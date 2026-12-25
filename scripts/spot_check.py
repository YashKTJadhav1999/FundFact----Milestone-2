"""Live-source spot check (Task 9.4): compare 10 answers with the live Groww pages.

    python -m scripts.spot_check

For each of 10 questions (8 schemes, 9 FAQ fields) it:
  1. asks the pipeline (fact lookup; no LLM needed),
  2. re-fetches the cited page now and re-parses it (`normalize_scheme`),
  3. checks the live value is stated in the answer, and that the value also appears
     literally in the raw page HTML (so the parser is not the only witness).

A "stale" result means the live page changed since the last ingestion run: the
answer was correct for its footer date, and the next daily run picks up the change.
Prints a Markdown table to paste into docs/manual-test-checklist.md.
"""

from __future__ import annotations

import html as htmllib
import logging
import sys
from datetime import UTC, datetime

from app.pipeline import QueryPipeline
from app.retrieval.store import IndexStore
from pipeline.normalize import normalize_scheme
from pipeline.scrape import Fetcher

CHECKS = [
    ("What is the expense ratio of HDFC Mid Cap Fund?", "expense_ratio_pct"),
    ("What is the exit load of HDFC Small Cap Fund?", "exit_load"),
    ("What is the minimum SIP amount for HDFC ELSS Tax Saver Fund?", "min_sip"),
    ("What is the lock-in period of HDFC ELSS Tax Saver Fund?", "lock_in"),
    ("What is the riskometer of HDFC Large Cap Fund?", "riskometer"),
    ("Which benchmark does HDFC Multi Cap Fund follow?", "benchmark"),
    ("Who manages HDFC Silver ETF FoF?", "fund_managers"),
    ("When was HDFC Defence Fund launched?", "launch_date"),
    ("TER of HDFC Pharma and Healthcare Fund", "expense_ratio_pct"),
    ("What is the minimum lump sum for HDFC Multi Cap Fund?", "min_lumpsum"),
]


def needles(field: str, value) -> list[str]:
    """Strings the answer must contain for this live value."""
    if value is None:
        return []
    if field == "expense_ratio_pct":
        return [f"{float(value):g}%"]
    if field in ("min_sip", "min_lumpsum"):
        return [f"{int(value):,}"]
    if field == "fund_managers":
        return list(value)
    if field == "launch_date":
        return [str(value.year)]
    if field == "exit_load":
        return [w for w in ("1%", "15 days", "30 days", "1 year", "Nil") if w.lower() in str(value).lower()]
    if field == "lock_in":
        return [str(value).split()[0]]          # "3 Years" -> "3"
    return [str(value)]


def raw_needles(field: str, value) -> list[str]:
    """Strings that must appear in the raw page HTML (independent of our parser)."""
    if value is None:
        return []
    if field == "expense_ratio_pct":
        return [f"{float(value):g}"]
    if field in ("min_sip", "min_lumpsum"):
        return [str(int(value))]
    if field == "fund_managers":
        return list(value)
    if field == "launch_date":
        return [str(value.year)]
    if field in ("exit_load", "lock_in"):
        return []                                # rephrased by the normaliser
    return [str(value)]


def main() -> int:
    logging.basicConfig(level=logging.ERROR)
    sys.stdout.reconfigure(encoding="utf-8")
    pipeline = QueryPipeline(IndexStore.load(), None)
    rows, ok = [], 0
    with Fetcher() as fetcher:
        for q, field in CHECKS:
            r = pipeline.answer(q)
            resp, _, err = fetcher.fetch(r.citation)
            if resp is None or err:
                rows.append((q, r.answer, f"fetch failed: {err}", "error"))
                continue
            page = resp.text
            live = normalize_scheme(page, r.scheme_id or "", r.citation, datetime.now(UTC))
            value = getattr(live, field)
            missing = [n for n in needles(field, value) if n.lower() not in r.answer.lower()]
            raw = htmllib.unescape(page)
            raw_missing = [n for n in raw_needles(field, value) if n not in raw]
            if raw_missing:
                verdict = f"parser? {raw_missing} not in raw HTML"
            elif missing:
                verdict = f"stale: live value {value!r}"
            else:
                verdict = "match"
                ok += 1
            shown = ", ".join(value) if isinstance(value, list) else value
            rows.append((q, r.answer, f"{field} = {shown}", verdict))

    print(f"Live-source spot check, {datetime.now(UTC):%Y-%m-%d %H:%M} UTC: {ok}/{len(CHECKS)} match\n")
    print("| # | Question | Answer | Live page value | Result |")
    print("|---|---|---|---|---|")
    for i, (q, a, v, verdict) in enumerate(rows, 1):
        print(f"| {i} | {q} | {a} | {v} | {verdict} |")
    return 0 if ok == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
