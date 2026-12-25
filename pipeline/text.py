"""Text helpers shared by the index builder (Phase 2) and the retriever (Phase 3)."""

from __future__ import annotations

import re

# Lowercase words and numbers; keeps decimals ("0.73") and short domain terms
# ("ter", "sip", "elss", "tri", "fof") as tokens.
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")

# Small stop-word list: only words that carry no meaning for FAQ lookups.
# Do NOT add domain words ("fund", "hdfc", "plan") or negations ("no", "not").
_STOPWORD_TEXT = (
    "a an and are as at be by can do does for from has have how i in is it its me my of on or "
    "the their this to was what when which who will with you your"
)
STOPWORDS = frozenset(_STOPWORD_TEXT.split())


def bm25_tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]
