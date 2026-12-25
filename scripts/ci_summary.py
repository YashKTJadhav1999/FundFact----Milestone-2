"""Markdown job summary for the daily ingestion workflow (Task 11.1 / 11.2).

    python -m scripts.ci_summary --date 2026-12-26 --result success --commit abc1234
    python -m scripts.ci_summary --date 2026-12-26 --result failure --failed-step "Validation gate"

Reads data/raw/<date>/run_summary.json (written by pipeline.run on success and
on failure) and prints Markdown for $GITHUB_STEP_SUMMARY:
  - outcome (committed / no change / failed: nothing committed),
  - stage table, changed facts, stale sources, discovered schemes, error.
With --annotations it also prints GitHub `::warning::` / `::error::` lines.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(date: str) -> dict | None:
    path = ROOT / "data" / "raw" / date / "run_summary.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _stage_detail(stage: str, r: dict) -> str:
    if stage == "scrape":
        return f"{len(r.get('fetched', []))} fetched, {len(r.get('stale', []))} stale"
    if stage == "normalize":
        return (f"{len(r.get('written', []))} written, {len(r.get('unchanged', []))} unchanged, "
                f"{len(r.get('kept_previous', []))} kept previous, {len(r.get('missing', []))} missing")
    if stage == "chunk":
        return f"{r.get('total')} chunks ({'written' if r.get('written') else 'unchanged'})"
    if stage == "embed":
        return f"{r.get('embedded')} embedded, {r.get('reused')} reused"
    if stage == "index":
        return f"smoke queries {r.get('smoke_passed')}/{r.get('smoke_total')}"
    return ""


def render(s: dict | None, *, date: str, result: str, commit: str = "", failed_step: str = "") -> str:
    out = [f"## FundFacts daily ingestion · {date}", ""]
    if result == "success":
        out.append(f"**Result:** ✅ corpus refreshed and committed (`{commit}`)." if commit
                   else "**Result:** ✅ ran successfully, no data changed, nothing committed.")
    else:
        where = f" at **{failed_step}**" if failed_step else ""
        out.append(f"**Result:** ❌ failed{where}. **Nothing was committed**: `main` and the deployed API "
                   "keep serving the last good index.")
    out.append("")

    if s is None:
        out += ["_No run summary was written (the pipeline did not start)._", ""]
        return "\n".join(out)

    results = s.get("results") or {}
    out += ["| Stage | Time | Result |", "|---|---|---|"]
    for stage in s.get("stages", []):
        if stage not in (s.get("durations_s") or {}):
            out.append(f"| {stage} | – | not run |")
            continue
        failed = stage == s.get("failed_stage")
        detail = "❌ " + str(s.get("error")) if failed else _stage_detail(stage, results.get(stage) or {})
        out.append(f"| {stage} | {s['durations_s'][stage]:.1f} s | {detail} |")
    out.append("")

    changes = (results.get("normalize") or {}).get("changes") or {}
    out.append("### Changed facts")
    if changes:
        out += ["", "| Scheme | Field | Before | After |", "|---|---|---|---|"]
        for sid, fields in changes.items():
            for f, (old, new) in fields.items():
                out.append(f"| {sid} | {f} | {old} | {new} |")
    else:
        out.append("None.")
    out.append("")

    stale = (results.get("scrape") or {}).get("stale") or []
    out.append("### Stale sources")
    out += ([f"- `{x['id']}`: {x.get('error')} (last good record kept)" for x in stale] or ["None."])
    out.append("")

    disc = s.get("discovery") or {}
    out.append("### Discovered schemes (D4)")
    parts = [f"{k}: {', '.join(v)}" for k, v in disc.items() if v]
    out += ([f"- {p}" for p in parts] or ["No collection changes."])
    out.append("")
    return "\n".join(out)


def annotations(s: dict | None, result: str) -> list[str]:
    lines = []
    if s:
        for x in (s.get("results", {}).get("scrape") or {}).get("stale") or []:
            lines.append(f"::warning title=Stale source::{x['id']}: {x.get('error')}")
        if s.get("error"):
            lines.append(f"::error title=Ingestion failed::stage {s.get('failed_stage')}: {s.get('error')}")
    if result != "success" and not (s and s.get("error")):
        lines.append("::error title=Ingestion failed::see the job summary; nothing was committed")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--result", default="success", help="success | failure | cancelled")
    ap.add_argument("--commit", default="")
    ap.add_argument("--failed-step", default="")
    ap.add_argument("--annotations", action="store_true")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    s = load(args.date)
    if args.annotations:
        print("\n".join(annotations(s, args.result)))
    else:
        print(render(s, date=args.date, result=args.result, commit=args.commit, failed_step=args.failed_step))
    return 0


if __name__ == "__main__":
    sys.exit(main())
