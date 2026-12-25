"""Per-client request limit for /api/chat (Task 7.3).

Sliding window, in memory only. The client IP is never stored or logged as
is: the key is a salted hash (salt generated per process), so the table
cannot be turned back into IP addresses and is forgotten on restart.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable


class IPRateLimiter:
    def __init__(self, limit: int = 10, window_s: float = 60.0, *,
                 clock: Callable[[], float] = time.monotonic, max_clients: int = 10_000) -> None:
        self.limit, self.window_s, self.max_clients = limit, window_s, max_clients
        self._clock = clock
        self._salt = secrets.token_bytes(16)
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _key(self, client: str) -> str:
        return hashlib.sha256(self._salt + client.encode("utf-8")).hexdigest()[:24]

    def check(self, client: str) -> tuple[bool, float]:
        """(allowed, retry_after_seconds). Counts the request when allowed."""
        now = self._clock()
        key = self._key(client)
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window_s:
                hits.popleft()
            if len(hits) >= self.limit:
                return False, max(0.0, self.window_s - (now - hits[0]))
            hits.append(now)
            if len(self._hits) > self.max_clients:          # drop idle clients
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window_s]:
                    del self._hits[k]
            return True, 0.0
