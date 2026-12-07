"""Skill taxonomy loader, validator, and lookup abstraction."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.exceptions import DevReadyError

DEFAULT_TAXONOMY_PATH = Path(__file__).resolve().parent.parent / "data" / "skills_taxonomy.json"
_WHITESPACE_RE = re.compile(r"\s+")


class TaxonomyValidationError(DevReadyError, ValueError):
    """Raised when a skill taxonomy file or payload fails schema/consistency validation."""


TAXONOMY_VERSION_LENGTH = 16


def content_version(data: bytes) -> str:
    """First 16 hex characters of the SHA-256 of ``data`` (fits job_postings.taxonomy_version)."""
    return hashlib.sha256(data).hexdigest()[:TAXONOMY_VERSION_LENGTH]


def _entries_version(entries: tuple[SkillEntry, ...]) -> str:
    canonical = json.dumps(
        [[e.canonical, list(e.aliases), e.category] for e in entries],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return content_version(canonical.encode("utf-8"))


def normalize_term(term: str) -> str:
    """Normalize a skill name or alias to lowercase with collapsed whitespace."""
    return _WHITESPACE_RE.sub(" ", term.strip().lower())


@dataclass(frozen=True, slots=True)
class SkillEntry:
    """Validated canonical skill definition."""

    canonical: str
    aliases: tuple[str, ...]
    category: str


class SkillTaxonomy:
    """Validated, immutable lookup index of canonical technical skills and aliases."""

    def __init__(self, entries: list[SkillEntry], *, version: str | None = None) -> None:
        self._entries: tuple[SkillEntry, ...] = tuple(entries)
        self._version = version or _entries_version(self._entries)
        self._canonical_by_normalized: dict[str, str] = {}
        self._alias_to_canonical: dict[str, str] = {}
        self._entries_by_canonical: dict[str, SkillEntry] = {}

        for entry in self._entries:
            norm_canonical = normalize_term(entry.canonical)
            if not norm_canonical:
                raise TaxonomyValidationError("Canonical skill name cannot be empty.")

            existing_canonical = self._canonical_by_normalized.get(norm_canonical)
            if existing_canonical is not None:
                raise TaxonomyValidationError(
                    f"Duplicate canonical skill detected: {entry.canonical!r} "
                    f"conflicts with {existing_canonical!r}."
                )

            self._canonical_by_normalized[norm_canonical] = entry.canonical
            self._entries_by_canonical[entry.canonical] = entry

        for entry in self._entries:
            norm_canonical = normalize_term(entry.canonical)
            self._register_term(norm_canonical, entry.canonical)
            for alias in entry.aliases:
                norm_alias = normalize_term(alias)
                if not norm_alias:
                    raise TaxonomyValidationError(
                        f"Skill {entry.canonical!r} contains an empty alias."
                    )
                self._register_term(norm_alias, entry.canonical)

    def _register_term(self, normalized_term: str, canonical: str) -> None:
        existing = self._alias_to_canonical.get(normalized_term)
        if existing is not None and existing != canonical:
            raise TaxonomyValidationError(
                f"Conflicting alias {normalized_term!r}: maps to both "
                f"{existing!r} and {canonical!r}."
            )
        self._alias_to_canonical[normalized_term] = canonical

    @classmethod
    def from_json_file(cls, path: Path | str = DEFAULT_TAXONOMY_PATH) -> SkillTaxonomy:
        """Load and validate a skill taxonomy from a JSON file."""
        file_path = Path(path)
        try:
            raw_text = file_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise TaxonomyValidationError(
                f"Unable to read taxonomy file {file_path}: {exc}"
            ) from exc

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise TaxonomyValidationError(
                f"Invalid JSON in taxonomy file {file_path}: {exc}"
            ) from exc

        return cls.from_dict(payload, version=content_version(raw_text.encode("utf-8")))

    @property
    def version(self) -> str:
        """16-hex-character fingerprint of the taxonomy content.

        Loaded from a file: the SHA-256 of the file's bytes. Built from entries
        in code: the SHA-256 of a canonical JSON rendering of the entries.
        """
        return self._version

    @classmethod
    def from_dict(cls, payload: Any, *, version: str | None = None) -> SkillTaxonomy:
        """Validate and construct a SkillTaxonomy from a parsed JSON object."""
        if not isinstance(payload, dict) or "skills" not in payload:
            raise TaxonomyValidationError(
                "Taxonomy payload must be a JSON object containing a 'skills' list."
            )

        raw_skills = payload["skills"]
        if not isinstance(raw_skills, list):
            raise TaxonomyValidationError("Taxonomy 'skills' field must be a list.")

        entries: list[SkillEntry] = []
        for idx, item in enumerate(raw_skills):
            entries.append(cls._parse_entry(item, idx))

        return cls(entries, version=version)

    @staticmethod
    def _parse_entry(item: Any, index: int) -> SkillEntry:
        if not isinstance(item, dict):
            raise TaxonomyValidationError(f"Skill entry at index {index} must be a JSON object.")

        required_fields = ("canonical", "aliases", "category")
        missing = [field for field in required_fields if field not in item]
        if missing:
            raise TaxonomyValidationError(
                f"Skill entry at index {index} is missing required fields: {', '.join(missing)}."
            )

        raw_canonical = item["canonical"]
        raw_aliases = item["aliases"]
        raw_category = item["category"]

        if not isinstance(raw_canonical, str) or not raw_canonical.strip():
            raise TaxonomyValidationError(
                f"Skill entry at index {index} must have a non-empty string 'canonical'."
            )
        if not isinstance(raw_category, str) or not raw_category.strip():
            raise TaxonomyValidationError(
                f"Skill {raw_canonical!r} must have a non-empty string 'category'."
            )
        if not isinstance(raw_aliases, list) or not all(
            isinstance(alias, str) and alias.strip() for alias in raw_aliases
        ):
            raise TaxonomyValidationError(
                f"Skill {raw_canonical!r} 'aliases' must be a list of non-empty strings."
            )

        canonical = _WHITESPACE_RE.sub(" ", raw_canonical.strip())
        category = normalize_term(raw_category)
        deduped_aliases: list[str] = []
        seen_normalized: set[str] = set()
        for alias in raw_aliases:
            cleaned_alias = _WHITESPACE_RE.sub(" ", alias.strip())
            norm = normalize_term(cleaned_alias)
            if norm not in seen_normalized:
                seen_normalized.add(norm)
                deduped_aliases.append(cleaned_alias)

        return SkillEntry(
            canonical=canonical,
            aliases=tuple(deduped_aliases),
            category=category,
        )

    @property
    def entries(self) -> tuple[SkillEntry, ...]:
        """All validated skill entries in taxonomy order."""
        return self._entries

    @property
    def canonical_names(self) -> frozenset[str]:
        """Set of all canonical skill display names."""
        return frozenset(self._entries_by_canonical.keys())

    @property
    def categories(self) -> frozenset[str]:
        """Set of all normalized categories present in the taxonomy."""
        return frozenset(entry.category for entry in self._entries)

    @property
    def alias_to_canonical(self) -> Mapping[str, str]:
        """Normalized lowercase term -> canonical display name mapping."""
        return self._alias_to_canonical

    def resolve(self, term: str) -> str | None:
        """Resolve a raw term or alias to its canonical skill name, or None."""
        if not isinstance(term, str):
            return None
        return self._alias_to_canonical.get(normalize_term(term))

    def get_by_category(self, category: str) -> tuple[SkillEntry, ...]:
        """Return all skill entries belonging to a category."""
        norm_category = normalize_term(category)
        return tuple(entry for entry in self._entries if entry.category == norm_category)

    def __len__(self) -> int:
        return len(self._entries)
