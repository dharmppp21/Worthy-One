"""In-memory rate limiting for SignalForge.

A sliding window per client IP. Behind a reverse proxy the client IP is only
the real one if uvicorn trusts that proxy's X-Forwarded-For header
(FORWARDED_ALLOW_IPS, set in deploy/docker-compose.vm.yml); otherwise every
client arrives as the proxy's address and shares one bucket.

ponytail: per-process memory; a Redis-backed limiter is the upgrade path for
several backend instances.
"""

import math
import time

from fastapi import HTTPException, Request, status

from app.config import config


class _SlidingWindow:
    """In-memory sliding window. Not thread-safe: use it from the event loop."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._requests: dict[str, list[float]] = {}
        self._last_sweep = time.monotonic()

    def is_allowed(self, key: str) -> bool:
        now = time.monotonic()
        window_start = now - self._window_seconds
        self._sweep(now, window_start)

        timestamps = [t for t in self._requests.get(key, ()) if t > window_start]
        self._requests[key] = timestamps
        if len(timestamps) >= self._max_requests:
            return False
        timestamps.append(now)
        return True

    def retry_after(self, key: str) -> int:
        """Whole seconds until ``key`` gets a free slot again (at least 1)."""
        timestamps = self._requests.get(key)
        if not timestamps:
            return 1
        return max(1, math.ceil(timestamps[0] + self._window_seconds - time.monotonic()))

    def _sweep(self, now: float, window_start: float) -> None:
        # Once per window, forget clients that have gone quiet, so one entry per
        # distinct IP ever seen cannot pile up for the life of the process.
        if now - self._last_sweep < self._window_seconds:
            return
        self._last_sweep = now
        self._requests = {k: v for k, v in self._requests.items() if v and v[-1] > window_start}

    def reset(self) -> None:
        self._requests.clear()


_rate_limiter = _SlidingWindow(
    max_requests=config.RATE_LIMIT_REQUESTS,
    window_seconds=config.RATE_LIMIT_WINDOW_SECONDS,
)


async def rate_limit_dependency(request: Request) -> None:
    """FastAPI dependency that applies rate limiting by client IP.

    ``async`` on purpose: it then runs on the event loop instead of the
    threadpool, so concurrent requests cannot race on the window's state.
    Raises HTTP 429 with Retry-After when the limit is exceeded.
    """
    client_ip = request.client.host if request.client else "unknown"
    if not _rate_limiter.is_allowed(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please slow down your requests.",
            headers={"Retry-After": str(_rate_limiter.retry_after(client_ip))},
        )


def reset_rate_limiter() -> None:
    """Reset the rate limiter state. Useful for testing."""
    _rate_limiter.reset()
