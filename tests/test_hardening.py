"""Phase 10: response cache (10.1), structured logging (10.2), index reload."""

from __future__ import annotations

import io
import json
import logging
import shutil

import pytest
from fastapi.testclient import TestClient

from app.api.ip_limit import IPRateLimiter
from app.cache import ResponseCache, normalize_query
from app.generation.groq_client import LLMResult
from app.logging_setup import JsonFormatter, configure_logging
from app.main import create_app
from app.pipeline import QueryPipeline
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR

needs_index = pytest.mark.skipif(not (INDEX_DIR / "faiss.index").exists(), reason="index not built")

OPEN_Q = "tell me about HDFC Small Cap Fund"


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class VectorEmbedder:
    model_name = "fake"

    def __init__(self):
        self.vector = None

    def embed_query(self, text):
        return self.vector


class StubLLM:
    def __init__(self):
        self.calls = 0

    def complete(self, messages):
        self.calls += 1
        return LLMResult(text="HDFC Small Cap Fund invests mainly in small cap companies.",
                         prompt_tokens=300, completion_tokens=40, total_tokens=340)


def small_cap_store(index_dir=None):
    store = IndexStore.load(index_dir, embedder=VectorEmbedder())
    store.embedder.vector = store.vectors[store.by_id["hdfc-small-cap::overview"]]
    return store


# --------------------------------------------------------------------------- #
# 10.1 cache unit
# --------------------------------------------------------------------------- #
def test_normalize_query_ignores_case_punctuation_spacing_but_keeps_decimals():
    assert normalize_query("  What is the EXIT load of HDFC Mid Cap Fund?? ") == \
        normalize_query("what is the exit load of hdfc mid cap fund")
    assert normalize_query("Is the TER 0.73%?") == "is the ter 0.73%"


def test_cache_lru_ttl_and_stats():
    clock = Clock()
    c = ResponseCache(max_entries=2, ttl_s=10, clock=clock)
    a, b, d = c.key("a", None, "h"), c.key("b", None, "h"), c.key("d", None, "h")
    c.put(a, 1)
    c.put(b, 2)
    assert c.get(a) == 1                    # a is now most recent
    c.put(d, 3)                             # evicts b
    assert c.get(b) is None and c.get(d) == 3
    clock.t = 11
    assert c.get(a) is None                 # expired
    assert c.stats() == {"entries": 1, "hits": 2, "misses": 2, "hit_rate": 0.5, "max_entries": 2, "ttl_s": 10}


def test_cache_key_includes_scheme_context_and_index_hash():
    assert ResponseCache.key("and its exit load?", "hdfc-mid-cap", "h1") != \
        ResponseCache.key("and its exit load?", "hdfc-defence", "h1")
    assert ResponseCache.key("q", None, "h1") != ResponseCache.key("q", None, "h2")


# --------------------------------------------------------------------------- #
# 10.1 cache in the pipeline and /api/health
# --------------------------------------------------------------------------- #
@needs_index
def test_repeated_question_served_from_cache_and_seen_in_health():
    llm = StubLLM()
    pipeline = QueryPipeline(small_cap_store(), llm, cache=ResponseCache())
    with TestClient(create_app(pipeline, IPRateLimiter(limit=100))) as client:
        first = client.post("/api/chat", json={"query": OPEN_Q}).json()
        second = client.post("/api/chat", json={"query": "Tell me about HDFC Small Cap Fund!"}).json()
        health = client.get("/api/health").json()
    assert first == second and llm.calls == 1
    answers = health["answers"]
    assert answers["by_path"] == {"llm": 1, "cache": 1} and answers["llm_tokens"] == 340
    assert answers["cache"]["hits"] == 1 and answers["cache"]["hit_rate"] == 0.5


@needs_index
def test_pii_queries_are_never_cached():
    cache = ResponseCache()
    p = QueryPipeline(small_cap_store(), None, cache=cache)
    for _ in range(2):
        assert p.answer("My PAN is ABCPE1234F, exit load of HDFC Mid Cap?").type == "pii_blocked"
    assert len(cache) == 0 and cache.hits == cache.misses == 0


