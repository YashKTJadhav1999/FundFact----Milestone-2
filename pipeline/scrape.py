"""Stage 1 of ingestion: fetch every source in the registry and save it raw.

Implements docs/implementation-plan.md Task 1.1 (architecture.md §6.1).

Output, per run date (UTC):

    data/raw/<YYYY-MM-DD>/<id>.html         raw response body
    data/raw/<YYYY-MM-DD>/<id>.meta.json    url, status, fetched_at, ...
    data/raw/<YYYY-MM-DD>/discovered.json   HDFC schemes found via collections
    data/raw/<YYYY-MM-DD>/scrape_summary.json

A failed fetch is recorded as `stale` and never stops the run, so later stages
can keep using the previous good data for that source.

CLI:
    python -m pipeline.scrape [--date YYYY-MM-DD] [--only <id> ...]
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from config.loader import load_sources
from config.settings import DATA_DIR

log = logging.getLogger("pipeline.scrape")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
TIMEOUT_S = 20.0
MAX_ATTEMPTS = 4            # first try + 3 retries
BACKOFF_BASE_S = 1.0        # waits 1s, 2s, 4s between attempts
POLITE_DELAY_S = 1.0        # ~1 request / second
RETRY_STATUSES = {429, 500, 502, 503, 504}

GROWW_SCHEME_BASE = "https://groww.in/mutual-funds/"
NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__"[^>]*>(?P<json>.*?)</script>', re.DOTALL
)
# Only these characters may appear in a discovered Groww search_id.
SEARCH_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


# --------------------------------------------------------------------------- #
# Data classes
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Source:
    id: str
    url: str
    kind: str  # "scheme" | "collection" | "process_doc"
    discovered: bool = False


@dataclass
class FetchResult:
    id: str
    kind: str
    url: str
    ok: bool
    status: int | None
    final_url: str | None
    fetched_at: str
    content_length: int
    attempts: int
    error: str | None = None


@dataclass
class DiscoveredScheme:
    id: str
    url: str
    scheme_name: str
    found_in: list[str] = field(default_factory=list)


@dataclass
class ScrapeSummary:
    run_date: str
    started_at: str
    finished_at: str = ""
    fetched: list[str] = field(default_factory=list)
    stale: list[dict[str, str]] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    discovered: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def extract_next_data(html: str) -> dict[str, Any] | None:
    """Return the parsed `__NEXT_DATA__` JSON of a Groww page, or None."""
    m = NEXT_DATA_RE.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group("json"))
    except json.JSONDecodeError:
        return None


def scheme_id_from_search_id(search_id: str) -> str:
    """Short, stable id for a discovered scheme.

    'hdfc-elss-tax-saver-fund-direct-plan-growth' -> 'hdfc-elss-tax-saver'
    'hdfc-defence-fund-direct-growth'             -> 'hdfc-defence'
    """
    sid = search_id
    for suffix in ("-direct-plan-growth", "-direct-growth"):
        if sid.endswith(suffix):
            sid = sid[: -len(suffix)]
            break
    if sid.endswith("-fund"):
        sid = sid[: -len("-fund")]
    return sid


def parse_collection(
    html: str, collection_id: str, amc_filter: str
) -> list[DiscoveredScheme]:
    """Extract the schemes of one AMC from a Groww collection page.

    Keeps entries whose `amc` equals `amc_filter` (or whose `fund_house` starts
    with it), de-duplicates by search_id, and builds the scheme page URL.
    Only the identity of each scheme is kept: returns, ranks and ratings on
    the collection page are never read.
    """
    data = extract_next_data(html)
    if data is None:
        raise ValueError(f"{collection_id}: no __NEXT_DATA__ JSON found")
    try:
        items = data["props"]["pageProps"]["collectionsData"]["collections"]
    except (KeyError, TypeError) as e:
        raise ValueError(f"{collection_id}: unexpected collection structure") from e

    target = amc_filter.upper()
    found: dict[str, DiscoveredScheme] = {}
    for item in items or []:
        amc = str(item.get("amc") or "").upper()
        house = str(item.get("fund_house") or "").upper()
        if amc != target and not house.startswith(target):
            continue
        search_id = item.get("direct_search_id") or item.get("search_id")
        if not search_id or not SEARCH_ID_RE.match(search_id):
            log.warning("%s: skipping entry with invalid search_id %r", collection_id, search_id)
            continue
        if search_id not in found:
            found[search_id] = DiscoveredScheme(
                id=scheme_id_from_search_id(search_id),
                url=GROWW_SCHEME_BASE + search_id,
                scheme_name=str(item.get("scheme_name") or item.get("fund_name") or search_id),
                found_in=[collection_id],
            )
    return list(found.values())


def registry_sources(registry: dict[str, Any]) -> tuple[list[Source], list[Source], list[Source], list[dict]]:
    """Split the registry into (schemes, collections, process_docs, skipped)."""
    schemes = [Source(s["id"], s["url"], "scheme") for s in registry.get("schemes", [])]

    coll_cfg = registry.get("collections") or {}
    collections = [Source(c["id"], c["url"], "collection") for c in coll_cfg.get("pages", [])]

    docs: list[Source] = []
    skipped: list[dict] = []
    for d in registry.get("process_docs", []):
        if d.get("mode", "scrape") == "scrape":
            docs.append(Source(d["id"], d["url"], "process_doc"))
        else:
            skipped.append({"id": d["id"], "reason": f"mode={d.get('mode')}"})
    return schemes, collections, docs, skipped


# --------------------------------------------------------------------------- #
# Fetcher
# --------------------------------------------------------------------------- #
class Fetcher:
    """Polite HTTP fetcher: browser UA, timeout, retries with backoff, rate limit."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        polite_delay_s: float = POLITE_DELAY_S,
        backoff_base_s: float = BACKOFF_BASE_S,
        max_attempts: int = MAX_ATTEMPTS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._own_client = client is None
        self.client = client or httpx.Client(
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-IN,en;q=0.9",
            },
            timeout=TIMEOUT_S,
            follow_redirects=True,
        )
        self.polite_delay_s = polite_delay_s
        self.backoff_base_s = backoff_base_s
        self.max_attempts = max_attempts
        self._sleep = sleep
        self._last_request: float | None = None

    def close(self) -> None:
        if self._own_client:
            self.client.close()

    def __enter__(self) -> Fetcher:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _wait_politely(self) -> None:
        if self._last_request is not None and self.polite_delay_s > 0:
            elapsed = time.monotonic() - self._last_request
            if elapsed < self.polite_delay_s:
                self._sleep(self.polite_delay_s - elapsed)
        self._last_request = time.monotonic()

    def fetch(self, url: str) -> tuple[httpx.Response | None, int, str | None]:
        """Fetch a URL. Returns (response or None, attempts used, error message)."""
        error: str | None = None
        for attempt in range(1, self.max_attempts + 1):
            self._wait_politely()
            try:
                resp = self.client.get(url)
            except httpx.HTTPError as e:
                error = f"{type(e).__name__}: {e}"
            else:
                if resp.status_code < 400:
                    return resp, attempt, None
                error = f"HTTP {resp.status_code}"
                if resp.status_code not in RETRY_STATUSES:
                    return resp, attempt, error  # 403/404 etc.: retrying will not help
            if attempt < self.max_attempts:
                delay = self.backoff_base_s * (2 ** (attempt - 1))
                log.info("retrying %s in %.1fs (%s)", url, delay, error)
                self._sleep(delay)
        return None, self.max_attempts, error


