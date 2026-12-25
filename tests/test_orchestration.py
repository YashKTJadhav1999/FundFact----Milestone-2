"""Phase 6 tests: ingestion orchestrator (pipeline/run.py), discovered-scheme rule (D4),
same-day idempotency of the normalizer, and the query orchestrator (app/pipeline.py)."""

import json
import logging

import pytest

from app.generation.composer import violations
from app.generation.groq_client import LLMResult, LLMUnavailable
from app.pipeline import MAX_QUERY_CHARS, InvalidQuery, QueryPipeline, clean_query
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR
from pipeline.normalize import NormalizeSummary, _save
from pipeline.run import STAGES, apply_discovery, describe, run, update_discovery

# --------------------------------------------------------------------------- #
# D4: discovered schemes
# --------------------------------------------------------------------------- #
ELSS = {"id": "hdfc-elss-tax-saver", "url": "https://groww.in/mutual-funds/hdfc-elss", "scheme_name": "HDFC ELSS"}
DEF = {"id": "hdfc-defence", "url": "https://groww.in/mutual-funds/hdfc-defence", "scheme_name": "HDFC Defence"}


def test_discovery_added_seen_retained_removed():
    s, c = update_discovery({}, [ELSS, DEF], "2026-12-25")
    assert c["added"] == ["hdfc-defence", "hdfc-elss-tax-saver"] and s["hdfc-defence"]["missed_runs"] == 0

    s, c = update_discovery(s, [ELSS], "2026-12-26")             # Defence drops off the collection
    assert c["seen"] == ["hdfc-elss-tax-saver"] and c["retained"] == ["hdfc-defence"]
    assert s["hdfc-defence"]["missed_runs"] == 1

    s, c = update_discovery(s, [ELSS], "2026-12-27")
    assert s["hdfc-defence"]["missed_runs"] == 2 and c["retained"] == ["hdfc-defence"]

    s, c = update_discovery(s, [ELSS], "2026-12-28")             # 3rd run in a row: removed
    assert c["removed"] == ["hdfc-defence"] and "hdfc-defence" not in s


def test_discovery_reappearing_resets_count():
    s, _ = update_discovery({}, [DEF], "2026-12-25")
    s, _ = update_discovery(s, [], "2026-12-26")
    s, _ = update_discovery(s, [], "2026-12-27")
    s, c = update_discovery(s, [DEF], "2026-12-28")
    assert c["seen"] == ["hdfc-defence"] and s["hdfc-defence"]["missed_runs"] == 0


def test_discovery_same_day_rerun_counts_once():
    s, _ = update_discovery({}, [DEF], "2026-12-25")
    s, _ = update_discovery(s, [], "2026-12-26")
    s, _ = update_discovery(s, [], "2026-12-26")                 # re-run on the same day
    s, _ = update_discovery(s, [], "2026-12-26")
    assert s["hdfc-defence"]["missed_runs"] == 1


def test_apply_discovery_refetches_retained_and_deletes_removed(tmp_path):
    raw = tmp_path / "raw" / "2026-12-26"
    raw.mkdir(parents=True)
    (tmp_path / "processed").mkdir()
    (tmp_path / "processed" / "hdfc-old.json").write_text("{}")
    state = {
        "hdfc-defence": {**DEF, "first_seen": "2026-12-25", "last_seen": "2026-12-25", "missed_runs": 0,
                         "last_counted": "2026-12-25"},
        "hdfc-old": {"url": "https://groww.in/mutual-funds/hdfc-old", "scheme_name": "Old", "first_seen": "x",
                     "last_seen": "x", "missed_runs": 2, "last_counted": "2026-12-25"},
    }
    (tmp_path / "discovery_state.json").write_text(json.dumps(state))
    (raw / "discovered.json").write_text(json.dumps([ELSS]))
    calls = []

    changes = apply_discovery("2026-12-26", tmp_path, lambda d, ids: calls.append((d, ids)))
    assert changes == {"added": ["hdfc-elss-tax-saver"], "seen": [], "retained": ["hdfc-defence"],
                       "removed": ["hdfc-old"]}
    assert calls == [("2026-12-26", ["hdfc-defence"])]                       # retained scheme re-fetched
    ids = [d["id"] for d in json.loads((raw / "discovered.json").read_text())]
    assert ids == ["hdfc-defence", "hdfc-elss-tax-saver"]                    # kept in this run's list
    assert not (tmp_path / "processed" / "hdfc-old.json").exists()           # removed from the corpus
    assert set(json.loads((tmp_path / "discovery_state.json").read_text())) == {"hdfc-defence",
                                                                                "hdfc-elss-tax-saver"}


