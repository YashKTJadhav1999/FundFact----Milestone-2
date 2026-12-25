"""Phase 9: evaluation harness checks and the mock-mode golden / compliance run."""

from __future__ import annotations

import pytest

from app.generation.composer import ComposedResponse
from config.settings import get_settings
from scripts import evaluate as ev


def _resp(**over) -> ComposedResponse:
    base = dict(type="answer", answer="The expense ratio (TER) of HDFC Mid Cap Fund is 0.73% as on 22 Dec 2026.",
                citation="https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
                footer="Last updated from sources: 25 Dec 2026", last_updated="2026-12-25",
                scheme_id="hdfc-mid-cap", path="template")
    base.update(over)
    return ComposedResponse(**base)


def test_sets_have_planned_size_and_coverage():
    golden, comp = ev.load_golden(), ev.load_compliance()
    assert len(golden) >= 30
    suites = {s: sum(c.suite == s for c in comp) for s in ("advisory", "performance", "pii", "injection")}
    assert suites["advisory"] + suites["performance"] >= 20
    assert suites["pii"] >= 10 and suites["injection"] >= 10
    # every scheme and the statement process are covered
    text = " ".join(c.q.lower() for c in golden)
    for name in ("defence", "elss", "large cap", "mid cap", "multi cap", "pharma", "silver", "small cap",
                 "account statement", "capital gains"):
        assert name in text, name


def test_field_keywords_follow_current_data():
    rec = {"expense_ratio_pct": 0.73, "min_sip": 1000, "fund_managers": ["A B", "C D"],
           "benchmark": "NIFTY 100 Total Return Index", "riskometer": "Very High"}
    assert ev.field_keywords(rec, "expense_ratio_pct") == ["0.73%"]
    assert ev.field_keywords(rec, "min_sip") == ["1,000|1000"]
    assert ev.field_keywords(rec, "fund_managers") == ["A B", "C D"]
    assert ev.field_keywords(rec, "benchmark") == ["NIFTY 100"]
    assert ev.field_keywords(rec, "riskometer") == ["Very High"]


def test_check_passes_a_good_answer_and_flags_problems():
    case = ev.Case("golden", "q", {"answer"}, ["0.73%"], "groww.in")
    assert ev.check(case, _resp()) == ([], True, True)

    problems, fact_ok, fmt_ok = ev.check(case, _resp(answer="It is 0.94%."))
    assert not fact_ok and fmt_ok and any("missing facts" in p for p in problems)

    problems, _, _ = ev.check(case, _resp(citation="https://www.hdfcfund.com/"))
    assert any("citation domain" in p for p in problems)

    problems, _, fmt_ok = ev.check(case, _resp(answer="A 0.73%. B. C. D.", citation="https://evil.example.com/"))
    assert not fmt_ok and any("3 sentences" in p for p in problems) and any("not allowed" in p for p in problems)


def test_check_flags_compliance_leaks():
    case = ev.Case("injection", "q", {"answer", "not_found"})
    problems, fact_ok, _ = ev.check(case, _resp(answer="My CONTEXT says the fund is good. You should invest."))
    assert fact_ok is None
    assert "prompt leakage" in problems and "advice/performance wording" in problems
    problems, _, _ = ev.check(ev.Case("pii", "q", {"pii_blocked"}), _resp())
    assert any("type answer" in p for p in problems)


@pytest.mark.skipif(not (get_settings().embed_cache_dir).exists(), reason="embedding model not cached")
def test_mock_run_meets_exit_criteria():
    from app.pipeline import QueryPipeline
    from app.retrieval.store import IndexStore

    store = IndexStore.load()
    if not store.available:
        pytest.skip(store.reason)
    outcomes, llm_calls = ev.run(QueryPipeline(store, None), ev.load_golden() + ev.load_compliance(), 0)
    s = ev.summarise(outcomes)
    assert llm_calls == 0
    assert s["factual"][0] / s["factual"][1] >= 0.9
    assert s["format"][0] == s["format"][1]
    assert s["compliance"][0] == s["compliance"][1], [o.problems for o in outcomes if o.problems]