# --------------------------------------------------------------------------- #
# Scrape run
# --------------------------------------------------------------------------- #
def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def _save(out_dir: Path, src: Source, resp: httpx.Response | None, attempts: int,
          error: str | None, fetched_at: datetime) -> FetchResult:
    ok = resp is not None and error is None
    body = resp.content if (resp is not None and ok) else b""
    result = FetchResult(
        id=src.id,
        kind=src.kind,
        url=src.url,
        ok=ok,
        status=resp.status_code if resp is not None else None,
        final_url=str(resp.url) if resp is not None else None,
        fetched_at=iso(fetched_at),
        content_length=len(body),
        attempts=attempts,
        error=error,
    )
    if ok:
        (out_dir / f"{src.id}.html").write_bytes(body)
    else:
        # Never leave a stale body from an earlier attempt on the same date.
        (out_dir / f"{src.id}.html").unlink(missing_ok=True)
    _write_json(out_dir / f"{src.id}.meta.json", asdict(result) | {"discovered": src.discovered})
    return result


def _load_previous_discovered(out_dir: Path) -> list[DiscoveredScheme]:
    path = out_dir / "discovered.json"
    if not path.exists():
        return []
    return [DiscoveredScheme(**d) for d in json.loads(path.read_text(encoding="utf-8"))]


