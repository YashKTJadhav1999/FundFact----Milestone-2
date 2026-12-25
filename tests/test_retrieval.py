"""Phase 3 unit tests: resolver, field detector, fact lookup, retriever, search routing.

They use the real index/ (chunks, vectors, BM25) with a fake query embedder, so
no model download is needed. The real model is evaluated by
`python -m scripts.check_embeddings --pipeline` (Task 3.5).
"""

from pathlib import Path

import numpy as np
import pytest
import yaml

from app.retrieval.fact_lookup import fact_lookup, needs_clarification
from app.retrieval.fields import detect_fields
from app.retrieval.resolver import SchemeResolver
from app.retrieval.retriever import retrieve, scheme_mask
from app.retrieval.search import Searcher
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR

DATA = Path(__file__).parent / "data"
LABELLED = yaml.safe_load((DATA / "retrieval_questions.yaml").read_text(encoding="utf-8"))
HELDOUT = yaml.safe_load((DATA / "retrieval_heldout.yaml").read_text(encoding="utf-8"))

pytestmark = pytest.mark.skipif(not (INDEX_DIR / "faiss.index").exists(), reason="index not built")


class VectorEmbedder:
    """Returns a chosen chunk's own vector as the 'query' vector (exact match by construction)."""

    model_name = "fake"

    def __init__(self, store_vectors=None):
        self.next_vector = None
        self.dim = 384

    def embed_query(self, text):
        return self.next_vector


@pytest.fixture(scope="module")
def store():
    emb = VectorEmbedder()
    s = IndexStore.load(embedder=emb)
    assert s.available, s.reason
    return s


@pytest.fixture(scope="module")
def resolver():
    return SchemeResolver()


def query_like(store, chunk_id):
    """Make the fake embedder return the vector of `chunk_id`."""
    store.embedder.next_vector = store.vectors[store.by_id[chunk_id]]


# --------------------------------------------------------------------------- #
# Resolver
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("item", LABELLED["answerable"] + LABELLED["unanswerable"] + HELDOUT["answerable"],
                         ids=lambda i: i["q"][:40])
def test_resolver_on_question_sets(resolver, item):
    expected = [item["scheme"]] if item.get("scheme") else []
    assert resolver.resolve(item["q"]) == expected


@pytest.mark.parametrize("query,expected", [
    ("hdfc midcap exit load", ["hdfc-mid-cap"]),
    ("smal cap fund sip", ["hdfc-small-cap"]),                     # typo -> fuzzy
    ("exit laod hdfc defence fund", ["hdfc-defence"]),
    ("hdfc top 100 benchmark", ["hdfc-large-cap"]),                # old name alias
    ("what is a mid cap fund?", ["hdfc-mid-cap"]),                 # decided: the only mid-cap scheme
    ("compare hdfc mid cap and hdfc small cap", ["hdfc-mid-cap", "hdfc-small-cap"]),
    ("What is the weather in Mumbai?", []),
    ("How do I update my KYC?", []),
    ("What is the minimum SIP amount?", []),
])
def test_resolver_cases(resolver, query, expected):
    assert resolver.resolve(query) == expected


def test_multi_cap_is_not_mid_or_small(resolver):
    assert resolver.resolve("hdfc multi cap expense ratio") == ["hdfc-multi-cap"]


