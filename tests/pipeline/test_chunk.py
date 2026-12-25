"""Tests for pipeline/chunk.py (Task 1.3)."""

import json
import re
from datetime import UTC, date, datetime

import pytest

from config.settings import DATA_DIR
from pipeline.chunk import (
    ChunkSummary,
    build_chunks,
    display_name,
    estimate_tokens,
    exit_load_sentence,
    fmt_pct,
    process_chunks,
    run_chunk,
)
from pipeline.models import ProcessDoc, SchemeFacts

FETCHED = datetime(2026, 12, 25, 5, 0, tzinfo=UTC)
FACT_FIELDS = {"expense_ratio", "exit_load", "min_sip", "min_lumpsum", "lock_in", "riskometer",
               "benchmark", "fund_managers", "launch_date", "objective"}


def scheme(**kw) -> SchemeFacts:
    base = dict(
        scheme_id="hdfc-mid-cap", scheme_name="HDFC Mid Cap Fund Direct Growth", amc="HDFC Mutual Fund",
        plan_type="Direct", category="Equity", sub_category="Mid Cap",
        expense_ratio_pct=0.73, expense_ratio_as_on=date(2026, 12, 22),
        exit_load="Exit load of 1%, if redeemed within 1 year.", min_sip=100, min_lumpsum=100,
        sip_allowed=True, lumpsum_allowed=True, lock_in=None, riskometer="Very High",
        benchmark="NIFTY Midcap 150 Total Return Index", fund_managers=["Chirag Setalvad", "Gopal Agrawal"],
        launch_date=date(2013, 1, 1), stamp_duty="0.005% (from July 1st, 2020)",
        objective="The scheme seeks long-term capital appreciation.",
        source_url="https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth", fetched_at=FETCHED,
    )
    base.update(kw)
    return SchemeFacts(**base)


DEFENCE = dict(scheme_id="hdfc-defence", scheme_name="HDFC Defence Fund Direct Growth",
               sub_category="Thematic", lumpsum_allowed=False, min_lumpsum=None,
               source_url="https://groww.in/mutual-funds/hdfc-defence-fund-direct-growth")
ELSS = dict(scheme_id="hdfc-elss-tax-saver", scheme_name="HDFC ELSS Tax Saver Fund Direct Plan Growth",
            sub_category="ELSS", lock_in="3 years", exit_load="Nil", min_sip=500, min_lumpsum=500,
            source_url="https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
            fetched_at=datetime(2026, 12, 24, 5, 0, tzinfo=UTC))

REGISTRY = {"process_docs": [
    {"id": "kfintech-cas", "url": "https://mfs.kfintech.com/cas", "mode": "scrape"},
    {"id": "mfcentral", "url": "https://www.mfcentral.com/", "mode": "scrape", "chunk": False},
]}

KFIN_TEXT = "\n".join([
    "## Consolidated Account Statement",
    '"KFintech and CAMS have come together to provide great convenience to investors by allowing '
    'them to see a consolidated view of their portfolio as a Mailback Statement."',
    "Statement Type", "Summary", "Detailed", "Enter Email ID", "Enter PAN (optional)", "Enter Password",
    "Your password must contain:", "1 uppercase letter (A–Z)",
    "@ ! # $ * _ - & % ^ + = . , ; : ( ) [ ] < > / | ' \"",
    "Re-Enter Password", "Security Check",
    "Note : The statement will be delivered to you in a secure PDF format at https://example.org/x.",
    "You will need this password to open the statement.",
])


def kfin_doc(text: str = KFIN_TEXT, doc_id: str = "kfintech-cas") -> ProcessDoc:
    return ProcessDoc(doc_id=doc_id, title="Consolidated Account Statement | KFintech MFS Investor Portal",
                      text=text, source_url="https://mfs.kfintech.com/cas", fetched_at=FETCHED)


def build(schemes, docs=()):
    return build_chunks(list(schemes), list(docs), REGISTRY, ChunkSummary())


