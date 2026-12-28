"""Per-host token bucket. Blocks (sleeps) until a token is available, up to max_wait."""
import threading
import time
from collections.abc import Callable


class RateLimitTimeout(Exception):
    pass


class _Bucket:
    def __init__(self, rps: float, burst: int, clock: Callable[[], float]):
        self.rps, self.capacity, self.clock = rps, float(burst), clock
        self.tokens = float(burst)
        self.updated = clock()

    def take(self) -> float:
        """Return seconds to wait before the token is usable (0 if immediate)."""
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rps)
        self.updated = now
        self.tokens -= 1
        return 0.0 if self.tokens >= 0 else -self.tokens / self.rps


class HostRateLimiter:
    def __init__(
        self,
        default_rps: float,
        burst: int,
        per_host_rps: dict[str, float] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        max_wait: float = 30.0,
    ):
        self.default_rps, self.burst = default_rps, burst
        self.per_host = per_host_rps or {}
        self.clock, self.sleep, self.max_wait = clock, sleep, max_wait
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def acquire(self, host: str) -> float:
        host = host.lower()
        with self._lock:
            b = self._buckets.setdefault(host, _Bucket(self.per_host.get(host, self.default_rps), self.burst, self.clock))
            wait = b.take()
            if wait > self.max_wait:
                b.tokens += 1  # give the token back
                raise RateLimitTimeout(f"rate limit for {host}: would wait {wait:.1f}s")
        if wait > 0:
            self.sleep(wait)
        return wait
