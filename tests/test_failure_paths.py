"""Phase 10, Task 10.3: every failure row of Arch §12, end to end through the API.

| Arch §12 failure                          | Test here                                   | Unit tests elsewhere |
|-------------------------------------------|---------------------------------------------|----------------------|
| Source page fails to fetch / parse        | test_stale_sources_shown_in_health_and_answers_still_served | pipeline/test_normalize.py::test_invalid_page_keeps_previous_record, pipeline/test_embed_index.py::test_stale_sources_recorded |
| Validation gate fails                     | test_broken_new_index_keeps_serving_previous | pipeline/test_embed_index.py::test_stale_embeddings_fail_validation |
| Index files missing at startup            | test_missing_index_degraded_mode            | test_api.py::test_degraded_mode |
| Groq timeout, 5xx, budget exhausted       | test_llm_down_*                             | test_generation.py::test_groq_errors_become_llm_unavailable |
| Groq 429                                  | test_groq_429_twice_falls_back_*           | test_generation.py::test_groq_429_* |
| Composer validation fails                 | test_composer_violation_*                   | test_generation.py::test_compose_violations_become_safe_not_found |
| Collection page drops a scheme            | (ingestion only)                            | test_orchestration.py::test_discovery_added_seen_retained_removed |
"""

from __future__ import annotations

import json
import logging
import shutil

import groq
import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.ip_limit import IPRateLimiter
from app.cache import ResponseCache
from app.generation import templates
from app.generation.composer import is_allowed_citation, split_sentences
from app.generation.groq_client import LLMUnavailable
from app.main import create_app
from app.pipeline import QueryPipeline
from app.ratelimit import BudgetExceeded
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR
from tests.test_generation import completion, fake_llm, rate_limit_error, req

pytestmark = pytest.mark.skipif(not (INDEX_DIR / "faiss.index").exists(), reason="index not built")

FACT_Q = "What is the expense ratio of HDFC Mid Cap Fund?"           # direct fact lookup
OPEN_Q = "tell me about HDFC Small Cap Fund"                          # needs the LLM


class VectorEmbedder:
    model_name = "fake"

    def __init__(self):
        self.vector = None

    def embed_query(self, text):
        return self.vector


class FailingLLM:
    def __init__(self, error):
        self.error, self.calls = error, 0

    def complete(self, messages):
        self.calls += 1
        raise self.error


def make_client(llm=None, store=None, cache=None):
    if store is None:
        store = IndexStore.load(embedder=VectorEmbedder())
        store.embedder.vector = store.vectors[store.by_id["hdfc-small-cap::overview"]]
    pipeline = QueryPipeline(store, llm, cache=cache)
    return TestClient(create_app(pipeline, IPRateLimiter(limit=1000)), raise_server_exceptions=False), pipeline


def compliant(body):
    assert body["answer"] and len(split_sentences(body["answer"])) <= 3
    assert is_allowed_citation(body["citation"]) and "http" not in body["answer"]
    assert body["footer"].startswith("Last updated from sources: ")
    return body


# --------------------------------------------------------------------------- #
# Groq timeout / 5xx / budget exhausted
# --------------------------------------------------------------------------- #
LLM_ERRORS = [
    LLMUnavailable("timeout"),
    LLMUnavailable("HTTP 503"),
    BudgetExceeded("daily token budget used"),
]


@pytest.mark.parametrize("error", LLM_ERRORS, ids=["timeout", "5xx", "budget"])
def test_llm_down_fact_lookup_still_answers_from_template(error):
    llm = FailingLLM(error)
    client, _ = make_client(llm)
    with client:
        b = compliant(client.post("/api/chat", json={"query": FACT_Q}).json())
    assert b["type"] == "answer" and "0.73%" in b["answer"] and llm.calls == 0


@pytest.mark.parametrize("error", LLM_ERRORS, ids=["timeout", "5xx", "budget"])
def test_llm_down_open_question_gets_extractive_answer(error):
    llm = FailingLLM(error)
    client, pipeline = make_client(llm)
    with client:
        r = client.post("/api/chat", json={"query": OPEN_Q})
    b = compliant(r.json())
    assert r.status_code == 200 and b["type"] == "answer" and llm.calls == 1
    assert "groww.in" in b["citation"] and "Small Cap" in b["answer"]
    assert pipeline.stats()["by_path"] == {"extractive_fallback": 1}


def test_groq_timeout_through_real_client_falls_back():
    llm, comp, _ = fake_llm(groq.APITimeoutError(request=req()))
    client, pipeline = make_client(llm)
    with client:
        b = compliant(client.post("/api/chat", json={"query": OPEN_Q}).json())
    assert b["type"] == "answer" and len(comp.calls) == 1
    assert pipeline.stats()["by_path"] == {"extractive_fallback": 1}


def test_groq_5xx_through_real_client_falls_back():
    err = groq.InternalServerError("boom", response=httpx.Response(503, request=req()), body=None)
    llm, comp, _ = fake_llm(err)
    client, pipeline = make_client(llm)
    with client:
        b = compliant(client.post("/api/chat", json={"query": OPEN_Q}).json())
    assert b["type"] == "answer" and pipeline.stats()["by_path"] == {"extractive_fallback": 1}


