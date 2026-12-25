"""Stage 4 of ingestion: chunks -> unit-length embedding vectors.

Implements docs/implementation-plan.md Task 2.2 (architecture.md §6.4).

Input:  index/chunks.jsonl
Output: index/embeddings.npy       float32 [n_chunks, dim], row i <-> line i of chunks.jsonl
        index/embedding_ids.json   model, dim, and (chunk_id, content_hash) per row

Incremental: a chunk whose content_hash (and model) is unchanged reuses its
previous vector, so a daily run only embeds what actually changed.

CLI:
    python -m pipeline.embed
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from config.settings import INDEX_DIR, get_settings

log = logging.getLogger("pipeline.embed")

# BGE v1.5 models expect this prefix on queries (not on passages).
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    model_name: str
    dim: int

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...


def normalize_rows(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32)
    norms = np.linalg.norm(v, axis=-1, keepdims=True)
    if np.any(norms == 0):
        raise ValueError("zero-length embedding vector")
    return (v / norms).astype(np.float32)


class FastEmbedder:
    """`fastembed` (ONNX, CPU) wrapper. The model loads lazily on first use."""

    def __init__(self, model_name: str | None = None, cache_dir: str | Path | None = None) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.embed_model
        self.cache_dir = str(cache_dir or settings.embed_cache_dir)
        self._model = None
        self._dim: int | None = None

    def _load(self):
        if self._model is None:
            from fastembed import TextEmbedding  # heavy import, only when needed

            log.info("loading embedding model %s (cache: %s)", self.model_name, self.cache_dir)
            self._model = TextEmbedding(self.model_name, cache_dir=self.cache_dir)
        return self._model

    @property
    def dim(self) -> int:
        if self._dim is None:
            self._dim = int(self.embed_passages(["dimension probe"]).shape[1])
        return self._dim

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self._dim or 0), dtype=np.float32)
        vecs = normalize_rows(np.array(list(self._load().embed(list(texts)))))
        self._dim = int(vecs.shape[1])
        return vecs

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed_passages([BGE_QUERY_PREFIX + text])[0]


# --------------------------------------------------------------------------- #
# Incremental embedding of chunks.jsonl
# --------------------------------------------------------------------------- #
@dataclass
class EmbedSummary:
    model: str
    dim: int
    total: int
    embedded: int
    reused: int
    written: bool


def load_chunks(index_dir: Path) -> list[dict]:
    path = index_dir / "chunks.jsonl"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found; run pipeline.chunk first")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _load_previous(index_dir: Path, model_name: str) -> dict[str, np.ndarray]:
    """content_hash -> vector from the previous run (same model only)."""
    ids_path, vec_path = index_dir / "embedding_ids.json", index_dir / "embeddings.npy"
    if not (ids_path.exists() and vec_path.exists()):
        return {}
    meta = json.loads(ids_path.read_text(encoding="utf-8"))
    if meta.get("model") != model_name:
        log.info("embedding model changed (%s -> %s): re-embedding everything", meta.get("model"), model_name)
        return {}
    vecs = np.load(vec_path)
    rows = meta.get("rows", [])
    if len(rows) != len(vecs):
        log.warning("previous embeddings are inconsistent; re-embedding everything")
        return {}
    return {r["content_hash"]: vecs[i] for i, r in enumerate(rows)}


def run_embed(*, index_dir: Path | None = None, embedder: Embedder | None = None) -> EmbedSummary:
    index_dir = index_dir or INDEX_DIR
    embedder = embedder or FastEmbedder()
    chunks = load_chunks(index_dir)

    previous = _load_previous(index_dir, embedder.model_name)
    todo = [i for i, c in enumerate(chunks) if c["content_hash"] not in previous]
    new_vecs = embedder.embed_passages([chunks[i]["text"] for i in todo]) if todo else None

    dim = int(new_vecs.shape[1]) if new_vecs is not None else len(next(iter(previous.values())))
    matrix = np.zeros((len(chunks), dim), dtype=np.float32)
    fresh = dict(zip(todo, new_vecs, strict=True)) if new_vecs is not None else {}
    for i, c in enumerate(chunks):
        matrix[i] = fresh[i] if i in fresh else previous[c["content_hash"]]

    meta = {
        "model": embedder.model_name,
        "dim": dim,
        "rows": [{"chunk_id": c["chunk_id"], "content_hash": c["content_hash"]} for c in chunks],
    }
    meta_text = json.dumps(meta, indent=1, sort_keys=True) + "\n"

    ids_path, vec_path = index_dir / "embedding_ids.json", index_dir / "embeddings.npy"
    unchanged = (
        not todo
        and ids_path.exists()
        and ids_path.read_text(encoding="utf-8") == meta_text
        and vec_path.exists()
        and np.array_equal(np.load(vec_path), matrix)
    )
    if not unchanged:
        np.save(vec_path, matrix)
        ids_path.write_text(meta_text, encoding="utf-8", newline="\n")
    return EmbedSummary(model=embedder.model_name, dim=dim, total=len(chunks),
                        embedded=len(todo), reused=len(chunks) - len(todo), written=not unchanged)


def main(argv: Iterable[str] | None = None) -> int:
    argparse.ArgumentParser(description="Embed index/chunks.jsonl").parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    s = run_embed()
    print(f"{s.total} chunks with {s.model} (dim {s.dim}): {s.embedded} embedded, {s.reused} reused; "
          f"{'written' if s.written else 'unchanged'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