@needs_index
def test_cache_disabled_when_not_configured():
    llm = StubLLM()
    p = QueryPipeline(small_cap_store(), llm)
    p.answer(OPEN_Q)
    p.answer(OPEN_Q)
    assert llm.calls == 2 and p.stats()["cache"] == {"enabled": False}


# --------------------------------------------------------------------------- #
# 10.1 a new index clears the cache
# --------------------------------------------------------------------------- #
@needs_index
def test_new_index_is_loaded_and_cache_cleared(tmp_path):
    idx = tmp_path / "index"
    shutil.copytree(INDEX_DIR, idx)
    cache = ResponseCache()
    llm = StubLLM()
    p = QueryPipeline(small_cap_store(idx), llm, cache=cache, index_dir=idx)
    p.answer(OPEN_Q)
    assert len(cache) == 1 and p.reload_if_changed() is False          # unchanged manifest: no reload

    m = json.loads((idx / "manifest.json").read_text(encoding="utf-8"))
    m["corpus_hash"], m["run_date"] = "sha256:tomorrow", "2026-12-26"
    (idx / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    old_store = p.store
    assert p.reload_if_changed() is True
    assert p.store is not old_store and p.store.manifest["run_date"] == "2026-12-26"
    assert p.store.embedder is old_store.embedder                       # model not reloaded
    assert len(cache) == 0 and p.stats()["index_reloads"] == 1
    assert p.answerer.llm is llm


def test_maybe_reload_is_throttled_and_off_by_default(tmp_path):
    p = QueryPipeline(IndexStore.load(tmp_path), None, index_dir=tmp_path)
    assert p.maybe_reload() is False                                    # reload_check_s = 0
    p.reload_check_s = 3600
    assert p.maybe_reload() is False                                    # checked < 1 h ago


# --------------------------------------------------------------------------- #
# 10.2 structured logging
# --------------------------------------------------------------------------- #
def _json_lines(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


@needs_index
def test_request_logs_are_json_with_arch_15_fields():
    stream = io.StringIO()
    configure_logging("INFO", True, stream=stream)
    try:
        p = QueryPipeline(small_cap_store(), StubLLM(), cache=ResponseCache())
        with TestClient(create_app(p, IPRateLimiter(limit=100))) as client:
            configure_logging("INFO", True, stream=stream)      # create_app reconfigures to stdout
            client.post("/api/chat", json={"query": OPEN_Q}, headers={"X-Request-ID": "abc123"})
            client.post("/api/chat", json={"query": OPEN_Q})
            client.post("/api/chat", json={"query": "My PAN is ABCPE1234F, exit load of HDFC ELSS?"})
    finally:
        configure_logging("INFO", True)
    events = [e for e in _json_lines(stream) if e.get("event") == "chat"]
    assert len(events) == 3
    llm, cached, pii = events
    for e in events:
        assert {"ts", "level", "logger", "request_id", "type", "scheme_id", "path", "top_score",
                "prompt_tokens", "completion_tokens", "latency_ms"} <= set(e)
    assert llm["request_id"] == "abc123" and llm["path"] == "llm" and llm["prompt_tokens"] == 300
    assert llm["top_score"] is not None and llm["query"] == OPEN_Q
    assert cached["path"] == "cache" and cached["prompt_tokens"] == 0
    assert pii["type"] == "pii_blocked" and "query" not in pii
    assert "ABCPE1234F" not in json.dumps(events)


def test_json_formatter_redacts_pii_from_any_message():
    rec = logging.LogRecord("app.x", logging.WARNING, __file__, 1, "user said %s", ("call 9876543210",), None)
    rec.fields = {"note": "pan ABCPE1234F", "n": 3}
    out = json.loads(JsonFormatter().format(rec))
    assert "9876543210" not in out["msg"] and "ABCPE1234F" not in out["note"] and out["n"] == 3
