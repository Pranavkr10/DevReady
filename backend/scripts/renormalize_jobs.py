"""Recompute job normalization from the stored raw descriptions.

Runs the current normalization (HTML cleaning, remote inference, skill
extraction, content hash) on every stored job and reports what would change.

Run from the backend/ directory:

    python scripts/renormalize_jobs.py                     # dry run against DATABASE_URL
    python scripts/renormalize_jobs.py --from-json rows.json
    python scripts/renormalize_jobs.py --report report.json

DRY RUN IS THE DEFAULT: it only SELECTs. ``--apply`` writes the recomputed
fields back with UPDATE statements (never DELETE) and additionally requires
``--i-have-reviewed-the-dry-run`` and ``--expected-changed-rows N`` (the
"changed" count from the reviewed dry run; apply aborts if it differs).

Apply safety:

- One transaction for all rows: either every UPDATE commits or none does.
- Only the columns in ``UPDATED_FIELDS`` that actually changed are SET.
  Identity and lifecycle columns (``PROTECTED_FIELDS``: id, source,
  external_id, first_seen_at, last_seen_at, expires_at, is_expired, ...) are
  never written.
- Rows are addressed by primary key, with a compare-and-swap guard on the
  values that were read (last_seen_at, content_hash, is_remote). A sync touches
  last_seen_at on every row it sees, so a sync that ran after the read makes the
  guard fail. Any guard failure rolls the whole transaction back and nothing is
  written; re-run the dry run and apply again.

Assumption: before this change ``is_remote`` was copied verbatim from the
provider's flag, so the stored value is used as the provider flag. Hybrid
wording in the title or location still overrides it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.clients.job_api_client import RawJobPosting  # noqa: E402
from app.services.job_ingestor import normalize_raw_job  # noqa: E402
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy  # noqa: E402

FIELDS = (
    "id",
    "source",
    "external_id",
    "title",
    "company",
    "location",
    "tags",
    "employment_types",
    "description_raw",
    "description_clean",
    "is_remote",
    "required_skills",
    "preferred_skills",
    "content_hash",
    "last_seen_at",
)
UPDATED_FIELDS = (
    "description_clean",
    "is_remote",
    "required_skills",
    "preferred_skills",
    "content_hash",
)
# Never written by --apply. Checked at import time.
PROTECTED_FIELDS = (
    "id",
    "source",
    "external_id",
    "title",
    "company",
    "location",
    "tags",
    "employment_types",
    "description_raw",
    "url",
    "published_at",
    "first_seen_at",
    "last_seen_at",
    "expires_at",
    "is_expired",
)
assert not set(UPDATED_FIELDS) & set(PROTECTED_FIELDS)
# Values read with the row and re-checked by the UPDATE (compare-and-swap).
GUARD_FIELDS = ("last_seen_at", "content_hash", "is_remote")

_MARKUP_RE = re.compile(r"<\s*/?\s*(?:a|p|em|strong|span|div|br|li|ul|ol|b|i|h[1-6])\b", re.I)
WATCHED_SKILLS = ("Go", "C", "R")


@dataclass(frozen=True)
class RowChange:
    key: str
    title: str
    before: dict[str, Any]
    after: dict[str, Any]

    @property
    def changed_fields(self) -> list[str]:
        return [f for f in UPDATED_FIELDS if self.before[f] != self.after[f]]


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = json.loads(value)
    return [str(v) for v in value]


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"true", "t", "1"}
    return bool(value)


def recompute(row: Mapping[str, Any], taxonomy: SkillTaxonomy) -> RowChange:
    """Apply current normalization to one stored row. Pure: no I/O."""
    before = {
        "description_clean": row["description_clean"] or "",
        "is_remote": _as_bool(row["is_remote"]),
        "required_skills": sorted(_as_list(row["required_skills"])),
        "preferred_skills": sorted(_as_list(row["preferred_skills"])),
        "content_hash": row["content_hash"],
    }
    record = normalize_raw_job(
        RawJobPosting(
            title=row["title"],
            company=row["company"],
            description=row["description_raw"] or "",
            url="",
            source=row["source"],
            published_at=None,
            salary_min=None,
            salary_max=None,
            external_id=row["external_id"],
            location=row["location"],
            remote=before["is_remote"],
            tags=_as_list(row["tags"]),
            job_types=_as_list(row.get("employment_types")),
        ),
        taxonomy,
    )
    after = {
        "description_clean": record.description_clean,
        "is_remote": record.is_remote,
        "required_skills": sorted(record.required_skills),
        "preferred_skills": sorted(record.preferred_skills),
        "content_hash": record.content_hash,
    }
    return RowChange(
        key=f"{row['source']}:{row['external_id']}",
        title=row["title"],
        before=before,
        after=after,
    )


def _skills(values: Mapping[str, Any]) -> set[str]:
    return set(values["required_skills"]) | set(values["preferred_skills"])


def build_report(changes: list[RowChange], *, example_limit: int = 15) -> dict[str, Any]:
    """Aggregate before/after impact across all rows."""
    total = len(changes)
    skills_before: Counter[str] = Counter()
    skills_after: Counter[str] = Counter()
    for change in changes:
        skills_before.update(_skills(change.before))
        skills_after.update(_skills(change.after))

    skill_deltas = {
        skill: {"before": skills_before[skill], "after": skills_after[skill]}
        for skill in sorted(set(skills_before) | set(skills_after))
        if skills_before[skill] != skills_after[skill]
    }
    to_remote = [c for c in changes if not c.before["is_remote"] and c.after["is_remote"]]
    from_remote = [c for c in changes if c.before["is_remote"] and not c.after["is_remote"]]
    skill_changed = [c for c in changes if _skills(c.before) != _skills(c.after)]

    hashes_after = Counter(c.after["content_hash"] for c in changes)
    shared_hash_groups = {h: n for h, n in hashes_after.items() if n > 1}

    def example(change: RowChange) -> dict[str, Any]:
        return {
            "key": change.key,
            "title": change.title[:90],
            "removed_skills": sorted(_skills(change.before) - _skills(change.after)),
            "added_skills": sorted(_skills(change.after) - _skills(change.before)),
        }

    return {
        "rows": total,
        "rows_with_any_change": sum(1 for c in changes if c.changed_fields),
        "fields_changed": {
            field: sum(1 for c in changes if field in c.changed_fields) for field in UPDATED_FIELDS
        },
        "html_markup_in_description_clean": {
            "before": sum(1 for c in changes if _MARKUP_RE.search(c.before["description_clean"])),
            "after": sum(1 for c in changes if _MARKUP_RE.search(c.after["description_clean"])),
        },
        "remote": {
            "before": sum(1 for c in changes if c.before["is_remote"]),
            "after": sum(1 for c in changes if c.after["is_remote"]),
            "to_true": [f"{c.title[:70]} [{c.key}]" for c in to_remote],
            "to_false": [f"{c.title[:70]} [{c.key}]" for c in from_remote],
        },
        "skills": {
            "jobs_with_changed_skills": len(skill_changed),
            "jobs_without_skills": {
                "before": sum(1 for c in changes if not _skills(c.before)),
                "after": sum(1 for c in changes if not _skills(c.after)),
            },
            "skill_mentions": {
                "before": sum(skills_before.values()),
                "after": sum(skills_after.values()),
            },
            "watched": {
                s: {"before": skills_before[s], "after": skills_after[s]} for s in WATCHED_SKILLS
            },
            "all_count_changes": skill_deltas,
            "examples": [example(c) for c in skill_changed[:example_limit]],
        },
        "content_hash": {
            "changed": sum(1 for c in changes if "content_hash" in c.changed_fields),
            "groups_sharing_a_hash_after": len(shared_hash_groups),
        },
    }


def print_report(report: dict[str, Any]) -> None:
    print(f"Rows analysed: {report['rows']}  (changed: {report['rows_with_any_change']})")
    print("Fields that would change:")
    for field, count in report["fields_changed"].items():
        print(f"  {field:<18} {count}")
    markup = report["html_markup_in_description_clean"]
    print(f"HTML markup in description_clean: {markup['before']} -> {markup['after']}")
    remote = report["remote"]
    print(f"is_remote=true: {remote['before']} -> {remote['after']}")
    for line in remote["to_true"]:
        print(f"  + {line}")
    for line in remote["to_false"]:
        print(f"  - {line}")
    skills = report["skills"]
    print(f"Jobs whose skills change: {skills['jobs_with_changed_skills']}")
    print(
        "Jobs with no skills: "
        f"{skills['jobs_without_skills']['before']} -> {skills['jobs_without_skills']['after']}"
    )
    print(
        "Skill mentions: "
        f"{skills['skill_mentions']['before']} -> {skills['skill_mentions']['after']}"
    )
    for name, counts in skills["watched"].items():
        print(f"  {name:<3} {counts['before']:>3} -> {counts['after']}")
    others = {k: v for k, v in skills["all_count_changes"].items() if k not in WATCHED_SKILLS}
    if others:
        print("  other skills with changed counts:")
        for name, counts in others.items():
            print(f"    {name:<14} {counts['before']:>3} -> {counts['after']}")
    content_hash = report["content_hash"]
    print(
        f"content_hash changes: {content_hash['changed']} "
        f"(groups sharing a hash afterwards: {content_hash['groups_sharing_a_hash_after']})"
    )


# --- data access -------------------------------------------------------------


async def load_rows_from_database() -> list[dict[str, Any]]:
    from sqlalchemy import select

    from app.core.config import settings
    from app.core.database import create_db_engine
    from app.models.job import JobPosting

    engine = create_db_engine(settings.DATABASE_URL.get_secret_value())
    try:
        async with engine.connect() as conn:
            columns = [getattr(JobPosting, f) for f in FIELDS]
            result = await conn.execute(select(*columns).order_by(JobPosting.external_id))
            return [dict(row._mapping) for row in result]
    finally:
        await engine.dispose()


def load_rows_from_json(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data["rows"] if isinstance(data, dict) else data
    optional = {"id", "employment_types", "last_seen_at"}
    missing = [f for f in FIELDS if f not in rows[0] and f not in optional]
    if missing:
        raise SystemExit(f"JSON rows are missing fields: {', '.join(missing)}")
    return rows


class ConcurrentChangeError(RuntimeError):
    """A row changed between the read and the UPDATE; the transaction was rolled back."""

    def __init__(self, keys: list[str]) -> None:
        super().__init__(f"{len(keys)} row(s) changed since they were read: {', '.join(keys[:10])}")
        self.keys = keys


async def apply_changes(changes: Iterable[RowChange], rows: list[dict[str, Any]]) -> int:
    """UPDATE changed rows in one transaction, guarded by compare-and-swap.

    Never deletes. Raises ``ConcurrentChangeError`` (after rolling back every
    UPDATE in this run) if any guarded row no longer matches what was read.
    """
    from sqlalchemy import update

    from app.core.config import settings
    from app.core.database import create_db_engine
    from app.models.job import JobPosting

    by_key = {f"{r['source']}:{r['external_id']}": r for r in rows}
    pending = [c for c in changes if c.changed_fields]
    engine = create_db_engine(settings.DATABASE_URL.get_secret_value())
    conflicts: list[str] = []
    try:
        async with engine.begin() as conn:
            for change in pending:
                row = by_key[change.key]
                if row.get("id") is None or row.get("last_seen_at") is None:
                    raise ValueError(f"{change.key}: rows for --apply need id and last_seen_at")
                values = {f: change.after[f] for f in change.changed_fields}
                result = await conn.execute(
                    update(JobPosting)
                    .where(
                        JobPosting.id == row["id"],
                        JobPosting.last_seen_at == row["last_seen_at"],
                        JobPosting.content_hash == change.before["content_hash"],
                        JobPosting.is_remote == change.before["is_remote"],
                    )
                    .values(**values)
                )
                if result.rowcount != 1:
                    conflicts.append(change.key)
            if conflicts:
                # Raising inside begin() rolls back every UPDATE above.
                raise ConcurrentChangeError(conflicts)
    finally:
        await engine.dispose()
    return len(pending)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from-json", type=Path, help="read rows from a JSON export")
    parser.add_argument("--report", type=Path, help="write the full report as JSON")
    parser.add_argument("--apply", action="store_true", help="write changes (UPDATE only)")
    parser.add_argument("--i-have-reviewed-the-dry-run", action="store_true", dest="reviewed")
    parser.add_argument(
        "--expected-changed-rows",
        type=int,
        help="with --apply: the 'changed' count from the reviewed dry run",
    )
    args = parser.parse_args(argv)

    if args.apply and args.from_json:
        parser.error("--apply works only against the database, not --from-json")
    if args.apply and not args.reviewed:
        parser.error("--apply also requires --i-have-reviewed-the-dry-run")
    if args.apply and args.expected_changed_rows is None:
        parser.error("--apply also requires --expected-changed-rows N from the dry run")

    taxonomy = SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)
    rows = (
        load_rows_from_json(args.from_json)
        if args.from_json
        else asyncio.run(load_rows_from_database())
    )
    changes = [recompute(row, taxonomy) for row in rows]
    report = build_report(changes)
    print("DRY RUN: nothing is written." if not args.apply else "APPLY MODE")
    print_report(report)
    if args.report:
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Full report written to {args.report}")

    if args.apply:
        if report["rows_with_any_change"] != args.expected_changed_rows:
            print(
                f"ABORTED: {report['rows_with_any_change']} rows would change, "
                f"expected {args.expected_changed_rows}. Nothing was written."
            )
            return 3
        try:
            updated = asyncio.run(apply_changes(changes, rows))
        except ConcurrentChangeError as exc:
            print(f"ABORTED and rolled back: {exc}. Nothing was written; re-run the dry run.")
            return 4
        print(f"Updated {updated} rows. No rows were deleted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
