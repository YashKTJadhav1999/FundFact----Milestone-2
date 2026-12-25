"""Read-only view of the built index (Task 3.1).

Loads index/chunks.jsonl, faiss.index, bm25.pkl and manifest.json once.
If files are missing or the configured embedding model differs from the one
the index was built with, the store is marked unavailable (degraded mode,
Arch §12) instead of raising, so refusals and redirects can still work.
"""

from __future__ import annotations

import json
import logging
import pickle
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import faiss
import numpy as np

from config.settings import INDEX_DIR, get_settings
from pipeline.embed import Embedder, FastEmbedder

log = logging.getLogger("app.retrieval.store")

REQUIRED_FILES = ("chunks.jsonl", "faiss.index", "bm25.pkl", "manifest.json")


@dataclass
class IndexStore:
    chunks: list[dict] = field(default_factory=list)
    vectors: np.ndarray = field(default_factory=lambda: np.zeros((0, 0), dtype=np.float32))
    bm25: Any = None
    manifest: dict = field(default_factory=dict)
    embedder: Embedder | None = None
    available: bool = False
    reason: str = ""
    by_id: dict[str, int] = field(default_factory=dict)

    @classmethod
    def load(cls, index_dir: Path | None = None, *, embedder: Embedder | None = None,
             expected_model: str | None = None) -> IndexStore:
        index_dir = index_dir or INDEX_DIR
        missing = [f for f in REQUIRED_FILES if not (index_dir / f).exists()]
        if missing:
            log.error("index unavailable: missing %s", missing)
            return cls(reason=f"missing index files: {missing}")

        manifest = json.loads((index_dir / "manifest.json").read_text(encoding="utf-8"))
        model = manifest.get("embedding_model", "")
        expected = expected_model or get_settings().embed_model
        if embedder is None and model != expected:
            log.error("index built with %s but EMBED_MODEL is %s", model, expected)
            return cls(manifest=manifest,
                       reason=f"embedding model mismatch: index {model}, settings {expected}")

        chunks = [json.loads(x) for x in (index_dir / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
                  if x.strip()]
        index = faiss.read_index(str(index_dir / "faiss.index"))
        if index.ntotal != len(chunks):
            return cls(manifest=manifest, reason=f"index has {index.ntotal} rows, chunks.jsonl {len(chunks)}")
        vectors = index.reconstruct_n(0, index.ntotal)
        # Our own file, written by pipeline.index; never load pickles from elsewhere.
        bm25 = pickle.loads((index_dir / "bm25.pkl").read_bytes())  # noqa: S301

        return cls(
            chunks=chunks, vectors=vectors, bm25=bm25, manifest=manifest,
            embedder=embedder or FastEmbedder(model), available=True,
            by_id={c["chunk_id"]: i for i, c in enumerate(chunks)},
        )

    def chunk(self, chunk_id: str) -> dict | None:
        i = self.by_id.get(chunk_id)
        return self.chunks[i] if i is not None else None

    @property
    def scheme_ids(self) -> list[str]:
        return sorted({c["scheme_id"] for c in self.chunks if c["scheme_id"]})