# --------------------------------------------------------------------------- #
# run(): stage orchestration
# --------------------------------------------------------------------------- #
def fake_stages(log, fail_at=None):
    def make(name):
        def fn(run_date):
            log.append(name)
            if name == fail_at:
                raise RuntimeError(f"{name} broke")
            return {"stage": name}
        return fn
    return {s: make(s) for s in STAGES}


def test_run_all_stages_in_order(tmp_path):
    calls = []
    s = run(None, "2026-12-25", data_dir=tmp_path, stage_fns=fake_stages(calls), refetch=None)
    assert calls == list(STAGES) and s.ok and set(s.durations_s) == set(STAGES)
    saved = json.loads((tmp_path / "raw" / "2026-12-25" / "run_summary.json").read_text())
    assert saved["ok"] and saved["results"]["index"] == {"stage": "index"}


def test_run_subset_keeps_pipeline_order(tmp_path):
    calls = []
    run(["index", "chunk"], "2026-12-25", data_dir=tmp_path, stage_fns=fake_stages(calls), refetch=None)
    assert calls == ["chunk", "index"]


def test_run_stops_at_failing_stage(tmp_path):
    calls = []
    s = run(None, "2026-12-25", data_dir=tmp_path, stage_fns=fake_stages(calls, fail_at="embed"), refetch=None)
    assert calls == ["scrape", "normalize", "chunk", "embed"]
    assert not s.ok and s.failed_stage == "embed" and "embed broke" in s.error
    assert "FAILED at embed" in describe(s)


def test_run_rejects_unknown_stage(tmp_path):
    with pytest.raises(ValueError, match="unknown stages"):
        run(["scrape", "deploy"], "2026-12-25", data_dir=tmp_path, stage_fns=fake_stages([]))


# --------------------------------------------------------------------------- #
# Same-day idempotency of the normalizer
# --------------------------------------------------------------------------- #
class _Rec:
    def __init__(self, data):
        self.data = data

    def model_dump(self, mode="json"):
        return self.data


def test_same_day_refetch_keeps_record_new_day_updates(tmp_path, monkeypatch):
    import pipeline.normalize as norm

    monkeypatch.setattr(norm, "to_json", lambda r: json.dumps(r.data, indent=2, sort_keys=True) + "\n")
    base = {"scheme_id": "x", "exit_load": "1%", "fetched_at": "2026-12-25T05:00:00Z"}
    s = NormalizeSummary("2026-12-25")
    _save(_Rec(base), "x", tmp_path, s)
    _save(_Rec({**base, "fetched_at": "2026-12-25T11:00:00Z"}), "x", tmp_path, s)     # same day re-run
    assert s.unchanged == ["x"]
    assert json.loads((tmp_path / "x.json").read_text())["fetched_at"] == "2026-12-25T05:00:00Z"
    _save(_Rec({**base, "fetched_at": "2026-12-26T05:00:00Z"}), "x", tmp_path, s)     # next day
    assert json.loads((tmp_path / "x.json").read_text())["fetched_at"] == "2026-12-26T05:00:00Z"


# --------------------------------------------------------------------------- #
# Query orchestrator
# --------------------------------------------------------------------------- #
class ChunkVectorEmbedder:
    """Returns the vector of a chosen chunk as the query vector."""

    model_name = "fake"

    def __init__(self):
        self.vector = None

    def embed_query(self, text):
        return self.vector


class StubLLM:
    def __init__(self, reply="A factual answer from the context.", error=None):
        self.reply, self.error, self.calls = reply, error, 0

    def complete(self, messages):
        self.calls += 1
        if self.error:
            raise self.error
        return LLMResult(text=self.reply, prompt_tokens=300, completion_tokens=60, total_tokens=360)


@pytest.fixture
def make_pipeline():
    if not (INDEX_DIR / "faiss.index").exists():
        pytest.skip("index not built")
    store = IndexStore.load(embedder=ChunkVectorEmbedder())

    def build(llm=None, like=None):
        if like:
            store.embedder.vector = store.vectors[store.by_id[like]]
        return QueryPipeline(store, llm)
    return build


