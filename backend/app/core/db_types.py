"""Database-neutral column types shared by the ORM models and migrations."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

JSONType = JSON().with_variant(JSONB(), "postgresql")
"""JSONB on PostgreSQL, JSON on SQLite (tests)."""


class UTCDateTime(TypeDecorator[datetime]):
    """``timestamptz`` that only ever holds timezone-aware UTC datetimes.

    - Writing a naive datetime raises ``ValueError`` instead of silently storing
      an ambiguous local time.
    - Reading always returns an aware UTC datetime. PostgreSQL returns aware
      values already; SQLite drops the offset, so the stored (UTC) value gets
      ``tzinfo=UTC`` attached. This keeps cache-age comparisons such as
      ``decide_cache_action()`` working the same on both databases.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError(f"UTCDateTime expects a datetime, got {type(value).__name__}.")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("UTCDateTime refuses naive datetimes; pass a timezone-aware value.")
        return value.astimezone(UTC)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


def utcnow() -> datetime:
    """Aware 'now' in UTC, used for Python-side column defaults."""
    return datetime.now(UTC)
