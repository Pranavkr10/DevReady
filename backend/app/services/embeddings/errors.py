"""Embedding errors (plan section 9.4). Messages never quote job or profile text."""

from __future__ import annotations

from app.core.exceptions import ConfigurationError, DevReadyError


class EmbeddingUnavailable(ConfigurationError):
    """The model cannot be used: missing files, checksum mismatch, failed verification."""


class EmbeddingBusy(DevReadyError):
    """Queue timeout: the inference semaphore was not acquired in time. Nothing ran."""


class EmbeddingTimeout(DevReadyError):
    """Inference timeout: a running call exceeded its limit and was stopped."""


class EmbeddingInferenceError(DevReadyError):
    """An ordinary inference failure (no stop was requested)."""


class InferenceTerminated(DevReadyError):
    """Internal: the worker stopped because a stop was requested (never reaches callers)."""


class WindowingError(DevReadyError):
    """A text could not be cut into valid windows. A programming error, never silent."""
