"""Groq chat client with budget control (Task 4.2, Arch §7.6, §8).

- One call = acquire budget -> chat.completions.create -> record real usage.
- 429: honour `retry-after` once (up to MAX_RETRY_AFTER_S), then give up.
- Timeout, connection error, 5xx, auth/bad-request, or an empty answer
  (all tokens spent on reasoning) -> LLMUnavailable, so the caller can fall back.
- The SDK's own retries are off (max_retries=0): retries are decided here,
  where the budget is tracked. The API key is never logged.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.generation.prompts import estimate_tokens
from app.ratelimit import BudgetExceeded, RateLimiter
from config.settings import get_settings

log = logging.getLogger("app.generation.groq")

MAX_RETRY_AFTER_S = 10.0


class LLMUnavailable(RuntimeError):
    """The LLM could not produce an answer (network, server, limit or empty output)."""


@dataclass(frozen=True)
class LLMResult:
    text: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    finish_reason: str | None = None


class GroqLLM:
    def __init__(self, *, client: Any = None, limiter: RateLimiter | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        s = get_settings()
        self.model = s.groq_model
        self.max_completion_tokens = s.llm_max_completion_tokens
        self.temperature = s.llm_temperature
        self.reasoning_effort = s.llm_reasoning_effort
        self.limiter = limiter or RateLimiter()
        self._sleep = sleep
        if client is None:
            from groq import Groq  # imported lazily so tests and lookup-only runs need no key

            client = Groq(api_key=s.require_groq_key(), timeout=s.llm_timeout_s, max_retries=0)
        self.client = client

    def complete(self, messages: list[dict[str, str]]) -> LLMResult:
        estimated = sum(estimate_tokens(m["content"]) for m in messages) + self.max_completion_tokens
        reservation = self.limiter.acquire(estimated)       # may raise BudgetExceeded
        try:
            response = self._call_with_one_retry(messages)
        except LLMUnavailable:
            self.limiter.refund(reservation)
            raise
        usage = getattr(response, "usage", None)
        total = int(getattr(usage, "total_tokens", 0) or estimated)
        self.limiter.record(reservation, total)

        choice = response.choices[0]
        text = (choice.message.content or "").strip()
        if not text:
            raise LLMUnavailable(f"empty answer (finish_reason={choice.finish_reason})")
        return LLMResult(
            text=text,
            prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            total_tokens=total,
            finish_reason=choice.finish_reason,
        )

    def _create(self, messages):
        return self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            max_completion_tokens=self.max_completion_tokens,
            reasoning_effort=self.reasoning_effort,
        )

    def _call_with_one_retry(self, messages):
        import groq

        for attempt in (1, 2):
            try:
                return self._create(messages)
            except groq.RateLimitError as e:
                retry_after = _retry_after_seconds(e)
                if attempt == 1 and retry_after is not None and retry_after <= MAX_RETRY_AFTER_S:
                    log.warning("Groq 429, retrying once after %.1fs", retry_after)
                    self._sleep(retry_after)
                    continue
                raise LLMUnavailable("Groq rate limit (429)") from e
            except (groq.APITimeoutError, groq.APIConnectionError) as e:
                raise LLMUnavailable(f"Groq unreachable: {type(e).__name__}") from e
            except groq.APIStatusError as e:      # 5xx, 401, 400, ...
                raise LLMUnavailable(f"Groq error HTTP {e.status_code}") from e
        raise LLMUnavailable("Groq rate limit (429) after retry")


def _retry_after_seconds(error: Exception) -> float | None:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None) or {}
    value = headers.get("retry-after") if hasattr(headers, "get") else None
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


__all__ = ["BudgetExceeded", "GroqLLM", "LLMResult", "LLMUnavailable"]
