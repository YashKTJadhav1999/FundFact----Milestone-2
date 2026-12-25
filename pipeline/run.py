"""Ingestion orchestrator (Task 6.1, Arch §6.6).

    python -m pipeline.run [--stages scrape,normalize,chunk,embed,index] [--date YYYY-MM-DD]

Runs the stages in order. Each stage reads the previous stage's output from
disk, so any stage can be re-run alone (e.g. `--stages chunk,embed,index`).

Also applies the discovered-scheme rule (D4): a scheme found through a Groww
collection page stays in the corpus while it keeps appearing; once it has been
missing from the collections for 3 runs in a row it is removed (its processed
record is deleted and it drops out of the index). While it is missing but not
yet removed, its own scheme page is still fetched, so its facts stay fresh.
State lives in `data/discovery_state.json` (committed with the data).

Writes a run summary (stage durations, counts, changed facts, stale sources,
discovered schemes added / retained / removed) to
`data/raw/<date>/run_summary.json`, which is gitignored, so re-running on the
same day leaves the committed files unchanged.

Exit code 1 if a stage fails (e.g. the index validation gate).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from config.settings import DATA_DIR

log = logging.getLogger("pipeline.run")

STAGES = ("scrape", "normalize", "chunk", "embed", "index")
MISSED_RUNS_BEFORE_REMOVAL = 3


@dataclass
class RunSummary:
    run_date: str
    stages: list[str]
    ok: bool = True
    failed_stage: str | None = None
    error: str | None = None
    durations_s: dict[str, float] = field(default_factory=dict)
    results: dict[str, Any] = field(default_factory=dict)
    discovery: dict[str, list[str]] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# D4: discovered-scheme bookkeeping
# --------------------------------------------------------------------------- #
def update_discovery(state: dict[str, dict], discovered: list[dict], run_date: str,
                     limit: int = MISSED_RUNS_BEFORE_REMOVAL) -> tuple[dict[str, dict], dict[str, list[str]]]:
    """Return (new state, changes) for one run.

    state: scheme_id -> {url, scheme_name, first_seen, last_seen, missed_runs}
    changes: {"added": [...], "seen": [...], "retained": [...], "removed": [...]}
    A run is counted once per date, so re-running on the same day does not
    advance `missed_runs`.
    """
    new_state = {k: dict(v) for k, v in state.items()}
    today = {d["id"]: d for d in discovered}
    changes: dict[str, list[str]] = {"added": [], "seen": [], "retained": [], "removed": []}

    for sid, d in today.items():
        entry = new_state.get(sid)
        if entry is None:
            new_state[sid] = {"url": d["url"], "scheme_name": d.get("scheme_name", sid),
                              "first_seen": run_date, "last_seen": run_date, "missed_runs": 0,
                              "last_counted": run_date}
            changes["added"].append(sid)
        else:
            entry.update(url=d["url"], last_seen=run_date, missed_runs=0, last_counted=run_date)
            changes["seen"].append(sid)

    for sid, entry in list(new_state.items()):
        if sid in today:
            continue
        if entry.get("last_counted") != run_date:          # count each date once
            entry["missed_runs"] = int(entry.get("missed_runs", 0)) + 1
            entry["last_counted"] = run_date
        if entry["missed_runs"] >= limit:
            del new_state[sid]
            changes["removed"].append(sid)
        else:
            changes["retained"].append(sid)
    for v in changes.values():
        v.sort()
    return new_state, changes


def _load_state(path: Path) -> dict[str, dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def apply_discovery(run_date: str, data_dir: Path, refetch: Callable[[str, list[str]], Any] | None) -> dict:
    """After scraping: update the state, keep retained schemes in the run, drop removed ones."""
    raw_dir = data_dir / "raw" / run_date
    disc_path = raw_dir / "discovered.json"
    discovered = json.loads(disc_path.read_text(encoding="utf-8")) if disc_path.exists() else []
    state_path = data_dir / "discovery_state.json"
    state, changes = update_discovery(_load_state(state_path), discovered, run_date)

    # Retained schemes are not on today's collection pages: add them to this run's discovered
    # list (so normalize picks them up) and fetch their own pages.
    retained = [s for s in changes["retained"] if s in state]
    if retained:
        known = {d["id"] for d in discovered}
        discovered += [{"id": s, "url": state[s]["url"], "scheme_name": state[s]["scheme_name"],
                        "found_in": ["retained"]} for s in retained if s not in known]
        _write_json(disc_path, sorted(discovered, key=lambda d: d["id"]))
        if refetch is not None:
            refetch(run_date, retained)

    for sid in changes["removed"]:
        processed = data_dir / "processed" / f"{sid}.json"
        if processed.exists():
            processed.unlink()
            log.warning("discovered scheme %s missing for %d runs: removed from the corpus",
                        sid, MISSED_RUNS_BEFORE_REMOVAL)

    if state != _load_state(state_path):
        _write_json(state_path, state)
    return changes


# --------------------------------------------------------------------------- #
# Stages
# --------------------------------------------------------------------------- #
def _default_stages() -> dict[str, Callable[..., Any]]:
    from pipeline.chunk import run_chunk
    from pipeline.embed import run_embed
    from pipeline.index import run_index
    from pipeline.normalize import run_normalize
    from pipeline.scrape import run_scrape

    return {
        "scrape": lambda d: run_scrape(d),
        "normalize": lambda d: run_normalize(d),
        "chunk": lambda d: run_chunk(),
        "embed": lambda d: run_embed(),
        "index": lambda d: run_index(),
    }


def _refetch(run_date: str, ids: list[str]) -> None:
    from pipeline.scrape import run_scrape

    run_scrape(run_date, only=ids)


def _jsonable(obj: Any) -> Any:
    try:
        return asdict(obj)
    except TypeError:
        return obj


def run(stages: list[str] | None = None, run_date: str | None = None, *, data_dir: Path | None = None,
        stage_fns: dict[str, Callable[..., Any]] | None = None,
        refetch: Callable[[str, list[str]], Any] | None = _refetch) -> RunSummary:
    stages = stages or list(STAGES)
    unknown = [s for s in stages if s not in STAGES]
    if unknown:
        raise ValueError(f"unknown stages {unknown}; choose from {STAGES}")
    stages = [s for s in STAGES if s in stages]           # always run in pipeline order
    data_dir = data_dir or DATA_DIR
    run_date = run_date or datetime.now(UTC).date().isoformat()
    fns = stage_fns or _default_stages()
    summary = RunSummary(run_date=run_date, stages=stages)

    for stage in stages:
        t0 = time.perf_counter()
        log.info("== stage %s", stage)
        try:
            summary.results[stage] = _jsonable(fns[stage](run_date))
            if stage == "scrape":
                summary.discovery = apply_discovery(run_date, data_dir, refetch)
        except Exception as e:      # noqa: BLE001 - report which stage failed, then stop
            summary.ok, summary.failed_stage, summary.error = False, stage, f"{type(e).__name__}: {e}"
            log.error("stage %s failed: %s", stage, summary.error)
            break
        finally:
            summary.durations_s[stage] = round(time.perf_counter() - t0, 2)

    raw_dir = data_dir / "raw" / run_date
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "run_summary.json").write_text(
        json.dumps(asdict(summary), indent=2, ensure_ascii=False, sort_keys=True, default=str) + "\n",
        encoding="utf-8")
    return summary


def describe(s: RunSummary) -> str:
    """Short human-readable summary (also used for the CI job summary in Phase 11)."""
    lines = [f"run {s.run_date}: {'OK' if s.ok else 'FAILED at ' + str(s.failed_stage)}"]
    for stage in s.stages:
        if stage not in s.durations_s:
            continue
        r = s.results.get(stage) or {}
        detail = ""
        if stage == "scrape" and isinstance(r, dict):
            detail = f"{len(r.get('fetched', []))} fetched, {len(r.get('stale', []))} stale"
        elif stage == "normalize" and isinstance(r, dict):
            detail = (f"{len(r.get('written', []))} written, {len(r.get('unchanged', []))} unchanged, "
                      f"{len(r.get('kept_previous', []))} kept previous, {len(r.get('missing', []))} missing")
        elif stage == "chunk" and isinstance(r, dict):
            detail = f"{r.get('total')} chunks, {'written' if r.get('written') else 'unchanged'}"
        elif stage == "embed" and isinstance(r, dict):
            detail = f"{r.get('embedded')} embedded, {r.get('reused')} reused"
        elif stage == "index" and isinstance(r, dict):
            detail = f"smoke {r.get('smoke_passed')}/{r.get('smoke_total')}, written: {r.get('written') or 'nothing'}"
        lines.append(f"  {stage:<10} {s.durations_s[stage]:>6.2f}s  {detail}")
    if s.discovery:
        lines.append("  discovered schemes: " + ", ".join(f"{k} {v}" for k, v in s.discovery.items() if v))
    norm = s.results.get("normalize")
    changes = norm.get("changes") if isinstance(norm, dict) else None
    for sid, fields in (changes or {}).items():
        for f, (old, new) in fields.items():
            lines.append(f"  changed {sid}.{f}: {old!r} -> {new!r}")
    stale = (s.results.get("scrape") or {}).get("stale") if isinstance(s.results.get("scrape"), dict) else None
    for item in stale or []:
        lines.append(f"  stale {item['id']}: {item['error']}")
    if s.error:
        lines.append(f"  ERROR: {s.error}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the ingestion pipeline")
    parser.add_argument("--stages", default=",".join(STAGES), help=f"comma-separated subset of {','.join(STAGES)}")
    parser.add_argument("--date", help="run date (YYYY-MM-DD, default: today UTC)")
    args = parser.parse_args(argv)
    if args.date:
        try:
            datetime.strptime(args.date, "%Y-%m-%d")
        except ValueError:
            parser.error("--date must be YYYY-MM-DD")
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(name)s: %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    summary = run([s.strip() for s in args.stages.split(",") if s.strip()], args.date)
    print("\n" + describe(summary))
    return 0 if summary.ok else 1


if __name__ == "__main__":
    sys.exit(main())
