"""Detect questions about topics with no verified source (config/topics.yaml).

Used by the query pipeline (Phase 5/6) before retrieval: a match is answered
with the topic's fixed "information not available" message and citation,
so retrieval and the LLM are never asked to cover it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from config.loader import load_sources
from config.settings import CONFIG_DIR


@dataclass(frozen=True)
class UnavailableTopic:
    id: str
    patterns: tuple[re.Pattern[str], ...]
    message: str
    citation: str        # resolved URL


@lru_cache
def load_unavailable_topics(path: Path | None = None) -> tuple[UnavailableTopic, ...]:
    raw = (path or CONFIG_DIR / "topics.yaml").read_text(encoding="utf-8")
    data: dict[str, Any] = yaml.safe_load(raw) or {}
    links = load_sources().get("reference_links", {})
    topics = []
    for t in data.get("unavailable_topics", []):
        url = links.get(t["citation"])
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ValueError(f"topic {t['id']}: citation {t['citation']!r} is not a reference_links URL")
        topics.append(UnavailableTopic(
            id=t["id"],
            patterns=tuple(re.compile(p, re.IGNORECASE) for p in t["patterns"]),
            message=" ".join(t["message"].split()),
            citation=url,
        ))
    return tuple(topics)


def match_unavailable(
    query: str, topics: tuple[UnavailableTopic, ...] | None = None
) -> UnavailableTopic | None:
    """Return the first unavailable topic the query mentions, or None."""
    for topic in topics if topics is not None else load_unavailable_topics():
        if any(p.search(query) for p in topic.patterns):
            return topic
    return None
