"""Dense retrieval with scheme filter and field promotion (Task 3.4, Arch §7.5).

1. Mask: the named schemes' chunks + shared chunks (all chunks if none named).
2. Dense cosine over the mask (bge query prefix applied by the embedder).
3. Optional BM25 via weighted RRF (weight 0 by default: off).
4. Field promotion: chunks of the detected field first, order kept within groups.
5. Top-k, plus the best dense score for the off-topic floor.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from app.retrieval.store import IndexStore
from config.settings import get_settings
from pipeline.text import bm25_tokenize

RRF_K = 60


@dataclass(frozen=True)
class ScoredChunk:
    chunk: dict
    dense_score: float
    bm25_score: float
    rank: int


@dataclass
class RetrievalResult:
    chunks: list[ScoredChunk] = field(default_factory=list)
    best_dense_score: float = 0.0
    below_floor: bool = False


def scheme_mask(store: IndexStore, schemes: list[str]) -> np.ndarray:
    if not schemes:
        return np.ones(len(store.chunks), dtype=bool)
    allowed = set(schemes)
    return np.array([c["scheme_id"] is None or c["scheme_id"] in allowed for c in store.chunks])


def retrieve(store: IndexStore, query: str, schemes: list[str], fields: list[str], *,
             top_k: int | None = None, bm25_weight: float | None = None,
             min_score: float | None = None) -> RetrievalResult:
    s = get_settings()
    top_k = top_k if top_k is not None else s.retrieval_top_k
    bm25_weight = bm25_weight if bm25_weight is not None else s.retrieval_bm25_weight
    min_score = min_score if min_score is not None else s.retrieval_min_score
    if not store.available or not store.chunks:
        return RetrievalResult(below_floor=True)

    mask = scheme_mask(store, schemes)
    dense = store.vectors @ store.embedder.embed_query(query)
    candidates = [int(i) for i in np.argsort(-dense) if mask[i]]
    best = float(dense[candidates[0]]) if candidates else 0.0

    bm25 = np.zeros(len(store.chunks))
    if bm25_weight > 0 and store.bm25 is not None:
        bm25 = np.asarray(store.bm25.get_scores(bm25_tokenize(query)), dtype=float)
        sparse_order = sorted(candidates, key=lambda i: -bm25[i])
        fused: dict[int, float] = defaultdict(float)
        for pos, i in enumerate(candidates):
            fused[i] += 1.0 / (RRF_K + pos + 1)
        for pos, i in enumerate(sparse_order):
            fused[i] += bm25_weight / (RRF_K + pos + 1)
        candidates = sorted(candidates, key=lambda i: -fused[i])

    if len(fields) == 1:
        target = fields[0]
        candidates = sorted(candidates, key=lambda i: store.chunks[i]["field"] != target)   # stable

    top = [ScoredChunk(chunk=store.chunks[i], dense_score=float(dense[i]), bm25_score=float(bm25[i]),
                       rank=r + 1)
           for r, i in enumerate(candidates[:top_k])]
    return RetrievalResult(chunks=top, best_dense_score=best, below_floor=best < min_score)
