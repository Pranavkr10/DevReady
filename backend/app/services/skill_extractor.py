"""Deterministic regex-based canonical skill extraction."""

from __future__ import annotations

import re
from functools import lru_cache

from app.services.alias_policy import (
    EXTRA_LANGUAGE_NEIGHBORS,
    MatchPolicy,
    matches_in_free_text,
    matches_in_language_list,
    policy_for,
)
from app.services.taxonomy import SkillTaxonomy, normalize_term

PROGRAMMING_LANGUAGES_CATEGORY = "programming_languages"


@lru_cache(maxsize=16)
def _compile_taxonomy_pattern(
    normalized_terms: tuple[str, ...],
) -> re.Pattern[str] | None:
    """Compile a single deterministic, longest-match-first regex for a taxonomy."""
    if not normalized_terms:
        return None

    # Sort longest-first so multi-word or special-char terms (e.g., "c++",
    # "github actions", "spring boot") take precedence over shorter substrings.
    sorted_terms = sorted(normalized_terms, key=lambda item: (-len(item), item))
    alternatives: list[str] = []
    for term in sorted_terms:
        escaped = re.escape(term)
        # Allow flexible whitespace (newlines/multiple spaces) between multi-word terms.
        escaped = escaped.replace(r"\ ", r"\s+")
        alternatives.append(escaped)

    combined = "|".join(alternatives)
    # Use custom boundaries rather than \b so symbols like C++, C#, and .NET match
    # cleanly while preventing false positives like "js" inside "Node.js" or "c" inside "C++".
    return re.compile(rf"(?<![\w.])(?:{combined})(?![\w+#])")


def extract_skills(text: str, taxonomy: SkillTaxonomy) -> set[str]:
    """Extract unique canonical skills from free text using deterministic regexes.

    Most terms match case-insensitively with symbol-aware boundaries. Ambiguous
    terms follow ``app.services.alias_policy``: "Go" only as exactly "Go" and not
    before a hyphen; "R" and "C" only when listed next to another programming
    language. Their explicit aliases ("golang", "r programming", "ansi c",
    "embedded c") match normally.

    Args:
        text: Unmodified input text (e.g., job description or repository README).
        taxonomy: Validated SkillTaxonomy instance.

    Returns:
        A set of canonical skill names matched in `text`.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a string.")
    if not text.strip() or len(taxonomy) == 0:
        return set()

    standard_terms: list[str] = []
    governed_terms: list[tuple[str, MatchPolicy]] = []
    for term in taxonomy.alias_to_canonical:
        policy = policy_for(term)
        if policy is MatchPolicy.STANDARD:
            standard_terms.append(term)
        else:
            governed_terms.append((term, policy))

    matched_canonicals: set[str] = set()
    pattern = _compile_taxonomy_pattern(tuple(sorted(standard_terms)))
    if pattern is not None:
        for match in pattern.finditer(text.lower()):
            canonical = taxonomy.resolve(normalize_term(match.group(0)))
            if canonical is not None:
                matched_canonicals.add(canonical)

    if governed_terms:
        language_terms = _language_terms(taxonomy)
        for term, policy in sorted(governed_terms):
            canonical = taxonomy.resolve(term)
            if canonical is None or canonical in matched_canonicals:
                continue
            # Policies apply to the written form: the canonical casing ("Go", "R").
            written = canonical if normalize_term(canonical) == term else term
            if policy is MatchPolicy.STRUCTURED_ONLY:
                found = matches_in_language_list(text, written, language_terms)
            else:
                found = matches_in_free_text(text, written, policy)
            if found:
                matched_canonicals.add(canonical)

    return matched_canonicals


def _language_terms(taxonomy: SkillTaxonomy) -> tuple[str, ...]:
    """Every programming-language name and alias, plus common non-taxonomy ones."""
    terms: set[str] = set(EXTRA_LANGUAGE_NEIGHBORS)
    for entry in taxonomy.get_by_category(PROGRAMMING_LANGUAGES_CATEGORY):
        terms.add(normalize_term(entry.canonical))
        terms.update(normalize_term(alias) for alias in entry.aliases)
    return tuple(sorted(terms))
