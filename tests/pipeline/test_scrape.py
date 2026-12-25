"""Tests for pipeline/scrape.py (Task 1.1). All HTTP is mocked with respx."""

import json
from datetime import UTC, datetime

import httpx
import pytest
import respx

from pipeline.scrape import (
    Fetcher,
    parse_collection,
    run_scrape,
    scheme_id_from_search_id,
)


def next_data_page(page_props: dict) -> str:
    payload = json.dumps({"props": {"pageProps": page_props}})
    return f'<html><body><script id="__NEXT_DATA__" type="application/json">{payload}</script></body></html>'


def collection_page(items: list[dict]) -> str:
    return next_data_page({"collectionsData": {"collections": items}})


HDFC_ELSS = {
    "amc": "HDFC", "fund_house": "HDFC Mutual Fund",
    "search_id": "hdfc-elss-tax-saver-fund-direct-plan-growth",
    "scheme_name": "HDFC ELSS Tax Saver Fund Direct Plan Growth", "return1y": 12.3,
}
HDFC_MID = {  # same as a pinned scheme -> must not be "discovered"
    "amc": "HDFC", "fund_house": "HDFC Mutual Fund",
    "search_id": "hdfc-mid-cap-fund-direct-growth", "scheme_name": "HDFC Mid Cap Fund Direct Growth",
}
OTHER_AMC = {
    "amc": "SBI", "fund_house": "SBI Mutual Fund",
    "search_id": "sbi-pharma-fund-direct-growth", "scheme_name": "SBI Healthcare",
}

REGISTRY = {
    "schemes": [{"id": "hdfc-mid-cap", "url": "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth"}],
    "collections": {
        "follow": True,
        "amc_filter": "HDFC",
        "pages": [{"id": "best-tax-saving", "url": "https://groww.in/mutual-funds/collections/best-tax-saving"}],
    },
    "process_docs": [
        {"id": "cams-cas", "url": "https://www.camsonline.com/cas", "mode": "scrape"},
        {"id": "curated-doc", "url": "https://example.org/curated", "mode": "curated"},
    ],
    "reference_links": {},
}


def fixed_now() -> datetime:
    return datetime(2026, 12, 25, 5, 0, 0, tzinfo=UTC)


def make_fetcher(**kw) -> Fetcher:
    return Fetcher(polite_delay_s=0, backoff_base_s=0, sleep=lambda s: None, **kw)


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "search_id,expected",
    [
        ("hdfc-elss-tax-saver-fund-direct-plan-growth", "hdfc-elss-tax-saver"),
        ("hdfc-defence-fund-direct-growth", "hdfc-defence"),
        ("hdfc-pharma-and-healthcare-fund-direct-growth", "hdfc-pharma-and-healthcare"),
    ],
)
def test_scheme_id_from_search_id(search_id, expected):
    assert scheme_id_from_search_id(search_id) == expected


def test_parse_collection_keeps_only_hdfc_and_dedupes():
    html = collection_page([OTHER_AMC, HDFC_ELSS, HDFC_ELSS, HDFC_MID])
    found = parse_collection(html, "best-tax-saving", "HDFC")
    assert [d.id for d in found] == ["hdfc-elss-tax-saver", "hdfc-mid-cap"]
    assert found[0].url == "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth"
    assert found[0].found_in == ["best-tax-saving"]


def test_parse_collection_matches_on_fund_house_when_amc_missing():
    item = dict(HDFC_ELSS, amc=None)
    assert len(parse_collection(collection_page([item]), "c", "HDFC")) == 1


def test_parse_collection_rejects_unsafe_search_id():
    bad = dict(HDFC_ELSS, search_id="../../evil")
    assert parse_collection(collection_page([bad]), "c", "HDFC") == []


def test_parse_collection_without_next_data_raises():
    with pytest.raises(ValueError):
        parse_collection("<html>no data</html>", "c", "HDFC")


# --------------------------------------------------------------------------- #
# Fetcher
# --------------------------------------------------------------------------- #
@respx.mock
def test_fetcher_retries_on_503_then_succeeds():
    route = respx.get("https://x.test/p").mock(
        side_effect=[httpx.Response(503), httpx.Response(503), httpx.Response(200, text="ok")]
    )
    with make_fetcher() as f:
        resp, attempts, error = f.fetch("https://x.test/p")
    assert resp is not None and resp.status_code == 200
    assert attempts == 3 and error is None and route.call_count == 3


@respx.mock
def test_fetcher_does_not_retry_403():
    route = respx.get("https://x.test/p").mock(return_value=httpx.Response(403))
    with make_fetcher() as f:
        _, attempts, error = f.fetch("https://x.test/p")
    assert error == "HTTP 403" and attempts == 1 and route.call_count == 1


