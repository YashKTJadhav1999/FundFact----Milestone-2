"""Phase 0 checks: settings load with defaults and config files are consistent."""

from config.loader import load_schemes, load_sources
from config.settings import Settings


def test_settings_defaults_without_env(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    s = Settings(_env_file=None)
    assert s.groq_model == "openai/gpt-oss-120b"
    assert s.embed_model == "BAAI/bge-small-en-v1.5"
    assert s.llm_tpm_budget < 8000 and s.llm_rpm_budget < 30
    assert s.llm_tpd_budget < 200_000 and s.llm_rpd_budget < 1000
    assert s.threads_enabled is False
    assert s.groq_api_key is None


def test_require_groq_key_fails_clearly_when_missing(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    s = Settings(_env_file=None)
    try:
        s.require_groq_key()
    except RuntimeError as e:
        assert "GROQ_API_KEY" in str(e)
    else:
        raise AssertionError("expected RuntimeError")


def test_settings_read_env(monkeypatch):
    monkeypatch.setenv("RETRIEVAL_TOP_K", "3")
    monkeypatch.setenv("THREADS_ENABLED", "true")
    s = Settings(_env_file=None)
    assert s.retrieval_top_k == 3
    assert s.threads_enabled is True


def test_sources_registry_shape():
    src = load_sources()
    assert {"schemes", "collections", "process_docs", "reference_links"} <= src.keys()
    assert len(src["schemes"]) == 5
    for entry in src["schemes"] + src["collections"]["pages"] + src["process_docs"]:
        assert entry["id"] and entry["url"].startswith("https://")
    assert all(d["mode"] in {"scrape", "curated"} for d in src["process_docs"])


def test_source_ids_unique():
    src = load_sources()
    ids = [e["id"] for e in src["schemes"] + src["collections"]["pages"] + src["process_docs"]]
    assert len(ids) == len(set(ids))


def test_schemes_match_sources():
    schemes = load_schemes()["schemes"]
    pinned = {s["id"] for s in schemes if not s.get("discovered")}
    source_ids = {s["id"] for s in load_sources()["schemes"]}
    assert pinned == source_ids                 # every pinned scheme has a source, and vice versa
    ids = [s["id"] for s in schemes]
    assert len(ids) == len(set(ids))
    for s in schemes:
        assert s["name"] and s["aliases"]


def test_process_doc_modes():
    docs = {d["id"]: d for d in load_sources()["process_docs"]}
    assert not any(d["id"].startswith("cams") or "camsonline" in d["url"] for d in docs.values())
    assert docs["mfcentral"].get("chunk") is False
