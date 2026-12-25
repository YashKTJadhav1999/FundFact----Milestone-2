"""Tests for pipeline/embed.py, pipeline/index.py and pipeline/text.py (Phase 2).

A deterministic bag-of-words embedder stands in for the real model, so these
tests need no model download. The real model is exercised by
`python -m pipeline.index` (smoke queries) and `python -m scripts.check_embeddings`.
"""

import hashlib
import json
import pickle
import re

import faiss
import numpy as np
import pytest

from pipeline.chunk import Chunk, serialize
from pipeline.embed import BGE_QUERY_PREFIX, normalize_rows, run_embed
from pipeline.index import ValidationError, run_index
from pipeline.text import bm25_tokenize

DIM = 256


class FakeEmbedder:
    """Hashes words into a fixed-size count vector. Similar wording -> similar vectors."""

    def __init__(self, model_name: str = "fake/bow-v1"):
        self.model_name = model_name
        self.dim = DIM
        self.calls = 0

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(DIM, dtype=np.float32)
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % DIM] += 1.0
        v[0] += 0.01                      # never all-zero
        return v

    def embed_passages(self, texts):
        self.calls += len(texts)
        return normalize_rows(np.array([self._vec(t) for t in texts]))

    def embed_query(self, text):
        return self.embed_passages([BGE_QUERY_PREFIX + text])[0]


class RandomEmbedder(FakeEmbedder):
    """Ignores meaning: smoke queries must fail with this."""

    def embed_passages(self, texts):
        rng = np.random.default_rng(abs(hash(tuple(texts))) % 2**32)
        return normalize_rows(rng.normal(size=(len(texts), DIM)))


SCHEMES = {"hdfc-mid-cap": "HDFC Mid Cap Fund", "hdfc-small-cap": "HDFC Small Cap Fund"}
REGISTRY = {"schemes": [{"id": sid, "url": f"https://groww.in/mutual-funds/{sid}"} for sid in SCHEMES]}


def make_chunks(extra_text: str = "") -> list[Chunk]:
    out = []
    for sid, name in SCHEMES.items():
        base = dict(scheme_id=sid, scheme_name=f"{name} Direct Growth",
                    source_url=f"https://groww.in/mutual-funds/{sid}", fetched_at="2026-12-25T05:00:00Z")
        out += [
            Chunk(chunk_id=f"{sid}::exit_load", type="fact", field="exit_load",
                  text=f"{name} charges an exit load of 1% if redeemed within 1 year.{extra_text}", **base),
            Chunk(chunk_id=f"{sid}::min_sip", type="fact", field="min_sip",
                  text=f"The minimum SIP amount for {name} is ₹100.", **base),
            Chunk(chunk_id=f"{sid}::lock_in", type="fact", field="lock_in",
                  text=f"{name} has no lock-in period.", **base),
            Chunk(chunk_id=f"{sid}::expense_ratio", type="fact", field="expense_ratio",
                  text=f"The expense ratio (TER) of {name} is 0.73% as on 22 Dec 2026.", **base),
        ]
    out.append(Chunk(chunk_id="general::stamp_duty", type="general", scheme_id=None, scheme_name=None,
                     field="stamp_duty", text="Stamp duty on investments is 0.005% (from July 1st, 2020).",
                     source_url="https://groww.in/mutual-funds/hdfc-mid-cap",
                     fetched_at="2026-12-24T05:00:00Z"))
    return sorted(out, key=lambda c: c.chunk_id)


def write_chunks(index_dir, chunks):
    index_dir.mkdir(parents=True, exist_ok=True)
    (index_dir / "chunks.jsonl").write_text(serialize(chunks), encoding="utf-8")


@pytest.fixture
def built(tmp_path):
    idx = tmp_path / "index"
    write_chunks(idx, make_chunks())
    emb = FakeEmbedder()
    run_embed(index_dir=idx, embedder=emb)
    summary = run_index(index_dir=idx, data_dir=tmp_path / "data", registry=REGISTRY, embedder=emb)
    return idx, emb, summary


# --------------------------------------------------------------------------- #
# text
# --------------------------------------------------------------------------- #
def test_bm25_tokenize_keeps_domain_terms_and_decimals():
    toks = bm25_tokenize("What is the TER of HDFC ELSS? It's 0.73% (as on 22 Dec) — SIP ₹500, no lock-in.")
    for t in ("ter", "hdfc", "elss", "0.73", "sip", "500", "no", "lock"):
        assert t in toks
    for stop in ("what", "is", "the", "of"):
        assert stop not in toks


# --------------------------------------------------------------------------- #
# embed
# --------------------------------------------------------------------------- #
def test_embed_writes_unit_vectors_aligned_with_chunks(tmp_path):
    idx = tmp_path / "index"
    chunks = make_chunks()
    write_chunks(idx, chunks)
    s = run_embed(index_dir=idx, embedder=FakeEmbedder())
    vecs = np.load(idx / "embeddings.npy")
    meta = json.loads((idx / "embedding_ids.json").read_text(encoding="utf-8"))
    assert s.embedded == len(chunks) and s.reused == 0 and s.written
    assert vecs.shape == (len(chunks), DIM) and vecs.dtype == np.float32
    assert np.allclose(np.linalg.norm(vecs, axis=1), 1.0)
    assert [r["chunk_id"] for r in meta["rows"]] == [c.chunk_id for c in chunks]
    assert meta["model"] == "fake/bow-v1" and meta["dim"] == DIM


