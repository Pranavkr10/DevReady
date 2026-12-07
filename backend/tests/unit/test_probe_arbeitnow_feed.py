"""The Arbeitnow feed probe script, driven by a mocked HTTP transport (no network)."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "probe_arbeitnow_feed.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("probe_arbeitnow_feed", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


probe = _load_script()


def _page(slugs: list[str], *, created: list[int], has_next: bool, frm: int = 1) -> dict:
    return {
        "data": [{"slug": s, "created_at": c} for s, c in zip(slugs, created, strict=True)],
        "links": {"next": "https://example.test/?page=x" if has_next else None},
        "meta": {"per_page": len(slugs), "from": frm, "to": frm + len(slugs) - 1},
    }


def _run(responses: list[httpx.Response], **config) -> tuple[dict, list[int], list[float]]:
    requested: list[int] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(int(request.url.params["page"]))
        return responses[len(requested) - 1]

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = probe.run_probe(
            client,
            probe.ProbeConfig(**config),
            sleep=sleeps.append,
            clock=lambda: 0.0,
            now=lambda: datetime(2026, 12, 5, tzinfo=UTC),
        )
    return report, requested, sleeps


def test_follows_has_next_to_the_end_with_spacing() -> None:
    report, requested, sleeps = _run(
        [
            httpx.Response(200, json=_page(["a", "b"], created=[9, 8], has_next=True)),
            httpx.Response(200, json=_page(["b", "c"], created=[8, 7], has_next=True, frm=3)),
            httpx.Response(200, json=_page(["d"], created=[5], has_next=False, frm=5)),
        ],
        delay_seconds=15.0,
    )
    assert requested == [1, 2, 3]
    assert sleeps == [15.0, 15.0]
    assert report["ended_by"] == "feed_end"
    s = report["summary"]
    assert (s["pages_ok"], s["items_total"], s["unique_slugs"]) == (3, 5, 4)
    assert s["repeated_slugs"] == 1
    assert s["repeat_page_gaps"] == {1: 1}
    assert s["ordered_within_pages"] and s["ordered_across_pages"]
    assert s["meta_consistent"]
    assert s["rate_limited_after_requests"] is None


def test_stops_at_first_429_and_keeps_rate_limit_headers() -> None:
    report, requested, _ = _run(
        [
            httpx.Response(200, json=_page(["a"], created=[1], has_next=True)),
            httpx.Response(429, headers={"X-RateLimit-Limit": "20", "Server": "x"}),
            httpx.Response(200, json=_page(["never"], created=[1], has_next=False)),
        ]
    )
    assert requested == [1, 2]
    assert report["ended_by"] == "rate_limited"
    assert report["pages"][-1]["rate_limit_headers"] == {"x-ratelimit-limit": "20"}
    assert report["summary"]["rate_limited_after_requests"] == 1


def test_stops_at_max_pages_and_on_errors() -> None:
    report, requested, _ = _run(
        [httpx.Response(200, json=_page([f"s{i}"], created=[1], has_next=True)) for i in range(5)],
        max_pages=2,
    )
    assert requested == [1, 2]
    assert report["ended_by"] == "max_pages"

    report, _, _ = _run([httpx.Response(500)])
    assert report["ended_by"] == "error"

    report, _, _ = _run([httpx.Response(200, content=b"not json")])
    assert report["ended_by"] == "error"
    assert report["pages"][0]["error"] == "invalid_json"


def test_detects_inconsistent_meta_and_disorder() -> None:
    bad = _page(["a", "b"], created=[1, 5], has_next=False)
    bad["meta"]["from"] = 101
    report, _, _ = _run([httpx.Response(200, json=bad)])
    assert report["summary"]["meta_consistent"] is False
    assert report["summary"]["ordered_within_pages"] is False


def test_report_never_contains_descriptions() -> None:
    page = _page(["a"], created=[1], has_next=False)
    page["data"][0]["description"] = "<p>secret text</p>"
    report, _, _ = _run([httpx.Response(200, json=page)])
    assert "secret text" not in json.dumps(report)


def test_compare_reports_measures_overlap_and_page_shift() -> None:
    first, _, _ = _run(
        [
            httpx.Response(200, json=_page(["a", "b"], created=[9, 8], has_next=True)),
            httpx.Response(200, json=_page(["c"], created=[7], has_next=False)),
        ]
    )
    second, _, _ = _run(
        [
            httpx.Response(200, json=_page(["new", "a"], created=[10, 9], has_next=True)),
            httpx.Response(200, json=_page(["b", "c"], created=[8, 7], has_next=False)),
        ]
    )
    result = probe.compare_reports(first, second)
    assert (result["shared"], result["only_first"], result["only_second"]) == (3, 0, 1)
    assert result["page_shift_counts"] == {0: 2, 1: 1}
    assert result["page_shift_max"] == 1


def test_cli_refuses_fast_delay_and_existing_output(tmp_path: Path) -> None:
    out = tmp_path / "r.json"
    assert probe.main(["probe", "--out", str(out), "--delay", "1"]) == 2
    out.write_text("{}", encoding="utf-8")
    assert probe.main(["probe", "--out", str(out)]) == 2


def test_max_pages_must_be_positive() -> None:
    with pytest.raises(ValueError):
        _run([], max_pages=0)
