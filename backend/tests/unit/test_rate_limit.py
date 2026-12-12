"""FetchRateLimiter: per-client and global sliding windows."""

from __future__ import annotations

import pytest

from app.services.rate_limit import FetchRateLimiter, ProfileFetchRateLimited


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(clock: Clock, *, per_client: int = 2, global_limit: int = 0) -> FetchRateLimiter:
    return FetchRateLimiter(
        per_client=per_client, global_limit=global_limit, window_seconds=60, clock=clock
    )


def test_allows_up_to_the_per_client_limit_then_blocks() -> None:
    limiter = make(Clock())
    limiter.acquire("a")
    limiter.acquire("a")

    with pytest.raises(ProfileFetchRateLimited) as exc:
        limiter.acquire("a")
    assert exc.value.retry_after == 60


def test_retry_after_counts_down_to_when_the_oldest_fetch_leaves() -> None:
    clock = Clock()
    limiter = make(clock)
    limiter.acquire("a")
    clock.now += 20
    limiter.acquire("a")
    clock.now += 10

    with pytest.raises(ProfileFetchRateLimited) as exc:
        limiter.acquire("a")
    assert exc.value.retry_after == 30


def test_retry_after_is_at_least_one_second() -> None:
    clock = Clock()
    limiter = make(clock, per_client=1)
    limiter.acquire("a")
    clock.now += 59.9

    with pytest.raises(ProfileFetchRateLimited) as exc:
        limiter.acquire("a")
    assert exc.value.retry_after == 1


def test_a_fetch_leaves_the_window_after_window_seconds() -> None:
    clock = Clock()
    limiter = make(clock, per_client=1)
    limiter.acquire("a")
    clock.now += 60

    limiter.acquire("a")  # does not raise


def test_clients_are_counted_separately() -> None:
    limiter = make(Clock(), per_client=1)
    limiter.acquire("a")
    limiter.acquire("b")

    with pytest.raises(ProfileFetchRateLimited):
        limiter.acquire("a")


def test_global_limit_applies_across_clients() -> None:
    limiter = make(Clock(), per_client=5, global_limit=2)
    limiter.acquire("a")
    limiter.acquire("b")

    with pytest.raises(ProfileFetchRateLimited):
        limiter.acquire("c")


def test_a_blocked_fetch_is_not_recorded() -> None:
    clock = Clock()
    limiter = make(clock, per_client=1, global_limit=2)
    limiter.acquire("a")
    with pytest.raises(ProfileFetchRateLimited):
        limiter.acquire("a")

    limiter.acquire("b")  # the blocked attempt didn't use the global budget


def test_zero_disables_a_limit() -> None:
    limiter = make(Clock(), per_client=0, global_limit=0)
    for _ in range(1000):
        limiter.acquire("a")


def test_expired_entries_are_pruned() -> None:
    clock = Clock()
    limiter = make(clock, per_client=1, global_limit=1)
    limiter.acquire("a")
    clock.now += 61
    limiter.acquire("b")

    assert set(limiter._events) == {"b", "*"}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"per_client": -1, "global_limit": 0, "window_seconds": 60},
        {"per_client": 0, "global_limit": -1, "window_seconds": 60},
        {"per_client": 1, "global_limit": 1, "window_seconds": 0},
    ],
)
def test_rejects_invalid_settings(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        FetchRateLimiter(**kwargs)