# --------------------------------------------------------------------------- #
# Field detector
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("query,expected", [
    ("TER of hdfc small cap", ["expense_ratio"]),
    ("annual fees of hdfc multicap fund", ["expense_ratio"]),
    ("How much do I pay every year to hold HDFC Mid Cap?", ["expense_ratio"]),
    ("exit laod hdfc defence", ["exit_load"]),
    ("withdrawal penalty silver fof", ["exit_load"]),
    ("minimum SIP for hdfc elss", ["min_sip"]),
    ("lump sum or SIP, what is the minimum one-time amount?", ["min_lumpsum"]),   # lump sum wins over SIP
    ("is my money stuck if I invest in HDFC ELSS?", ["lock_in"]),                  # not "objective"
    ("how risky is hdfc defence", ["riskometer"]),
    ("which index does HDFC Multi Cap track", ["benchmark"]),
    ("who runs the HDFC Silver ETF FoF", ["fund_managers"]),
    ("inception date HDFC Pharma", ["launch_date"]),
    ("what does HDFC Defence Fund invest in", ["objective"]),
    ("stamp duty on purchase", ["stamp_duty"]),
    ("tell me about HDFC Small Cap Fund", []),
    ("Can NRIs invest in HDFC ELSS?", []),                                       # unanswerable; not objective
])
def test_detect_fields(query, expected):
    assert detect_fields(query) == expected


# --------------------------------------------------------------------------- #
# Fact lookup + clarify
# --------------------------------------------------------------------------- #
def test_fact_lookup_one_scheme_one_field(store):
    hit = fact_lookup(store, ["hdfc-mid-cap"], ["expense_ratio"])
    assert hit["chunk_id"] == "hdfc-mid-cap::expense_ratio" and "0.73%" in hit["text"]
    assert hit["source_url"].startswith("https://groww.in/") and hit["fetched_at"]


def test_fact_lookup_stamp_duty_with_or_without_scheme(store):
    assert fact_lookup(store, [], ["stamp_duty"])["chunk_id"] == "general::stamp_duty"
    assert fact_lookup(store, ["hdfc-mid-cap"], ["stamp_duty"])["chunk_id"] == "general::stamp_duty"


@pytest.mark.parametrize("schemes,fields", [
    ([], ["exit_load"]),                                   # no scheme
    (["hdfc-mid-cap", "hdfc-small-cap"], ["exit_load"]),   # two schemes
    (["hdfc-mid-cap"], []),                                # no field
    (["hdfc-mid-cap"], ["exit_load", "min_sip"]),          # two fields
    (["hdfc-mid-cap"], ["no_such_field"]),                 # field without a chunk
])
def test_fact_lookup_returns_none(store, schemes, fields):
    assert fact_lookup(store, schemes, fields) is None


def test_needs_clarification():
    assert needs_clarification([], ["min_sip"])
    assert not needs_clarification([], ["stamp_duty"])        # shared fact: no scheme needed
    assert not needs_clarification(["hdfc-mid-cap"], ["min_sip"])
    assert not needs_clarification([], [])


def test_lookup_answers_every_single_field_question(store, resolver):
    """Exit criterion: lookup returns the right chunk for every 1-scheme, 1-field question."""
    checked = 0
    for item in LABELLED["answerable"] + HELDOUT["answerable"]:
        schemes, fields = resolver.resolve(item["q"]), detect_fields(item["q"])
        hit = fact_lookup(store, schemes, fields)
        if hit is not None:
            checked += 1
            assert hit["chunk_id"] == item["expected"], item["q"]
    assert checked >= 45


# --------------------------------------------------------------------------- #
# Retriever
# --------------------------------------------------------------------------- #
def test_scheme_mask_keeps_shared_chunks(store):
    mask = scheme_mask(store, ["hdfc-mid-cap"])
    allowed = {store.chunks[i]["chunk_id"] for i in np.flatnonzero(mask)}
    assert "general::stamp_duty" in allowed and "kfintech-cas::section-1" in allowed
    assert all(c.startswith(("hdfc-mid-cap::", "general::", "kfintech-cas::")) for c in allowed)
    assert scheme_mask(store, []).all()


def test_retrieve_filters_to_scheme(store):
    query_like(store, "hdfc-small-cap::exit_load")        # query looks exactly like Small Cap's exit load
    res = retrieve(store, "q", ["hdfc-mid-cap"], [], top_k=3, bm25_weight=0, min_score=0.5)
    assert all(c.chunk["scheme_id"] in ("hdfc-mid-cap", None) for c in res.chunks)
    assert res.chunks[0].chunk["chunk_id"] == "hdfc-mid-cap::exit_load"


