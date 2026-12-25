"""Tests for pipeline/normalize.py (Task 1.2). Synthetic pages; real-page
fixtures are added in Task 1.5."""

import json
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from pipeline.normalize import (
    clean_text,
    extract_visible_text,
    format_lock_in,
    load_curated_doc,
    normalize_process_page,
    normalize_scheme,
    run_normalize,
)

FETCHED = datetime(2026, 12, 25, 5, 0, tzinfo=UTC)
URL = "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth"


def scheme_page(**overrides) -> str:
    m = {
        "scheme_name": "HDFC Mid Cap Fund Direct Growth",
        "fund_house": "HDFC Mutual Fund",
        "plan_type": "Direct",
        "category": "Equity",
        "sub_category": "Mid Cap",
        "expense_ratio": 0.74,
        "historic_fund_expense": [
            {"as_on_date": "2026-12-20T00:00:00", "expense_ratio": 0.75},
            {"as_on_date": "2026-12-22T00:00:00", "expense_ratio": 0.73},   # latest, not first
            {"as_on_date": "2026-12-21T00:00:00", "expense_ratio": 0.74},
        ],
        "exit_load": "Exit load of 1% if redeemed within 1 year.",
        "min_sip_investment": 100,
        "min_investment_amount": 100,
        "sip_allowed": True,
        "lumpsum_allowed": True,
        "lock_in": {"years": None, "months": None, "days": None},
        "nfo_risk": "Moderately High",
        "return_stats": [{"risk": "Very High", "return1y": 25.1, "return3y": 30.2}],
        "benchmark": "NIFTY Midcap 150 TRI",
        "benchmark_name": "NIFTY Midcap 150 Total Return Index",
        "fund_manager": "Old Manager",
        "fund_manager_details": [
            {"person_name": "Chirag Setalvad"},
            {"person_name": "Gopal Agrawal"},
            {"person_name": "Chirag Setalvad"},
        ],
        "launch_date": "01-Jan-2013",
        "stamp_duty": "0.005% (from July 1st, 2020)",
        "description": "The scheme seeks long-term capital appreciation.",
        "sid_url": "https://www.hdfcfund.com",
        "scheme_info_link": "https://www.hdfcfund.com/our-products/hdfc-mid-cap-fund",
        "brochure_link": "https://www.hdfcfund.com/our-products/hdfc-mid-cap-fund",
        "amc_page_url": "https://groww.in/mutual-funds/amc/hdfc-mutual-funds",
        "groww_rating": 5,
        "peerComparison": [{"scheme_name": "Other Fund", "return1y": 40}],
        "simple_return": {"return1y": 25.1},
    }
    m.update(overrides)
    payload = json.dumps({"props": {"pageProps": {"mfServerSideData": m}}})
    return f'<html><script id="__NEXT_DATA__" type="application/json">{payload}</script></html>'


# --------------------------------------------------------------------------- #
# Scheme pages
# --------------------------------------------------------------------------- #
def test_normalize_scheme_maps_fields():
    r = normalize_scheme(scheme_page(), "hdfc-mid-cap", URL, FETCHED)
    assert r.scheme_name == "HDFC Mid Cap Fund Direct Growth"
    assert r.amc == "HDFC Mutual Fund"
    assert r.expense_ratio_pct == 0.73 and r.expense_ratio_as_on == date(2026, 12, 22)
    assert r.exit_load == "Exit load of 1% if redeemed within 1 year."
    assert r.min_sip == 100 and r.min_lumpsum == 100
    assert r.lock_in is None
    assert r.riskometer == "Very High"                       # return_stats, not nfo_risk
    assert r.benchmark == "NIFTY Midcap 150 Total Return Index"
    assert r.fund_managers == ["Chirag Setalvad", "Gopal Agrawal"]   # details win, de-duplicated
    assert r.launch_date == date(2013, 1, 1)
    # sid_url (bare homepage) and the Groww AMC page are skipped; brochure duplicates scheme_page.
    assert {k: str(v) for k, v in r.official_links.items()} == {
        "scheme_page": "https://www.hdfcfund.com/our-products/hdfc-mid-cap-fund"}
    assert str(r.source_url) == URL and r.fetched_at == FETCHED


def test_normalize_scheme_never_copies_returns_or_ratings():
    r = normalize_scheme(scheme_page(), "hdfc-mid-cap", URL, FETCHED)
    dumped = json.dumps(r.model_dump(mode="json"))
    for banned in ("return1y", "return3y", "groww_rating", "peerComparison", "Other Fund", "25.1"):
        assert banned not in dumped


def test_official_links_only_specific_hdfcfund_pages():
    r = normalize_scheme(scheme_page(scheme_info_link=None, brochure_link=None), "x", URL, FETCHED)
    assert r.official_links == {}   # bare homepage and Groww AMC page are skipped


def test_fund_manager_fallback_to_single_field():
    r = normalize_scheme(scheme_page(fund_manager_details=[]), "x", URL, FETCHED)
    assert r.fund_managers == ["Old Manager"]


