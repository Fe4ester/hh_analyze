"""Synchronous rate limiter for single-worker HTTP flow."""

from __future__ import annotations

import time
from random import SystemRandom


class RateLimiter:
    """Ensure minimum interval between any HTTP requests."""

    def __init__(self, min_interval_seconds: float = 2.0, max_interval_seconds: float | None = None) -> None:
        if max_interval_seconds is not None and max_interval_seconds < min_interval_seconds:
            raise ValueError("max_interval_seconds must be >= min_interval_seconds")
        self.min_interval_seconds = min_interval_seconds
        self.max_interval_seconds = max_interval_seconds if max_interval_seconds is not None else min_interval_seconds
        self._last_request_at: float | None = None
        self._random = SystemRandom()

    def wait(self) -> None:
        """Block until next request is allowed."""
        now = time.monotonic()
        target_interval = self._random.uniform(self.min_interval_seconds, self.max_interval_seconds)
        if self._last_request_at is not None:
            elapsed = now - self._last_request_at
            to_sleep = target_interval - elapsed
            if to_sleep > 0:
                time.sleep(to_sleep)
        self._last_request_at = time.monotonic()
