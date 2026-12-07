"""Tests for scripts/renormalize_jobs.py (dry run by default; apply only on SQLite)."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.job import JobPosting
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy
from tests.integration.conftest import BACKEND_ROOT

ESCAPED = (
    "&lt;p&gt;Sell to the C-suite. Launch our go-to-market.&lt;/p&gt;"
    "&lt;a class=&quot;c-link&quot; href=&quot;https://x&quot;&gt;Privacy&lt;/a&gt;"
)


def _row(external_id: str, **overrides) -> dict:
    row = {
        "id": None,
        "source": "arbeitnow",
        "external_id": external_id,
        "title": "Account Executive",
        "company": "Acme",
        "location": "Paris",
        "tags": [],
        "employment_types": [],
        "description_raw": "<p>Sales role.</p>",
        "description_clean": "Sales role.",
        "is_remote": False,
        "required_skills": [],
        "preferred_skills": [],
        "content_hash": "old",
    }
    row.update(overrides)
    return row


# Shaped like the stored (old) values the audit found in Neon.
ROWS = [
    _row(
        "tide",
        description_raw=ESCAPED,
        description_clean=(
            'Sell to the C-suite. Launch our go-to-market.<a class="c-link" '
            'href="https://x">Privacy</a>'
        ),
        required_skills=["C", "Go"],
    ),
    _row(
        "lilt", title="Native Language Specialist - Dutch - Remote", location="Netherlands (Remote)"
    ),
    _row("hybrid", title="Controller | Flexible Remote-Option", location="Hamburg", is_remote=True),
    _row(
        "firmware",
        title="Embedded Engineer",
        description_raw="<p>Reading or writing C/C++ for firmware.</p>",
        description_clean="Reading or writing C/C++ for firmware.",
        required_skills=["C", "C++"],
    ),
    _row(
        "simvia",
        title="Senior Product Designer",
        tags=json.dumps(["Product"]),  # JSON columns may arrive as strings
        description_raw="<p>every R&amp;D member</p>",
        description_clean="every R&D member",
        required_skills=json.dumps(["R"]),
    ),
]


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "renormalize_jobs", BACKEND_ROOT / "scripts" / "renormalize_jobs.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module via sys.modules
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def test_recompute_and_report(script: ModuleType, taxonomy: SkillTaxonomy) -> None:
    changes = {c.key: c for c in (script.recompute(r, taxonomy) for r in ROWS)}

    tide = changes["arbeitnow:tide"]
    assert (
        tide.after["description_clean"] == "Sell to the C-suite. Launch our go-to-market.\nPrivacy"
    )
    assert tide.after["required_skills"] == []
    assert {"description_clean", "required_skills", "content_hash"} <= set(tide.changed_fields)

    assert changes["arbeitnow:lilt"].after["is_remote"] is True
    assert changes["arbeitnow:hybrid"].after["is_remote"] is False
    assert changes["arbeitnow:firmware"].after["required_skills"] == ["C", "C++"]
    assert changes["arbeitnow:simvia"].after["required_skills"] == []

    report = script.build_report(list(changes.values()))
    assert report["rows"] == 5
    assert report["html_markup_in_description_clean"] == {"before": 1, "after": 0}
    assert report["remote"]["before"] == 1 and report["remote"]["after"] == 1
    assert len(report["remote"]["to_true"]) == 1 and len(report["remote"]["to_false"]) == 1
    assert report["skills"]["watched"]["C"] == {"before": 2, "after": 1}
    assert report["skills"]["watched"]["Go"] == {"before": 1, "after": 0}
    assert report["skills"]["watched"]["R"] == {"before": 1, "after": 0}


def test_cli_dry_run_from_json(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    export = tmp_path / "rows.json"
    export.write_text(json.dumps(ROWS), encoding="utf-8")
    report_path = tmp_path / "report.json"

    assert script.main(["--from-json", str(export), "--report", str(report_path)]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN: nothing is written." in out
    assert "is_remote=true: 1 -> 1" in out
    assert json.loads(report_path.read_text(encoding="utf-8"))["rows"] == 5


def test_apply_requires_explicit_review_flag(script: ModuleType) -> None:
    with pytest.raises(SystemExit) as info:
        script.main(["--apply"])
    assert info.value.code == 2
    with pytest.raises(SystemExit):
        script.main(["--apply", "--from-json", "x.json", "--i-have-reviewed-the-dry-run"])


NOW = datetime(2026, 12, 5, tzinfo=UTC)


@pytest.fixture
def seeded_db(script: ModuleType, migrated_db_url: str, monkeypatch: pytest.MonkeyPatch):
    """The ROWS stored in a migrated SQLite database; yields a sync engine."""
    sync_url = migrated_db_url.replace("sqlite+aiosqlite", "sqlite")
    engine = create_engine(sync_url)
    with Session(engine) as session:
        for row in ROWS:
            session.add(
                JobPosting(
                    external_id=row["external_id"],
                    source=row["source"],
                    content_hash=row["content_hash"],
                    title=row["title"],
                    company=row["company"],
                    location=row["location"],
                    is_remote=row["is_remote"],
                    tags=json.loads(row["tags"]) if isinstance(row["tags"], str) else row["tags"],
                    description_raw=row["description_raw"],
                    description_clean=row["description_clean"],
                    url="https://x",
                    required_skills=script._as_list(row["required_skills"]),
                    preferred_skills=[],
                    first_seen_at=NOW - timedelta(days=3),
                    last_seen_at=NOW,
                    expires_at=NOW + timedelta(days=30),
                )
            )
        session.commit()
    monkeypatch.setattr(settings, "DATABASE_URL", SecretStr(migrated_db_url))
    yield engine
    engine.dispose()


def _snapshot(engine) -> dict[str, dict]:
    with Session(engine) as session:
        return {
            r.external_id: {
                "id": r.id,
                "description_clean": r.description_clean,
                "is_remote": r.is_remote,
                "required_skills": list(r.required_skills),
                "content_hash": r.content_hash,
                "first_seen_at": r.first_seen_at.replace(tzinfo=UTC),
                "last_seen_at": r.last_seen_at.replace(tzinfo=UTC),
                "expires_at": r.expires_at.replace(tzinfo=UTC),
                "is_expired": r.is_expired,
                "url": r.url,
                "description_raw": r.description_raw,
            }
            for r in session.execute(select(JobPosting)).scalars()
        }


def test_protected_fields_are_never_updated(script: ModuleType) -> None:
    assert not set(script.UPDATED_FIELDS) & set(script.PROTECTED_FIELDS)
    assert {"first_seen_at", "last_seen_at", "expires_at", "id"} <= set(script.PROTECTED_FIELDS)


def test_apply_requires_expected_count(script: ModuleType) -> None:
    with pytest.raises(SystemExit) as info:
        script.main(["--apply", "--i-have-reviewed-the-dry-run"])
    assert info.value.code == 2


def test_apply_updates_in_place_and_never_deletes(
    script: ModuleType, seeded_db, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _snapshot(seeded_db)
    args = ["--apply", "--i-have-reviewed-the-dry-run", "--expected-changed-rows", "5"]
    assert script.main(args) == 0
    assert "Updated 5 rows. No rows were deleted." in capsys.readouterr().out

    with Session(seeded_db) as session:
        assert session.execute(select(func.count()).select_from(JobPosting)).scalar_one() == 5
    after = _snapshot(seeded_db)
    assert after["tide"]["required_skills"] == []
    assert "<a" not in after["tide"]["description_clean"]
    assert after["lilt"]["is_remote"] is True
    assert after["hybrid"]["is_remote"] is False
    assert after["firmware"]["required_skills"] == ["C", "C++"]
    for key, row in after.items():
        for column in (
            "id",
            "first_seen_at",
            "last_seen_at",
            "expires_at",
            "is_expired",
            "url",
            "description_raw",
        ):
            assert row[column] == before[key][column], (key, column)


def test_apply_is_idempotent(
    script: ModuleType, seeded_db, capsys: pytest.CaptureFixture[str]
) -> None:
    base = ["--apply", "--i-have-reviewed-the-dry-run", "--expected-changed-rows"]
    assert script.main([*base, "5"]) == 0
    first = _snapshot(seeded_db)
    capsys.readouterr()
    assert script.main([*base, "0"]) == 0
    assert "Updated 0 rows." in capsys.readouterr().out
    assert _snapshot(seeded_db) == first


def test_apply_only_sets_changed_columns(script: ModuleType, seeded_db) -> None:
    import asyncio

    rows = asyncio.run(script.load_rows_from_database())
    taxonomy = SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)
    changes = [script.recompute(r, taxonomy) for r in rows]
    firmware = next(c for c in changes if c.key.endswith(":firmware"))
    # Skills and remote are already right; only the hash (seeded as "old") differs.
    assert firmware.changed_fields == ["content_hash"]


def test_expected_count_mismatch_writes_nothing(
    script: ModuleType, seeded_db, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _snapshot(seeded_db)
    args = ["--apply", "--i-have-reviewed-the-dry-run", "--expected-changed-rows", "4"]
    assert script.main(args) == 3
    assert "Nothing was written." in capsys.readouterr().out
    assert _snapshot(seeded_db) == before


def test_concurrent_change_rolls_back_everything(script: ModuleType, seeded_db) -> None:
    import asyncio

    rows = asyncio.run(script.load_rows_from_database())
    taxonomy = SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)
    changes = [script.recompute(r, taxonomy) for r in rows]

    # A sync runs between the read and the apply and touches one row.
    with Session(seeded_db) as session:
        lilt = session.execute(
            select(JobPosting).where(JobPosting.external_id == "lilt")
        ).scalar_one()
        lilt.last_seen_at = NOW + timedelta(hours=1)
        session.commit()
    before = _snapshot(seeded_db)

    with pytest.raises(script.ConcurrentChangeError) as info:
        asyncio.run(script.apply_changes(changes, rows))
    assert info.value.keys == ["arbeitnow:lilt"]
    assert _snapshot(seeded_db) == before  # the other four UPDATEs were rolled back
