"""Measure the Arbeitnow feed: its real size, pagination, duplicates and rate limit.

Read-only: it sends GET requests to the public API and writes a JSON report.
It never touches the database. Run from the backend/ directory:

    python scripts/probe_arbeitnow_feed.py probe --out .feed-probes/2026-12-05.json
    python scripts/probe_arbeitnow_feed.py compare .feed-probes/day1.json .feed-probes/day2.json

Be polite to a free API: the default spacing is one request every 15 seconds,
the run stops at the first HTTP 429 or error, and you should run it at most
once a day. The report keeps job slugs (public identifiers) and a few
timestamps per page, never job descriptions.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.clients.job_api_client import ARBEITNOW_API_URL  # noqa: E402

REPORT_VERSION = 1
USER_AGENT = "feed-size-probe/1.0"
RATE_LIMIT_HEADER_PREFIXES = ("x-ratelimit", "ratelimit", "retry-after")


@dataclass(frozen=True, slots=True)
class ProbeConfig:
    delay_seconds: float = 15.0
    max_pages: int = 60
    timeout_seconds: float = 30.0
    start_page: int = 1


def _rate_limit_headers(response: httpx.Response) -> dict[str, str]:
    return {
        name.lower(): value
        for name, value in response.headers.items()
        if name.lower().startswith(RATE_LIMIT_HEADER_PREFIXES)
    }


def _created_at_range(items: list[dict[str, Any]]) -> tuple[int | None, int | None, bool]:
    """(min, max, non_increasing) of the integer created_at values on one page."""
    values = [item["created_at"] for item in items if isinstance(item.get("created_at"), int)]
    if not values:
        return None, None, True
    non_increasing = all(a >= b for a, b in zip(values, values[1:], strict=False))
    return min(values), max(values), non_increasing


def run_probe(
    client: httpx.Client,
    config: ProbeConfig,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Fetch pages until the feed ends, the page limit is hit, or a request fails."""
    if config.max_pages < 1:
        raise ValueError("max_pages must be >= 1.")
    started_at = now()
    start = clock()
    pages: list[dict[str, Any]] = []
    page = config.start_page
    ended_by = "max_pages"
    while len(pages) < config.max_pages:
        if pages:
            sleep(config.delay_seconds)
        offset = round(clock() - start, 1)
        try:
            response = client.get(ARBEITNOW_API_URL, params={"page": page})
        except httpx.HTTPError as exc:
            pages.append({"page": page, "t": offset, "error": type(exc).__name__})
            ended_by = "error"
            break
        record: dict[str, Any] = {
            "page": page,
            "t": offset,
            "status": response.status_code,
            "bytes": len(response.content),
            "rate_limit_headers": _rate_limit_headers(response),
        }
        if response.status_code == 429:
            pages.append(record)
            ended_by = "rate_limited"
            break
        if response.status_code != 200:
            pages.append(record)
            ended_by = "error"
            break
        try:
            payload = response.json()
            items = payload["data"]
        except (ValueError, KeyError, TypeError):
            record["error"] = "invalid_json"
            pages.append(record)
            ended_by = "error"
            break
        links = payload.get("links") if isinstance(payload.get("links"), dict) else {}
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        created_min, created_max, ordered = _created_at_range(items)
        record.update(
            {
                "items": len(items),
                "has_next": bool(links.get("next")),
                "meta_per_page": meta.get("per_page"),
                "meta_from": meta.get("from"),
                "meta_to": meta.get("to"),
                "created_at_min": created_min,
                "created_at_max": created_max,
                "created_at_non_increasing": ordered,
                "slugs": [str(item.get("slug", "")) for item in items],
            }
        )
        pages.append(record)
        if not record["has_next"]:
            ended_by = "feed_end"
            break
        page += 1
    return {
        "report_version": REPORT_VERSION,
        "started_at": started_at.isoformat(),
        "config": {
            "delay_seconds": config.delay_seconds,
            "max_pages": config.max_pages,
            "start_page": config.start_page,
        },
        "ended_by": ended_by,
        "pages": pages,
        "summary": summarize_pages(pages),
    }


