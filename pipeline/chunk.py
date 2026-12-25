"""Stage 3 of ingestion: processed records -> retrievable chunks.

Implements docs/implementation-plan.md Task 1.3 (decision D2).

The corpus is structured data, so chunk text is *generated* from fields: one
self-contained sentence per fact per scheme, plus one overview per scheme,
shared `general` facts, and filtered `process` sections from statement pages.

Input:  data/processed/*.json  (SchemeFacts / ProcessDoc)
Output: index/chunks.jsonl     (sorted by chunk_id; byte-identical for same input)

CLI:
    python -m pipeline.chunk
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from config.loader import load_sources
from config.settings import DATA_DIR, INDEX_DIR
from pipeline.models import ProcessDoc, SchemeFacts

log = logging.getLogger("pipeline.chunk")

MAX_CHUNK_TOKENS = 300
MERGE_BELOW_TOKENS = 40
TOKENS_PER_WORD = 1.35         # rough estimate for English with bge's WordPiece tokenizer

# Fields that are scheme-agnostic by nature. If every scheme has the same
# value they collapse into one `general` chunk. Fields that are equal only by
# coincidence today (e.g. riskometer "Very High" for all 8) stay per scheme.
GENERAL_FIELDS = ("stamp_duty",)


# --------------------------------------------------------------------------- #
# Chunk record
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    type: str                      # fact | overview | general | process
    scheme_id: str | None
    scheme_name: str | None
    field: str | None
    text: str
    source_url: str
    fetched_at: str

    @property
    def content_hash(self) -> str:
        return "sha256:" + hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "type": self.type,
            "scheme_id": self.scheme_id,
            "scheme_name": self.scheme_name,
            "field": self.field,
            "text": self.text,
            "source_url": self.source_url,
            "fetched_at": self.fetched_at,
            "content_hash": self.content_hash,
        }


def estimate_tokens(text: str) -> int:
    return round(len(text.split()) * TOKENS_PER_WORD)


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #
_PLAN_SUFFIX_RE = re.compile(r"\s+Direct(?:\s+Plan)?(?:\s*[-–]\s*|\s+)Growth(?:\s+Option)?$", re.IGNORECASE)


def display_name(scheme_name: str) -> str:
    """'HDFC ELSS Tax Saver Fund Direct Plan Growth' -> 'HDFC ELSS Tax Saver Fund'."""
    return _PLAN_SUFFIX_RE.sub("", scheme_name).strip() or scheme_name


def fmt_date(d: date | datetime) -> str:
    """D Mon YYYY, e.g. '2 Jun 2023'."""
    return f"{d.day} {d.strftime('%b %Y')}"


def fmt_pct(x: float) -> str:
    """Exact value, no trailing zeros: 1.0 -> '1', 0.73 -> '0.73'."""
    return f"{x:g}"


def fmt_inr(n: int) -> str:
    return f"₹{n}"


def join_names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def article(word: str) -> str:
    return "an" if word[:1].upper() in "AEIOU" else "a"


def benchmark_text(benchmark: str) -> str:
    return f"{benchmark} (TRI)" if "total return index" in benchmark.lower() else benchmark


def exit_load_sentence(name: str, raw: str) -> str:
    value = raw.strip().rstrip(".").strip()
    if value.lower() in {"nil", "none", "0", "0%", "no exit load"}:
        return f"{name} has no exit load (Nil)."
    value = re.sub(r"^exit load of\s*", "", value, flags=re.IGNORECASE)
    value = re.sub(r"%\s*,\s*", "% ", value)          # "1%, if" -> "1% if"
    if re.match(r"^\d", value):
        return f"{name} charges an exit load of {value}."
    return f"The exit load of {name} is as follows: {value}."


# --------------------------------------------------------------------------- #
# Scheme chunks
# --------------------------------------------------------------------------- #
def _fact_texts(s: SchemeFacts, name: str) -> dict[str, str | None]:
    """field -> sentence (None = no chunk). Order here is not significant."""
    is_elss = s.sub_category.strip().upper() == "ELSS"

    if s.lumpsum_allowed is False:
        lumpsum = (f"{name} does not accept lump sum (one-time) investments; "
                   "you can invest only through SIP.")
    elif s.min_lumpsum is not None:
        lumpsum = f"The minimum lump sum (one-time) investment for {name} is {fmt_inr(s.min_lumpsum)}."
    else:
        lumpsum = None

    if s.lock_in:
        lock_in = f"{name} has a lock-in period of {s.lock_in}."
    elif not is_elss:
        # The source lists no lock-in for this non-ELSS scheme.
        lock_in = f"{name} has no lock-in period."
    else:
        lock_in = None   # an ELSS without a lock-in value is suspicious: say nothing
        log.warning("%s is ELSS but has no lock_in value; no lock-in chunk", s.scheme_id)

    managers = s.fund_managers
    return {
        "expense_ratio": (
            f"The expense ratio (TER) of {name} is {fmt_pct(s.expense_ratio_pct)}%"
            + (f" as on {fmt_date(s.expense_ratio_as_on)}." if s.expense_ratio_as_on else ".")
        ) if s.expense_ratio_pct is not None else None,
        "exit_load": exit_load_sentence(name, s.exit_load) if s.exit_load else None,
        "min_sip": (f"The minimum SIP amount for {name} is {fmt_inr(s.min_sip)}."
                    if s.min_sip is not None else None),
        "min_lumpsum": lumpsum,
        "lock_in": lock_in,
        "riskometer": f"The riskometer (risk level) of {name} is {s.riskometer}." if s.riskometer else None,
        "benchmark": (f"The benchmark index of {name} is {benchmark_text(s.benchmark)}."
                      if s.benchmark else None),
        "fund_managers": (
            (f"The fund manager of {name} is {managers[0]}." if len(managers) == 1
             else f"The fund managers of {name} are {join_names(managers)}.")
            if managers else None
        ),
        "launch_date": (f"The Direct Plan of {name} was launched on {fmt_date(s.launch_date)}."
                        if s.launch_date else None),
        "objective": f"Investment objective of {name}: {s.objective}" if s.objective else None,
    }


def _overview_text(s: SchemeFacts, name: str) -> str:
    parts = [
        f"{name} is {article(s.sub_category)} {s.sub_category} scheme in the {s.category} category "
        f"from {s.amc} ({s.plan_type} Plan, Growth option)."
    ]
    if s.benchmark:
        parts.append(f"Benchmark: {benchmark_text(s.benchmark)}.")
    if s.riskometer:
        parts.append(f"Riskometer: {s.riskometer}.")
    if s.objective:
        parts.append(f"Objective: {s.objective}")
    return " ".join(parts)


def scheme_chunks(s: SchemeFacts, general_fields: set[str]) -> list[Chunk]:
    name = display_name(s.scheme_name)
    base = {
        "scheme_id": s.scheme_id,
        "scheme_name": s.scheme_name,
        "source_url": str(s.source_url),
        "fetched_at": _iso(s.fetched_at),
    }
    out = [
        Chunk(chunk_id=f"{s.scheme_id}::{f}", type="fact", field=f, text=t, **base)
        for f, t in _fact_texts(s, name).items()
        if t is not None
    ]
    # Shared-capable fields that are NOT shared this run become per-scheme facts.
    if "stamp_duty" not in general_fields and s.stamp_duty:
        out.append(Chunk(chunk_id=f"{s.scheme_id}::stamp_duty", type="fact", field="stamp_duty",
                         text=f"The stamp duty for {name} is {s.stamp_duty}.", **base))
    out.append(Chunk(chunk_id=f"{s.scheme_id}::overview", type="overview", field="overview",
                     text=_overview_text(s, name), **base))
    return out


_GENERAL_TEMPLATES: dict[str, Callable[[str], str]] = {
    "stamp_duty": lambda v: (
        f"Stamp duty on investments in all the HDFC Mutual Fund schemes covered here is {v}."
    ),
}


def general_chunks(schemes: list[SchemeFacts]) -> tuple[list[Chunk], set[str]]:
    """One chunk per GENERAL_FIELDS field whose value is identical (and present) for every scheme."""
    chunks: list[Chunk] = []
    shared: set[str] = set()
    if len(schemes) < 2:
        return chunks, shared
    ordered = sorted(schemes, key=lambda s: s.scheme_id)
    for f in GENERAL_FIELDS:
        values = {getattr(s, f) for s in ordered}
        if len(values) != 1 or None in values:
            continue
        value = values.pop()
        oldest = min(ordered, key=lambda s: s.fetched_at)
        chunks.append(Chunk(
            chunk_id=f"general::{f}", type="general", scheme_id=None, scheme_name=None, field=f,
            text=_GENERAL_TEMPLATES[f](value),
            source_url=str(ordered[0].source_url),
            fetched_at=_iso(oldest.fetched_at),     # never newer than the data
        ))
        shared.add(f)
    return chunks, shared


# --------------------------------------------------------------------------- #
# Process chunks
# --------------------------------------------------------------------------- #
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_BANNED_RE = re.compile(r"\b(returns?|rating|ranks?|ranking)\b", re.IGNORECASE)
_SENTENCE_END_RE = re.compile(r"[.!?][\"'”’)]*$")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“])")


_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")


def _word_count(line: str) -> int:
    """Real words only, so symbol rows like '@ ! # $ * _' count as zero."""
    return len(_WORD_RE.findall(line))


def _is_content_line(line: str) -> bool:
    """Keep real sentences; drop UI labels, form fields and button text.

    A line stays if it has >= 12 words, or >= 6 words and ends like a sentence.
    """
    words = _word_count(line)
    return words >= 12 or (words >= 6 and bool(_SENTENCE_END_RE.search(line)))


def _as_sentence(line: str) -> str:
    return line if _SENTENCE_END_RE.search(line) else line + "."


def _clean_line(line: str) -> str:
    line = _URL_RE.sub("", line)
    line = re.sub(r"\s+", " ", line).strip()
    line = re.sub(r"\s+([,.;:])", r"\1", line)
    return line.strip("\"“”").strip()


def _sections(text: str) -> list[tuple[str | None, list[str]]]:
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    for raw in text.splitlines():
        if raw.startswith("## "):
            sections.append((raw[3:].strip(), []))
            continue
        line = _clean_line(raw)
        if not line or _BANNED_RE.search(line) or not _is_content_line(line):
            continue
        sections[-1][1].append(_as_sentence(line))
    return [(h, lines) for h, lines in sections if any(_word_count(x) >= 8 for x in lines)]


def _split_long(lines: list[str], budget: int) -> list[list[str]]:
    """Split into parts of <= budget tokens at sentence boundaries, 1-sentence overlap."""
    sentences = [s for line in lines for s in _SENT_SPLIT_RE.split(line) if s.strip()]
    parts: list[list[str]] = []
    current: list[str] = []
    for sent in sentences:
        if current and estimate_tokens(" ".join(current + [sent])) > budget:
            parts.append(current)
            current = [current[-1]]          # 1-sentence overlap
        current.append(sent)
    if current:
        parts.append(current)
    return parts


def process_chunks(doc: ProcessDoc) -> list[Chunk]:
    title = doc.title.replace(" | ", " - ").strip()
    merged: list[tuple[str | None, list[str]]] = []
    for heading, lines in _sections(doc.text):
        if merged and estimate_tokens(" ".join(lines)) < MERGE_BELOW_TOKENS:
            merged[-1] = (merged[-1][0], merged[-1][1] + lines)
        else:
            merged.append((heading, lines))

    out: list[Chunk] = []
    for heading, lines in merged:
        prefix = title
        if heading and heading.lower() not in title.lower():
            prefix = f"{title}: {heading}"
        budget = MAX_CHUNK_TOKENS - estimate_tokens(prefix) - 2
        for part in _split_long(lines, budget):
            n = len(out) + 1
            out.append(Chunk(
                chunk_id=f"{doc.doc_id}::section-{n}", type="process",
                scheme_id=None, scheme_name=None, field=None,
                text=f"{prefix}. {' '.join(part)}",
                source_url=str(doc.source_url), fetched_at=_iso(doc.fetched_at),
            ))
    return out


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #
def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass
class ChunkSummary:
    total: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    schemes: list[str] = field(default_factory=list)
    process_docs: list[str] = field(default_factory=list)
    skipped_docs: list[dict[str, str]] = field(default_factory=list)
    written: bool = False


def load_records(processed_dir: Path) -> tuple[list[SchemeFacts], list[ProcessDoc]]:
    schemes: list[SchemeFacts] = []
    docs: list[ProcessDoc] = []
    for path in sorted(processed_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if "scheme_id" in data:
            schemes.append(SchemeFacts.model_validate(data))
        elif "doc_id" in data:
            docs.append(ProcessDoc.model_validate(data))
        else:
            log.warning("skipping %s: not a SchemeFacts or ProcessDoc record", path.name)
    return schemes, docs


def build_chunks(
    schemes: list[SchemeFacts], docs: list[ProcessDoc], registry: dict[str, Any], summary: ChunkSummary
) -> list[Chunk]:
    doc_cfg = {d["id"]: d for d in registry.get("process_docs", [])}

    general, shared = general_chunks(schemes)
    chunks = list(general)
    for s in sorted(schemes, key=lambda s: s.scheme_id):
        chunks.extend(scheme_chunks(s, shared))
        summary.schemes.append(s.scheme_id)

    for d in sorted(docs, key=lambda d: d.doc_id):
        cfg = doc_cfg.get(d.doc_id)
        if cfg is None:
            summary.skipped_docs.append({"id": d.doc_id, "reason": "not in sources.yaml"})
            continue
        if cfg.get("chunk", True) is False:
            summary.skipped_docs.append({"id": d.doc_id, "reason": "chunk: false"})
            continue
        doc_chunks = process_chunks(d)
        if not doc_chunks:
            summary.skipped_docs.append({"id": d.doc_id, "reason": "no content left after filtering"})
            continue
        chunks.extend(doc_chunks)
        summary.process_docs.append(d.doc_id)

    _validate(chunks)
    chunks.sort(key=lambda c: c.chunk_id)
    summary.total = len(chunks)
    for c in chunks:
        summary.by_type[c.type] = summary.by_type.get(c.type, 0) + 1
    return chunks


def _validate(chunks: list[Chunk]) -> None:
    ids = [c.chunk_id for c in chunks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate chunk_ids: {sorted(dupes)}")
    for c in chunks:
        if not c.text.strip():
            raise ValueError(f"{c.chunk_id}: empty text")
        if _URL_RE.search(c.text):
            raise ValueError(f"{c.chunk_id}: chunk text must not contain URLs")
        if estimate_tokens(c.text) > MAX_CHUNK_TOKENS:
            raise ValueError(f"{c.chunk_id}: {estimate_tokens(c.text)} tokens > {MAX_CHUNK_TOKENS}")
        if not c.source_url or not c.fetched_at:
            raise ValueError(f"{c.chunk_id}: missing source_url or fetched_at")


def serialize(chunks: list[Chunk]) -> str:
    return "".join(json.dumps(c.to_dict(), ensure_ascii=False, sort_keys=True) + "\n" for c in chunks)


def run_chunk(
    *, data_dir: Path | None = None, index_dir: Path | None = None, registry: dict[str, Any] | None = None
) -> ChunkSummary:
    processed_dir = (data_dir or DATA_DIR) / "processed"
    index_dir = index_dir or INDEX_DIR
    registry = registry if registry is not None else load_sources()

    schemes, docs = load_records(processed_dir)
    if not schemes:
        raise FileNotFoundError(f"no scheme records in {processed_dir}; run pipeline.normalize first")

    summary = ChunkSummary()
    content = serialize(build_chunks(schemes, docs, registry, summary))

    index_dir.mkdir(parents=True, exist_ok=True)
    out = index_dir / "chunks.jsonl"
    if not out.exists() or out.read_text(encoding="utf-8") != content:
        out.write_text(content, encoding="utf-8", newline="\n")
        summary.written = True
    return summary


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description="Build index/chunks.jsonl from data/processed/").parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    s = run_chunk()
    types = ", ".join(f"{k}={v}" for k, v in sorted(s.by_type.items()))
    print(f"{s.total} chunks ({types}) from {len(s.schemes)} schemes and {len(s.process_docs)} process docs; "
          f"{'written' if s.written else 'unchanged'}")
    for d in s.skipped_docs:
        print(f"  skipped {d['id']}: {d['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
