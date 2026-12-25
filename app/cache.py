"""Response cache (Task 10.1, Arch §8.3).

LRU keyed on (normalised query, context scheme, index content hash), TTL 24 h.
Repeated questions cost no LLM tokens. When the index changes, its content hash
changes, so old entries can never be served; the pipeline also clears the cache
when it reloads a new index.

Not cached (decided by the pipeline): PII-blocked queries (the key would hold
the PII), degraded/unavailable replies and extractive fallbacks (the LLM may be
back for the next request).
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable
from typing import Generic, TypeVar

V = TypeVar("V")

_PUNCT_RE = re.compile(r"[^\w\s%₹.]")


def normalize_query(q: str) -> str:
    """Case, punctuation and spacing do not change the answer: 'Exit load of X?' == 'exit load of x'."""
    q = unicodedata.normalize("NFKC", q).casefold()
    q = _PUNCT_RE.sub(" ", q)
    q = re.sub(r"\.(?!\d)", " ", q)            # drop full stops, keep decimals like 0.73
    return re.sub(r"\s+", " ", q).strip()


class ResponseCache(Generic[V]):
    def __init__(self, max_entries: int = 512, ttl_s: float = 86_400.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.max_entries = max_entries
        self.ttl_s = ttl_s
        self._clock = clock
        self._data: OrderedDict[tuple, tuple[float, V]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(query: str, scheme_id: str | None, index_hash: str) -> tuple[str, str, str]:
        return normalize_query(query), scheme_id or "", index_hash

    def get(self, key: tuple) -> V | None:
        with self._lock:
            item = self._data.get(key)
            if item is None or self._clock() - item[0] > self.ttl_s:
                if item is not None:
                    del self._data[key]
                self.misses += 1
                return None
            self._data.move_to_end(key)
            self.hits += 1
            return item[1]

    def put(self, key: tuple, value: V) -> None:
        with self._lock:
            self._data[key] = (self._clock(), value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        return len(self._data)

    def stats(self) -> dict:
        with self._lock:
            lookups = self.hits + self.misses
            return {"entries": len(self._data), "hits": self.hits, "misses": self.misses,
                    "hit_rate": round(self.hits / lookups, 3) if lookups else 0.0,
                    "max_entries": self.max_entries, "ttl_s": self.ttl_s}
