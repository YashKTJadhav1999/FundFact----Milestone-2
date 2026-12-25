"""Phase 1 tests on real (trimmed) pages captured on 2026-12-25 (Task 1.5).

Fixtures are produced by `python -m scripts.make_fixtures`. If Groww changes its
page structure, refresh the fixtures and these tests show exactly what broke.
"""

import json
import re
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from pipeline.chunk import run_chunk
from pipeline.normalize import normalize_process_page, normalize_scheme, run_normalize
from pipeline.scrape import parse_collection

FIX = Path(__file__).resolve().parent.parent / "fixtures"
FETCHED = datetime(2026, 12, 25, 13, 3, tzinfo=UTC)
GROWW = "https://groww.in/mutual-funds/"
BANNED_KEYS = re.compile(r'"(return\d+[dwmy]|return_stats|groww_rating|peerComparison|simple_return|sip_return|nav)"')


def page(name: str) -> str:
    return (FIX / f"{name}.html").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Normalizer on real scheme pages
# --------------------------------------------------------------------------- #
def test_mid_cap_fields():
    r = normalize_scheme(page("hdfc-mid-cap"), "hdfc-mid-cap", GROWW + "hdfc-mid-cap-fund-direct-growth", FETCHED)
    assert r.scheme_name == "HDFC Mid Cap Fund Direct Growth"
    assert r.amc == "HDFC Mutual Fund" and r.plan_type == "Direct"
    assert (r.category, r.sub_category) == ("Equity", "Mid Cap")
    assert r.expense_ratio_pct == 0.73 and r.expense_ratio_as_on == date(2026, 12, 22)
    assert r.exit_load == "Exit load of 1% if redeemed within 1 year."
    assert (r.min_sip, r.min_lumpsum) == (100, 100)
    assert r.lock_in is None                                   # {years: null, ...} -> None
    assert r.riskometer == "Very High"                         # return_stats, not nfo_risk ("Moderately High")
    assert r.benchmark == "NIFTY Midcap 150 Total Return Index"
    assert r.fund_managers == ["Chirag Setalvad", "Bhagyesh Kagalkar", "Gopal Agrawal"]
    assert r.launch_date == date(2013, 1, 1)
    assert r.official_links == {}                              # sid_url is only the homepage


def test_elss_lock_in_is_three_years():
    r = normalize_scheme(page("hdfc-elss-tax-saver"), "hdfc-elss-tax-saver",
                         GROWW + "hdfc-elss-tax-saver-fund-direct-plan-growth", FETCHED)
    assert r.lock_in == "3 years"
    assert r.sub_category == "ELSS" and r.min_sip == 500 and r.exit_load == "Nil"


def test_defence_is_sip_only():
    r = normalize_scheme(page("hdfc-defence"), "hdfc-defence", GROWW + "hdfc-defence-fund-direct-growth", FETCHED)
    assert r.lumpsum_allowed is False and r.min_lumpsum is None and r.min_sip == 100


# --------------------------------------------------------------------------- #
# Collections
# --------------------------------------------------------------------------- #
def test_collections_keep_only_hdfc():
    tax = parse_collection(page("best-tax-saving"), "best-tax-saving", "HDFC")
    high = parse_collection(page("best-high-return"), "best-high-return", "HDFC")
    assert [d.id for d in tax] == ["hdfc-elss-tax-saver"]
    assert sorted(d.id for d in high) == ["hdfc-defence", "hdfc-pharma-and-healthcare"]
    for d in tax + high:
        assert d.url.startswith(GROWW + "hdfc-") and d.scheme_name.startswith("HDFC ")


# --------------------------------------------------------------------------- #
# Process pages
# --------------------------------------------------------------------------- #
def test_kfintech_page_extracts_cas_text():
    doc = normalize_process_page(page("kfintech-cas"), "kfintech-cas", "https://mfs.kfintech.com/x", FETCHED)
    assert "Mailback" in doc.text and "secure PDF" in doc.text



# --------------------------------------------------------------------------- #
# End to end: raw fixtures -> processed -> chunks
# --------------------------------------------------------------------------- #
REGISTRY = {
    "schemes": [{"id": "hdfc-mid-cap", "url": GROWW + "hdfc-mid-cap-fund-direct-growth"}],
    "collections": {"pages": []},
    "process_docs": [{"id": "kfintech-cas", "url": "https://mfs.kfintech.com/investor/General/ConsolidatedAccountStatement",
                      "mode": "scrape"}],
}
DISCOVERED = [
    {"id": "hdfc-elss-tax-saver", "url": GROWW + "hdfc-elss-tax-saver-fund-direct-plan-growth",
     "scheme_name": "HDFC ELSS Tax Saver Fund Direct Plan Growth", "found_in": ["best-tax-saving"]},
    {"id": "hdfc-defence", "url": GROWW + "hdfc-defence-fund-direct-growth",
     "scheme_name": "HDFC Defence Fund Direct Growth", "found_in": ["best-high-return"]},
]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    data = tmp_path_factory.mktemp("data")
    raw = data / "raw" / "2026-12-25"
    raw.mkdir(parents=True)
    for name in ("hdfc-mid-cap", "hdfc-elss-tax-saver", "hdfc-defence", "kfintech-cas"):
        shutil.copy(FIX / f"{name}.html", raw / f"{name}.html")
        (raw / f"{name}.meta.json").write_text(json.dumps({"ok": True, "fetched_at": "2026-12-25T13:03:00Z"}))
    (raw / "discovered.json").write_text(json.dumps(DISCOVERED))

    norm = run_normalize("2026-12-25", registry=REGISTRY, data_dir=data)
    run_chunk(data_dir=data, index_dir=data / "index", registry=REGISTRY)
    chunks = [json.loads(x) for x in (data / "index" / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
    return data, norm, chunks


def test_end_to_end_records(built):
    data, norm, _ = built
    assert sorted(norm.written) == ["hdfc-defence", "hdfc-elss-tax-saver", "hdfc-mid-cap", "kfintech-cas"]
    assert norm.missing == [] and norm.kept_previous == []


def test_no_return_rank_or_rating_data_anywhere(built):
    data, _, chunks = built
    for p in (data / "processed").glob("*.json"):
        assert not BANNED_KEYS.search(p.read_text(encoding="utf-8")), p.name
    raw_chunks = (data / "index" / "chunks.jsonl").read_text(encoding="utf-8")
    assert not BANNED_KEYS.search(raw_chunks)
    text = " ".join(c["text"] for c in chunks)
    assert not re.search(r"(?<!total )\b(returns?|rating|ranks?|cagr)\b", text, re.IGNORECASE)


def test_chunk_ids_unique_and_sourced(built):
    _, _, chunks = built
    ids = [c["chunk_id"] for c in chunks]
    assert len(ids) == len(set(ids))
    for c in chunks:
        assert c["source_url"].startswith("https://") and c["fetched_at"]
    by_type = {t: sum(c["type"] == t for c in chunks) for t in ("fact", "overview", "general", "process")}
    assert by_type == {"fact": 30, "overview": 3, "general": 1, "process": 1}