def test_expense_ratio_fallback_when_no_history():
    r = normalize_scheme(scheme_page(historic_fund_expense=[]), "x", URL, FETCHED)
    assert r.expense_ratio_pct == 0.74 and r.expense_ratio_as_on is None


def test_sip_only_scheme_has_no_min_lumpsum():
    r = normalize_scheme(scheme_page(lumpsum_allowed=False, min_investment_amount=0), "x", URL, FETCHED)
    assert r.lumpsum_allowed is False and r.min_lumpsum is None and r.min_sip == 100


def test_elss_lock_in():
    r = normalize_scheme(scheme_page(lock_in={"years": 3, "months": 0, "days": 0}), "x", URL, FETCHED)
    assert r.lock_in == "3 years"


def test_missing_values_become_none():
    r = normalize_scheme(scheme_page(exit_load="", benchmark=None, benchmark_name=None,
                                     return_stats=[], launch_date="not a date"), "x", URL, FETCHED)
    assert r.exit_load is None and r.benchmark is None and r.riskometer is None and r.launch_date is None


def test_other_amc_is_rejected():
    with pytest.raises(ValueError, match="fund_house"):
        normalize_scheme(scheme_page(fund_house="SBI Mutual Fund"), "x", URL, FETCHED)


def test_page_without_next_data_is_rejected():
    with pytest.raises(ValueError):
        normalize_scheme("<html></html>", "x", URL, FETCHED)


def test_out_of_range_expense_ratio_fails_validation():
    with pytest.raises(ValidationError):
        normalize_scheme(scheme_page(historic_fund_expense=[], expense_ratio=73), "x", URL, FETCHED)


@pytest.mark.parametrize("lock_in,expected", [
    ({"years": 3, "months": 0, "days": 0}, "3 years"),
    ({"years": 1, "months": 6, "days": None}, "1 year 6 months"),
    ({"years": None, "months": None, "days": 30}, "30 days"),
    ({"years": None, "months": None, "days": None}, None),
    (None, None),
])
def test_format_lock_in(lock_in, expected):
    assert format_lock_in(lock_in) == expected


def test_clean_text():
    assert clean_text("  Min  SIP Rs. 500 only ") == "Min SIP ₹500 only"
    assert clean_text("INR 1000") == "₹1000"
    assert clean_text("India�s first") == "India's first"
    assert clean_text("   ") is None


# --------------------------------------------------------------------------- #
# Process pages
# --------------------------------------------------------------------------- #
PROCESS_HTML = """
<html><head><title>Consolidated Account Statement | Portal</title></head>
<body>
  <nav>Home About Us Contact</nav>
  <form id="aspnetForm">
    <h2>Consolidated   Account
        Statement</h2>
    <p>If you have registered an email address in your folios, you can use this
       Mailback Service to obtain a <b>consolidated PDF</b> statement.</p>
    <ul><li>Select statement type</li><li>Enter your email</li></ul>
    <input type="text" value="SHOULD NOT APPEAR"><button>Submit</button>
    <div class="cookie-banner">We use cookies</div>
  </form>
  <script>var x = "SHOULD NOT APPEAR";</script>
  <footer>Copyright</footer>
</body></html>
"""


def test_extract_visible_text_structure():
    title, text = extract_visible_text(PROCESS_HTML)
    assert title == "Consolidated Account Statement | Portal"
    lines = text.splitlines()
    assert lines[0] == "## Consolidated Account Statement"
    assert ("If you have registered an email address in your folios, you can use this Mailback "
            "Service to obtain a consolidated PDF statement.") in lines   # inline tags + newlines joined
    assert "Select statement type" in lines and "Enter your email" in lines
    for gone in ("SHOULD NOT APPEAR", "Home About Us", "Copyright", "cookies", "Submit"):
        assert gone not in text


def test_process_page_too_short_is_rejected():
    with pytest.raises(ValueError, match="curated"):
        normalize_process_page("<html><body><p>Loading...</p></body></html>", "cams-cas",
                               "https://www.camsonline.com/x", FETCHED)


def test_process_page_ok():
    extra = "".join(f"<p>Statement detail number {i} for investors.</p>" for i in range(10))
    html = PROCESS_HTML.replace("</ul>", "</ul>" + extra)
    doc = normalize_process_page(html, "kfintech-cas", "https://mfs.kfintech.com/x", FETCHED)
    assert doc.origin == "scrape" and doc.title.startswith("Consolidated")


# --------------------------------------------------------------------------- #
# Curated docs
# --------------------------------------------------------------------------- #
CURATED = """---
source_url: https://www.camsonline.com/cas
title: CAMS Consolidated Account Statement
reviewed_on: 2026-12-25
---
# How to get a CAS
1. Open the CAMS CAS page.
2. Enter your registered email.
"""