def by_id(chunks):
    return {c.chunk_id: c for c in chunks}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw,expected", [
    ("HDFC Mid Cap Fund Direct Growth", "HDFC Mid Cap Fund"),
    ("HDFC ELSS Tax Saver Fund Direct Plan Growth", "HDFC ELSS Tax Saver Fund"),
    ("HDFC Silver ETF FoF Direct Growth", "HDFC Silver ETF FoF"),
    ("HDFC Something Fund", "HDFC Something Fund"),
])
def test_display_name(raw, expected):
    assert display_name(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("Exit load of 1%, if redeemed within 1 year.", "X charges an exit load of 1% if redeemed within 1 year."),
    ("Exit load of 1% if redeemed within 1 year", "X charges an exit load of 1% if redeemed within 1 year."),
    ("Nil", "X has no exit load (Nil)."),
    ("For redemption beyond 10% of units: 1%.", "The exit load of X is as follows: For redemption "
                                                 "beyond 10% of units: 1%."),
])
def test_exit_load_sentence(raw, expected):
    assert exit_load_sentence("X", raw) == expected


def test_fmt_pct_keeps_exact_value():
    assert fmt_pct(1.0) == "1" and fmt_pct(0.73) == "0.73" and fmt_pct(0.005) == "0.005"


# --------------------------------------------------------------------------- #
# Scheme chunks
# --------------------------------------------------------------------------- #
def test_ten_facts_and_one_overview_per_scheme():
    chunks = build([scheme(), scheme(**DEFENCE), scheme(**ELSS)])
    for sid in ("hdfc-mid-cap", "hdfc-defence", "hdfc-elss-tax-saver"):
        mine = [c for c in chunks if c.scheme_id == sid]
        assert {c.field for c in mine if c.type == "fact"} == FACT_FIELDS
        assert sum(c.type == "overview" for c in mine) == 1


def test_fact_templates():
    c = by_id(build([scheme()]))
    assert c["hdfc-mid-cap::expense_ratio"].text == \
        "The expense ratio (TER) of HDFC Mid Cap Fund is 0.73% as on 22 Dec 2026."
    assert c["hdfc-mid-cap::exit_load"].text == \
        "HDFC Mid Cap Fund charges an exit load of 1% if redeemed within 1 year."
    assert c["hdfc-mid-cap::min_sip"].text == "The minimum SIP amount for HDFC Mid Cap Fund is ₹100."
    assert c["hdfc-mid-cap::lock_in"].text == "HDFC Mid Cap Fund has no lock-in period."
    assert c["hdfc-mid-cap::benchmark"].text.endswith("NIFTY Midcap 150 Total Return Index (TRI).")
    assert c["hdfc-mid-cap::fund_managers"].text == \
        "The fund managers of HDFC Mid Cap Fund are Chirag Setalvad and Gopal Agrawal."
    assert c["hdfc-mid-cap::launch_date"].text == "The Direct Plan of HDFC Mid Cap Fund was launched on 1 Jan 2013."


def test_defence_is_sip_only_and_elss_has_three_year_lock_in():
    c = by_id(build([scheme(**DEFENCE), scheme(**ELSS)]))
    assert "invest only through SIP" in c["hdfc-defence::min_lumpsum"].text
    assert c["hdfc-elss-tax-saver::lock_in"].text == "HDFC ELSS Tax Saver Fund has a lock-in period of 3 years."
    assert c["hdfc-elss-tax-saver::exit_load"].text == "HDFC ELSS Tax Saver Fund has no exit load (Nil)."
    assert c["hdfc-elss-tax-saver::overview"].text.startswith("HDFC ELSS Tax Saver Fund is an ELSS scheme")


def test_elss_without_lock_in_gets_no_lock_in_chunk():
    chunks = build([scheme(**dict(ELSS, lock_in=None))])
    assert "hdfc-elss-tax-saver::lock_in" not in by_id(chunks)


