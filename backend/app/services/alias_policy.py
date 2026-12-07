"""How ambiguous skill terms may be matched in free text (job descriptions, READMEs).

Some canonical skill names are also ordinary words or letters:

- "R" appears in "R&D"; "C" in "Plan C", "Series C", "C-level", "Grade C".
- "Go" appears in "go live", "go above and beyond".

Policies:

- ``standard``: case-insensitive, with the same word boundaries the extractor
  uses (so "C++", "C#" and ".NET" stay distinct).
- ``case_sensitive``: only the exact casing, and not followed by a hyphen:
  "Go" matches, "go", "go-to-market" and "Go-Live" do not.
- ``structured_only``: not matched in ordinary free text. The skill comes from
  structured signals (GitHub language bytes, manifests, exact job tags), its
  explicit aliases ("r programming", "ansi c", "embedded c"), or the one
  free-text exception: the exact canonical form listed next to another
  programming language ("C/C++", "Python, R", "SAS or R").

Phrase exclusions: before a governed term is matched, known non-skill phrases
are masked out of the text. For "Go" these are "Go To Market" / "Go to market",
"Go Live" / "Go Lives" (any casing, space or hyphen) and product names ending in
"Go" ("Vinted Go", "Amazon Go", "Pokémon Go"). This applies to descriptions and
to job tags that are not exact taxonomy terms (e.g. the Arbeitnow tag
"Go To Market"), because both go through ``matches_in_free_text``.

Known limitation, ``case_sensitive`` "Go": any other capitalized verb "Go" at the
start of a sentence ("Go above and beyond") still matches. The unambiguous alias
"golang" stays ``standard``. Tests pin this.

``skill_extractor.extract_skills`` applies these policies to job descriptions,
job tags that are not exact taxonomy terms, and README text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from enum import StrEnum
from functools import lru_cache
from types import MappingProxyType

from app.services.taxonomy import normalize_term


class MatchPolicy(StrEnum):
    STANDARD = "standard"
    CASE_SENSITIVE = "case_sensitive"
    STRUCTURED_ONLY = "structured_only"


# Keyed by normalized term (see taxonomy.normalize_term). Every other alias and
# canonical name is STANDARD.
AMBIGUOUS_TERM_POLICIES: Mapping[str, MatchPolicy] = MappingProxyType(
    {
        "r": MatchPolicy.STRUCTURED_ONLY,
        "c": MatchPolicy.STRUCTURED_ONLY,
        "go": MatchPolicy.CASE_SENSITIVE,
    }
)

# Known non-skill phrases per normalized term, masked before matching. The term
# itself stays case-sensitive; the surrounding words are case-insensitive.
GO_PRODUCT_NAMES: tuple[str, ...] = ("vinted", "amazon", "pokémon", "pokemon")
TERM_EXCLUSIONS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "go": (
            r"(?<![\w.])Go[\s-]+(?i:to)[\s-]+(?i:market)(?!\w)",
            r"(?<![\w.])Go[\s-]+(?i:lives?)(?!\w)",
            r"(?i:(?<![\w.])(?:" + "|".join(GO_PRODUCT_NAMES) + r"))\s+Go(?!\w)",
        ),
    }
)

# Same boundaries as skill_extractor: no word char or "." before the term, and
# no word char, "+" or "#" after it. Case-sensitive terms also reject a hyphen
# after them ("Go-to-market", "Go-Live").
_BOUNDARY_BEFORE = r"(?<![\w.])"
_BOUNDARY_AFTER = r"(?![\w+#])"
_BOUNDARY_AFTER_CASE_SENSITIVE = r"(?![\w+#-])"

# Programming languages that are not in the taxonomy but commonly appear next to
# R or C in requirement lists. Used only as neighbors for the list exception.
EXTRA_LANGUAGE_NEIGHBORS: tuple[str, ...] = (
    "sas",
    "stata",
    "spss",
    "matlab",
    "julia",
    "perl",
    "fortran",
    "haskell",
    "lua",
    "dart",
    "elixir",
    "erlang",
    "clojure",
    "objective-c",
    "assembly",
    "cuda",
    "vhdl",
    "verilog",
)
# Separators that make a list of languages. "&" only before the term, so
# "R&D" never counts.
_LIST_SEPARATOR_BEFORE = r"(?:,|/|&|(?i:\band\b|\bor\b|\bund\b|\boder\b))"
_LIST_SEPARATOR_AFTER = r"(?:,|/|(?i:\band\b|\bor\b|\bund\b|\boder\b))"


def policy_for(term: str) -> MatchPolicy:
    """The match policy for a canonical name or alias."""
    return AMBIGUOUS_TERM_POLICIES.get(normalize_term(term), MatchPolicy.STANDARD)


def matches_in_free_text(text: str, term: str, policy: MatchPolicy | str) -> bool:
    """Whether ``term`` occurs in ``text`` under ``policy``.

    For ``case_sensitive`` the term is matched exactly as written (pass the
    display form, e.g. "Go").
    """
    resolved = MatchPolicy(policy)
    if resolved is MatchPolicy.STRUCTURED_ONLY or not text or not term.strip():
        return False
    return _pattern(term.strip(), resolved).search(mask_exclusions(text, term)) is not None


def mask_exclusions(text: str, term: str) -> str:
    """Replace the known non-skill phrases for ``term`` with a space."""
    pattern = _exclusion_pattern(normalize_term(term))
    return text if pattern is None else pattern.sub(" ", text)


def matches_in_language_list(text: str, term: str, language_terms: Iterable[str]) -> bool:
    """Whether ``term`` (exact casing) appears directly next to another language.

    The structured_only exception: "C/C++", "C, C++", "Python, R", "R and SAS",
    "SAS oder R" count; "R&D", "C-level", "Plan C", "erfahrene:r" do not.
    ``language_terms`` are matched case-insensitively.
    """
    cleaned = term.strip()
    if not text or not cleaned:
        return False
    own = normalize_term(cleaned)
    neighbors = tuple(
        sorted(
            {normalize_term(t) for t in language_terms if t and normalize_term(t) != own},
            key=lambda item: (-len(item), item),
        )
    )
    if not neighbors:
        return False
    return _language_list_pattern(cleaned, neighbors).search(text) is not None


@lru_cache(maxsize=512)
def _pattern(term: str, policy: MatchPolicy) -> re.Pattern[str]:
    if policy is MatchPolicy.CASE_SENSITIVE:
        body = re.escape(term)
        flags = 0
        after = _BOUNDARY_AFTER_CASE_SENSITIVE
    else:
        body = re.escape(normalize_term(term)).replace(r"\ ", r"\s+")
        flags = re.IGNORECASE
        after = _BOUNDARY_AFTER
    return re.compile(f"{_BOUNDARY_BEFORE}{body}{after}", flags)


@lru_cache(maxsize=64)
def _exclusion_pattern(normalized_term: str) -> re.Pattern[str] | None:
    phrases = TERM_EXCLUSIONS.get(normalized_term)
    if not phrases:
        return None
    return re.compile("|".join(f"(?:{p})" for p in phrases))


@lru_cache(maxsize=64)
def _language_list_pattern(term: str, neighbors: tuple[str, ...]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(n).replace(r"\ ", r"\s+") for n in neighbors)
    language = f"(?i:{_BOUNDARY_BEFORE}(?:{alternatives}){_BOUNDARY_AFTER})"
    own = f"{_BOUNDARY_BEFORE}{re.escape(term)}"
    # The term itself is case-sensitive and must not continue as "R&D", "C-level".
    own_end = r"(?![\w+#&-])"
    before = rf"{language}\s*{_LIST_SEPARATOR_BEFORE}\s*{own}{own_end}"
    after = rf"{own}\s*{_LIST_SEPARATOR_AFTER}\s*{language}"
    return re.compile(f"(?:{before})|(?:{after})")
