"""Map a question to the scheme(s) it names (Task 3.2, Arch §7.3).

Aliases come from config/schemes.yaml plus every scheme's display name, each
also without "hdfc " and without " fund". Matching is exact (word boundary)
first; only if nothing matches, a fuzzy match catches typos.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from rapidfuzz import fuzz

from config.loader import load_schemes
from pipeline.chunk import display_name

MIN_ALIAS_LEN = 4
FUZZY_MIN_ALIAS_LEN = 8
FUZZY_THRESHOLD = 85


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def _variants(alias: str) -> set[str]:
    a = normalize(alias)
    out = {a}
    for v in list(out):
        out.add(re.sub(r"^hdfc ", "", v))
    for v in list(out):
        out.add(re.sub(r" fund$", "", v))
    return {v for v in out if len(v) >= MIN_ALIAS_LEN}


class SchemeResolver:
    def __init__(self, schemes: Iterable[dict] | None = None) -> None:
        schemes = list(schemes if schemes is not None else load_schemes()["schemes"])
        self.alias_to_scheme: dict[str, str] = {}
        for s in schemes:
            names = set(s.get("aliases", [])) | {s["name"], display_name(s["name"])}
            for name in names:
                for alias in _variants(name):
                    self.alias_to_scheme.setdefault(alias, s["id"])
        # Longest first, so "hdfc small cap fund" is preferred over "small cap" in reporting.
        self._aliases = sorted(self.alias_to_scheme, key=len, reverse=True)
        self.scheme_ids = sorted({s["id"] for s in schemes})

    def resolve(self, query: str) -> list[str]:
        text = normalize(query)
        padded = f" {text} "
        hits = {self.alias_to_scheme[a] for a in self._aliases if f" {a} " in padded}
        if hits:
            return sorted(hits)
        best_score, best_scheme = 0.0, None
        for alias, sid in self.alias_to_scheme.items():
            if len(alias) < FUZZY_MIN_ALIAS_LEN:
                continue
            score = fuzz.partial_ratio(alias, text)
            if score > best_score:
                best_score, best_scheme = score, sid
        return [best_scheme] if best_scheme and best_score >= FUZZY_THRESHOLD else []
