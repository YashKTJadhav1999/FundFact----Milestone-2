"""Direct fact lookup and the clarify rule (Task 3.3, Arch §7.4).

One scheme + one field (or a shared field such as stamp duty) is answered
straight from its fact chunk: the chunk text is already a complete sentence
with a source, so no retrieval and no LLM are needed.
"""

from __future__ import annotations

from app.retrieval.fields import GENERAL_FIELDS, PER_SCHEME_FIELDS
from app.retrieval.store import IndexStore


def fact_lookup(store: IndexStore, schemes: list[str], fields: list[str]) -> dict | None:
    """Return the fact chunk that answers the question, or None."""
    if len(fields) != 1:
        return None
    f = fields[0]
    if f in GENERAL_FIELDS:
        shared = store.chunk(f"general::{f}")
        if shared is not None:
            return shared
        return store.chunk(f"{schemes[0]}::{f}") if len(schemes) == 1 else None
    if len(schemes) != 1:
        return None
    # None if the scheme has no such fact (e.g. an ELSS without a lock-in value).
    return store.chunk(f"{schemes[0]}::{f}")


def needs_clarification(schemes: list[str], fields: list[str]) -> bool:
    """A per-scheme fact asked without naming a scheme: the candidates are near-identical."""
    return not schemes and len(fields) == 1 and fields[0] in PER_SCHEME_FIELDS
