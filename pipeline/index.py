"""Stage 5 of ingestion: vectors + chunks -> FAISS + BM25 indexes + manifest.

Implements docs/implementation-plan.md Task 2.3 (architecture.md §6.5).

Input:  index/chunks.jsonl, index/embeddings.npy, index/embedding_ids.json
Output: index/faiss.index   IndexFlatIP over unit vectors (exact cosine)
        index/bm25.pkl      BM25Okapi over bm25_tokenize(text)
        index/manifest.json what the index contains (no timestamps: identical
                            input -> byte-identical output)

The validation gate fails the stage (exit 1) if the index is inconsistent or
smoke queries do not find the expected chunks; nothing is then committed.

CLI:
    python -m pipeline.index
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import pickle
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import faiss
import numpy as np
from rank_bm25 import BM25Okapi

from config.loader import load_sources
from config.settings import DATA_DIR, INDEX_DIR
from pipeline.chunk import display_name
from pipeline.embed import Embedder, FastEmbedder, load_chunks
from pipeline.text import bm25_tokenize

log = logging.getLogger("pipeline.index")

MANIFEST_VERSION = 1
# Smoke queries per pinned scheme, run with the scheme filter the resolver
# will apply (Arch §7.3). {name} is the display name. Field -> question.
SMOKE_QUERIES = {
    "exit_load": "What is the exit load of {name}?",
    "min_sip": "What is the minimum SIP amount for {name}?",
    "lock_in": "Is there a lock-in period for {name}?",
}
SMOKE_TOP_K = 3


class ValidationError(RuntimeError):
    pass


@dataclass
class IndexSummary:
    chunks: int = 0
    dim: int = 0
    model: str = ""
    written: list[str] = field(default_factory=list)
    smoke_passed: int = 0
    smoke_total: int = 0


# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #
def build_faiss(vectors: np.ndarray) -> faiss.Index:
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(np.ascontiguousarray(vectors, dtype=np.float32))
    return index


def faiss_bytes(index: faiss.Index) -> bytes:
    return faiss.serialize_index(index).tobytes()


def build_bm25(chunks: list[dict]) -> BM25Okapi:
    return BM25Okapi([bm25_tokenize(c["text"]) for c in chunks])


def bm25_bytes(bm25: BM25Okapi) -> bytes:
    buf = io.BytesIO()
    pickle.dump(bm25, buf, protocol=4)
    return buf.getvalue()


def _latest_stale_sources(data_dir: Path) -> list[str]:
    raw = data_dir / "raw"
    if not raw.exists():
        return []
    for d in sorted((p for p in raw.iterdir() if p.is_dir()), reverse=True):
        summary = d / "scrape_summary.json"
        if summary.exists():
            return sorted(s["id"] for s in json.loads(summary.read_text(encoding="utf-8")).get("stale", []))
    return []


def build_manifest(chunks: list[dict], model: str, dim: int, chunks_bytes: bytes,
                   stale: list[str]) -> dict[str, Any]:
    schemes = sorted({c["scheme_id"] for c in chunks if c["scheme_id"]})
    return {
        "version": MANIFEST_VERSION,
        "run_date": max(c["fetched_at"] for c in chunks)[:10],   # newest data in the index
        "embedding_model": model,
        "dim": dim,
        "chunk_count": len(chunks),
        "chunks_by_type": dict(sorted(Counter(c["type"] for c in chunks).items())),
        "chunks_by_scheme": dict(sorted(Counter(c["scheme_id"] or "_shared" for c in chunks).items())),
        "schemes": schemes,
        "stale_sources": stale,
        "corpus_hash": "sha256:" + hashlib.sha256(chunks_bytes).hexdigest(),
    }


# --------------------------------------------------------------------------- #
# Validation gate
# --------------------------------------------------------------------------- #
def validate(chunks: list[dict], vectors: np.ndarray, ids_meta: dict, index: faiss.Index,
             pinned: list[str], embedder: Embedder | None) -> tuple[int, int]:
    """Raise ValidationError on any problem. Returns (smoke passed, smoke total)."""
    errors: list[str] = []
    if index.ntotal != len(chunks) or len(vectors) != len(chunks):
        errors.append(f"row count mismatch: {len(chunks)} chunks, {len(vectors)} vectors, "
                      f"{index.ntotal} in FAISS")
    if index.d != ids_meta["dim"] or vectors.shape[1] != ids_meta["dim"]:
        errors.append(f"dimension mismatch: manifest {ids_meta['dim']}, vectors {vectors.shape[1]}, "
                      f"FAISS {index.d}")
    rows = ids_meta["rows"]
    if [r["chunk_id"] for r in rows] != [c["chunk_id"] for c in chunks] or \
            [r["content_hash"] for r in rows] != [c["content_hash"] for c in chunks]:
        errors.append("embeddings are stale: embedding_ids.json does not match chunks.jsonl "
                      "(run pipeline.embed)")
    norms = np.linalg.norm(vectors, axis=1)
    if not np.allclose(norms, 1.0, atol=1e-3):
        errors.append("vectors are not unit length")
    covered = {c["scheme_id"] for c in chunks if c["type"] == "fact"}
    missing = sorted(set(pinned) - covered)
    if missing:
        errors.append(f"pinned schemes without fact chunks: {missing}")
    if errors:
        raise ValidationError("; ".join(errors))

    if embedder is None:
        return 0, 0
    ids = [c["chunk_id"] for c in chunks]
    passed, total, failures = 0, 0, []
    for sid in pinned:
        names = {c["scheme_name"] for c in chunks if c["scheme_id"] == sid and c["scheme_name"]}
        name = display_name(sorted(names)[0])
        mask = np.array([c["scheme_id"] in (sid, None) for c in chunks])
        for fld, template in SMOKE_QUERIES.items():
            expected = f"{sid}::{fld}"
            if expected not in ids:
                continue
            scores = np.where(mask, vectors @ embedder.embed_query(template.format(name=name)), -1.0)
            top = [ids[i] for i in np.argsort(-scores)[:SMOKE_TOP_K]]
            total += 1
            if expected in top:
                passed += 1
            else:
                failures.append(f"{expected} not in top {SMOKE_TOP_K}: {top}")
    if failures:
        raise ValidationError("smoke queries failed: " + "; ".join(failures))
    return passed, total


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #
def _write_if_changed(path: Path, data: bytes, summary: IndexSummary) -> None:
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)
        summary.written.append(path.name)


def run_index(*, index_dir: Path | None = None, data_dir: Path | None = None,
              registry: dict | None = None, embedder: Embedder | None = None,
              smoke: bool = True) -> IndexSummary:
    index_dir = index_dir or INDEX_DIR
    data_dir = data_dir or DATA_DIR
    registry = registry if registry is not None else load_sources()

    chunks = load_chunks(index_dir)
    chunks_bytes = (index_dir / "chunks.jsonl").read_bytes()
    ids_path, vec_path = index_dir / "embedding_ids.json", index_dir / "embeddings.npy"
    if not (ids_path.exists() and vec_path.exists()):
        raise FileNotFoundError("embeddings not found; run pipeline.embed first")
    ids_meta = json.loads(ids_path.read_text(encoding="utf-8"))
    vectors = np.load(vec_path)

    index = build_faiss(vectors)
    if smoke and embedder is None:
        embedder = FastEmbedder(ids_meta["model"])
    pinned = [s["id"] for s in registry.get("schemes", [])]
    passed, total = validate(chunks, vectors, ids_meta, index, pinned, embedder if smoke else None)

    manifest = build_manifest(chunks, ids_meta["model"], int(ids_meta["dim"]), chunks_bytes,
                              _latest_stale_sources(data_dir))
    summary = IndexSummary(chunks=len(chunks), dim=int(ids_meta["dim"]), model=ids_meta["model"],
                           smoke_passed=passed, smoke_total=total)
    _write_if_changed(index_dir / "faiss.index", faiss_bytes(index), summary)
    _write_if_changed(index_dir / "bm25.pkl", bm25_bytes(build_bm25(chunks)), summary)
    _write_if_changed(index_dir / "manifest.json",
                      (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"), summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build FAISS + BM25 indexes and manifest from embeddings")
    parser.add_argument("--no-smoke", action="store_true", help="skip smoke queries (no model load)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    try:
        s = run_index(smoke=not args.no_smoke)
    except ValidationError as e:
        print(f"VALIDATION FAILED: {e}", file=sys.stderr)
        return 1
    smoke = f"smoke {s.smoke_passed}/{s.smoke_total}" if s.smoke_total else "smoke skipped"
    print(f"index: {s.chunks} chunks, dim {s.dim}, {s.model}; {smoke}; "
          f"written: {', '.join(s.written) or 'nothing (unchanged)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
