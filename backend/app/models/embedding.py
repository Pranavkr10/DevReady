"""Stored job embeddings (migration 0006, plan section 4.2).

One row per (job, ``embedding_version``): the aggregated, L2-normalized vector
of the job's input text, as float32 little-endian bytes. A row is valid only
for the version and the ``input_hash`` it was made from; rows of other versions
are ignored, never mixed in.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import numpy as np
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.db_types import UTCDateTime, utcnow

VECTOR_DTYPE = np.dtype("<f4")  # float32, little-endian


class JobEmbedding(Base):
    __tablename__ = "job_embeddings"
    __table_args__ = (
        UniqueConstraint("job_id", "embedding_version"),
        Index("ix_job_embeddings_version_updated", "embedding_version", "updated_at"),
        CheckConstraint("dim BETWEEN 1 AND 4096", name="dim_range"),
        CheckConstraint("window_count >= 1", name="window_count_positive"),
        CheckConstraint("token_count >= 0", name="token_count_non_negative"),
        # length() returns bytes for both PostgreSQL bytea and SQLite blobs.
        CheckConstraint("length(vector) = dim * 4", name="vector_length"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # CASCADE: an embedding is derived data and goes with its job.
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_postings.id", ondelete="CASCADE"), nullable=False
    )
    embedding_version: Mapped[str] = mapped_column(String(128), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dim: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    window_count: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    windows_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    vector: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


def vector_to_bytes(vector: np.ndarray) -> bytes:
    """A 1-D vector as float32 little-endian bytes (``len == dim * 4``)."""
    array = np.asarray(vector)
    if array.ndim != 1 or array.size == 0:
        raise ValueError(f"expected a non-empty 1-D vector, got shape {array.shape}")
    return array.astype(VECTOR_DTYPE).tobytes()


def vector_from_bytes(data: bytes, dim: int) -> np.ndarray:
    """The inverse of ``vector_to_bytes``; checks the length against ``dim``."""
    if len(data) != dim * VECTOR_DTYPE.itemsize:
        raise ValueError(f"vector has {len(data)} bytes, expected {dim * VECTOR_DTYPE.itemsize}")
    return np.frombuffer(data, dtype=VECTOR_DTYPE).astype(np.float32)