def test_embed_is_incremental(tmp_path):
    idx = tmp_path / "index"
    write_chunks(idx, make_chunks())
    emb = FakeEmbedder()
    run_embed(index_dir=idx, embedder=emb)
    before = (idx / "embeddings.npy").read_bytes()

    again = run_embed(index_dir=idx, embedder=emb)
    assert again.embedded == 0 and not again.written
    assert (idx / "embeddings.npy").read_bytes() == before

    write_chunks(idx, make_chunks(extra_text=" Changed."))        # 2 exit_load chunks change
    changed = run_embed(index_dir=idx, embedder=emb)
    assert changed.embedded == 2 and changed.reused == len(make_chunks()) - 2 and changed.written


def test_model_change_reembeds_everything(tmp_path):
    idx = tmp_path / "index"
    write_chunks(idx, make_chunks())
    run_embed(index_dir=idx, embedder=FakeEmbedder("fake/a"))
    s = run_embed(index_dir=idx, embedder=FakeEmbedder("fake/b"))
    assert s.embedded == len(make_chunks()) and s.reused == 0


def test_query_prefix_is_applied():
    emb = FakeEmbedder()
    assert not np.allclose(emb.embed_query("exit load"), emb.embed_passages(["exit load"])[0])


# --------------------------------------------------------------------------- #
# index
# --------------------------------------------------------------------------- #
def test_index_files_and_manifest(built):
    idx, _, summary = built
    assert set(summary.written) == {"faiss.index", "bm25.pkl", "manifest.json"}
    assert summary.smoke_total == 6 and summary.smoke_passed == 6        # 3 fields x 2 pinned schemes
    m = json.loads((idx / "manifest.json").read_text(encoding="utf-8"))
    assert m["embedding_model"] == "fake/bow-v1" and m["dim"] == DIM
    assert m["chunk_count"] == 9 and m["chunks_by_type"] == {"fact": 8, "general": 1}
    assert m["chunks_by_scheme"] == {"_shared": 1, "hdfc-mid-cap": 4, "hdfc-small-cap": 4}
    assert m["schemes"] == ["hdfc-mid-cap", "hdfc-small-cap"]
    assert m["run_date"] == "2026-12-25"
    assert m["corpus_hash"] == "sha256:" + hashlib.sha256((idx / "chunks.jsonl").read_bytes()).hexdigest()
    assert "created_at" not in m                                          # no timestamps -> idempotent


def test_faiss_rows_match_chunk_lines(built):
    idx, emb, _ = built
    index = faiss.read_index(str(idx / "faiss.index"))
    ids = [json.loads(x)["chunk_id"] for x in (idx / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
    assert index.ntotal == len(ids) and index.d == DIM
    _, top = index.search(emb.embed_query("minimum SIP amount HDFC Small Cap Fund")[None, :], 1)
    assert ids[top[0][0]] == "hdfc-small-cap::min_sip"


def test_bm25_finds_literal_terms(built):
    idx, _, _ = built
    bm25 = pickle.loads((idx / "bm25.pkl").read_bytes())
    ids = [json.loads(x)["chunk_id"] for x in (idx / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
    scores = bm25.get_scores(bm25_tokenize("TER hdfc mid cap"))
    assert ids[int(np.argmax(scores))] == "hdfc-mid-cap::expense_ratio"


def test_index_is_idempotent(built, tmp_path):
    idx, emb, _ = built
    again = run_index(index_dir=idx, data_dir=tmp_path / "data", registry=REGISTRY, embedder=emb)
    assert again.written == []


def test_stale_embeddings_fail_validation(built, tmp_path):
    idx, emb, _ = built
    write_chunks(idx, make_chunks(extra_text=" Changed."))      # chunks changed, embed not re-run
    with pytest.raises(ValidationError, match="stale"):
        run_index(index_dir=idx, data_dir=tmp_path / "data", registry=REGISTRY, embedder=emb)


def test_missing_pinned_scheme_fails_validation(built, tmp_path):
    idx, emb, _ = built
    registry = {"schemes": REGISTRY["schemes"] + [{"id": "hdfc-large-cap", "url": "https://x"}]}
    with pytest.raises(ValidationError, match="hdfc-large-cap"):
        run_index(index_dir=idx, data_dir=tmp_path / "data", registry=registry, embedder=emb)


def test_meaningless_embeddings_fail_smoke_queries(tmp_path):
    idx = tmp_path / "index"
    write_chunks(idx, make_chunks())
    emb = RandomEmbedder()
    run_embed(index_dir=idx, embedder=emb)
    with pytest.raises(ValidationError, match="smoke"):
        run_index(index_dir=idx, data_dir=tmp_path / "data", registry=REGISTRY, embedder=emb)
    assert not (idx / "faiss.index").exists()                   # nothing written on failure


def test_stale_sources_recorded(tmp_path):
    idx = tmp_path / "index"
    write_chunks(idx, make_chunks())
    emb = FakeEmbedder()
    run_embed(index_dir=idx, embedder=emb)
    raw = tmp_path / "data" / "raw" / "2026-12-25"
    raw.mkdir(parents=True)
    (raw / "scrape_summary.json").write_text(json.dumps({"stale": [{"id": "kfintech-cas", "error": "HTTP 503"}]}))
    run_index(index_dir=idx, data_dir=tmp_path / "data", registry=REGISTRY, embedder=emb)
    assert json.loads((idx / "manifest.json").read_text())["stale_sources"] == ["kfintech-cas"]
