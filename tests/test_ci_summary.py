"""Phase 11: job summary for the daily ingestion workflow."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts import ci_summary as cs

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ingest.yml"

OK_RUN = {
    "run_date": "2026-12-26", "stages": ["scrape", "normalize", "chunk", "embed", "index"], "ok": True,
    "failed_stage": None, "error": None,
    "durations_s": {"scrape": 12.3, "normalize": 0.2, "chunk": 0.1, "embed": 1.5, "index": 2.0},
    "results": {
        "scrape": {"fetched": ["a", "b"], "stale": [{"id": "kfintech-cas", "error": "HTTP 503"}]},
        "normalize": {"written": ["hdfc-mid-cap"], "unchanged": ["x"], "kept_previous": [], "missing": [],
                      "changes": {"hdfc-mid-cap": {"expense_ratio_pct": [0.73, 0.75]}}},
        "chunk": {"total": 90, "written": True},
        "embed": {"embedded": 1, "reused": 89},
        "index": {"smoke_passed": 15, "smoke_total": 15},
    },
    "discovery": {"added": [], "seen": ["hdfc-defence"], "retained": [], "removed": []},
}

FAILED_RUN = {
    "run_date": "2026-12-26", "stages": ["chunk", "embed", "index"], "ok": False, "failed_stage": "index",
    "error": "ValidationError: pinned schemes without fact chunks: ['hdfc-mid-cap']",
    "durations_s": {"chunk": 0.0, "embed": 0.0, "index": 0.0},
    "results": {"chunk": {"total": 79, "written": True}, "embed": {"embedded": 0, "reused": 79}},
    "discovery": {},
}


def test_success_summary_lists_commit_changes_stale_and_discovery():
    md = cs.render(OK_RUN, date="2026-12-26", result="success", commit="abc1234")
    assert "committed (`abc1234`)" in md
    assert "| scrape | 12.3 s | 2 fetched, 1 stale |" in md
    assert "| hdfc-mid-cap | expense_ratio_pct | 0.73 | 0.75 |" in md
    assert "`kfintech-cas`: HTTP 503 (last good record kept)" in md
    assert "seen: hdfc-defence" in md


def test_success_without_commit_says_nothing_changed():
    md = cs.render(OK_RUN, date="2026-12-26", result="success")
    assert "no data changed, nothing committed" in md


def test_failure_summary_says_nothing_committed_and_shows_error():
    md = cs.render(FAILED_RUN, date="2026-12-26", result="failure", failed_step="Validation gate")
    assert "failed at **Validation gate**" in md and "Nothing was committed" in md
    assert "| index | 0.0 s | ❌ ValidationError: pinned schemes without fact chunks" in md
    assert "| scrape |" not in md


def test_missing_run_summary_is_reported():
    md = cs.render(None, date="2026-12-26", result="failure", failed_step="Ingestion pipeline")
    assert "did not start" in md


def test_annotations():
    assert cs.annotations(OK_RUN, "success") == ["::warning title=Stale source::kfintech-cas: HTTP 503"]
    errs = cs.annotations(FAILED_RUN, "failure")
    assert len(errs) == 1 and errs[0].startswith("::error title=Ingestion failed::stage index")
    assert cs.annotations(None, "failure") == ["::error title=Ingestion failed::see the job summary; nothing was committed"]


@pytest.mark.skipif(not WORKFLOW.exists(), reason=".github/workflows/ingest.yml not present")
def test_workflow_schedule_and_safety_settings():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    on = wf[True]                                       # YAML 1.1 reads the `on:` key as True
    assert on["schedule"] == [{"cron": "0 5 * * *"}]    # 05:00 UTC = 10:30 AM IST
    assert "workflow_dispatch" in on
    assert wf["permissions"] == {"contents": "write"}
    assert wf["concurrency"]["group"] == "ingest" and wf["concurrency"]["cancel-in-progress"] is False
    steps = {s.get("name"): s for s in wf["jobs"]["ingest"]["steps"]}
    commit = steps["Commit refreshed corpus"]["run"]
    assert "git add -- data/processed index data/discovery_state.json" in commit
    assert "data: refresh corpus" in commit
    # the commit step only runs when everything before it succeeded (no `if: always()`)
    assert "if" not in steps["Commit refreshed corpus"]
    assert steps["Job summary"]["if"] == "always()"
    assert steps["Upload raw snapshot (debugging, 7 days)"]["with"]["retention-days"] == 7