@pytest.mark.parametrize("query,rtype,path", [
    ("My PAN is ABCPE1234F, what is the exit load?", "pii_blocked", "pii_blocked"),
    ("Should I invest in HDFC Mid Cap Fund?", "refusal", "refusal"),
    ("What are the returns of HDFC Small Cap?", "performance_redirect", "performance_redirect"),
    ("NAV of HDFC Defence today", "performance_redirect", "nav_redirect"),
    ("Exit load of SBI Small Cap", "out_of_scope", "out_of_scope"),
    ("capital gains statement", "not_found", "unavailable_topic"),
    ("What is the expense ratio of HDFC Mid Cap Fund?", "answer", "template"),
    ("what is the exit load?", "clarify", "clarify"),
])
def test_branches_without_llm_call(make_pipeline, query, rtype, path):
    llm = StubLLM()
    r = make_pipeline(llm).answer(query)
    assert (r.type, r.path) == (rtype, path) and llm.calls == 0
    assert violations(r) == []


def test_retrieval_goes_to_llm(make_pipeline):
    llm = StubLLM("HDFC Small Cap Fund is a small cap equity scheme with a Very High riskometer.")
    p = make_pipeline(llm, like="hdfc-small-cap::overview")
    r = p.answer("tell me about HDFC Small Cap Fund")
    assert r.type == "answer" and r.path == "llm" and llm.calls == 1 and r.usage["total_tokens"] == 360
    assert r.citation == p.store.chunk("hdfc-small-cap::overview")["source_url"]


def test_llm_failure_falls_back(make_pipeline):
    p = make_pipeline(StubLLM(error=LLMUnavailable("down")), like="hdfc-small-cap::overview")
    r = p.answer("tell me about HDFC Small Cap Fund")
    assert r.path == "extractive_fallback" and violations(r) == []


def test_off_topic_below_floor_is_not_found(make_pipeline):
    p = make_pipeline(StubLLM())
    p.store.embedder.vector = -p.store.vectors[0]
    assert p.answer("tell me something unrelated please").type == "not_found"


def test_follow_up_uses_context_scheme(make_pipeline):
    r = make_pipeline(StubLLM()).answer("and its exit load?", context_schemes=["hdfc-defence"])
    assert r.path == "template" and "HDFC Defence Fund" in r.answer


def test_stats_count_paths_and_tokens(make_pipeline):
    p = make_pipeline(StubLLM(), like="hdfc-small-cap::overview")
    p.answer("Should I invest in HDFC Mid Cap?")
    p.answer("expense ratio of HDFC Mid Cap")
    p.answer("tell me about HDFC Small Cap Fund")
    st = p.stats()
    assert st["questions"] == 3 and st["by_path"] == {"refusal": 1, "template": 1, "llm": 1}
    assert st["llm_tokens"] == 360 and st["index_available"] is True


def test_invalid_queries(make_pipeline):
    p = make_pipeline(StubLLM())
    for bad in ("", "   ", "​\u0000", "x" * (MAX_QUERY_CHARS + 1)):
        with pytest.raises(InvalidQuery):
            p.answer(bad)


def test_clean_query():
    assert clean_query("  exit\u0000 load​  of\n HDFC  ") == "exit load of HDFC"
    assert clean_query("ｅｘｉｔ load") == "exit load"            # NFKC full-width


def _chat_events(caplog):
    return [r.fields for r in caplog.records if getattr(r, "fields", {}).get("event") == "chat"]


def test_pii_never_logged(make_pipeline, caplog):
    caplog.set_level(logging.INFO)
    make_pipeline(StubLLM()).answer("email me at someone@example.com about HDFC ELSS")
    (event,) = _chat_events(caplog)
    assert event["type"] == "pii_blocked" and "query" not in event
    assert "someone@example.com" not in caplog.text and "someone@example.com" not in str(event)


def test_other_queries_logged_redacted_only(make_pipeline, caplog):
    caplog.set_level(logging.INFO)
    make_pipeline(StubLLM()).answer("expense ratio of HDFC Mid Cap")
    (event,) = _chat_events(caplog)
    assert event["query"] == "expense ratio of HDFC Mid Cap" and event["path"] == "template"


def test_unavailable_index_still_answers_guardrails(tmp_path):
    p = QueryPipeline(IndexStore.load(tmp_path))
    assert p.answer("Should I invest in HDFC Mid Cap?").type == "refusal"
    assert p.answer("expense ratio of HDFC Mid Cap").type == "unavailable"
    assert p.stats()["index_available"] is False

