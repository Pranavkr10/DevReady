"""In-process sliding-window limit on GitHub profile fetches.

Only requests that would call GitHub are counted (cache misses, expired
snapshots, ``refresh=true``); cache hits are not. Each fetch must fit both a
per-client window and a global window, the global one protecting the shared
GitHub token (about 82 GitHub calls per fetch at 20 repositories, against 5,000
per hour).

State lives in this process: it resets on restart and isn't shared between
processes. That fits one Render instance with one worker; several workers or
instances would each enforce their own windows.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable

from app.core.exceptions import DevReadyError

GLOBAL_KEY = "*"


class ProfileFetchRateLimited(DevReadyError):
    """Raised before a GitHub fetch the limiter didn't allow."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"Profile fetch limit reached; retry in {retry_after}s.")
        self.retry_after = retry_after


class FetchRateLimiter:
    """Allow at most ``per_client`` and ``global_limit`` fetches per ``window_seconds``.

    A limit of 0 disables that window. ``acquire`` has no ``await`` inside, so on
    one event loop the check and the record happen together.
    """

    def __init__(
        self,
        *,
        per_client: int,
        global_limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if per_client < 0 or global_limit < 0 or window_seconds <= 0:
            raise ValueError("limits must be >= 0 and window_seconds > 0.")
        self._per_client = per_client
        self._global = global_limit
        self._window = window_seconds
        self._clock = clock
        self._events: dict[str, deque[float]] = {}

    def acquire(self, client: str) -> None:
        """Record one fetch for ``client``, or raise ``ProfileFetchRateLimited``."""
        now = self._clock()
        self._prune(now)
        waits = [
            self._wait(key, limit, now)
            for key, limit in ((client, self._per_client), (GLOBAL_KEY, self._global))
            if limit
        ]
        blocked = [w for w in waits if w is not None]
        if blocked:
            raise ProfileFetchRateLimited(max(blocked))
        for key, limit in ((client, self._per_client), (GLOBAL_KEY, self._global)):
            if limit:
                self._events.setdefault(key, deque()).append(now)

    def _wait(self, key: str, limit: int, now: float) -> int | None:
        events = self._events.get(key)
        if events is None or len(events) < limit:
            return None
        # The oldest counted fetch must leave the window before another fits.
        return max(math.ceil(events[len(events) - limit] + self._window - now), 1)

    def _prune(self, now: float) -> None:
        cutoff = now - self._window
        for key in list(self._events):
            events = self._events[key]
            while events and events[0] <= cutoff:
                events.popleft()
            if not events:
                del self._events[key]
