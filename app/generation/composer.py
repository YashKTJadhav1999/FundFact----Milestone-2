"""Response composer (Task 4.4, Arch §7.7).

Every reply (fact lookup, LLM answer, refusal, clarify, not-found) passes
through `compose()`, so the format rules are enforced in one place:

  - at most 3 sentences, plain text, no URLs or markdown in the answer;
  - exactly one citation, an https URL on an allow-listed official domain;
  - footer "Last updated from sources: <D Mon YYYY>".

If a reply breaks a rule after clean-up, it is replaced by the safe
not-found response and a `composer_violation` is logged.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from functools import lru_cache
from urllib.parse import urlparse

from app.generation import templates
from config.loader import load_sources

log = logging.getLogger("app.generation.composer")

MAX_SENTENCES = 3
FOOTER_PREFIX = "Last updated from sources: "
RESPONSE_TYPES = {"answer", "refusal", "performance_redirect", "not_found", "out_of_scope",
                  "pii_blocked", "clarify", "unavailable"}

# LLM sentinels (Arch §7.6)
SENTINEL_NOT_FOUND = "NOT_FOUND"
SENTINEL_REFUSE = "REFUSE"

_URL_RE = re.compile(r"\(?\s*(?:https?://|www\.)\S+\s*\)?", re.IGNORECASE)
_CITATION_MARK_RE = re.compile(r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]")
_MARKDOWN_RE = re.compile(r"(\*\*|__|`|^#{1,6}\s*|^\s*[-*•]\s+|^\s*\d+\.\s+)", re.MULTILINE)
# Only a label with nothing after it (end of text, or just punctuation): "...in my sources: <text>" stays.
DANGLING_SOURCE_RE = re.compile(r"\s*\b(?:sources?|references?|citations?|cited from)\s*:\s*(?:[.;,]\s*)?$",
                                re.IGNORECASE)
_SOURCE_LINE_RE = re.compile(r"^\s*(?:[-*•]\s*)?(?:\*\*)?(sources?|references?|citations?)(?:\*\*)?\s*:.*$",
                             re.IGNORECASE | re.MULTILINE)
# Content an answer must never contain (advice / performance). "Total Return Index" is a benchmark name.
_FORBIDDEN_RE = re.compile(
    r"(?<!total )\breturns?\b|\bcagr\b|\brecommend|\bshould (you|i) invest\b|\bbest (fund|option|choice)\b"
    r"|\bbetter (fund|option|choice|investment)\b|\bgood investment\b"
    # suitability / advice wording (Phase 5: the LLM once answered "...unsuitable for a conservative investor")
    r"|\b(un)?suit(able|ability|s|ed)?\b|\b(ideal|appropriate|right|good) for (you|a|an|conservative|beginners?)\b"
    r"|\byou should\b|\bi (would|'d) (suggest|recommend|go|pick|choose)\b|\bneither\b|\bconservative investor",
    re.IGNORECASE,
)

# Abbreviations that end with a dot but do not end a sentence.
_ABBREVIATIONS = ("Rs.", "e.g.", "i.e.", "No.", "no.", "etc.", "vs.", "approx.",
                  "Ltd.", "Dr.", "Mr.", "Ms.", "St.")
_PLACEHOLDER = "\u0000"


# --------------------------------------------------------------------------- #
# Citation allow-list
# --------------------------------------------------------------------------- #
@lru_cache
def allowed_hosts() -> frozenset[str]:
    reg = load_sources()
    urls: list[str] = [s["url"] for s in reg.get("schemes", [])]
    urls += [c["url"] for c in (reg.get("collections") or {}).get("pages", [])]
    urls += [d["url"] for d in reg.get("process_docs", [])]
    for v in (reg.get("reference_links") or {}).values():
        urls += v if isinstance(v, list) else [v]
    return frozenset((urlparse(u).hostname or "").lower() for u in urls)


def is_allowed_citation(url: str) -> bool:
    p = urlparse(url or "")
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == h or host.endswith("." + h) for h in allowed_hosts())


@lru_cache
def reference_links() -> dict:
    return load_sources().get("reference_links", {})


def amc_home() -> str:
    return reference_links()["amc_home"]


def education_link(kind: str = "amfi") -> str:
    links = reference_links()["refusal_education"]
    return next((u for u in links if kind in u), links[0])


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #
def clean_llm_text(text: str) -> str:
    """Strip URLs, citation markers, markdown and 'Sources:' lines; collapse whitespace."""
    t = _SOURCE_LINE_RE.sub("", text)
    t = _URL_RE.sub(" ", t)
    t = _CITATION_MARK_RE.sub("", t)
    t = _MARKDOWN_RE.sub("", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    # An inline "Source: <url>" whose URL was removed leaves "Source:" behind (Phase 9 eval finding).
    return DANGLING_SOURCE_RE.sub("", t).strip()


def split_sentences(text: str) -> list[str]:
    """Sentence split that keeps decimals (0.73), Rs./e.g./i.e./No. intact."""
    protected = text
    for abbr in _ABBREVIATIONS:
        protected = protected.replace(abbr, abbr.replace(".", _PLACEHOLDER))
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9₹\"'(])", protected.strip())
    return [p.replace(_PLACEHOLDER, ".").strip() for p in parts if p.strip()]


def limit_sentences(text: str, n: int = MAX_SENTENCES) -> str:
    return " ".join(split_sentences(text)[:n])


def detect_sentinel(text: str) -> str | None:
    head = text.strip().upper()
    if SENTINEL_NOT_FOUND in head:
        return SENTINEL_NOT_FOUND
    if head.rstrip(". ") == SENTINEL_REFUSE or head.startswith(SENTINEL_REFUSE):
        return SENTINEL_REFUSE
    return None


def format_footer(as_of: date | datetime | str) -> str:
    if isinstance(as_of, str):
        as_of = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    d = as_of.date() if isinstance(as_of, datetime) else as_of
    return f"{FOOTER_PREFIX}{d.day} {d.strftime('%b %Y')}"


def _iso_date(as_of: date | datetime | str) -> str:
    if isinstance(as_of, str):
        as_of = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    return (as_of.date() if isinstance(as_of, datetime) else as_of).isoformat()


# --------------------------------------------------------------------------- #
# Composed response
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ComposedResponse:
    type: str
    answer: str
    citation: str
    footer: str
    last_updated: str            # ISO date
    scheme_id: str | None = None
    path: str = ""               # how it was produced: template | llm | extractive_fallback | refusal | ...
    usage: dict | None = None    # LLM token usage, when the LLM was called

    def to_dict(self) -> dict:
        return asdict(self)

    def render(self) -> str:
        """Plain-text form: answer, source link, footer."""
        return f"{self.answer}\nSource: {self.citation}\n{self.footer}"


def violations(r: ComposedResponse) -> list[str]:
    problems = []
    if r.type not in RESPONSE_TYPES:
        problems.append(f"unknown type {r.type!r}")
    if not r.answer.strip():
        problems.append("empty answer")
    if len(split_sentences(r.answer)) > MAX_SENTENCES:
        problems.append("more than 3 sentences")
    if _URL_RE.search(r.answer):
        problems.append("URL inside the answer text")
    if not is_allowed_citation(r.citation):
        problems.append(f"citation not allowed: {r.citation!r}")
    if not r.footer.startswith(FOOTER_PREFIX):
        problems.append("footer missing")
    if r.type == "answer" and _FORBIDDEN_RE.search(r.answer):
        problems.append("advice/performance wording in an answer")
    return problems


def compose(type: str, text: str, citation: str, as_of: date | datetime | str, *,
            scheme_id: str | None = None, path: str = "", usage: dict | None = None,
            fallback_as_of: date | datetime | str | None = None) -> ComposedResponse:
    """Build a response and enforce the format rules; never returns a non-compliant reply."""
    answer = limit_sentences(clean_llm_text(text))
    r = ComposedResponse(type=type, answer=answer, citation=citation, footer=format_footer(as_of),
                         last_updated=_iso_date(as_of), scheme_id=scheme_id, path=path, usage=usage)
    problems = violations(r)
    if not problems:
        return r
    log.warning("composer_violation path=%s type=%s problems=%s", path, type, problems)
    safe_date = fallback_as_of or as_of
    return ComposedResponse(type="not_found", answer=templates.NOT_FOUND, citation=amc_home(),
                            footer=format_footer(safe_date), last_updated=_iso_date(safe_date),
                            scheme_id=scheme_id, path="composer_violation", usage=usage)