def test_single_manager_wording():
    c = by_id(build([scheme(fund_managers=["Chirag Setalvad"])]))
    assert c["hdfc-mid-cap::fund_managers"].text == "The fund manager of HDFC Mid Cap Fund is Chirag Setalvad."


def test_missing_values_produce_no_chunk():
    c = by_id(build([scheme(expense_ratio_pct=None, benchmark=None, lumpsum_allowed=None, min_lumpsum=None)]))
    for f in ("expense_ratio", "benchmark", "min_lumpsum"):
        assert f"hdfc-mid-cap::{f}" not in c


def test_overview_excludes_costs_and_minimums():
    ov = by_id(build([scheme()]))["hdfc-mid-cap::overview"].text
    assert "Riskometer: Very High" in ov and "Direct Plan, Growth option" in ov
    for absent in ("0.73", "exit load", "₹", "SIP"):
        assert absent not in ov


def test_metadata():
    for ch in build([scheme(), scheme(**ELSS)]):
        d = ch.to_dict()
        assert d["source_url"].startswith("https://groww.in/") and d["fetched_at"].endswith("Z")
        assert d["content_hash"].startswith("sha256:") and len(d["content_hash"]) == 7 + 64
        if ch.type in ("fact", "overview"):
            assert d["scheme_name"].endswith("Growth")      # full name kept in metadata


# --------------------------------------------------------------------------- #
# General chunks
# --------------------------------------------------------------------------- #
def test_shared_stamp_duty_becomes_one_general_chunk():
    chunks = build([scheme(), scheme(**DEFENCE), scheme(**ELSS)])
    stamp = [c for c in chunks if c.field == "stamp_duty"]
    assert [c.chunk_id for c in stamp] == ["general::stamp_duty"]
    g = stamp[0]
    assert g.scheme_id is None and "0.005%" in g.text
    assert g.fetched_at == "2026-12-24T05:00:00Z"       # oldest scheme, never newer than the data


def test_differing_stamp_duty_stays_per_scheme():
    chunks = build([scheme(), scheme(**dict(DEFENCE, stamp_duty="0.01%"))])
    ids = {c.chunk_id for c in chunks if c.field == "stamp_duty"}
    assert ids == {"hdfc-mid-cap::stamp_duty", "hdfc-defence::stamp_duty"}


def test_coincidentally_equal_fields_stay_per_scheme():
    chunks = build([scheme(), scheme(**DEFENCE)])     # both riskometer "Very High"
    assert {c.chunk_id for c in chunks if c.field == "riskometer"} == \
        {"hdfc-mid-cap::riskometer", "hdfc-defence::riskometer"}


# --------------------------------------------------------------------------- #
# Process chunks
# --------------------------------------------------------------------------- #
def test_process_chunk_filters_form_labels_and_urls():
    chunks = process_chunks(kfin_doc())
    assert len(chunks) == 1
    text = chunks[0].text
    assert chunks[0].chunk_id == "kfintech-cas::section-1"
    assert text.startswith("Consolidated Account Statement - KFintech MFS Investor Portal. KFintech and CAMS")
    for gone in ("Enter Password", "Re-Enter", "Enter PAN", "Security Check", "uppercase", "@ !", "http"):
        assert gone not in text
    assert "You will need this password to open the statement." in text


def test_process_doc_with_only_labels_yields_nothing():
    assert process_chunks(kfin_doc("## Login\nEnter Email ID\nEnter Password\nSubmit")) == []


def test_long_section_is_split_with_overlap():
    sentences = [f"Sentence number {i} explains one more step of the statement request process." for i in range(60)]
    chunks = process_chunks(kfin_doc("## Steps\n" + "\n".join(sentences)))
    assert len(chunks) > 1
    assert all(estimate_tokens(c.text) <= 300 for c in chunks)
    first_last = chunks[0].text.rsplit(". ", 1)[-1]
    assert first_last.rstrip(".") in chunks[1].text      # 1-sentence overlap


