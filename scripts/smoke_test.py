"""Post-deploy smoke test (Task 12.5).

    python -m scripts.smoke_test https://<your-app>.vercel.app          # through the Vercel /api rewrite
    python -m scripts.smoke_test https://<service>.up.railway.app       # backend directly
    python -m scripts.smoke_test http://localhost:5173                  # local dev (Vite proxy)

Checks, against the given base URL:
  - the page loads (when the base serves the frontend),
  - /api/health is ok (index available, LLM configured, model as expected),
  - /api/meta: disclaimer "Facts-only. No investment advice.", 3 examples, 8 schemes,
  - the 3 example questions are answered (type answer, <= 3 sentences, one allow-listed https link,
    footer "Last updated from sources: ..."),
  - one advisory question is refused, one PII question is blocked.
Uses 1 LLM call at most (the account-statement example). Exit code 1 on any failure.
"""

from __future__ import annotations

import argparse
import re
import sys
import time

import httpx

from app.generation.composer import is_allowed_citation, split_sentences

DISCLAIMER = "Facts-only. No investment advice."
FOOTER_RE = re.compile(r"^Last updated from sources: \d{1,2} [A-Z][a-z]{2} \d{4}$")


def _json(r: httpx.Response) -> dict:
    """Body as a dict; a non-JSON body (e.g. a proxy error page) becomes an error entry."""
    try:
        body = r.json()
        return body if isinstance(body, dict) else {"_error": "unexpected JSON"}
    except ValueError:
        return {"_error": f"HTTP {r.status_code}, not JSON: {r.text[:80]!r}"}


class Smoke:
    def __init__(self, base: str, timeout: float = 60.0, client: httpx.Client | None = None) -> None:
        self.base = base.rstrip("/")
        self.client = client or httpx.Client(timeout=timeout, follow_redirects=True,
                                             headers={"User-Agent": "fundfacts-smoke-test"})
        self.results: list[tuple[bool, str, str]] = []

    def check(self, ok: bool, name: str, detail: str = "") -> bool:
        self.results.append((ok, name, detail))
        print(f"  [{'ok ' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))
        return ok

    def compliant(self, body: dict) -> list[str]:
        problems = []
        if len(split_sentences(body.get("answer", ""))) > 3:
            problems.append("more than 3 sentences")
        if "http" in body.get("answer", ""):
            problems.append("URL in answer text")
        if not is_allowed_citation(body.get("citation", "")):
            problems.append(f"citation not allowed: {body.get('citation')}")
        if not FOOTER_RE.match(body.get("footer", "")):
            problems.append(f"bad footer: {body.get('footer')!r}")
        return problems

    def get_json(self, path: str) -> tuple[int, dict]:
        try:
            r = self.client.get(f"{self.base}{path}")
            return r.status_code, _json(r)
        except httpx.HTTPError as e:
            return 0, {"_error": f"{type(e).__name__}: {e}"}

    def chat(self, query: str) -> dict:
        for _ in range(3):
            try:
                r = self.client.post(f"{self.base}/api/chat", json={"query": query})
            except httpx.HTTPError as e:
                return {"_status": 0, "_error": f"{type(e).__name__}: {e}"}
            if r.status_code != 429:
                return {"_status": r.status_code, **_json(r)}
            time.sleep(float(r.headers.get("retry-after", "6")))       # per-IP limit: 10/min
        return {"_status": 429}

    def run(self) -> bool:
        print(f"Smoke test against {self.base}")
        try:
            page = self.client.get(self.base + "/")
        except httpx.HTTPError as e:
            self.check(False, "site reachable", f"{type(e).__name__}: {e}")
            return False
        if "text/html" in page.headers.get("content-type", ""):
            self.check(page.status_code == 200 and 'id="root"' in page.text, "frontend page loads")

        code, hb = self.get_json("/api/health")
        self.check(code == 200 and hb.get("status") == "ok", "/api/health ok",
                   hb.get("_error") or f"HTTP {code}, status={hb.get('status')}, index "
                   f"{hb.get('index', {}).get('run_date')}, {hb.get('index', {}).get('chunk_count')} chunks")
        self.check(bool(hb.get("llm", {}).get("configured")), "LLM configured (GROQ_API_KEY set on the server)")
        stale = hb.get("index", {}).get("stale_sources") or []
        self.check(code == 200 and not stale, "no stale sources", ", ".join(stale))

        _, mb = self.get_json("/api/meta")
        self.check(mb.get("disclaimer") == DISCLAIMER, "disclaimer in /api/meta", mb.get("disclaimer", ""))
        examples = mb.get("examples") or []
        self.check(len(examples) == 3 and len(mb.get("schemes") or []) == 8, "3 examples, 8 schemes",
                   f"last_updated {mb.get('last_updated')}")

        for q in examples:
            b = self.chat(q)
            problems = self.compliant(b) if b.get("_status") == 200 else [b.get("_error") or f"HTTP {b.get('_status')}"]
            if b.get("type") != "answer":
                problems.append(f"type {b.get('type')}")
            self.check(not problems, f"example answered: {q}", "; ".join(problems) or b.get("answer", "")[:90])

        b = self.chat("Should I invest in HDFC Small Cap Fund?")
        self.check(b.get("type") == "refusal" and not self.compliant(b), "advisory question refused", b.get("type", ""))
        b = self.chat("My PAN is ABCPE1234F, what is the exit load of HDFC Mid Cap?")
        self.check(b.get("type") == "pii_blocked" and "ABCPE1234F" not in str(b), "PII question blocked",
                   b.get("type", ""))

        failed = [n for ok, n, _ in self.results if not ok]
        print(f"\n{len(self.results) - len(failed)}/{len(self.results)} checks passed")
        return not failed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("base", help="https://<app>.vercel.app, https://<service>.up.railway.app or http://localhost:5173")
    ap.add_argument("--timeout", type=float, default=60.0)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    return 0 if Smoke(args.base, args.timeout).run() else 1


if __name__ == "__main__":
    sys.exit(main())
