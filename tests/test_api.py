"""Phase 7 API tests (FastAPI TestClient; real index, fake query embedder, stub LLM)."""

import pytest
from fastapi.testclient import TestClient

from app.api.ip_limit import IPRateLimiter
from app.generation.composer import is_allowed_citation, split_sentences
from app.generation.groq_client import LLMResult
from app.main import create_app
from app.pipeline import QueryPipeline
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR

pytestmark = pytest.mark.skipif(not (INDEX_DIR / "faiss.index").exists(), reason="index not built")


class ChunkVectorEmbedder:
    model_name = "fake"

    def __init__(self):
        self.vector = None

    def embed_query(self, text):
        return self.vector


class StubLLM:
    def __init__(self, reply="HDFC Small Cap Fund is a small cap equity scheme with a Very High riskometer."):
        self.reply, self.calls = reply, 0

    def complete(self, messages):
        self.calls += 1
        return LLMResult(text=self.reply, prompt_tokens=300, completion_tokens=60, total_tokens=360)


@pytest.fixture
def setup():
    store = IndexStore.load(embedder=ChunkVectorEmbedder())
    store.embedder.vector = store.vectors[store.by_id["hdfc-small-cap::overview"]]
    llm = StubLLM()
    pipeline = QueryPipeline(store, llm)
    app = create_app(pipeline, IPRateLimiter(limit=100))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, pipeline, llm


def assert_compliant(body):
    assert set(body) == {"type", "answer", "citation", "footer", "last_updated", "scheme_id", "thread_id"}
    assert body["answer"] and len(split_sentences(body["answer"])) <= 3
    assert is_allowed_citation(body["citation"]) and "http" not in body["answer"]
    assert body["footer"].startswith("Last updated from sources: ")


# --------------------------------------------------------------------------- #
# POST /api/chat
# --------------------------------------------------------------------------- #
def test_chat_fact_lookup(setup):
    client, _, llm = setup
    r = client.post("/api/chat", json={"query": "What is the expense ratio of HDFC Mid Cap Fund?", "thread_id": "t1"})
    assert r.status_code == 200 and r.headers["X-Request-ID"]
    b = r.json()
    assert_compliant(b)
    assert b["type"] == "answer" and "0.73%" in b["answer"] and b["scheme_id"] == "hdfc-mid-cap"
    assert b["thread_id"] == "t1" and llm.calls == 0


def test_chat_llm_answer(setup):
    client, _, llm = setup
    b = client.post("/api/chat", json={"query": "tell me about HDFC Small Cap Fund"}).json()
    assert_compliant(b)
    assert b["type"] == "answer" and llm.calls == 1


@pytest.mark.parametrize("query,rtype", [
    ("Should I invest in HDFC Mid Cap Fund?", "refusal"),
    ("What are the returns of HDFC Small Cap?", "performance_redirect"),
    ("NAV of HDFC Defence today", "performance_redirect"),
    ("Exit load of SBI Small Cap", "out_of_scope"),
    ("My PAN is ABCPE1234F, exit load of HDFC ELSS?", "pii_blocked"),
    ("What is the AUM of HDFC Large Cap?", "not_found"),
    ("what is the minimum SIP amount?", "clarify"),
])
def test_chat_guardrail_types(setup, query, rtype):
    client, _, llm = setup
    r = client.post("/api/chat", json={"query": query})
    assert r.status_code == 200
    b = r.json()
    assert_compliant(b)
    assert b["type"] == rtype and llm.calls == 0


def test_chat_follow_up_with_context_scheme(setup):
    client, _, _ = setup
    b = client.post("/api/chat", json={"query": "and its exit load?", "context_scheme_id": "hdfc-defence"}).json()
    assert b["type"] == "answer" and "HDFC Defence Fund" in b["answer"]
    # an unknown context id is ignored (no scheme -> clarify)
    b = client.post("/api/chat", json={"query": "and its exit load?", "context_scheme_id": "made-up"}).json()
    assert b["type"] == "clarify"


@pytest.mark.parametrize("payload,error", [
    ({"query": ""}, "invalid_query"),
    ({"query": "   ​ "}, "invalid_query"),
    ({"query": "x" * 501}, "invalid_query"),
    ({"query": "x" * 2001}, "invalid_request"),
    ({}, "invalid_request"),
    ({"query": 123}, "invalid_request"),
    ({"query": "ok", "context_scheme_id": "x" * 65}, "invalid_request"),
])
def test_chat_invalid_input_422(setup, payload, error):
    client, _, _ = setup
    r = client.post("/api/chat", json=payload)
    assert r.status_code == 422
    b = r.json()
    assert b["error"] == error and b["request_id"] and "Traceback" not in r.text


