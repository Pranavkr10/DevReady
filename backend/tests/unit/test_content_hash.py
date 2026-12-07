"""Unit tests for job posting content fingerprints."""

from __future__ import annotations

from app.repositories.job_repository import compute_content_hash


def _h(**overrides: str | None) -> str:
    fields: dict = {
        "company": "Acme",
        "title": "Backend Dev",
        "location": "Berlin",
        "description_clean": "Python and FastAPI",
    }
    fields.update(overrides)
    return compute_content_hash(**fields)


def test_hash_ignores_case_and_whitespace() -> None:
    assert _h() == _h(
        company=" acme ", title="backend   dev", description_clean="python and\nFastAPI"
    )


def test_hash_changes_with_content() -> None:
    base = _h()
    assert _h(company="Other") != base
    assert _h(title="Frontend Dev") != base
    assert _h(location="Munich") != base
    assert _h(description_clean="Go and gRPC") != base


def test_hash_treats_missing_location_as_empty() -> None:
    assert _h(location=None) == _h(location="")
    assert len(_h()) == 64
