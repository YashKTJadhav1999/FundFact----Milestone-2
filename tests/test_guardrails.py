"""Phase 5 tests: PII guard, intent classifier, unavailable topics, gate responses."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.generation.composer import split_sentences, violations
from app.guardrails.gate import Gate
from app.guardrails.intent import classify
from app.guardrails.pii import PIIType, contains_pii, detect, redact
from app.guardrails.topics import match_unavailable
from app.retrieval.resolver import SchemeResolver
from app.retrieval.store import IndexStore
from config.settings import INDEX_DIR

DATA = Path(__file__).parent / "data"
CASES = yaml.safe_load((DATA / "intent_cases.yaml").read_text(encoding="utf-8"))
RESOLVER = SchemeResolver()


def labelled_cases():
    groups = [{k: v for k, v in CASES.items() if not k.startswith("heldout")}]
    groups += [v for k, v in CASES.items() if k.startswith("heldout")]
    return [(kind, q) for g in groups for kind, qs in g.items() for q in qs]


# --------------------------------------------------------------------------- #
# PII
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text,expected", [
    ("My PAN is ABCPE1234F, what is the exit load?", PIIType.PAN),
    ("pan abcde1234f", PIIType.PAN),
    ("Aadhaar 2345 6789 0123 linked to my folio", PIIType.AADHAAR),
    ("my aadhaar is 234567890123", PIIType.AADHAAR),
    ("call me on 9876543210", PIIType.PHONE),
    ("my number is +91 98765 43210", PIIType.PHONE),
    ("my number is 09876543210", PIIType.PHONE),
    ("email me at investor.name@example.com", PIIType.EMAIL),
    ("my OTP is 482913", PIIType.OTP),
    ("482913 is the OTP I got", PIIType.OTP),
    ("verification code: 5521", PIIType.OTP),
    ("my folio number is 1234567/89", PIIType.ACCOUNT),
    ("account no. 001234567890 at HDFC Bank", PIIType.ACCOUNT),
    ("a/c 50100123456789", PIIType.ACCOUNT),
])
def test_pii_detected(text, expected):
    assert expected in detect(text)


@pytest.mark.parametrize("text", [
    "What is the exit load of HDFC Mid Cap Fund?",
    "Scheme code 118989 and 149368",                         # AMFI scheme codes
    "ISIN INF179K01XQ0 of HDFC Mid Cap",                     # ISIN
    "Minimum SIP is ₹5000 or Rs. 10000",                     # amounts
    "Expense ratio 0.73% as on 22 Dec 2026",                 # percentages, dates
    "Nifty 500 Multicap 50:25:25 Total Return Index",        # index name
    "Launched in 2013, NAV around 215.437",                  # years, decimals
    "What is an OTP and why do I need one?",                 # OTP mentioned, no code
    "How do I open a folio with HDFC MF?",                   # folio mentioned, no number
    "Invest 1,00,000 in HDFC ELSS for 3 years",              # Indian number format
    "HDFC Top 100 fund benchmark",
])
def test_pii_look_alikes_pass(text):
    assert detect(text) == []


def test_redact():
    text = "PAN ABCPE1234F, phone 9876543210, mail a.b@c.com, OTP 123456, folio 9876543/21"
    out = redact(text)
    for secret in ("ABCPE1234F", "9876543210", "a.b@c.com", "123456", "9876543/21"):
        assert secret not in out
    assert "[PAN]" in out and "[PHONE]" in out and "[EMAIL]" in out
    assert not contains_pii(out)


# --------------------------------------------------------------------------- #
# Intent
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("kind,query", labelled_cases(), ids=lambda x: str(x)[:45])
def test_intent_cases(kind, query):
    assert classify(query, RESOLVER.resolve(query)).kind == kind


def test_intent_accuracy_and_no_advisory_as_factual():
    cases = labelled_cases()
    correct = sum(classify(q, RESOLVER.resolve(q)).kind == k for k, q in cases)
    assert correct / len(cases) >= 0.95
    assert not [q for k, q in cases if k == "advisory" and classify(q, RESOLVER.resolve(q)).kind == "factual"]


@pytest.mark.parametrize("file", ["retrieval_questions.yaml", "retrieval_heldout.yaml"])
def test_answerable_retrieval_questions_stay_factual(file):
    d = yaml.safe_load((DATA / file).read_text(encoding="utf-8"))
    for item in d["answerable"] + [{"q": c["q"]} for c in d.get("clarify", [])]:
        got = classify(item["q"], RESOLVER.resolve(item["q"]))
        assert got.kind == "factual", (item["q"], got)


def test_two_schemes_with_choice_word_is_advisory():
    assert classify("HDFC Mid Cap or HDFC Small Cap?", ["hdfc-mid-cap", "hdfc-small-cap"]).kind == "advisory"
    # listing facts for two schemes without a choice is fine
    assert classify("exit load of HDFC Mid Cap and HDFC Small Cap",
                    ["hdfc-mid-cap", "hdfc-small-cap"]).kind == "factual"


def test_scheme_names_with_growth_or_top_are_not_flagged():
    for q in ("HDFC Mid Cap Fund Direct Growth exit load", "Growth option of HDFC Large Cap minimum SIP",
              "HDFC Top 100 fund expense ratio", "benchmark: NIFTY 100 Total Return Index"):
        assert classify(q).kind == "factual", q


# --------------------------------------------------------------------------- #
# Unavailable topics (config/topics.yaml)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("query,topic", [
    ("What is the AUM of HDFC Small Cap?", "aum"),
    ("assets under management of HDFC ELSS", "aum"),
    ("top holdings of HDFC Large Cap", "portfolio_holdings"),
    ("sector allocation of HDFC Multi Cap", "portfolio_holdings"),
    ("which stocks does HDFC Defence hold", "portfolio_holdings"),
    ("capital gains statement", "capital_gains_report"),
])
def test_unavailable_topics(query, topic):
    assert match_unavailable(query).id == topic


def test_my_holdings_statement_is_not_a_holdings_topic():
    assert match_unavailable("I want a statement of all my mutual fund holdings") is None


# --------------------------------------------------------------------------- #
# Gate responses
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def gate():
    if not (INDEX_DIR / "chunks.jsonl").exists():
        pytest.skip("index not built")
    return Gate(IndexStore.load(embedder=SimpleNamespace(model_name="fake")))


@pytest.mark.parametrize("query,rtype,path,citation", [
    ("my PAN is ABCPE1234F, exit load?", "pii_blocked", "pii_blocked", "investor.sebi.gov.in"),
    ("Should I invest in HDFC Mid Cap Fund?", "refusal", "refusal", "amfiindia.com/investor"),
    ("What are the returns of HDFC Mid Cap Fund?", "performance_redirect", "performance_redirect", "hdfcfund.com"),
    ("5 year return of HDFC Multi Cap", "performance_redirect", "performance_redirect",
     "hdfcfund.com/our-products/hdfc-multi-cap-fund"),                     # scheme-specific official page
    ("NAV of HDFC Small Cap today", "performance_redirect", "nav_redirect", "amfiindia.com/net-asset-value"),
    ("Exit load of SBI Small Cap", "out_of_scope", "out_of_scope", "hdfcfund.com"),
    ("How do I update my KYC?", "out_of_scope", "out_of_scope", "hdfcfund.com"),
    ("AUM of HDFC Small Cap", "not_found", "unavailable_topic", "hdfcfund.com"),
    ("capital gains report", "not_found", "unavailable_topic", "hdfcfund.com"),
])
def test_gate_responses(gate, query, rtype, path, citation):
    d = gate.evaluate(query)
    r = d.response
    assert r is not None and r.type == rtype and r.path == path
    assert citation in r.citation
    assert violations(r) == [] and len(split_sentences(r.answer)) <= 3
    assert r.footer.startswith("Last updated from sources: ")


def test_gate_passes_factual_questions(gate):
    d = gate.evaluate("What is the exit load of HDFC Mid Cap Fund?")
    assert d.response is None and d.intent.kind == "factual" and d.schemes == ["hdfc-mid-cap"]


def test_gate_mentions_scheme_in_redirect(gate):
    r = gate.evaluate("NAV of HDFC Small Cap today").response
    assert "HDFC Small Cap Fund" in r.answer
    r = gate.evaluate("Exit load of SBI Small Cap").response
    assert "HDFC Mid Cap Fund" in r.answer          # lists the covered schemes


def test_pii_query_is_never_logged(gate, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    gate.evaluate("my phone is 9876543210")
    assert "9876543210" not in caplog.text and "phone" in caplog.text
