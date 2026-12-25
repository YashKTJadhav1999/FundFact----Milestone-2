"""Groq free-tier budget guard (Task 4.1, Arch §8.3).

Per-minute limits (requests, tokens) are token buckets that refill
continuously. Per-day limits are counters that reset at 00:00 UTC.

    reservation = limiter.acquire(estimated_tokens)   # waits up to max_wait, else BudgetExceeded
    ... call the LLM ...
    limiter.record(reservation, actual_tokens)        # correct the estimate from `usage`
    # or limiter.refund(reservation) if the call failed before using tokens

Thread-safe (FastAPI runs sync endpoints in a thread pool).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from config.settings import get_settings


class BudgetExceeded(RuntimeError):
    """The call would exceed a Groq limit and no capacity frees up within max_wait."""


@dataclass(frozen=True)
class Reservation:
    tokens: int


class RateLimiter:
    def __init__(
        self,
        rpm: int | None = None,
        tpm: int | None = None,
        rpd: int | None = None,
        tpd: int | None = None,
        *,
        max_wait_s: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        s = get_settings()
        self.rpm = rpm or s.llm_rpm_budget
        self.tpm = tpm or s.llm_tpm_budget
        self.rpd = rpd or s.llm_rpd_budget
        self.tpd = tpd or s.llm_tpd_budget
        self.max_wait_s = max_wait_s
        self._clock, self._today, self._sleep = clock, today, sleep
        self._lock = threading.Lock()
        self._req_bucket = float(self.rpm)
        self._tok_bucket = float(self.tpm)
        self._last = clock()
        self._day = today()
        self._req_day = 0
        self._tok_day = 0

    # ------------------------------------------------------------------ internals
    def _refill(self) -> None:
        now = self._clock()
        elapsed = max(0.0, now - self._last)
        self._last = now
        self._req_bucket = min(self.rpm, self._req_bucket + elapsed * self.rpm / 60.0)
        self._tok_bucket = min(self.tpm, self._tok_bucket + elapsed * self.tpm / 60.0)
        today = self._today()
        if today != self._day:
            self._day, self._req_day, self._tok_day = today, 0, 0

    def _wait_needed(self, tokens: int) -> float:
        """Seconds until both minute buckets have room (0 if they already do)."""
        need_req = max(0.0, 1.0 - self._req_bucket) * 60.0 / self.rpm
        need_tok = max(0.0, tokens - self._tok_bucket) * 60.0 / self.tpm
        return max(need_req, need_tok)

    # ------------------------------------------------------------------ public API
    def acquire(self, tokens: int) -> Reservation:
        if tokens > self.tpm:
            raise BudgetExceeded(f"request of ~{tokens} tokens exceeds the per-minute budget {self.tpm}")
        deadline = self._clock() + self.max_wait_s
        while True:
            with self._lock:
                self._refill()
                if self._req_day + 1 > self.rpd:
                    raise BudgetExceeded("daily request budget used up")
                if self._tok_day + tokens > self.tpd:
                    raise BudgetExceeded("daily token budget used up")
                wait = self._wait_needed(tokens)
                if wait <= 0:
                    self._req_bucket -= 1
                    self._tok_bucket -= tokens
                    self._req_day += 1
                    self._tok_day += tokens
                    return Reservation(tokens)
            remaining = deadline - self._clock()
            if wait > remaining:
                raise BudgetExceeded(
                    f"per-minute budget: would need to wait {wait:.1f}s (max {self.max_wait_s}s)")
            self._sleep(wait)

    def record(self, reservation: Reservation, actual_tokens: int) -> None:
        """Correct the *daily* count with the real usage from the response.

        The per-minute bucket keeps the full reservation (prompt + max_completion_tokens):
        Groq counts the requested completion budget against tokens-per-minute when the
        request is made, so crediting unused tokens back here caused 429s in Phase 5.
        If the call used *more* than reserved, the extra is also taken from the minute bucket.
        """
        delta = actual_tokens - reservation.tokens
        with self._lock:
            self._refill()
            if delta > 0:
                self._tok_bucket -= delta      # may go negative: later calls then wait
            self._tok_day = max(0, self._tok_day + delta)

    def refund(self, reservation: Reservation) -> None:
        """The call failed before consuming tokens: give the tokens back (the request still counts)."""
        with self._lock:
            self._refill()
            self._tok_bucket = min(self.tpm, self._tok_bucket + reservation.tokens)
            self._tok_day = max(0, self._tok_day - reservation.tokens)

    def snapshot(self) -> dict[str, float | int]:
        with self._lock:
            self._refill()
            return {
                "requests_left_this_minute": int(self._req_bucket),
                "tokens_left_this_minute": int(self._tok_bucket),
                "requests_left_today": self.rpd - self._req_day,
                "tokens_left_today": self.tpd - self._tok_day,
            }
