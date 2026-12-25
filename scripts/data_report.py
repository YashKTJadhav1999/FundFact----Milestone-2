"""Phase 1 data check (Task 1.5): what is in data/processed/ and index/chunks.jsonl.

Prints
  1. a schemes x fields table (filled / missing),
  2. the status of every process doc in sources.yaml,
  3. chunk counts per type and per scheme,
  4. a compliance scan for return / rank / rating data.

Exits 1 if the compliance scan finds anything.

    python -m scripts.data_report
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter

from config.loader import load_sources
from config.settings import DATA_DIR, INDEX_DIR

FIELDS = [
    ("expense_ratio_pct", "TER"), ("exit_load", "exit"), ("min_sip", "SIP"), ("min_lumpsum", "lump"),
    ("lock_in", "lock"), ("riskometer", "risk"), ("benchmark", "bench"), ("fund_managers", "mgrs"),
    ("launch_date", "launch"), ("objective", "obj"), ("stamp_duty", "stamp"), ("official_links", "links"),
]
BANNED_KEYS = re.compile(
    r'"(return\d+[dwmy]|return_stats|groww_rating|peerComparison|simple_return|sip_return)"'
)
BANNED_TEXT = re.compile(r"(?<!total )\b(returns?|cagr|rating|ranks?|ranking)\b", re.IGNORECASE)


def filled(v) -> bool:
    return v not in (None, "", [], {})


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    processed = DATA_DIR / "processed"
    records = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(processed.glob("*.json"))}
    schemes = {k: v for k, v in records.items() if "scheme_id" in v}
    docs = {k: v for k, v in records.items() if "doc_id" in v}

    # 1. schemes x fields
    print(f"\n1. SCHEMES x FIELDS  ({len(schemes)} schemes; Y = filled, . = missing)\n")
    width = max(map(len, schemes), default=10)
    print(" " * (width + 2) + " ".join(f"{short:>6}" for _, short in FIELDS) + "   fetched")
    for sid, s in schemes.items():
        cells = " ".join(f"{('Y' if filled(s.get(f)) else '.'):>6}" for f, _ in FIELDS)
        print(f"{sid:<{width}}  {cells}   {s['fetched_at'][:10]}")
    totals = " ".join(f"{sum(filled(s.get(f)) for s in schemes.values()):>6}" for f, _ in FIELDS)
    print(f"{'filled':<{width}}  {totals}")

    # 2. process docs
    registry = load_sources()
    print("\n2. PROCESS DOCS\n")
    for d in registry.get("process_docs", []):
        rec = docs.get(d["id"])
        status = (f"processed ({rec['origin']}, {len(rec['text'])} chars)" if rec
                  else "MISSING (no processed record)")
        chunk = "not chunked (chunk: false)" if d.get("chunk", True) is False else "chunked"
        print(f"  {d['id']:<20} mode={d.get('mode', 'scrape'):<8} {status:<40} {chunk}")

    # 3. chunks
    chunks_path = INDEX_DIR / "chunks.jsonl"
    chunks = []
    if chunks_path.exists():
        chunks = [json.loads(x) for x in chunks_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    print(f"\n3. CHUNKS  ({len(chunks)} in {chunks_path.relative_to(INDEX_DIR.parent)})\n")
    for t, n in sorted(Counter(c["type"] for c in chunks).items()):
        print(f"  {t:<10} {n}")
    per_scheme = Counter(c["scheme_id"] or "(none)" for c in chunks)
    print("  per scheme: " + ", ".join(f"{k}={v}" for k, v in sorted(per_scheme.items())))
    no_chunks = sorted(set(schemes) - set(per_scheme))
    if no_chunks:
        print(f"  WARNING: schemes with no chunks: {no_chunks}")

    # 4. compliance scan
    problems = [f"processed/{k}.json has key {m.group(1)}" for k, v in records.items()
                if (m := BANNED_KEYS.search(json.dumps(v)))]
    problems += [f"{c['chunk_id']}: '{m.group(0)}' in text"
                 for c in chunks if (m := BANNED_TEXT.search(c["text"]))]
    problems += [f"{c['chunk_id']}: URL in text" for c in chunks if re.search(r"https?://|www\.", c["text"])]
    print("\n4. COMPLIANCE SCAN (returns / ranks / ratings / URLs)\n")
    print("  OK - nothing found" if not problems else "\n".join(f"  FAIL {p}" for p in problems))
    print()
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