# --------------------------------------------------------------------------- #
# Groq 429: honour retry-after once, then fall back
# --------------------------------------------------------------------------- #
def test_groq_429_once_then_success_uses_llm():
    llm, comp, clock = fake_llm(rate_limit_error("2"), completion("HDFC Small Cap Fund invests in small caps."))
    client, pipeline = make_client(llm)
    with client:
        b = compliant(client.post("/api/chat", json={"query": OPEN_Q}).json())
    assert len(comp.calls) == 2 and 2.0 in clock.sleeps
    assert b["answer"] == "HDFC Small Cap Fund invests in small caps." and pipeline.stats()["by_path"] == {"llm": 1}


def test_groq_429_twice_falls_back_to_extractive():
    llm, comp, _ = fake_llm(rate_limit_error(), rate_limit_error())
    client, pipeline = make_client(llm)
    with client:
        b = compliant(client.post("/api/chat", json={"query": OPEN_Q}).json())
    assert len(comp.calls) == 2 and b["type"] == "answer"
    assert pipeline.stats()["by_path"] == {"extractive_fallback": 1}


def test_fallback_answers_are_not_cached_so_the_llm_is_tried_again():
    llm, comp, _ = fake_llm(groq.APITimeoutError(request=req()),
                            completion("HDFC Small Cap Fund invests in small caps."))
    client, pipeline = make_client(llm, cache=ResponseCache())
    with client:
        first = client.post("/api/chat", json={"query": OPEN_Q}).json()
        second = client.post("/api/chat", json={"query": OPEN_Q}).json()
        third = client.post("/api/chat", json={"query": OPEN_Q}).json()
    assert first["answer"] != second["answer"] == third["answer"]
    assert pipeline.stats()["by_path"] == {"extractive_fallback": 1, "llm": 1, "cache": 1}


# --------------------------------------------------------------------------- #
# Composer validation fails -> safe not-found + composer_violation log
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("reply", [
    "You should invest in HDFC Small Cap Fund because its returns are the best.",      # advice / returns
    "https://evil.example.com",                                                          # empty after clean-up
], ids=["advice", "only-a-link"])
def test_composer_violation_returns_safe_not_found(reply, caplog):
    llm, _, _ = fake_llm(completion(reply))
    client, pipeline = make_client(llm)
    caplog.set_level(logging.WARNING, logger="app.generation.composer")
    with client:
        b = compliant(client.post("/api/chat", json={"query": OPEN_Q}).json())
    assert b["type"] == "not_found" and b["citation"].startswith("https://www.hdfcfund.com")
    assert b["answer"] == templates.NOT_FOUND
    assert pipeline.stats()["by_path"] == {"composer_violation": 1}
    assert any("composer_violation" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- #
# Index missing / broken / stale
# --------------------------------------------------------------------------- #
def test_missing_index_degraded_mode(tmp_path):
    client, _ = make_client(store=IndexStore.load(tmp_path))
    with client:
        h = client.get("/api/health").json()
        fact = client.post("/api/chat", json={"query": FACT_Q})
        refusal = client.post("/api/chat", json={"query": "Should I invest in HDFC Mid Cap?"})
        pii = client.post("/api/chat", json={"query": "My PAN is ABCPE1234F"})
    assert h["status"] == "degraded" and h["index"]["chunk_count"] == 0
    assert fact.status_code == 503 and compliant(fact.json())["type"] == "unavailable"
    assert refusal.status_code == 200 and refusal.json()["type"] == "refusal"
    assert pii.json()["type"] == "pii_blocked"


def _copy_index(dst):
    shutil.copytree(INDEX_DIR, dst)
    return dst


def test_broken_new_index_keeps_serving_previous(tmp_path):
    idx = _copy_index(tmp_path / "index")
    store = IndexStore.load(idx, embedder=VectorEmbedder())
    pipeline = QueryPipeline(store, None, index_dir=idx)
    # a new build lands with a changed manifest but a missing FAISS file
    m = json.loads((idx / "manifest.json").read_text(encoding="utf-8"))
    m["corpus_hash"] = "sha256:new"
    (idx / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    (idx / "faiss.index").unlink()
    assert pipeline.reload_if_changed() is False
    assert pipeline.store is store and pipeline.answer(FACT_Q).type == "answer"


def test_stale_sources_shown_in_health_and_answers_still_served():
    store = IndexStore.load(embedder=VectorEmbedder())
    store.manifest = {**store.manifest, "stale_sources": ["hdfc-mid-cap"]}
    client, _ = make_client(store=store)
    with client:
        h = client.get("/api/health").json()
        b = compliant(client.post("/api/chat", json={"query": FACT_Q}).json())
    assert h["index"]["stale_sources"] == ["hdfc-mid-cap"]
    # the last good record is served, dated by its own fetch time (footer), not today
    assert b["type"] == "answer" and "0.73%" in b["answer"]
