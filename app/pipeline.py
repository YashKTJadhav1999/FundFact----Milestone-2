"""Query orchestrator (Task 6.2, Arch §7): one question in, one compliant response out.

    trim / validate -> PII guard + intent (Gate) -> resolver -> fact lookup / clarify /
    retrieval + floor (Searcher) -> LLM or extractive fallback (Answerer) -> composer

Every response comes from the composer (<= 3 sentences, exactly 1 allow-listed
link, footer). Counts per answer path are kept for /api/health (Phase 7).

`context_schemes` lets a caller pass the scheme of an earlier question in the
conversation, so "and its exit load?" resolves (the optional thread store,
Task 6.3, would supply it; without it the API is stateless).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from app.cache import ResponseCache
from app.generation.answer import Answerer
from app.generation.composer import ComposedResponse
from app.guardrails.gate import Gate
from app.guardrails.pii import contains_pii, redact
from app.retrieval.search import Searcher
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR

log = logging.getLogger("app.pipeline")

# Not cached: replies that depend on a passing condition (LLM down, index missing) or would key on PII.
UNCACHED_TYPES = frozenset({"pii_blocked", "unavailable"})
UNCACHED_PATHS = frozenset({"extractive_fallback", "degraded", "composer_violation"})

MAX_QUERY_CHARS = 500
_CONTROL_RE = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f​-‏  ]")


class InvalidQuery(ValueError):
    """Empty or too-long question (the API turns this into HTTP 422)."""


def clean_query(raw: str | None) -> str:
    """NFKC-normalise, drop control / zero-width characters, collapse whitespace, check length."""
    q = unicodedata.normalize("NFKC", raw or "")
    q = _CONTROL_RE.sub(" ", q)
    q = re.sub(r"\s+", " ", q).strip()
    if not q:
        raise InvalidQuery("question is empty")
    if len(q) > MAX_QUERY_CHARS:
        raise InvalidQuery(f"question is longer than {MAX_QUERY_CHARS} characters")
    return q


@dataclass
class PipelineResult:
    response: ComposedResponse
    stage: str            # cache | gate | search
    latency_ms: float


class QueryPipeline:
    def __init__(self, store: IndexStore, llm: object | None = None, *,
                 cache: ResponseCache[ComposedResponse] | None = None,
                 index_dir: Path | None = None, reload_check_s: float = 0.0) -> None:
        self.cache = cache
        self.index_dir = index_dir or INDEX_DIR
        self.reload_check_s = reload_check_s          # 0 = never look for a new index (tests, scripts)
        self._last_reload_check = time.monotonic()
        self._reload_lock = threading.Lock()
        self._lock = threading.Lock()
        self._paths: Counter[str] = Counter()
        self._types: Counter[str] = Counter()
        self._llm_tokens = 0
        self._reloads = 0
        self._use_store(store, llm)

    def _use_store(self, store: IndexStore, llm: object | None) -> None:
        self.store = store
        self.gate = Gate(store)
        self.searcher = Searcher(store, self.gate.resolver)
        self.answerer = Answerer(store, llm)

    @property
    def index_hash(self) -> str:
        return str(self.store.manifest.get("corpus_hash") or "none")

    @classmethod
    def from_settings(cls, store: IndexStore | None = None) -> QueryPipeline:
        """Build with the real index, the response cache and, if GROQ_API_KEY is set, the Groq LLM."""
        from config.settings import get_settings

        s = get_settings()
        store = store or IndexStore.load()
        llm = None
        if s.groq_api_key:
            from app.generation.groq_client import GroqLLM

            llm = GroqLLM()
        cache = ResponseCache(s.cache_max_entries, s.cache_ttl_s) if s.cache_max_entries > 0 else None
        return cls(store, llm, cache=cache, reload_check_s=s.index_reload_check_s)

    # ------------------------------------------------------------------ index reload
    def maybe_reload(self) -> bool:
        """At most every `reload_check_s`, load a new index if manifest.json changed (Task 10.1)."""
        if not self.reload_check_s or time.monotonic() - self._last_reload_check < self.reload_check_s:
            return False
        if not self._reload_lock.acquire(blocking=False):
            return False                               # another request is already checking
        try:
            self._last_reload_check = time.monotonic()
            return self.reload_if_changed()
        finally:
            self._reload_lock.release()

    def reload_if_changed(self) -> bool:
        try:
            manifest = json.loads((self.index_dir / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if self.store.available and manifest.get("corpus_hash") == self.store.manifest.get("corpus_hash"):
            return False
        old = self.store
        same_model = old.embedder is not None and manifest.get("embedding_model") == old.manifest.get(
            "embedding_model")
        new = IndexStore.load(self.index_dir, embedder=old.embedder if same_model else None)
        if not new.available:
            log.warning("index reload skipped: %s", new.reason)
            return False
        self._use_store(new, self.answerer.llm)
        if self.cache is not None:
            self.cache.clear()
        with self._lock:
            self._reloads += 1
        log.info("index reloaded", extra={"fields": {"event": "index_reload", "run_date": new.manifest.get(
            "run_date"), "chunks": len(new.chunks), "corpus_hash": self.index_hash}})
        return True

    # ------------------------------------------------------------------ answering
    def answer(self, query: str, *, context_schemes: list[str] | None = None) -> ComposedResponse:
        return self.run(query, context_schemes=context_schemes).response

    def run(self, query: str, *, context_schemes: list[str] | None = None,
            request_id: str | None = None) -> PipelineResult:
        t0 = time.perf_counter()
        q = clean_query(query)
        has_pii = contains_pii(q)
        context = context_schemes[0] if context_schemes else None

        key = None
        top_score = None
        if self.cache is not None and not has_pii:
            key = self.cache.key(q, context, self.index_hash)
            cached = self.cache.get(key)
            if cached is not None:
                resp, stage = replace(cached, path="cache", usage=None), "cache"
                return self._finish(resp, stage, q, has_pii, t0, request_id, top_score)

        decision = self.gate.evaluate(q)
        if decision.response is not None:
            resp, stage = decision.response, "gate"
        else:
            result = self.searcher.search(q, context_schemes=context_schemes)
            if result.retrieval is not None:
                top_score = round(result.retrieval.best_dense_score, 3)
            resp, stage = self.answerer.answer(q, result), "search"

        if key is not None and resp.type not in UNCACHED_TYPES and resp.path not in UNCACHED_PATHS:
            self.cache.put(key, resp)
        return self._finish(resp, stage, q, has_pii, t0, request_id, top_score)

    def _finish(self, resp: ComposedResponse, stage: str, q: str, has_pii: bool, t0: float,
                request_id: str | None, top_score: float | None) -> PipelineResult:
        latency = (time.perf_counter() - t0) * 1000
        self._record(resp)
        usage = resp.usage or {}
        fields = {
            "event": "chat", "request_id": request_id, "type": resp.type, "scheme_id": resp.scheme_id,
            "path": resp.path, "stage": stage, "top_score": top_score,
            "prompt_tokens": usage.get("prompt_tokens", 0), "completion_tokens": usage.get("completion_tokens", 0),
            "latency_ms": round(latency, 1),
        }
        # PII-blocked queries are never logged, not even redacted; others only after redact().
        if not (has_pii or resp.type == "pii_blocked"):
            fields["query"] = redact(q)
        log.info("chat %s via %s", resp.type, resp.path, extra={"fields": fields})
        return PipelineResult(resp, stage, latency)

    def _record(self, resp: ComposedResponse) -> None:
        with self._lock:
            self._paths[resp.path] += 1
            self._types[resp.type] += 1
            self._llm_tokens += int((resp.usage or {}).get("total_tokens", 0))

    def stats(self) -> dict:
        """Counters for /api/health."""
        with self._lock:
            out = {
                "questions": sum(self._paths.values()),
                "by_path": dict(self._paths),
                "by_type": dict(self._types),
                "llm_tokens": self._llm_tokens,
                "index_available": self.store.available,
                "index_reloads": self._reloads,
            }
        out["cache"] = self.cache.stats() if self.cache is not None else {"enabled": False}
        llm = self.answerer.llm
        if llm is not None and hasattr(llm, "limiter"):
            out["llm_budget"] = llm.limiter.snapshot()
        return out
