"""Stage 2 of ingestion: raw pages -> validated SchemeFacts / ProcessDoc records.

Implements docs/implementation-plan.md Task 1.2 (architecture.md §5.3, §6.2).

Input:  data/raw/<date>/<id>.html + <id>.meta.json (from pipeline.scrape)
        data/curated/<id>.md (process docs with `mode: curated`)
Output: data/processed/<id>.json (pretty, sorted keys)
        data/raw/<date>/normalize_summary.json

Rules:
- Fields are copied from the raw data through an explicit allow-list, so
  returns, NAV history, ranks, ratings and peer comparisons never leave here.
- Missing values become None; defaults are never invented.
- If a source is stale or fails validation, its previous processed record is
  kept and a warning is logged. One bad page never wipes out existing data.
- Each record is diffed against its previous version and changes are logged.

CLI:
    python -m pipeline.normalize [--date YYYY-MM-DD] [--only <id> ...]
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ValidationError
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from config.loader import load_sources
from config.settings import DATA_DIR
from pipeline.models import ProcessDoc, SchemeFacts
from pipeline.scrape import extract_next_data

log = logging.getLogger("pipeline.normalize")

EXPECTED_AMC = "HDFC Mutual Fund"
OFFICIAL_LINK_HOSTS = ("hdfcfund.com",)   # only the AMC's own site counts as "official"
MIN_PROCESS_TEXT_CHARS = 300              # below this, the page is a JS shell / not useful
# Compared when diffing; fetched_at changes every run and is not a "fact change".
DIFF_IGNORE = {"fetched_at"}


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #
_WS_RE = re.compile(r"[ \t ]+")
_RUPEE_RE = re.compile(r"(?<![A-Za-z])(?:Rs\.?|INR)\s*(?=\d)")


def clean_text(value: Any) -> str | None:
    """NFKC-normalize, unify the rupee symbol, collapse whitespace. '' -> None."""
    if value is None:
        return None
    s = unicodedata.normalize("NFKC", str(value))
    # Some source pages contain U+FFFD where a curly apostrophe was lost ("India�s").
    s = re.sub(r"(?<=\w)�(?=[st]\b)", "'", s).replace("�", "")
    s = _RUPEE_RE.sub("₹", s)
    s = _WS_RE.sub(" ", s).strip()
    return s or None


def _clean_multiline(text: str) -> str:
    lines = []
    for raw in text.splitlines():
        line = clean_text(raw)
        if line and (not lines or lines[-1] != line):   # drop blanks and repeated lines
            lines.append(line)
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Field parsers
# --------------------------------------------------------------------------- #
def parse_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_amount(value: Any) -> int | None:
    """INR amount; 0 or negative means 'not applicable' and becomes None."""
    f = parse_float(value)
    if f is None or f <= 0:
        return None
    return int(round(f))


def parse_iso_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def parse_launch_date(value: Any) -> date | None:
    """Groww format '01-Jan-2013'."""
    if not value:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            continue
    return None


def format_lock_in(lock_in: Any) -> str | None:
    """{'years': 3, 'months': 0, 'days': 0} -> '3 years'; all empty -> None."""
    if not isinstance(lock_in, dict):
        return None
    parts = []
    for key, unit in (("years", "year"), ("months", "month"), ("days", "day")):
        n = lock_in.get(key)
        if isinstance(n, int | float) and n > 0:
            n = int(n)
            parts.append(f"{n} {unit}{'s' if n != 1 else ''}")
    return " ".join(parts) or None


def latest_expense(historic: Any) -> tuple[float | None, date | None]:
    """Pick the most recent (ratio, as_on_date) from historic_fund_expense."""
    best: tuple[date, float] | None = None
    for row in historic or []:
        if not isinstance(row, dict):
            continue
        d = parse_iso_date(row.get("as_on_date"))
        r = parse_float(row.get("expense_ratio"))
        if d is None or r is None:
            continue
        if best is None or d > best[0]:
            best = (d, r)
    return (best[1], best[0]) if best else (None, None)


def current_riskometer(m: dict[str, Any]) -> str | None:
    """Current riskometer is return_stats[0].risk; nfo_risk is the launch-time value."""
    stats = m.get("return_stats")
    if isinstance(stats, list) and stats and isinstance(stats[0], dict):
        return clean_text(stats[0].get("risk"))
    return None


def fund_managers(m: dict[str, Any]) -> list[str]:
    """Current managers from fund_manager_details; the single `fund_manager`
    field can be out of date, so it is only a fallback."""
    names: list[str] = []
    for d in m.get("fund_manager_details") or []:
        if isinstance(d, dict):
            name = clean_text(d.get("person_name") or d.get("name"))
            if name and name not in names:
                names.append(name)
    if not names and (single := clean_text(m.get("fund_manager"))):
        names = [single]
    return names


def official_links(m: dict[str, Any]) -> dict[str, str]:
    """Links on the AMC's own domain that point at a specific page.

    The bare homepage (Groww's `sid_url` is often just https://www.hdfcfund.com)
    is skipped: it is already in reference_links and is not scheme-specific.
    Groww's own `amc_page_url` is not an official source and is skipped too.
    """
    out: dict[str, str] = {}
    for key, name in (("sid_url", "sid"), ("scheme_info_link", "scheme_page"), ("brochure_link", "brochure")):
        url = clean_text(m.get(key))
        if not url:
            continue
        p = urlparse(url)
        host = (p.hostname or "").lower()
        if p.scheme != "https" or not any(host == h or host.endswith("." + h) for h in OFFICIAL_LINK_HOSTS):
            continue
        if p.path.strip("/") == "":
            continue
        if url not in out.values():
            out[name] = url
    return out


# --------------------------------------------------------------------------- #
# Record builders
# --------------------------------------------------------------------------- #
def normalize_scheme(html: str, scheme_id: str, source_url: str, fetched_at: datetime) -> SchemeFacts:
    """Build SchemeFacts from a Groww scheme page. Raises ValueError/ValidationError."""
    data = extract_next_data(html)
    if data is None:
        raise ValueError("no __NEXT_DATA__ JSON found")
    try:
        m = data["props"]["pageProps"]["mfServerSideData"]
    except (KeyError, TypeError) as e:
        raise ValueError("unexpected page structure: no mfServerSideData") from e
    if not isinstance(m, dict) or not m:
        raise ValueError("empty mfServerSideData")

    fund_house = clean_text(m.get("fund_house"))
    if fund_house != EXPECTED_AMC:
        raise ValueError(f"fund_house is {fund_house!r}, expected {EXPECTED_AMC!r}")

    ratio, as_on = latest_expense(m.get("historic_fund_expense"))
    if ratio is None:
        ratio = parse_float(m.get("expense_ratio"))

    lumpsum_allowed = m.get("lumpsum_allowed")
    sip_allowed = m.get("sip_allowed")

    return SchemeFacts(
        scheme_id=scheme_id,
        scheme_name=clean_text(m.get("scheme_name")) or "",
        amc=EXPECTED_AMC,
        plan_type=clean_text(m.get("plan_type")) or "",
        category=clean_text(m.get("category")) or "",
        sub_category=clean_text(m.get("sub_category")) or "",
        expense_ratio_pct=ratio,
        expense_ratio_as_on=as_on,
        exit_load=clean_text(m.get("exit_load")),
        min_sip=parse_amount(m.get("min_sip_investment")) if sip_allowed is not False else None,
        min_lumpsum=parse_amount(m.get("min_investment_amount")) if lumpsum_allowed is not False else None,
        sip_allowed=sip_allowed if isinstance(sip_allowed, bool) else None,
        lumpsum_allowed=lumpsum_allowed if isinstance(lumpsum_allowed, bool) else None,
        lock_in=format_lock_in(m.get("lock_in")),
        riskometer=current_riskometer(m),
        benchmark=clean_text(m.get("benchmark_name")) or clean_text(m.get("benchmark")),
        fund_managers=fund_managers(m),
        launch_date=parse_launch_date(m.get("launch_date")),
        stamp_duty=clean_text(m.get("stamp_duty")),
        objective=clean_text(m.get("description")),
        official_links=official_links(m),
        source_url=source_url,
        fetched_at=fetched_at,
    )


# `form` is deliberately not stripped: ASP.NET pages (e.g. KFintech) wrap the
# whole page in one <form>. Only the form controls themselves are removed.
_STRIP_SELECTORS = (
    "script", "style", "noscript", "template", "svg", "iframe", "canvas", "video", "audio",
    "nav", "header", "footer", "button", "select", "input", "textarea", "option",
    "[aria-hidden=true]", "[class*=cookie]", "[id*=cookie]", "[class*=Cookie]", "[id*=Cookie]",
)
_HEADINGS = ("h1", "h2", "h3", "h4")
_BLOCKS = (
    "p, div, li, ul, ol, dl, dt, dd, tr, td, th, table, section, article, aside, "
    "blockquote, pre, br, hr, h5, h6, label, figcaption"
)
_BLOCK_MARK = " "   # paragraph separator: marks block boundaries during extraction


def decode_html(raw: bytes) -> str:
    """Decode page bytes: UTF-8 first, then Windows-1252 as a fallback."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def extract_visible_text(html: str) -> tuple[str, str]:
    """Return (title, main visible text).

    One line per block element; line breaks inside the HTML source are treated
    as spaces so sentences are not split. Headings are marked with '## '.
    """
    tree = HTMLParser(html)
    title_node = tree.css_first("title")
    title = clean_text(title_node.text()) if title_node else None

    root = tree.css_first("main") or tree.body
    if root is None:
        return title or "", ""
    for sel in _STRIP_SELECTORS:
        for node in root.css(sel):
            node.decompose()
    for tag in _HEADINGS:
        for node in root.css(tag):
            heading = clean_text(node.text(separator=" "))
            if heading:
                node.replace_with(f"{_BLOCK_MARK}## {heading}{_BLOCK_MARK}")
            else:
                node.decompose()
    for node in root.css(_BLOCKS):
        node.insert_after(_BLOCK_MARK)

    # Not `\s`: it would also match the U+2029 block marker.
    flat = re.sub(r"[ \t\r\n\f\v  ]+", " ", root.text(separator=""))
    text = _clean_multiline(flat.replace(_BLOCK_MARK, "\n"))
    return title or "", text


def normalize_process_page(html: str, doc_id: str, source_url: str, fetched_at: datetime) -> ProcessDoc:
    title, text = extract_visible_text(html)
    plain = re.sub(r"^## ", "", text, flags=re.MULTILINE)
    if len(plain) < MIN_PROCESS_TEXT_CHARS:
        raise ValueError(
            f"only {len(plain)} characters of visible text (min {MIN_PROCESS_TEXT_CHARS}); "
            "page is likely rendered by JavaScript - consider mode: curated"
        )
    return ProcessDoc(doc_id=doc_id, title=title or doc_id, text=text,
                      source_url=source_url, fetched_at=fetched_at, origin="scrape")


_FRONT_MATTER_RE = re.compile(r"\A---\s*\n(?P<meta>.*?)\n---\s*\n(?P<body>.*)\Z", re.DOTALL)


def load_curated_doc(path: Path, doc_id: str, allowed_url: str) -> ProcessDoc:
    """Load data/curated/<id>.md (YAML front matter: source_url, title, reviewed_on)."""
    raw = path.read_text(encoding="utf-8")
    m = _FRONT_MATTER_RE.match(raw)
    if not m:
        raise ValueError(f"{path.name}: missing YAML front matter")
    meta = yaml.safe_load(m.group("meta")) or {}
    source_url = str(meta.get("source_url") or "")
    if source_url.rstrip("/") != allowed_url.rstrip("/"):
        raise ValueError(
            f"{path.name}: source_url {source_url!r} does not match sources.yaml ({allowed_url})"
        )
    reviewed = meta.get("reviewed_on")
    reviewed_on = reviewed if isinstance(reviewed, date) else parse_launch_date(reviewed)
    if reviewed_on is None:
        raise ValueError(f"{path.name}: reviewed_on must be a YYYY-MM-DD date")
    text = _clean_multiline(re.sub(r"^#{1,6}\s+", "## ", m.group("body"), flags=re.MULTILINE))
    return ProcessDoc(
        doc_id=doc_id,
        title=clean_text(meta.get("title")) or doc_id,
        text=text,
        source_url=source_url,
        fetched_at=datetime(reviewed_on.year, reviewed_on.month, reviewed_on.day, tzinfo=UTC),
        origin="curated",
    )


# --------------------------------------------------------------------------- #
# Persistence and diffing
# --------------------------------------------------------------------------- #
def to_json(record: BaseModel) -> str:
    return json.dumps(record.model_dump(mode="json"), indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def diff_records(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, list[Any]]:
    """Field -> [old, new] for every changed field (ignores fetched_at)."""
    if old is None:
        return {}
    return {
        k: [old.get(k), new.get(k)]
        for k in sorted(set(old) | set(new))
        if k not in DIFF_IGNORE and old.get(k) != new.get(k)
    }


@dataclass
class NormalizeSummary:
    run_date: str
    written: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    kept_previous: list[dict[str, str]] = field(default_factory=list)   # stale or failed, old record kept
    missing: list[dict[str, str]] = field(default_factory=list)         # stale or failed, nothing to keep
    changes: dict[str, dict[str, list[Any]]] = field(default_factory=dict)


def _save(record: BaseModel, record_id: str, processed_dir: Path, summary: NormalizeSummary) -> None:
    path = processed_dir / f"{record_id}.json"
    new_text = to_json(record)
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    changes = diff_records(old, json.loads(new_text))
    if changes:
        summary.changes[record_id] = changes
        for k, (a, b) in changes.items():
            log.info("changed %s.%s: %r -> %r", record_id, k, a, b)
    if old is not None and path.read_text(encoding="utf-8") == new_text:
        summary.unchanged.append(record_id)
        return
    # Same facts, re-fetched on the same UTC day: keep the old record, so re-running the
    # pipeline on one day changes no files (Task 6.1). On a new day fetched_at moves forward,
    # which keeps the "Last updated from sources" footer honest.
    if old is not None and not changes and str(old.get("fetched_at", ""))[:10] == str(
            json.loads(new_text).get("fetched_at", ""))[:10]:
        summary.unchanged.append(record_id)
        return
    path.write_text(new_text, encoding="utf-8")
    summary.written.append(record_id)


def _keep_previous(record_id: str, reason: str, processed_dir: Path, summary: NormalizeSummary) -> None:
    if (processed_dir / f"{record_id}.json").exists():
        summary.kept_previous.append({"id": record_id, "reason": reason})
        log.warning("KEPT PREVIOUS %-26s %s", record_id, reason)
    else:
        summary.missing.append({"id": record_id, "reason": reason})
        log.warning("MISSING       %-26s %s", record_id, reason)


def _read_raw(raw_dir: Path, record_id: str) -> tuple[str, dict[str, Any]] | str:
    """Return (html, meta) or an error string."""
    meta_path = raw_dir / f"{record_id}.meta.json"
    html_path = raw_dir / f"{record_id}.html"
    if not meta_path.exists():
        return "not fetched in this run"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not meta.get("ok") or not html_path.exists():
        return f"stale: {meta.get('error') or 'fetch failed'}"
    return decode_html(html_path.read_bytes()), meta


def _fetched_at(meta: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(meta["fetched_at"]).replace("Z", "+00:00"))


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #
def latest_run_date(raw_root: Path) -> str | None:
    dates = sorted(
        p.name for p in raw_root.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
    )
    return dates[-1] if dates else None


def run_normalize(
    run_date: str | None = None,
    only: list[str] | None = None,
    *,
    registry: dict[str, Any] | None = None,
    data_dir: Path | None = None,
) -> NormalizeSummary:
    registry = registry if registry is not None else load_sources()
    data_dir = data_dir or DATA_DIR
    raw_root, processed_dir, curated_dir = data_dir / "raw", data_dir / "processed", data_dir / "curated"
    processed_dir.mkdir(parents=True, exist_ok=True)

    run_date = run_date or latest_run_date(raw_root)
    if run_date is None:
        raise FileNotFoundError(f"no raw run folders in {raw_root}; run pipeline.scrape first")
    raw_dir = raw_root / run_date
    summary = NormalizeSummary(run_date=run_date)
    only_set = set(only) if only else None

    # Scheme pages: pinned + discovered in this run
    schemes = [(s["id"], s["url"]) for s in registry.get("schemes", [])]
    discovered_path = raw_dir / "discovered.json"
    if discovered_path.exists():
        pinned = {sid for sid, _ in schemes}
        schemes += [(d["id"], d["url"]) for d in json.loads(discovered_path.read_text(encoding="utf-8"))
                    if d["id"] not in pinned]

    for scheme_id, url in schemes:
        if only_set and scheme_id not in only_set:
            continue
        raw = _read_raw(raw_dir, scheme_id)
        if isinstance(raw, str):
            _keep_previous(scheme_id, raw, processed_dir, summary)
            continue
        html, meta = raw
        try:
            record = normalize_scheme(html, scheme_id, url, _fetched_at(meta))
        except (ValueError, ValidationError) as e:
            _keep_previous(scheme_id, f"invalid: {e}".splitlines()[0], processed_dir, summary)
            continue
        _save(record, scheme_id, processed_dir, summary)

    # Process documents
    for doc in registry.get("process_docs", []):
        doc_id, url, mode = doc["id"], doc["url"], doc.get("mode", "scrape")
        if only_set and doc_id not in only_set:
            continue
        try:
            if mode == "curated":
                path = curated_dir / f"{doc_id}.md"
                if not path.exists():
                    _keep_previous(doc_id, f"curated file {path.name} not found", processed_dir, summary)
                    continue
                record = load_curated_doc(path, doc_id, url)
            else:
                raw = _read_raw(raw_dir, doc_id)
                if isinstance(raw, str):
                    _keep_previous(doc_id, raw, processed_dir, summary)
                    continue
                html, meta = raw
                record = normalize_process_page(html, doc_id, url, _fetched_at(meta))
        except (ValueError, ValidationError) as e:
            _keep_previous(doc_id, f"invalid: {e}".splitlines()[0], processed_dir, summary)
            continue
        _save(record, doc_id, processed_dir, summary)

    if raw_dir.exists():
        (raw_dir / "normalize_summary.json").write_text(
            json.dumps(asdict(summary), indent=2, ensure_ascii=False, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize raw pages into data/processed/*.json")
    parser.add_argument("--date", help="raw run folder to read (default: latest)")
    parser.add_argument("--only", nargs="+", metavar="ID", help="normalize only these ids")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")

    summary = run_normalize(args.date, args.only)
    print(
        f"\nrun {summary.run_date}: {len(summary.written)} written, {len(summary.unchanged)} unchanged, "
        f"{len(summary.kept_previous)} kept previous, {len(summary.missing)} missing, "
        f"{len(summary.changes)} with changed facts"
    )
    for item in summary.kept_previous + summary.missing:
        print(f"  {item['id']}: {item['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
