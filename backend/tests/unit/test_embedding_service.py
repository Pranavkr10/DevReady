"""EmbeddingService timeouts, cancellation and the semaphore (plan section 9.7, tests 1-7).

A stub embedder blocks until ``terminate`` is set, optionally stops slowly,
and records when its thread returned. No model, deterministic.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time

import numpy as np
import pytest

from app.services.embeddings.errors import (
    EmbeddingBusy,
    EmbeddingInferenceError,
    EmbeddingTimeout,
)
from app.services.embeddings.service import EmbeddingService


class _Options:
    def __init__(self) -> None:
        self.terminate = False


class StubEmbedder:
    """Per call: "block" (until terminate), "fast", "late" (ignores terminate), or an exception."""

    dim = 4

    def __init__(self, *modes, slow_stop: float = 0.0, late_after: float = 0.15) -> None:
        self.modes = list(modes)
        self.slow_stop = slow_stop
        self.late_after = late_after
        self.started = threading.Event()
        self.returned_at: list[float] = []
        self.started_at: list[float] = []
        self.calls = 0
        self.options_seen: list[_Options] = []

    def make_run_options(self) -> _Options:
        return _Options()

    def embed(self, texts, *, control=None) -> np.ndarray:
        mode = self.modes[self.calls] if self.calls < len(self.modes) else "fast"
        self.calls += 1
        self.options_seen.append(control.run_options)
        self.started_at.append(time.monotonic())
        self.started.set()
        try:
            if isinstance(mode, Exception):
                raise mode
            if mode == "block":
                while not control.run_options.terminate:
                    time.sleep(0.002)
                time.sleep(self.slow_stop)
                raise RuntimeError("Exiting due to terminate flag being set to true.")
            if mode == "late":
                time.sleep(self.late_after)  # finishes after the timeout, ignoring terminate
            return np.ones((len(texts), self.dim), dtype=np.float32)
        finally:
            self.returned_at.append(time.monotonic())


def _service(embedder: StubEmbedder, **kwargs) -> EmbeddingService:
    defaults = {"queue_timeout_seconds": 5.0, "inference_timeout_seconds": 5.0}
    return EmbeddingService(lambda: embedder, **{**defaults, **kwargs})


def _record_releases(service: EmbeddingService) -> list[float]:
    releases: list[float] = []
    original = service._semaphore.release

    def release() -> None:
        releases.append(time.monotonic())
        original()

    service._semaphore.release = release  # type: ignore[method-assign]
    return releases


async def _until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition not reached"
        await asyncio.sleep(0.005)


# 1 ---------------------------------------------------------------------------------------------------


async def test_timeout_path() -> None:
    embedder = StubEmbedder("block")
    service = _service(embedder, inference_timeout_seconds=0.1)
    with pytest.raises(EmbeddingTimeout):
        await service.embed(["a"])
    control = service.last_control
    assert control.stop_reason == "timeout"
    assert control.caller_cancelled is False
    assert control.run_options.terminate is True
    assert control.thread_returned is True


# 2 ---------------------------------------------------------------------------------------------------


async def test_cancellation_triggers_termination() -> None:
    embedder = StubEmbedder("block")
    service = _service(embedder, inference_timeout_seconds=0)  # timeout off
    task = asyncio.create_task(service.embed(["a"]))
    await _until(embedder.started.is_set)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    control = service.last_control
    assert control.run_options.terminate is True
    assert (control.stop_reason, control.caller_cancelled) == ("cancelled", True)
    assert control.thread_returned is True


# 3 and 3a ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("cancels", [1, 2])
async def test_cancellation_during_the_post_timeout_wait(cancels: int) -> None:
    embedder = StubEmbedder("block", slow_stop=0.3)
    service = _service(embedder, inference_timeout_seconds=0.1)
    releases = _record_releases(service)
    task = asyncio.create_task(service.embed(["a"]))
    await _until(lambda: service.last_control is not None and service.last_control.stop_requested)
    assert service.last_control.stop_reason == "timeout"
    for _ in range(cancels):
        task.cancel()
        await asyncio.sleep(0.05)
    with pytest.raises(asyncio.CancelledError):
        await task
    raised_at = time.monotonic()

    control = service.last_control
    assert control.stop_reason == "timeout"  # first reason, not overwritten
    assert control.caller_cancelled is True
    assert control.first_cancel is not None
    returned = embedder.returned_at[0]
    assert releases and releases[0] >= returned
    assert raised_at >= returned


# 4 -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["timeout", "cancel"])
async def test_semaphore_is_held_until_the_worker_returns(path: str) -> None:
    embedder = StubEmbedder("block", "fast", slow_stop=0.3)
    service = _service(embedder, inference_timeout_seconds=0.1 if path == "timeout" else 0)
    releases = _record_releases(service)
    first = asyncio.create_task(service.embed(["a"]))
    await _until(embedder.started.is_set)
    second = asyncio.create_task(service.embed(["b"]))
    await asyncio.sleep(0.02)
    if path == "cancel":
        first.cancel()
    expected = asyncio.CancelledError if path == "cancel" else EmbeddingTimeout
    with pytest.raises(expected):
        await first
    vectors = await second

    assert vectors.shape == (1, 4)
    first_returned = embedder.returned_at[0]
    assert releases[0] >= first_returned
    # The second caller's inference started only after the first worker had returned.
    assert embedder.calls == 2
    assert embedder.started_at[1] >= first_returned
    assert embedder.started_at[1] >= releases[0]


async def test_a_short_queue_timeout_gives_busy_without_running() -> None:
    embedder = StubEmbedder("block", slow_stop=0.3)
    service = _service(embedder, inference_timeout_seconds=0.1, queue_timeout_seconds=0.05)
    first = asyncio.create_task(service.embed(["a"]))
    await _until(embedder.started.is_set)
    with pytest.raises(EmbeddingBusy):
        await service.embed(["b"])
    assert embedder.calls == 1  # the busy call never ran
    with pytest.raises(EmbeddingTimeout):
        await first


# 5 ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("timeout", [5.0, 0])
async def test_ordinary_errors_are_not_timeouts(timeout: float, caplog) -> None:
    embedder = StubEmbedder(RuntimeError("boom SENTINEL-TEXT"))
    service = _service(embedder, inference_timeout_seconds=timeout)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(EmbeddingInferenceError) as info:
            await service.embed(["SENTINEL-TEXT"])
    assert not isinstance(info.value, EmbeddingTimeout)
    assert service.last_control.stop_reason is None
    assert str(info.value) == "RuntimeError"
    assert "SENTINEL-TEXT" not in caplog.text  # class names only, never messages or text


# 6 -------------------------------------------------------------------------------------------------------


async def test_a_result_finished_after_a_late_stop_request_is_returned() -> None:
    embedder = StubEmbedder("late", late_after=0.15)
    service = _service(embedder, inference_timeout_seconds=0.05)
    vectors = await service.embed(["a", "b"])
    assert vectors.shape == (2, 4)
    assert service.last_control.stop_reason == "timeout"  # requested, too late to matter


# 7 -------------------------------------------------------------------------------------------------------


async def test_no_stop_flag_leaks_into_the_next_call() -> None:
    embedder = StubEmbedder("block", "fast")
    service = _service(embedder, inference_timeout_seconds=0.1)
    with pytest.raises(EmbeddingTimeout):
        await service.embed(["a"])
    vectors = await service.embed(["b"])
    assert vectors.shape == (1, 4)
    assert embedder.options_seen[0].terminate is True
    assert embedder.options_seen[1] is not embedder.options_seen[0]
    assert service.last_control.stop_reason is None


async def test_cancellation_while_queued_starts_nothing() -> None:
    embedder = StubEmbedder("block", slow_stop=0.2)
    service = _service(embedder, inference_timeout_seconds=0.1)
    first = asyncio.create_task(service.embed(["a"]))
    await _until(embedder.started.is_set)
    queued = asyncio.create_task(service.embed(["b"]))
    await asyncio.sleep(0.02)
    queued.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued
    with pytest.raises(EmbeddingTimeout):
        await first
    assert embedder.calls == 1


# --- review fixes ---------------------------------------------------------------------------------------


class _NoRunOptions(StubEmbedder):
    def __init__(self) -> None:
        super().__init__("fast")
        self.fail_options = True

    def make_run_options(self) -> _Options:
        if self.fail_options:
            self.fail_options = False
            raise RuntimeError("onnxruntime unavailable")
        return _Options()


async def test_a_failure_while_preparing_the_call_releases_the_permit() -> None:
    embedder = _NoRunOptions()
    service = _service(embedder, queue_timeout_seconds=0.2)
    with pytest.raises(EmbeddingInferenceError):
        await service.embed(["a"])
    # The permit came back: the next call runs instead of getting EmbeddingBusy.
    assert (await service.embed(["b"])).shape == (1, 4)
    assert embedder.calls == 1


async def test_ordinary_errors_carry_no_cause_and_no_text(caplog) -> None:
    import traceback

    # Built at runtime so no source line shown in a traceback contains it.
    sentinel = "-".join(["JOB", "TEXT", "SENTINEL"])
    embedder = StubEmbedder(ValueError(f"cannot process {sentinel!r}"))
    service = _service(embedder)
    with caplog.at_level(logging.WARNING, logger="app.services.embeddings.service"):
        with pytest.raises(EmbeddingInferenceError) as info:
            await service.embed([sentinel])
    error = info.value
    assert error.__cause__ is None and error.__suppress_context__ is True
    assert sentinel not in "".join(traceback.format_exception(error))
    # The failure is logged once: class name and frames, never the message.
    records = [r for r in caplog.records if getattr(r, "event", None) == "embedding_failed"]
    assert len(records) == 1
    logged = records[0].getMessage()
    assert "ValueError" in logged and 'File "' in logged
    assert sentinel not in caplog.text
