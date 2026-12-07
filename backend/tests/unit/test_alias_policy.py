"""Unit tests for ambiguous skill alias match policies (R, C, Go)."""

from __future__ import annotations

import pytest

from app.services.alias_policy import (
    AMBIGUOUS_TERM_POLICIES,
    MatchPolicy,
    matches_in_free_text,
    matches_in_language_list,
    policy_for,
)
from app.services.skill_extractor import extract_skills
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def test_policies_for_ambiguous_terms() -> None:
    assert policy_for("R") is MatchPolicy.STRUCTURED_ONLY
    assert policy_for("C") is MatchPolicy.STRUCTURED_ONLY
    assert policy_for("Go") is MatchPolicy.CASE_SENSITIVE
    # Unambiguous aliases of the same skills stay standard.
    for term in ("golang", "r language", "r programming", "c language", "ansi c"):
        assert policy_for(term) is MatchPolicy.STANDARD, term
    assert policy_for("C++") is MatchPolicy.STANDARD
    assert policy_for("C#") is MatchPolicy.STANDARD
    assert policy_for("Python") is MatchPolicy.STANDARD


def test_every_ambiguous_term_exists_in_the_taxonomy(taxonomy: SkillTaxonomy) -> None:
    resolvable = set(taxonomy.alias_to_canonical)
    assert set(AMBIGUOUS_TERM_POLICIES) <= resolvable


# --- Go: case_sensitive ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Experience with Go", True),
        ("Go programming", True),
        ("Strong Go and Python skills", True),
        ("Go, Rust or C++", True),
        ("ready to go live", False),
        ("you will go above and beyond", False),
        ("GO", False),  # different casing is not the language
        ("Gopher", False),
        ("Django", False),
    ],
)
def test_go_case_sensitive_matching(text: str, expected: bool) -> None:
    assert matches_in_free_text(text, "Go", MatchPolicy.CASE_SENSITIVE) is expected


def test_go_known_false_positive_at_sentence_start() -> None:
    """Documented limitation: a capitalized verb "Go" outside the excluded phrases
    still matches. Update this test on purpose if that changes.
    """
    assert matches_in_free_text("Go above and beyond", "Go", MatchPolicy.CASE_SENSITIVE) is True


# --- Go: phrase exclusions (Neon dry-run residue) -----------------------------


@pytest.mark.parametrize(
    "text",
    [
        # Real excerpts from the dry run.
        "Vinted Go enhances the shipping experience",
        "IT Hardware equipment across Vinted Go locations across France",
        "Ensure that Vinted Go Warehouse IT equipment is tracked",
        "Projektsteuerung: Begleitung von Go Lives, Rollouts & Weiterentwicklung",
        "Go To Market",
        # Variants of the same phrases.
        "Go to market strategy",
        "GO TO MARKET",
        "Go-To-Market",
        "Ready to Go Live",
        "Go Live in Q3",
        "Go-Lives",
        "Amazon Go stores",
        "Pokémon Go and Pokemon Go fans",
    ],
)
def test_go_phrase_exclusions(text: str) -> None:
    assert matches_in_free_text(text, "Go", MatchPolicy.CASE_SENSITIVE) is False


@pytest.mark.parametrize(
    "text",
    [
        "Go developer",
        "Go engineer",
        "Senior Go Engineer",
        "Python, Go, or Bash",
        "Backend: Go, Node.js (NestJS, Nx, TypeScript)",
        "scripting in Bash/Python (Go is a plus).",
        "we use Go, Ruby, Python, and Scala",
        "Go Developer (Go To Market team)",
        "Vinted Go team hiring a Go engineer",
    ],
)
def test_go_real_mentions_survive_exclusions(text: str) -> None:
    assert matches_in_free_text(text, "Go", MatchPolicy.CASE_SENSITIVE) is True


def test_golang_alias_is_not_masked(taxonomy: SkillTaxonomy) -> None:
    assert "Go" in extract_skills("Backend Engineer (Golang)", taxonomy)
    assert "Go" in extract_skills("golang microservices for Go To Market", taxonomy)


def test_exclusions_only_apply_to_their_term() -> None:
    from app.services.alias_policy import mask_exclusions

    assert mask_exclusions("Go To Market", "Python") == "Go To Market"
    assert "Go" not in mask_exclusions("Go To Market", "Go")


def test_golang_alias_is_unambiguous() -> None:
    assert matches_in_free_text("Golang microservices", "golang", MatchPolicy.STANDARD)
    assert matches_in_free_text("GOLANG", "golang", MatchPolicy.STANDARD)


# --- R and C: structured_only ------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Our R&D team is growing",
        "Experience with R and ggplot2",
        "Plan C: ready to go live",
        "Grade C or above",
        "Series C startup",
        "C-level stakeholders",
        "Embedded C firmware",
    ],
)
def test_structured_only_terms_never_match_free_text(text: str) -> None:
    assert matches_in_free_text(text, "R", MatchPolicy.STRUCTURED_ONLY) is False
    assert matches_in_free_text(text, "C", MatchPolicy.STRUCTURED_ONLY) is False


