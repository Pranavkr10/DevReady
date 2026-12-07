"""Unit tests for deterministic canonical skill extraction."""

from __future__ import annotations

import pytest

from app.services.skill_extractor import extract_skills
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy


@pytest.fixture(scope="module")
def default_taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def test_extracts_canonical_skill_names(default_taxonomy: SkillTaxonomy) -> None:
    text = "Looking for a backend engineer skilled in Python, FastAPI, and PostgreSQL."
    assert extract_skills(text, default_taxonomy) == {"Python", "FastAPI", "PostgreSQL"}


def test_extracts_aliases_as_canonical_names(default_taxonomy: SkillTaxonomy) -> None:
    text = "Experience with postgres, sklearn, k8s, and reactjs is required."
    assert extract_skills(text, default_taxonomy) == {
        "PostgreSQL",
        "scikit-learn",
        "Kubernetes",
        "React",
    }


def test_case_insensitive_matching(default_taxonomy: SkillTaxonomy) -> None:
    text = "We build with PYTHON, fAsTaPi, dOcKeR, and tailwindCSS."
    assert extract_skills(text, default_taxonomy) == {
        "Python",
        "FastAPI",
        "Docker",
        "Tailwind CSS",
    }


def test_word_boundaries_prevent_substring_false_positives(
    default_taxonomy: SkillTaxonomy,
) -> None:
    text = "JavaScript developer working on PostgreSQL and TypeScript without using Golang."
    extracted = extract_skills(text, default_taxonomy)

    assert "JavaScript" in extracted
    assert "PostgreSQL" in extracted
    assert "TypeScript" in extracted
    assert "Go" in extracted
    # "Java" must not match "JavaScript"; "SQL" must not match "PostgreSQL".
    assert "Java" not in extracted
    assert "SQL" not in extracted


def test_dot_boundary_prevents_js_match_inside_nodejs(
    default_taxonomy: SkillTaxonomy,
) -> None:
    text = "Strong experience with Node.js, Vue.js, and Next.js."
    extracted = extract_skills(text, default_taxonomy)

    assert extracted == {"Node.js", "Vue.js", "Next.js"}
    assert "JavaScript" not in extracted


def test_special_character_skills_match_accurately(
    default_taxonomy: SkillTaxonomy,
) -> None:
    text = "Systems programming in C++, C#, .NET, and CI/CD pipelines."
    extracted = extract_skills(text, default_taxonomy)

    assert {"C++", "C#", ".NET", "CI/CD"}.issubset(extracted)
    # "C" must not falsely match from "C++" or "C#"
    assert "C" not in extracted


def test_domain_name_dot_net_does_not_false_match(
    default_taxonomy: SkillTaxonomy,
) -> None:
    text = "Apply via careers.example.net with Python experience."
    extracted = extract_skills(text, default_taxonomy)

    assert extracted == {"Python"}
    assert ".NET" not in extracted


def test_duplicate_mentions_return_unique_canonical_set(
    default_taxonomy: SkillTaxonomy,
) -> None:
    text = "Python, python, Python3, and POSTGRES / PostgreSQL / postgres."
    assert extract_skills(text, default_taxonomy) == {"Python", "PostgreSQL"}


@pytest.mark.parametrize("empty_text", ["", "   ", "\n\t  "])
def test_empty_or_whitespace_input_returns_empty_set(
    default_taxonomy: SkillTaxonomy,
    empty_text: str,
) -> None:
    assert extract_skills(empty_text, default_taxonomy) == set()


def test_unknown_skills_return_empty_set(default_taxonomy: SkillTaxonomy) -> None:
    text = "Proficient in underwater basket weaving and proprietary internal tools."
    assert extract_skills(text, default_taxonomy) == set()