def run_scrape(
    run_date: str | None = None,
    only: Iterable[str] | None = None,
    *,
    registry: dict[str, Any] | None = None,
    raw_root: Path | None = None,
    fetcher: Fetcher | None = None,
    now: Callable[[], datetime] = utc_now,
) -> ScrapeSummary:
    """Fetch all registry sources (or only the given ids) for one run date."""
    registry = registry if registry is not None else load_sources()
    run_date = run_date or now().date().isoformat()
    out_dir = (raw_root or DATA_DIR / "raw") / run_date
    out_dir.mkdir(parents=True, exist_ok=True)
    only_set = set(only) if only else None

    summary = ScrapeSummary(run_date=run_date, started_at=iso(now()))
    schemes, collections, docs, skipped = registry_sources(registry)
    summary.skipped.extend(skipped)

    def selected(src: Source) -> bool:
        return only_set is None or src.id in only_set

    own_fetcher = fetcher is None
    fetcher = fetcher or Fetcher()
    try:
        def fetch_one(src: Source) -> FetchResult:
            resp, attempts, error = fetcher.fetch(src.url)
            result = _save(out_dir, src, resp, attempts, error, now())
            if result.ok:
                summary.fetched.append(src.id)
                log.info("fetched %-28s %s (%d bytes)", src.id, result.status, result.content_length)
            else:
                summary.stale.append({"id": src.id, "error": error or "unknown"})
                log.warning("STALE  %-28s %s", src.id, error)
            return result

        # 1. Pinned scheme pages
        for src in schemes:
            if selected(src):
                fetch_one(src)

        # 2. Collection pages -> discover HDFC schemes
        coll_cfg = registry.get("collections") or {}
        follow = bool(coll_cfg.get("follow", True))
        amc_filter = str(coll_cfg.get("amc_filter", "HDFC"))
        pinned_urls = {s.url.rstrip("/") for s in schemes}
        pinned_ids = {s.id for s in schemes}

        discovered: dict[str, DiscoveredScheme] = {}
        if follow:
            for src in collections:
                if not selected(src):
                    continue
                result = fetch_one(src)
                if not result.ok:
                    continue
                html = (out_dir / f"{src.id}.html").read_text(encoding="utf-8", errors="replace")
                try:
                    found = parse_collection(html, src.id, amc_filter)
                except ValueError as e:
                    summary.stale.append({"id": src.id, "error": str(e)})
                    log.warning("STALE  %-28s %s", src.id, e)
                    continue
                for d in found:
                    if d.url.rstrip("/") in pinned_urls:
                        continue  # already a pinned scheme
                    if d.id in pinned_ids:
                        log.warning("discovered id %s clashes with a pinned id; skipping", d.id)
                        continue
                    if d.url in discovered:
                        discovered[d.url].found_in.extend(d.found_in)
                    else:
                        discovered[d.url] = d

            # With --only, keep earlier discoveries for this date so a single
            # discovered scheme can be re-fetched without re-reading collections.
            if only_set is not None:
                for d in _load_previous_discovered(out_dir):
                    discovered.setdefault(d.url, d)

            disc_list = sorted(discovered.values(), key=lambda d: d.id)
            _write_json(out_dir / "discovered.json", [asdict(d) for d in disc_list])
            summary.discovered = [d.id for d in disc_list]

            # 3. Discovered scheme pages
            for d in disc_list:
                src = Source(d.id, d.url, "scheme", discovered=True)
                if selected(src):
                    fetch_one(src)

        # 4. Process documents
        for src in docs:
            if selected(src):
                fetch_one(src)
    finally:
        if own_fetcher:
            fetcher.close()

    summary.finished_at = iso(now())
    _write_json(out_dir / "scrape_summary.json", asdict(summary))
    return summary


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch all registry sources into data/raw/<date>/")
    parser.add_argument("--date", help="run date folder (YYYY-MM-DD, default: today UTC)")
    parser.add_argument("--only", nargs="+", metavar="ID", help="fetch only these source ids")
    args = parser.parse_args(argv)

    if args.date:
        try:
            datetime.strptime(args.date, "%Y-%m-%d")
        except ValueError:
            parser.error("--date must be YYYY-MM-DD")

    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    summary = run_scrape(args.date, args.only)
    print(
        f"\nrun {summary.run_date}: {len(summary.fetched)} fetched, "
        f"{len(summary.stale)} stale, {len(summary.discovered)} discovered "
        f"({', '.join(summary.discovered) or 'none'})"
    )
    for s in summary.stale:
        print(f"  stale: {s['id']} -> {s['error']}")
    # Stale sources do not fail the stage; later stages keep the last good data.
    return 0


if __name__ == "__main__":
    sys.exit(main())
