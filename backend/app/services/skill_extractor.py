"""Deterministic regex-based canonical skill extraction."""

from __future__ import annotations

import re
from functools import lru_cache

from app.services.taxonomy import SkillTaxonomy, normalize_term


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
    """Extract unique canonical skills from text using deterministic regex matching.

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

    terms_tuple = tuple(sorted(taxonomy.alias_to_canonical.keys()))
    pattern = _compile_taxonomy_pattern(terms_tuple)
    if pattern is None:
        return set()

    normalized_text = text.lower()
    matched_canonicals: set[str] = set()
    for match in pattern.finditer(normalized_text):
        canonical = taxonomy.resolve(normalize_term(match.group(0)))
        if canonical is not None:
            matched_canonicals.add(canonical)

    return matched_canonicals