@respx.mock
def test_fetcher_gives_up_after_max_attempts_on_network_error():
    route = respx.get("https://x.test/p").mock(side_effect=httpx.ConnectError("boom"))
    with make_fetcher(max_attempts=4) as f:
        resp, attempts, error = f.fetch("https://x.test/p")
    assert resp is None and attempts == 4 and "ConnectError" in error
    assert route.call_count == 4


def test_fetcher_waits_between_requests():
    waits: list[float] = []
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text="ok"))
    client = httpx.Client(transport=transport)
    f = Fetcher(client, polite_delay_s=1.0, sleep=waits.append)
    f.fetch("https://x.test/a")
    f.fetch("https://x.test/b")
    assert len(waits) == 1 and 0 < waits[0] <= 1.0


# --------------------------------------------------------------------------- #
# Full run
# --------------------------------------------------------------------------- #
@respx.mock
def test_run_scrape_end_to_end(tmp_path):
    respx.get("https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth").mock(
        return_value=httpx.Response(200, text=next_data_page({"mfServerSideData": {"scheme_name": "Mid"}}))
    )
    respx.get("https://groww.in/mutual-funds/collections/best-tax-saving").mock(
        return_value=httpx.Response(200, text=collection_page([OTHER_AMC, HDFC_ELSS, HDFC_MID]))
    )
    respx.get("https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth").mock(
        return_value=httpx.Response(200, text=next_data_page({"mfServerSideData": {"scheme_name": "ELSS"}}))
    )
    respx.get("https://www.camsonline.com/cas").mock(return_value=httpx.Response(500))
    curated = respx.get("https://example.org/curated")

    summary = run_scrape("2026-12-25", registry=REGISTRY, raw_root=tmp_path,
                         fetcher=make_fetcher(), now=fixed_now)

    out = tmp_path / "2026-12-25"
    assert summary.fetched == ["hdfc-mid-cap", "best-tax-saving", "hdfc-elss-tax-saver"]
    assert [s["id"] for s in summary.stale] == ["cams-cas"]
    assert summary.discovered == ["hdfc-elss-tax-saver"]          # pinned mid cap not re-discovered
    assert summary.skipped == [{"id": "curated-doc", "reason": "mode=curated"}]
    assert not curated.called

    # files
    assert (out / "hdfc-mid-cap.html").exists()
    assert (out / "hdfc-elss-tax-saver.html").exists()
    assert not (out / "cams-cas.html").exists()                    # failed fetch: no body
    meta = json.loads((out / "hdfc-elss-tax-saver.meta.json").read_text())
    assert meta["ok"] and meta["status"] == 200 and meta["discovered"] is True
    assert meta["fetched_at"] == "2026-12-25T05:00:00Z"
    stale_meta = json.loads((out / "cams-cas.meta.json").read_text())
    assert stale_meta["ok"] is False and stale_meta["error"] == "HTTP 500" and stale_meta["attempts"] == 4

    discovered = json.loads((out / "discovered.json").read_text())
    assert discovered == [{
        "id": "hdfc-elss-tax-saver",
        "url": "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
        "scheme_name": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
        "found_in": ["best-tax-saving"],
    }]
    assert json.loads((out / "scrape_summary.json").read_text())["run_date"] == "2026-12-25"

    # collection data must not leak returns into what we save about discoveries
    assert "return1y" not in (out / "discovered.json").read_text()


@respx.mock
def test_run_scrape_only_refetches_previously_discovered(tmp_path):
    out = tmp_path / "2026-12-25"
    out.mkdir(parents=True)
    (out / "discovered.json").write_text(json.dumps([{
        "id": "hdfc-elss-tax-saver",
        "url": "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
        "scheme_name": "HDFC ELSS", "found_in": ["best-tax-saving"],
    }]))
    route = respx.get("https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth").mock(
        return_value=httpx.Response(200, text="ok")
    )
    summary = run_scrape("2026-12-25", only=["hdfc-elss-tax-saver"], registry=REGISTRY,
                         raw_root=tmp_path, fetcher=make_fetcher(), now=fixed_now)
    assert route.call_count == 1
    assert summary.fetched == ["hdfc-elss-tax-saver"]


@respx.mock
def test_run_scrape_collections_follow_false(tmp_path):
    reg = json.loads(json.dumps(REGISTRY))
    reg["collections"]["follow"] = False
    reg["process_docs"] = []
    respx.get("https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth").mock(
        return_value=httpx.Response(200, text="ok")
    )
    coll = respx.get("https://groww.in/mutual-funds/collections/best-tax-saving")
    summary = run_scrape("2026-12-25", registry=reg, raw_root=tmp_path,
                         fetcher=make_fetcher(), now=fixed_now)
    assert not coll.called
    assert summary.fetched == ["hdfc-mid-cap"] and summary.discovered == []
