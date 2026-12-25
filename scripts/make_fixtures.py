"""Build test fixtures from a real scrape (Task 1.5).

Copies real pages from data/raw/<date>/ into tests/fixtures/, trimmed so the
repo stays small: the page is reduced to its `__NEXT_DATA__` JSON, and very
long arrays (daily expense history, holdings, ...) are cut to a few entries.
The structure and the field values the normalizer reads are kept as-is,
including return/rating fields, so tests can check they are dropped.

    python -m scripts.make_fixtures [--date YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import json

from config.settings import DATA_DIR, PROJECT_ROOT
from pipeline.normalize import latest_run_date
from pipeline.scrape import extract_next_data

FIXTURES = PROJECT_ROOT / "tests" / "fixtures"
SCHEME_PAGES = ("hdfc-mid-cap", "hdfc-elss-tax-saver", "hdfc-defence")
COLLECTION_PAGES = ("best-tax-saving", "best-high-return")
PROCESS_PAGES = ("kfintech-cas",)
MAX_LIST = 5
DROP_KEYS = {"holdings", "fund_news", "fund_events", "analysis", "stats"}   # large, never read


def _trim(obj, depth=0):
    if isinstance(obj, dict):
        return {k: _trim(v, depth + 1) for k, v in obj.items() if k not in DROP_KEYS}
    if isinstance(obj, list):
        return [_trim(v, depth + 1) for v in obj[:MAX_LIST]]
    return obj


def _wrap(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return ('<!DOCTYPE html><html><head><title>fixture</title></head><body>'
            f'<script id="__NEXT_DATA__" type="application/json">{payload}</script></body></html>\n')


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date")
    args = parser.parse_args()
    run_date = args.date or latest_run_date(DATA_DIR / "raw")
    raw = DATA_DIR / "raw" / run_date
    FIXTURES.mkdir(parents=True, exist_ok=True)

    for name in SCHEME_PAGES + COLLECTION_PAGES:
        data = extract_next_data((raw / f"{name}.html").read_text(encoding="utf-8"))
        if data is None:
            raise SystemExit(f"{name}: no __NEXT_DATA__")
        keep = {"props": {"pageProps": _trim(data["props"]["pageProps"])}}
        # Expense history must keep its newest rows (the normalizer picks the latest date).
        # Collection lists are short (~10) and the HDFC entries can be anywhere: keep them whole.
        coll = data["props"]["pageProps"].get("collectionsData")
        if coll is not None:
            keep["props"]["pageProps"]["collectionsData"]["collections"] = coll["collections"]
        mf = keep["props"]["pageProps"].get("mfServerSideData")
        if mf is not None:
            full = data["props"]["pageProps"]["mfServerSideData"].get("historic_fund_expense") or []
            mf["historic_fund_expense"] = sorted(full, key=lambda r: r.get("as_on_date") or "")[-MAX_LIST:]
        (FIXTURES / f"{name}.html").write_text(_wrap(keep), encoding="utf-8")

    for name in PROCESS_PAGES:   # process pages are small; keep them whole
        (FIXTURES / f"{name}.html").write_bytes((raw / f"{name}.html").read_bytes())

    for p in sorted(FIXTURES.glob("*.html")):
        print(f"{p.name:32} {p.stat().st_size:>8,} bytes")
    print(f"from data/raw/{run_date}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
