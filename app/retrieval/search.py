"""One entry point for Phase 3: question -> lookup / clarify / retrieval / not-found.

The query orchestrator (Phase 6) calls `search()` after the PII and intent
guards; generation (Phase 4) receives its chunks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.retrieval.fact_lookup import fact_lookup, needs_clarification
from app.retrieval.fields import detect_fields
from app.retrieval.resolver import SchemeResolver
from app.retrieval.retriever import RetrievalResult, retrieve
from app.retrieval.store import IndexStore

Path = Literal["lookup", "clarify", "retrieval", "not_found", "unavailable"]


@dataclass
class SearchResult:
    path: Path
    schemes: list[str]
    fields: list[str]
    chunks: list[dict] = field(default_factory=list)     # best first
    retrieval: RetrievalResult | None = None


class Searcher:
    def __init__(self, store: IndexStore, resolver: SchemeResolver | None = None) -> None:
        self.store = store
        self.resolver = resolver or SchemeResolver()

    def search(self, query: str, *, context_schemes: list[str] | None = None) -> SearchResult:
        """`context_schemes`: schemes from the conversation, used when the question names none (Phase 6)."""
        schemes = self.resolver.resolve(query) or list(context_schemes or [])
        fields = detect_fields(query)
        if not self.store.available:
            return SearchResult("unavailable", schemes, fields)

        hit = fact_lookup(self.store, schemes, fields)
        if hit is not None:
            return SearchResult("lookup", schemes, fields, [hit])
        if needs_clarification(schemes, fields):
            return SearchResult("clarify", schemes, fields)

        result = retrieve(self.store, query, schemes, fields)
        if result.below_floor or not result.chunks:
            return SearchResult("not_found", schemes, fields, retrieval=result)
        return SearchResult("retrieval", schemes, fields, [c.chunk for c in result.chunks], result)