def test_explicit_r_and_c_aliases_still_match() -> None:
    assert matches_in_free_text("Statistics in R language", "r language", MatchPolicy.STANDARD)
    assert matches_in_free_text("ANSI C on microcontrollers", "ansi c", MatchPolicy.STANDARD)


# --- standard: same boundaries as the extractor ------------------------------


@pytest.mark.parametrize(
    ("text", "term"),
    [
        ("We use C++ daily", "C++"),
        ("Build services in C#", "C#"),
        ("Python3 and FastAPI", "FastAPI"),
        ("node.js backends", "node.js"),
        ("Postgres and SQLAlchemy", "sqlalchemy"),
    ],
)
def test_standard_policy_agrees_with_extractor(
    taxonomy: SkillTaxonomy, text: str, term: str
) -> None:
    canonical = taxonomy.resolve(term)
    assert canonical is not None
    assert matches_in_free_text(text, term, MatchPolicy.STANDARD) is (
        canonical in extract_skills(text, taxonomy)
    )


def test_c_does_not_match_inside_cpp_or_csharp() -> None:
    assert not matches_in_free_text("C++ and C#", "C", MatchPolicy.STANDARD)
    assert not matches_in_free_text("C++ and C#", "C", MatchPolicy.CASE_SENSITIVE)


def test_extractor_applies_policies(taxonomy: SkillTaxonomy) -> None:
    """Inverted on purpose: this used to pin the false positives before the wiring."""
    assert "R" not in extract_skills("Our R&D team", taxonomy)
    assert "Go" not in extract_skills("go above and beyond", taxonomy)


# --- hyphen guard for case-sensitive terms -----------------------------------


@pytest.mark.parametrize(
    "text",
    ["Go-to-market strategy", "Own the Go-Live", "plan the go-live", "Go-based tooling"],
)
def test_case_sensitive_go_rejects_a_following_hyphen(text: str) -> None:
    assert matches_in_free_text(text, "Go", MatchPolicy.CASE_SENSITIVE) is False


def test_hyphen_guard_does_not_affect_standard_terms() -> None:
    assert matches_in_free_text("python-based tooling", "python", MatchPolicy.STANDARD)


# --- language-list exception for structured_only terms -----------------------

LANGUAGES = ("python", "c++", "c#", "rust", "sql", "sas", "java", "r", "c", "go")


@pytest.mark.parametrize(
    ("text", "term"),
    [
        ("Reading or writing C/C++ for firmware", "C"),
        ("C, C++ or Rust", "C"),
        ("C and C++", "C"),
        ("Java/C", "C"),
        ("Python, R and SQL", "R"),
        ("Python/R", "R"),
        ("SAS or R", "R"),
        ("R und Python", "R"),
        ("SAS & R", "R"),
        ("Statistik mit Python oder R", "R"),
    ],
)
def test_language_list_exception_keeps_real_mentions(text: str, term: str) -> None:
    assert matches_in_language_list(text, term, LANGUAGES) is True


@pytest.mark.parametrize(
    ("text", "term"),
    [
        ("Our R&D team", "R"),
        ("Python and R&D", "R"),
        ("Als erfahrene:r Projektplaner:in", "R"),
        ("eine*r Berater*in", "R"),
        ("Can lead C-level discussions", "C"),
        ("Python or C-level", "C"),
        ('<a class="c-link">', "C"),
        ("Plan C: ready to go live", "C"),
        ("python, r", "R"),  # term is case-sensitive: lone lowercase r is not R
    ],
)
def test_language_list_exception_rejects_false_positives(text: str, term: str) -> None:
    assert matches_in_language_list(text, term, LANGUAGES) is False


def test_language_list_known_limitation() -> None:
    """Documented edge: a non-language "C" directly followed by ", <language>" counts.

    "Series C, Python team" is rare; pinned so a later fix is a deliberate change.
    """
    assert matches_in_language_list("Series C, Python team", "C", LANGUAGES) is True


def test_language_list_needs_a_neighbor_other_than_itself() -> None:
    assert matches_in_language_list("R, R", "R", ("r",)) is False
    assert matches_in_language_list("", "R", LANGUAGES) is False


def test_empty_inputs_and_policy_strings() -> None:
    assert not matches_in_free_text("", "Go", MatchPolicy.CASE_SENSITIVE)
    assert not matches_in_free_text("Go", "  ", MatchPolicy.STANDARD)
    assert matches_in_free_text("Experience with Go", "Go", "case_sensitive")
    with pytest.raises(ValueError):
        matches_in_free_text("text", "Go", "fuzzy")