def test_chunk_false_and_unregistered_docs_are_skipped():
    summary = ChunkSummary()
    build_chunks([scheme()], [kfin_doc(doc_id="mfcentral"), kfin_doc(doc_id="unknown-doc")], REGISTRY, summary)
    assert summary.skipped_docs == [
        {"id": "mfcentral", "reason": "chunk: false"},
        {"id": "unknown-doc", "reason": "not in sources.yaml"},
    ]


# --------------------------------------------------------------------------- #
# Run + output file
# --------------------------------------------------------------------------- #
def test_run_chunk_writes_sorted_jsonl_and_is_idempotent(tmp_path):
    processed = tmp_path / "processed"
    processed.mkdir()
    for s in (scheme(), scheme(**DEFENCE)):
        (processed / f"{s.scheme_id}.json").write_text(json.dumps(s.model_dump(mode="json")), encoding="utf-8")
    (processed / "kfintech-cas.json").write_text(json.dumps(kfin_doc().model_dump(mode="json")), encoding="utf-8")

    s1 = run_chunk(data_dir=tmp_path, index_dir=tmp_path / "index", registry=REGISTRY)
    out = (tmp_path / "index" / "chunks.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in out.splitlines()]
    assert s1.written and s1.by_type == {"fact": 20, "overview": 2, "general": 1, "process": 1}
    assert [r["chunk_id"] for r in rows] == sorted(r["chunk_id"] for r in rows)

    s2 = run_chunk(data_dir=tmp_path, index_dir=tmp_path / "index", registry=REGISTRY)
    assert not s2.written
    assert (tmp_path / "index" / "chunks.jsonl").read_text(encoding="utf-8") == out


def test_run_chunk_without_records_fails(tmp_path):
    (tmp_path / "processed").mkdir()
    with pytest.raises(FileNotFoundError):
        run_chunk(data_dir=tmp_path, index_dir=tmp_path / "index", registry=REGISTRY)


# --------------------------------------------------------------------------- #
# Real corpus checks (plan Task 1.3 §8); skipped when data/processed is empty
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def real_chunks(tmp_path_factory):
    if not any((DATA_DIR / "processed").glob("hdfc-*.json")):
        pytest.skip("no processed data")
    out = tmp_path_factory.mktemp("idx")
    run_chunk(index_dir=out)
    return [json.loads(line) for line in (out / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]


def test_real_corpus_shape(real_chunks):
    schemes = {c["scheme_id"] for c in real_chunks if c["scheme_id"]}
    for sid in schemes:
        mine = [c for c in real_chunks if c["scheme_id"] == sid]
        assert {c["field"] for c in mine if c["type"] == "fact"} == FACT_FIELDS, sid
        assert sum(c["type"] == "overview" for c in mine) == 1


def test_real_corpus_content_rules(real_chunks):
    texts = [c["text"] for c in real_chunks]
    # "Total Return Index" is a benchmark name, not performance data.
    banned = re.compile(r"https?://|www\.|(?<!total )\breturns?\b|\brating\b|\branks?\b|fund launched",
                        re.IGNORECASE)
    assert not [t for t in texts if banned.search(t)]
    assert len(texts) == len(set(texts))
    assert all(estimate_tokens(t) <= 300 for t in texts)
    assert all(c["source_url"] and c["fetched_at"] for c in real_chunks)
    ids = {c["chunk_id"]: c["text"] for c in real_chunks}
    if "hdfc-defence::min_lumpsum" in ids:
        assert "only through SIP" in ids["hdfc-defence::min_lumpsum"]
    if "hdfc-elss-tax-saver::lock_in" in ids:
        assert "3 years" in ids["hdfc-elss-tax-saver::lock_in"]
    for c in real_chunks:
        if c["chunk_id"].startswith("kfintech-cas::"):
            assert "Enter Password" not in c["text"] and "Re-Enter" not in c["text"]
