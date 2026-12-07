"""Unit tests for SkillTaxonomy loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.taxonomy import (
    DEFAULT_TAXONOMY_PATH,
    SkillTaxonomy,
    TaxonomyValidationError,
)


def test_load_default_curated_taxonomy() -> None:
    taxonomy = SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)

    assert len(taxonomy) >= 95
    expected_categories = {
        "programming_languages",
        "backend_frameworks",
        "frontend_frameworks",
        "databases",
        "machine_learning_ai",
        "cloud_platforms",
        "devops",
        "data_engineering",
        "testing_tools",
        "version_control",
    }
    assert expected_categories.issubset(taxonomy.categories)
    assert "Python" in taxonomy.canonical_names
    assert "FastAPI" in taxonomy.canonical_names
    assert "PostgreSQL" in taxonomy.canonical_names


def test_resolve_normalizes_case_and_whitespace() -> None:
    taxonomy = SkillTaxonomy.from_dict(
        {
            "skills": [
                {
                    "canonical": "Tailwind CSS",
                    "aliases": ["tailwindcss", "Tailwind"],
                    "category": "frontend_frameworks",
                }
            ]
        }
    )

    assert taxonomy.resolve("tailwind css") == "Tailwind CSS"
    assert taxonomy.resolve("  TAILWIND   CSS ") == "Tailwind CSS"
    assert taxonomy.resolve("TAILWINDCSS") == "Tailwind CSS"
    assert taxonomy.resolve("unknown-skill") is None


def test_get_by_category_returns_matching_entries() -> None:
    taxonomy = SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)
    databases = taxonomy.get_by_category("DATABASES")

    db_names = {entry.canonical for entry in databases}
    assert {"PostgreSQL", "MySQL", "Redis", "MongoDB"}.issubset(db_names)


def test_deduplicates_same_skill_aliases_without_conflict() -> None:
    taxonomy = SkillTaxonomy.from_dict(
        {
            "skills": [
                {
                    "canonical": "React",
                    "aliases": ["React", "reactjs", "ReactJS"],
                    "category": "frontend_frameworks",
                }
            ]
        }
    )

    assert taxonomy.entries[0].aliases == ("React", "reactjs")
    assert taxonomy.resolve("reactjs") == "React"


def test_rejects_duplicate_canonical_names_case_insensitive() -> None:
    payload = {
        "skills": [
            {"canonical": "Python", "aliases": [], "category": "programming_languages"},
            {"canonical": "python", "aliases": ["py"], "category": "programming_languages"},
        ]
    }

    with pytest.raises(TaxonomyValidationError, match="Duplicate canonical skill"):
        SkillTaxonomy.from_dict(payload)


def test_rejects_conflicting_alias_across_different_skills() -> None:
    payload = {
        "skills": [
            {"canonical": "Java", "aliases": ["js"], "category": "programming_languages"},
            {"canonical": "JavaScript", "aliases": ["js"], "category": "programming_languages"},
        ]
    }

    with pytest.raises(TaxonomyValidationError, match="Conflicting alias 'js'"):
        SkillTaxonomy.from_dict(payload)


def test_rejects_alias_conflicting_with_another_canonical_name() -> None:
    payload = {
        "skills": [
            {"canonical": "Go", "aliases": [], "category": "programming_languages"},
            {"canonical": "Golang", "aliases": ["go"], "category": "programming_languages"},
        ]
    }

    with pytest.raises(TaxonomyValidationError, match="Conflicting alias 'go'"):
        SkillTaxonomy.from_dict(payload)


@pytest.mark.parametrize(
    "bad_payload",
    [
        [],
        {},
        {"skills": "not-a-list"},
        {"skills": ["not-a-dict"]},
        {"skills": [{"canonical": "Python", "aliases": []}]},
        {"skills": [{"canonical": "", "aliases": [], "category": "languages"}]},
        {"skills": [{"canonical": "Python", "aliases": [], "category": "   "}]},
        {"skills": [{"canonical": "Python", "aliases": "py", "category": "languages"}]},
        {"skills": [{"canonical": "Python", "aliases": [""], "category": "languages"}]},
        {"skills": [{"canonical": "Python", "aliases": [123], "category": "languages"}]},
    ],
)
def test_rejects_invalid_taxonomy_schema(bad_payload: object) -> None:
    with pytest.raises(TaxonomyValidationError):
        SkillTaxonomy.from_dict(bad_payload)


def test_rejects_missing_or_malformed_json_file(tmp_path: Path) -> None:
    missing_file = tmp_path / "does_not_exist.json"
    with pytest.raises(TaxonomyValidationError, match="Unable to read"):
        SkillTaxonomy.from_json_file(missing_file)

    malformed_file = tmp_path / "broken.json"
    malformed_file.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(TaxonomyValidationError, match="Invalid JSON"):
        SkillTaxonomy.from_json_file(malformed_file)


# --- taxonomy version ----------------------------------------------------------


def test_file_version_is_the_sha256_prefix_of_the_file_bytes() -> None:
    import hashlib

    from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy

    expected = hashlib.sha256(DEFAULT_TAXONOMY_PATH.read_bytes()).hexdigest()[:16]
    assert SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH).version == expected


def test_version_is_deterministic_and_tracks_content() -> None:
    from app.services.taxonomy import SkillTaxonomy

    payload = {"skills": [{"canonical": "Python", "aliases": ["py"], "category": "language"}]}
    first = SkillTaxonomy.from_dict(payload).version
    assert first == SkillTaxonomy.from_dict(payload).version
    assert len(first) == 16

    payload["skills"][0]["aliases"].append("python3")
    assert SkillTaxonomy.from_dict(payload).version != first