def test_load_curated_doc(tmp_path):
    p = tmp_path / "cams-cas.md"
    p.write_text(CURATED, encoding="utf-8")
    doc = load_curated_doc(p, "cams-cas", "https://www.camsonline.com/cas")
    assert doc.origin == "curated" and doc.title == "CAMS Consolidated Account Statement"
    assert doc.text.splitlines()[0] == "## How to get a CAS"
    assert doc.fetched_at == datetime(2026, 12, 25, tzinfo=UTC)


def test_curated_doc_url_must_match_registry(tmp_path):
    p = tmp_path / "cams-cas.md"
    p.write_text(CURATED, encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        load_curated_doc(p, "cams-cas", "https://www.camsonline.com/other")


# --------------------------------------------------------------------------- #
# Full run: keep-previous, diffing, unchanged detection
# --------------------------------------------------------------------------- #
REGISTRY = {
    "schemes": [
        {"id": "hdfc-mid-cap", "url": URL},
        {"id": "hdfc-small-cap", "url": "https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth"},
    ],
    "collections": {"pages": []},
    "process_docs": [{"id": "cams-cas", "url": "https://www.camsonline.com/cas", "mode": "curated"}],
}


def write_raw(data_dir, run_date, sid, html, ok=True, fetched_at="2026-12-25T05:00:00Z"):
    d = data_dir / "raw" / run_date
    d.mkdir(parents=True, exist_ok=True)
    if ok:
        (d / f"{sid}.html").write_text(html, encoding="utf-8")
    (d / f"{sid}.meta.json").write_text(json.dumps(
        {"ok": ok, "fetched_at": fetched_at, "error": None if ok else "HTTP 503"}))


def test_run_normalize_end_to_end(tmp_path):
    (tmp_path / "curated").mkdir()
    (tmp_path / "curated" / "cams-cas.md").write_text(CURATED, encoding="utf-8")
    write_raw(tmp_path, "2026-12-24", "hdfc-mid-cap", scheme_page(), fetched_at="2026-12-24T05:00:00Z")
    small = scheme_page(scheme_name="HDFC Small Cap Fund Direct Growth")
    write_raw(tmp_path, "2026-12-24", "hdfc-small-cap", small)

    s1 = run_normalize("2026-12-24", registry=REGISTRY, data_dir=tmp_path)
    assert sorted(s1.written) == ["cams-cas", "hdfc-mid-cap", "hdfc-small-cap"]
    saved = json.loads((tmp_path / "processed" / "hdfc-mid-cap.json").read_text(encoding="utf-8"))
    assert saved["expense_ratio_pct"] == 0.73
    assert list(saved) == sorted(saved)          # sorted keys for readable diffs

    # Next day: mid cap expense ratio changes, small cap fetch fails.
    new_hist = [{"as_on_date": "2026-12-25T00:00:00", "expense_ratio": 0.70}]
    write_raw(tmp_path, "2026-12-25", "hdfc-mid-cap", scheme_page(historic_fund_expense=new_hist))
    write_raw(tmp_path, "2026-12-25", "hdfc-small-cap", "", ok=False)

    s2 = run_normalize(registry=REGISTRY, data_dir=tmp_path)    # latest date picked automatically
    assert s2.run_date == "2026-12-25"
    assert s2.changes["hdfc-mid-cap"]["expense_ratio_pct"] == [0.73, 0.70]
    assert "fetched_at" not in s2.changes["hdfc-mid-cap"]
    assert s2.kept_previous == [{"id": "hdfc-small-cap", "reason": "stale: HTTP 503"}]
    assert (tmp_path / "processed" / "hdfc-small-cap.json").exists()     # previous record kept
    assert s2.unchanged == ["cams-cas"]
    assert (tmp_path / "raw" / "2026-12-25" / "normalize_summary.json").exists()


def test_invalid_page_keeps_previous_record(tmp_path):
    write_raw(tmp_path, "2026-12-24", "hdfc-mid-cap", scheme_page())
    run_normalize("2026-12-24", only=["hdfc-mid-cap"], registry=REGISTRY, data_dir=tmp_path)
    before = (tmp_path / "processed" / "hdfc-mid-cap.json").read_text(encoding="utf-8")

    write_raw(tmp_path, "2026-12-25", "hdfc-mid-cap", "<html>layout changed</html>")
    s = run_normalize("2026-12-25", only=["hdfc-mid-cap"], registry=REGISTRY, data_dir=tmp_path)
    assert s.kept_previous[0]["id"] == "hdfc-mid-cap"
    assert (tmp_path / "processed" / "hdfc-mid-cap.json").read_text(encoding="utf-8") == before


def test_missing_when_nothing_to_keep(tmp_path):
    write_raw(tmp_path, "2026-12-25", "hdfc-mid-cap", "", ok=False)
    s = run_normalize("2026-12-25", only=["hdfc-mid-cap", "cams-cas"], registry=REGISTRY, data_dir=tmp_path)
    assert {m["id"] for m in s.missing} == {"hdfc-mid-cap", "cams-cas"}
