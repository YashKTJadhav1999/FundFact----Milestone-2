"""Phase 12: deployment config and the post-deploy smoke test (run in-process against the app)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.ip_limit import IPRateLimiter
from app.generation.groq_client import LLMResult
from app.main import create_app
from app.pipeline import QueryPipeline
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR, PROJECT_ROOT
from scripts.smoke_test import Smoke


class VectorEmbedder:
    model_name = "fake"

    def __init__(self):
        self.vector = None

    def embed_query(self, text):
        return self.vector


class StubLLM:
    def complete(self, messages):
        return LLMResult(text="Register your email in your folios, then request the statement by email.",
                         prompt_tokens=300, completion_tokens=30, total_tokens=330)


def test_railway_config():
    cfg = json.loads((PROJECT_ROOT / "railway.json").read_text(encoding="utf-8"))
    deploy = cfg["deploy"]
    assert deploy["startCommand"].startswith("uvicorn app.main:app --host 0.0.0.0 --port $PORT")
    assert "--no-access-log" in deploy["startCommand"]                 # access log would record client IPs
    assert deploy["healthcheckPath"] == "/api/health"
    assert cfg["build"]["buildCommand"] == "python -m scripts.prefetch_model"
    assert (PROJECT_ROOT / ".python-version").read_text().strip() == "3.12"


def test_vercel_config():
    cfg = json.loads((PROJECT_ROOT / "web" / "vercel.json").read_text(encoding="utf-8"))
    assert cfg["framework"] == "vite" and cfg["outputDirectory"] == "dist"
    (api,) = [r for r in cfg["rewrites"] if r["source"] == "/api/:path*"]
    assert api["destination"].startswith("https://") and api["destination"].endswith("/api/:path*")
    headers = {h["key"] for block in cfg["headers"] for h in block["headers"]}
    assert {"X-Content-Type-Options", "Referrer-Policy", "X-Frame-Options"} <= headers
    pkg = json.loads((PROJECT_ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    assert pkg["scripts"]["build"].startswith("node scripts/check-vercel.mjs")


def test_cors_origin_regex_allows_vercel_previews(monkeypatch):
    from config.settings import get_settings

    monkeypatch.setenv("CORS_ORIGIN_REGEX", r"https://fundfacts-[a-z0-9-]+\.vercel\.app")
    get_settings.cache_clear()
    try:
        app = create_app(QueryPipeline(IndexStore.load(Path("/nonexistent")), None), IPRateLimiter(limit=100))
        with TestClient(app) as c:
            ok = c.options("/api/meta", headers={"Origin": "https://fundfacts-git-feat-x.vercel.app",
                                                 "Access-Control-Request-Method": "GET"})
            bad = c.options("/api/meta", headers={"Origin": "https://evil.example.com",
                                                  "Access-Control-Request-Method": "GET"})
        assert ok.headers.get("access-control-allow-origin") == "https://fundfacts-git-feat-x.vercel.app"
        assert "access-control-allow-origin" not in bad.headers
    finally:
        get_settings.cache_clear()


@pytest.mark.skipif(not (INDEX_DIR / "faiss.index").exists(), reason="index not built")
def test_smoke_test_passes_against_the_app():
    store = IndexStore.load(embedder=VectorEmbedder())
    store.embedder.vector = store.vectors[store.by_id["kfintech-cas::section-1"]]   # the statement example
    app = create_app(QueryPipeline(store, StubLLM()), IPRateLimiter(limit=100))
    with TestClient(app) as client:
        smoke = Smoke("http://testserver", client=client)
        assert smoke.run(), [r for r in smoke.results if not r[0]]
    names = [n for _, n, _ in smoke.results]
    assert "advisory question refused" in names and "PII question blocked" in names


def test_smoke_test_reports_unreachable_backend_without_crashing():
    import httpx

    def down(request):
        return httpx.Response(502, text="<html>Bad gateway</html>", headers={"content-type": "text/html"})

    smoke = Smoke("http://x", client=httpx.Client(transport=httpx.MockTransport(down)))
    assert smoke.run() is False
    assert any("not JSON" in d for ok, _, d in smoke.results if not ok)


def test_root_vercel_config_builds_web_and_matches_web_config():
    """Vercel uses ./vercel.json when the project's Root Directory is the repo root (the first deploy
    did that and served NOT_FOUND), and web/vercel.json when Root Directory is `web`. Both must agree."""
    root = json.loads((PROJECT_ROOT / "vercel.json").read_text(encoding="utf-8"))
    web = json.loads((PROJECT_ROOT / "web" / "vercel.json").read_text(encoding="utf-8"))
    assert root["outputDirectory"] == "web/dist"
    assert "--prefix web" in root["installCommand"] and "--prefix web" in root["buildCommand"]
    assert root["rewrites"] == web["rewrites"] and root["headers"] == web["headers"]
    assert "RAILWAY-DOMAIN" not in json.dumps(root)