def test_overlapping_aliases_prefer_longest_match() -> None:
    taxonomy = SkillTaxonomy.from_dict(
        {
            "skills": [
                {"canonical": "GitHub", "aliases": [], "category": "version_control"},
                {"canonical": "GitHub Actions", "aliases": [], "category": "devops"},
                {
                    "canonical": "ASP.NET Core",
                    "aliases": ["asp.net"],
                    "category": "backend_frameworks",
                },
                {"canonical": ".NET", "aliases": ["dotnet"], "category": "backend_frameworks"},
            ]
        }
    )

    assert extract_skills("Automate CI with GitHub Actions and ASP.NET Core.", taxonomy) == {
        "GitHub Actions",
        "ASP.NET Core",
    }
    assert extract_skills("Use GitHub and GitHub Actions together.", taxonomy) == {
        "GitHub",
        "GitHub Actions",
    }


def test_unicode_and_punctuation_boundaries(
    default_taxonomy: SkillTaxonomy,
) -> None:
    text = "Développeur «Docker», Python—FastAPI, (Kubernetes), Python、React!"
    extracted = extract_skills(text, default_taxonomy)

    assert extracted == {"Docker", "Python", "FastAPI", "Kubernetes", "React"}


def test_unicode_word_characters_prevent_partial_word_matches() -> None:
    taxonomy = SkillTaxonomy.from_dict(
        {"skills": [{"canonical": "Python", "aliases": [], "category": "programming_languages"}]}
    )

    assert extract_skills("überpython should not match, über-Python should.", taxonomy) == {
        "Python"
    }


def test_multiline_whitespace_in_multiword_aliases(
    default_taxonomy: SkillTaxonomy,
) -> None:
    text = "Deploying microservices with Google\n  Cloud   Platform and Spring\nBoot."
    assert extract_skills(text, default_taxonomy) == {
        "Google Cloud Platform",
        "Spring Boot",
    }


def test_empty_taxonomy_returns_empty_set() -> None:
    empty_taxonomy = SkillTaxonomy.from_dict({"skills": []})
    assert extract_skills("Python FastAPI Docker", empty_taxonomy) == set()


def test_does_not_modify_input_and_is_deterministic(
    default_taxonomy: SkillTaxonomy,
) -> None:
    original = "  Mixed CASE Python, FastAPI, PostgreSQL, and Docker  "
    snapshot = str(original)

    first = extract_skills(original, default_taxonomy)
    second = extract_skills(original, default_taxonomy)

    assert original == snapshot
    assert first == second == {"Python", "FastAPI", "PostgreSQL", "Docker"}


def test_non_string_input_raises_type_error(default_taxonomy: SkillTaxonomy) -> None:
    with pytest.raises(TypeError):
        extract_skills(None, default_taxonomy)  # type: ignore[arg-type]


# --- ambiguous single-letter / short languages (Phase 4 data audit) ----------


@pytest.mark.parametrize(
    "text",
    [
        "Launch and run our go-to-market",
        "Own the Go-Live in Q3",
        "build the playbook as you go: sales process",
        "Can lead C-level discussions with the C-suite",
        '<a class="c-link" href="https://x">',
        "Plan C or Series C funding",
        "Our R&D team",
        "Als erfahrene:r Projektplaner:in",
        "eine*r Berater*in",
    ],
)
def test_ambiguous_terms_do_not_match_ordinary_text(
    default_taxonomy: SkillTaxonomy, text: str
) -> None:
    assert not extract_skills(text, default_taxonomy) & {"Go", "C", "R"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Write Go services", {"Go"}),
        ("Experience with Go", {"Go"}),
        ("Golang microservices", {"Go"}),
        ("Reading or writing C/C++ for firmware", {"C", "C++"}),
        ("C, C++ or Rust", {"C", "C++", "Rust"}),
        ("Embedded C on STM32", {"C"}),
        ("ANSI C and the C language", {"C"}),
        ("Python, R and SQL", {"Python", "R", "SQL"}),
        ("Statistics in SAS or R", {"R"}),
        ("R programming", {"R"}),
    ],
)
def test_real_technical_mentions_of_ambiguous_terms(
    default_taxonomy: SkillTaxonomy, text: str, expected: set[str]
) -> None:
    assert expected <= extract_skills(text, default_taxonomy)


def test_cpp_and_csharp_do_not_imply_c(default_taxonomy: SkillTaxonomy) -> None:
    assert "C" not in extract_skills("C++ and C# engineers", default_taxonomy)