def test_field_promotion_moves_field_chunk_first(store):
    query_like(store, "hdfc-small-cap::overview")          # dense would put the overview first
    plain = retrieve(store, "q", ["hdfc-small-cap"], [], top_k=3, bm25_weight=0, min_score=0.5)
    promoted = retrieve(store, "q", ["hdfc-small-cap"], ["expense_ratio"], top_k=3, bm25_weight=0, min_score=0.5)
    assert plain.chunks[0].chunk["chunk_id"] == "hdfc-small-cap::overview"
    assert promoted.chunks[0].chunk["chunk_id"] == "hdfc-small-cap::expense_ratio"
    assert promoted.chunks[1].chunk["chunk_id"] == "hdfc-small-cap::overview"    # dense order kept after


def test_top_k_and_scores(store):
    query_like(store, "hdfc-mid-cap::min_sip")
    res = retrieve(store, "q", [], [], top_k=3, bm25_weight=0, min_score=0.5)
    assert len(res.chunks) == 3 and [c.rank for c in res.chunks] == [1, 2, 3]
    assert res.best_dense_score == pytest.approx(1.0, abs=1e-4) and not res.below_floor
    assert res.chunks[0].dense_score >= res.chunks[1].dense_score >= res.chunks[2].dense_score


def test_floor_marks_off_topic(store):
    store.embedder.next_vector = -store.vectors[0]          # points away from the corpus
    res = retrieve(store, "q", [], [], top_k=3, bm25_weight=0, min_score=0.5)
    assert res.below_floor


def test_bm25_weight_nudges_literal_matches(store):
    query_like(store, "hdfc-mid-cap::exit_load")

    def rank_of_ter(weight):
        res = retrieve(store, "TER expense ratio", ["hdfc-mid-cap"], [], top_k=20, bm25_weight=weight, min_score=0.5)
        return next(c for c in res.chunks if c.chunk["chunk_id"] == "hdfc-mid-cap::expense_ratio")

    off, on = rank_of_ter(0.0), rank_of_ter(1.0)
    assert off.bm25_score == 0.0                       # BM25 not computed when off
    assert on.bm25_score > 0 and on.rank < off.rank    # literal "TER" match moves up when enabled


# --------------------------------------------------------------------------- #
# Search routing
# --------------------------------------------------------------------------- #
def test_search_paths(store):
    s = Searcher(store)
    assert s.search("exit load of HDFC Mid Cap").path == "lookup"
    assert s.search("what is the exit load?").path == "clarify"
    query_like(store, "hdfc-small-cap::overview")
    r = s.search("tell me about HDFC Small Cap Fund")
    assert r.path == "retrieval" and r.chunks[0]["chunk_id"] == "hdfc-small-cap::overview"
    store.embedder.next_vector = -store.vectors[0]
    assert s.search("what is the weather in Mumbai").path == "not_found"


def test_search_uses_context_scheme_for_follow_ups(store):
    r = Searcher(store).search("and its exit load?", context_schemes=["hdfc-defence"])
    assert r.path == "lookup" and r.chunks[0]["chunk_id"] == "hdfc-defence::exit_load"


@pytest.mark.parametrize("item", HELDOUT["clarify"], ids=lambda i: i["q"])
def test_clarify_questions(store, item):
    assert Searcher(store).search(item["q"]).path == "clarify"


# --------------------------------------------------------------------------- #
# Store: degraded mode
# --------------------------------------------------------------------------- #
def test_store_missing_files(tmp_path):
    s = IndexStore.load(tmp_path)
    assert not s.available and "missing" in s.reason
    assert Searcher(s).search("exit load of HDFC Mid Cap").path == "unavailable"


def test_store_model_mismatch():
    s = IndexStore.load(expected_model="BAAI/bge-large-en-v1.5")
    assert not s.available and "mismatch" in s.reason