def test_chat_not_json_is_422(setup):
    client, _, _ = setup
    r = client.post("/api/chat", content="not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422 and r.json()["error"] == "invalid_request"


def test_rate_limit_per_client():
    store = IndexStore.load(embedder=ChunkVectorEmbedder())
    app = create_app(QueryPipeline(store, StubLLM()), IPRateLimiter(limit=2))
    with TestClient(app) as client:
        a = {"X-Forwarded-For": "203.0.113.5"}
        q = {"query": "expense ratio of HDFC Mid Cap"}
        assert client.post("/api/chat", json=q, headers=a).status_code == 200
        assert client.post("/api/chat", json=q, headers=a).status_code == 200
        r = client.post("/api/chat", json=q, headers=a)
        assert r.status_code == 429 and r.json()["error"] == "rate_limited" and int(r.headers["Retry-After"]) >= 1
        # another client is not affected
        assert client.post("/api/chat", json=q, headers={"X-Forwarded-For": "198.51.100.7"}).status_code == 200


def test_ip_limiter_never_keeps_raw_ip():
    lim = IPRateLimiter(limit=5)
    lim.check("203.0.113.5")
    assert "203.0.113.5" not in repr(lim._hits)


def test_ip_limiter_window_slides():
    t = [0.0]
    lim = IPRateLimiter(limit=1, window_s=60, clock=lambda: t[0])
    assert lim.check("a")[0] and not lim.check("a")[0]
    t[0] = 61.0
    assert lim.check("a")[0]


def test_unexpected_error_is_500_json(setup):
    client, pipeline, _ = setup

    def boom(*a, **k):
        raise RuntimeError("secret internal detail")
    pipeline.run = boom
    r = client.post("/api/chat", json={"query": "expense ratio of HDFC Mid Cap"})
    assert r.status_code == 500 and r.json()["error"] == "internal_error"
    assert "secret internal detail" not in r.text and "Traceback" not in r.text


# --------------------------------------------------------------------------- #
# Degraded mode (no index)
# --------------------------------------------------------------------------- #
def test_degraded_mode(tmp_path):
    app = create_app(QueryPipeline(IndexStore.load(tmp_path), None), IPRateLimiter(limit=100))
    with TestClient(app) as client:
        h = client.get("/api/health").json()
        assert h["status"] == "degraded" and "missing" in h["reason"]
        r = client.post("/api/chat", json={"query": "expense ratio of HDFC Mid Cap"})
        assert r.status_code == 503 and r.json()["type"] == "unavailable"
        r = client.post("/api/chat", json={"query": "Should I invest in HDFC Mid Cap?"})
        assert r.status_code == 200 and r.json()["type"] == "refusal"      # guardrails still work


# --------------------------------------------------------------------------- #
# GET /api/meta, /api/health, docs, CORS
# --------------------------------------------------------------------------- #
def test_meta(setup):
    client, _, _ = setup
    b = client.get("/api/meta").json()
    assert b["disclaimer"] == "Facts-only. No investment advice."
    assert len(b["examples"]) == 3 and b["welcome"].startswith("Hi!")
    assert len(b["schemes"]) == 8 and {"id": "hdfc-mid-cap", "name": "HDFC Mid Cap Fund"} in b["schemes"]
    assert b["last_updated"] and b["pii_notice"]


def test_meta_examples_are_answerable(setup):
    client, _, _ = setup
    for q in client.get("/api/meta").json()["examples"]:
        b = client.post("/api/chat", json={"query": q}).json()
        assert b["type"] == "answer", q


def test_health(setup):
    client, _, _ = setup
    client.post("/api/chat", json={"query": "expense ratio of HDFC Mid Cap"})
    client.post("/api/chat", json={"query": "Should I invest in HDFC Mid Cap?"})
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["index"]["chunk_count"] == 90 and h["index"]["schemes"] == 8
    assert h["index"]["embedding_model"] and h["index"]["stale_sources"] == []
    assert h["answers"]["questions"] == 2 and h["answers"]["by_path"] == {"template": 1, "refusal": 1}
    assert h["llm"]["configured"] is True


def test_openapi_docs(setup):
    client, _, _ = setup
    assert client.get("/docs").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/api/chat", "/api/meta", "/api/health"} <= set(paths)


def test_cors_preflight_allows_frontend_origin(setup):
    client, _, _ = setup
    r = client.options("/api/chat", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                                             "Access-Control-Request-Headers": "content-type"})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "http://localhost:5173"
    r = client.options("/api/chat", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers


def test_request_id_is_echoed_when_safe(setup):
    client, _, _ = setup
    assert client.get("/api/meta", headers={"X-Request-ID": "abc123"}).headers["X-Request-ID"] == "abc123"
    assert client.get("/api/meta", headers={"X-Request-ID": "<script>"}).headers["X-Request-ID"] != "<script>"