def summarize_pages(pages: list[dict[str, Any]]) -> dict[str, Any]:
    ok_pages = [p for p in pages if p.get("status") == 200 and "slugs" in p]
    occurrences: dict[str, list[int]] = defaultdict(list)
    for record in ok_pages:
        for slug in record["slugs"]:
            occurrences[slug].append(record["page"])
    repeated = {slug: where for slug, where in occurrences.items() if len(where) > 1}
    gaps = Counter(where[1] - where[0] for where in repeated.values())
    cross_page_ordered = all(
        a["created_at_min"] is None
        or b["created_at_max"] is None
        or a["created_at_min"] >= b["created_at_max"]
        for a, b in zip(ok_pages, ok_pages[1:], strict=False)
    )
    return {
        "pages_ok": len(ok_pages),
        "items_total": sum(p["items"] for p in ok_pages),
        "unique_slugs": len(occurrences),
        "repeated_slugs": len(repeated),
        "repeat_page_gaps": dict(sorted(gaps.items())),
        "page_sizes": [p["items"] for p in ok_pages],
        "bytes_total": sum(p.get("bytes", 0) for p in pages),
        "ordered_within_pages": all(p["created_at_non_increasing"] for p in ok_pages),
        "ordered_across_pages": cross_page_ordered,
        "meta_consistent": all(
            p["meta_per_page"] == p["items"]
            and p["meta_to"] is not None
            and p["meta_from"] is not None
            and p["meta_to"] - p["meta_from"] + 1 == p["items"]
            for p in ok_pages
        ),
        "rate_limited_after_requests": (
            len(pages) - 1 if pages and pages[-1].get("status") == 429 else None
        ),
    }


def compare_reports(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    """Overlap of two probe runs and how far shared jobs moved between pages."""

    def first_page_by_slug(report: dict[str, Any]) -> dict[str, int]:
        found: dict[str, int] = {}
        for record in report["pages"]:
            for slug in record.get("slugs", []):
                found.setdefault(slug, record["page"])
        return found

    a = first_page_by_slug(first)
    b = first_page_by_slug(second)
    shared = sorted(set(a) & set(b))
    shifts = [b[slug] - a[slug] for slug in shared]
    covered = min(first["summary"]["pages_ok"], second["summary"]["pages_ok"])
    a_window = {slug for slug, page in a.items() if page < first["config"]["start_page"] + covered}
    b_window = {slug for slug, page in b.items() if page < second["config"]["start_page"] + covered}
    return {
        "first_started_at": first["started_at"],
        "second_started_at": second["started_at"],
        "unique_first": len(a),
        "unique_second": len(b),
        "shared": len(shared),
        "only_first": len(set(a) - set(b)),
        "only_second": len(set(b) - set(a)),
        "pages_compared": covered,
        "only_first_within_common_pages": len(a_window - set(b)),
        "only_second_within_common_pages": len(b_window - set(a)),
        "page_shift_median": statistics.median(shifts) if shifts else None,
        "page_shift_max": max(shifts) if shifts else None,
        "page_shift_counts": dict(sorted(Counter(shifts).items())),
    }


def _print_summary(report: dict[str, Any]) -> None:
    s = report["summary"]
    print(f"ended_by={report['ended_by']} pages_ok={s['pages_ok']} items={s['items_total']}")
    print(f"unique_slugs={s['unique_slugs']} repeated_slugs={s['repeated_slugs']}")
    print(f"page_sizes={s['page_sizes']}")
    print(
        f"ordered_within_pages={s['ordered_within_pages']} "
        f"ordered_across_pages={s['ordered_across_pages']} meta_consistent={s['meta_consistent']}"
    )
    if s["rate_limited_after_requests"] is not None:
        print(f"rate_limited_after_requests={s['rate_limited_after_requests']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    probe = sub.add_parser("probe", help="fetch pages slowly and write a report")
    probe.add_argument("--out", type=Path, required=True)
    probe.add_argument("--delay", type=float, default=15.0)
    probe.add_argument("--max-pages", type=int, default=60)
    probe.add_argument("--start-page", type=int, default=1)
    compare = sub.add_parser("compare", help="compare two probe reports")
    compare.add_argument("first", type=Path)
    compare.add_argument("second", type=Path)
    args = parser.parse_args(argv)

    if args.command == "compare":
        first = json.loads(args.first.read_text(encoding="utf-8"))
        second = json.loads(args.second.read_text(encoding="utf-8"))
        print(json.dumps(compare_reports(first, second), indent=1))
        return 0

    if args.delay < 5:
        print("error: --delay below 5 seconds is not allowed for this free API", file=sys.stderr)
        return 2
    if args.out.exists():
        print(f"error: {args.out} exists; choose a new file", file=sys.stderr)
        return 2
    config = ProbeConfig(
        delay_seconds=args.delay, max_pages=args.max_pages, start_page=args.start_page
    )
    with httpx.Client(timeout=config.timeout_seconds, headers={"User-Agent": USER_AGENT}) as client:
        report = run_probe(client, config)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    _print_summary(report)
    print(f"report: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
