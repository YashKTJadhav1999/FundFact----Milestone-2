"""Capital-gains questions must be recognised as 'information not available'."""

import pytest

from app.guardrails.topics import load_unavailable_topics, match_unavailable


@pytest.mark.parametrize("query", [
    "How do I download my capital gains report?",
    "capital-gain statement for HDFC Mid Cap",
    "Where can I get my Capital Gains Statement?",
    "capital loss statement for last year",
    "how is LTCG calculated on HDFC ELSS?",
    "send me my CG statement",
])
def test_capital_gains_questions_are_unavailable(query):
    topic = match_unavailable(query)
    assert topic is not None and topic.id == "capital_gains_report"
    assert "not available" in topic.message
    assert topic.citation == "https://www.hdfcfund.com/"


@pytest.mark.parametrize("query", [
    "How do I get a consolidated account statement?",
    "What is the exit load of HDFC Mid Cap Fund?",
    "Does HDFC ELSS have a lock-in?",
    "What is the capital appreciation objective of HDFC Large Cap?",   # "capital" alone is fine
    "cagr of hdfc small cap",                                          # performance, handled elsewhere
])
def test_other_questions_are_not_matched(query):
    assert match_unavailable(query) is None


def test_topics_config_is_valid():
    topics = load_unavailable_topics()
    assert [t.id for t in topics] == ["capital_gains_report", "aum", "portfolio_holdings"]
