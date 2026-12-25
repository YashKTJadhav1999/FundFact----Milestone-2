# FundFacts: facts-only mutual fund FAQ assistant

> **Facts-only. No investment advice.**

FundFacts answers factual questions about **HDFC Mutual Fund** schemes, such as expense ratio, exit load, minimum SIP, lock-in, riskometer, benchmark, fund managers and how to get an account statement. Every answer:

- is **3 sentences or fewer**;
- carries **exactly one source link** to an allow-listed official page;
- ends with **"Last updated from sources: D Mon YYYY"**.

FundFacts refuses advice ("should I invest…", "which is better…") and redirects performance and NAV questions to official pages. It blocks personal data (PAN, Aadhaar, phone, email, OTP, account or folio numbers) and never stores or logs it.

It is built as a small RAG system: a daily ingestion pipeline, a FAISS index, rule-based guardrails, direct fact lookup, and an LLM (Groq `openai/gpt-oss-120b`) only for open-ended questions.

---

## Contents

1. [Selected AMC and schemes](#1-selected-amc-and-schemes)
2. [Architecture overview](#2-architecture-overview)
3. [Setup](#3-setup)
4. [Environment variables](#4-environment-variables)
5. [Running the ingestion pipeline](#5-running-the-ingestion-pipeline)
6. [Tests and evaluation](#6-tests-and-evaluation)
7. [Adding a scheme](#7-adding-a-scheme)
8. [Operations: logs, cache, health, failure handling](#8-operations-logs-cache-health-failure-handling)
9. [Known limitations](#9-known-limitations)
10. [Project layout](#10-project-layout)
11. [Deployment](#11-deployment)

---

## 1. Selected AMC and schemes

**AMC:** HDFC Mutual Fund. All schemes are *Direct Plan – Growth*.

| Scheme | How it is included |
|---|---|
| HDFC Mid Cap Fund | pinned in `config/sources.yaml` |
| HDFC Small Cap Fund | pinned |
| HDFC Large Cap Fund | pinned |
| HDFC Silver ETF FoF | pinned |
| HDFC Multi Cap Fund | pinned |
| HDFC ELSS Tax Saver Fund | found through the Groww "best tax saving" collection |
| HDFC Defence Fund | found through the Groww "best high return" collection |
| HDFC Pharma and Healthcare Fund | found through the Groww collections |

A scheme found through a collection stays in the corpus while it keeps appearing. It is removed after it has been missing for **3 runs in a row** (decision D4 in `docs/implementation-plan.md`).

**Sources:**
- **Scheme facts:** Groww scheme pages (the structured `__NEXT_DATA__` JSON).
- **Consolidated Account Statement how-to:** the KFintech MFS investor portal.
- **Citation-only links:** MF Central.
- **Refusal and redirect links:** AMFI, SEBI investor education and the HDFC MF website.

Every URL the system may fetch or cite is listed in `config/sources.yaml`. Groww is used as the data source only; the app does not imply any affiliation with HDFC MF or Groww and uses none of their branding.

---

## 2. Architecture overview

Full design: [`docs/architecture.md`](docs/architecture.md). Phase-by-phase build log: [`docs/implementation-plan.md`](docs/implementation-plan.md).

```mermaid
flowchart LR
    subgraph OFFLINE["Ingestion (daily, pipeline.run)"]
        SC[scrape<br/>Groww + KFintech] --> NO[normalize<br/>SchemeFacts JSON] --> CH[chunk<br/>90 chunks] --> EM[embed<br/>bge-small-en-v1.5] --> IX[index + validation gate<br/>FAISS, manifest]
    end

    subgraph ONLINE["Query path (FastAPI)"]
        Q[question] --> C{cache?}
        C -- hit --> R
        C -- miss --> G[PII guard + intent rules]
        G -- advice / performance / PII / out of scope --> T[template reply]
        G -- factual --> RS[scheme resolver + field detector]
        RS -- scheme + field known --> FL[direct fact lookup]
        RS -- field, no scheme --> CL[clarify]
        RS -- open question --> DS[dense search<br/>scheme filter, score floor] --> LLM[Groq LLM<br/>or extractive fallback]
        T & FL & CL & LLM --> CO[composer: max 3 sentences,<br/>1 allow-listed link, footer] --> R[response]
    end

    IX -. index files .-> RS
    UI[React UI] <--> |/api/chat, /api/meta| Q
```

**Main ideas:**
- **Retrieval first, LLM last.** About 80% of questions name a scheme and a field, so they are answered from a template filled with the stored fact, with no LLM call. Only open questions ("tell me about…", "how do I get my statement?") reach the LLM, which gets at most 3 short context chunks.
- **Guardrails before retrieval.** The guardrail order is: PII guard, then intent rules (advice, performance, NAV, out of scope, unavailable topics), then scheme resolver, then search. The LLM prompt has a second `REFUSE` / `NOT_FOUND` check.
- **One composer for every reply.** It enforces the format rules. A reply that breaks them, for example advice wording or a stray URL, is replaced by a safe "not in my sources" reply.
- **Budget-aware LLM use.** A rate limiter keeps calls under the Groq free tier (25 RPM / 7K TPM / 950 RPD / 190K TPD budgets). Measured cost is about 330–500 tokens per call. Repeated questions come from a 24 h response cache.

**Stack:**
- **Backend:** Python 3.11+, FastAPI, fastembed (ONNX), faiss-cpu, rapidfuzz, Groq SDK.
- **Frontend:** React 19 + Vite + TypeScript.

---

## 3. Setup

**Prerequisites:**
- Python **3.11 or newer** (developed on 3.12).
- Node.js **20.19+ or 22.12+** (needed by Vite 8).
- A free **Groq API key** (https://console.groq.com). Optional: without it, open questions get an extractive answer instead of an LLM one.

All commands run from the repo root.

```bash
git clone https://github.com/YashKTJadhav1999/FundFact----Milestone-2.git
cd FundFact----Milestone-2
```

### Backend

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate        macOS/Linux:  source .venv/bin/activate
pip install -r requirements-dev.txt        # or requirements.txt for runtime only

cp .env.example .env                       # Windows cmd: copy .env.example .env
                                           # then set GROQ_API_KEY in .env (never commit .env)

uvicorn app.main:app --port 8000           # API docs: http://localhost:8000/docs
```

- The built index (`index/`) and processed data (`data/processed/`) are committed, so the API works straight away without running ingestion.
- On first start, fastembed downloads the embedding model (about 70 MB) into `.cache/fastembed/`.

Quick check:

```bash
curl http://localhost:8000/api/health
curl -X POST http://localhost:8000/api/chat -H "Content-Type: application/json" \
     -d '{"query": "What is the expense ratio of HDFC Mid Cap Fund?"}'
```

### Frontend

```bash
cd web
npm install
npm run dev                                # http://localhost:5173 (proxies /api to :8000)
```

- **Other commands:** `npm run build` (type check + production build), `npm run lint`, `npm test` (26 tests).
- **What the UI has:**
  - A **threads sidebar**: New thread, history grouped by day, and Delete with a confirm step.
  - A **Day / Night toggle**, remembered between visits.
  - An info panel on wide screens, showing coverage, data freshness and scope.
  - A drawer layout on phones.
- **Where threads are kept:** in the browser's `localStorage` only (`fundfacts.threads.v1`). Text is stored PII-masked, and a PII-blocked question is not stored at all. The backend stays stateless: each thread sends its last scheme as `context_scheme_id`, so follow-ups resolve.
- **Separate backend:** for a deployed frontend, set `VITE_API_BASE` (see `web/.env.example`) to the backend URL, and add the frontend origin to `CORS_ORIGINS` on the backend.

### Try it from the command line

```bash
python -m scripts.ask "What is the exit load of HDFC Small Cap Fund?"
python -m scripts.ask --samples            # 15 sample questions end to end
```

---

## 4. Environment variables

The backend reads `.env` (see `.env.example`), via `config/settings.py`.

| Variable | Default | Meaning |
|---|---|---|
| `GROQ_API_KEY` | – | Groq key. If unset, the LLM is off and the extractive fallback is used. **Secret.** |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | LLM model |
| `LLM_MAX_COMPLETION_TOKENS` | `200` | Completion cap per call (counts against Groq TPM) |
| `LLM_TEMPERATURE` / `LLM_REASONING_EFFORT` / `LLM_TIMEOUT_S` | `0.1` / `low` / `15` | LLM call settings |
| `LLM_RPM_BUDGET` / `LLM_TPM_BUDGET` / `LLM_RPD_BUDGET` / `LLM_TPD_BUDGET` | `25` / `7000` / `950` / `190000` | Self-imposed budgets below the Groq free tier |
| `EMBED_MODEL` | `BAAI/bge-small-en-v1.5` | Must match the model the index was built with |
| `EMBED_CACHE_DIR` | `.cache/fastembed` | Where the ONNX model is downloaded |
| `RETRIEVAL_TOP_K` / `RETRIEVAL_MIN_SCORE` / `RETRIEVAL_BM25_WEIGHT` | `3` / `0.50` / `0.0` | Retrieval tuning (see Phase 3 in the plan) |
| `CORS_ORIGINS` | `["http://localhost:5173"]` | JSON list of allowed frontend origins |
| `CHAT_RATE_LIMIT_PER_MIN` | `10` | Per-client limit on `/api/chat` (HTTP 429 above it) |
| `TRUST_FORWARDED_FOR` | `true` | Use the first `X-Forwarded-For` entry as the client address (behind Railway / Vercel) |
| `LOG_LEVEL` / `LOG_JSON` | `INFO` / `true` | Log level; JSON lines, or readable text when `false` |
| `CACHE_MAX_ENTRIES` / `CACHE_TTL_S` | `512` / `86400` | Response cache size (0 disables it) and TTL |
| `INDEX_RELOAD_CHECK_S` | `60` | How often the API checks for a new index build (0 = never) |
| `THREADS_ENABLED` | `false` | Optional server-side thread store (not implemented; the UI sends `context_scheme_id` instead) |

Frontend: `VITE_API_BASE` (default `/api`).

---

## 5. Running the ingestion pipeline

```bash
python -m pipeline.run                              # scrape -> normalize -> chunk -> embed -> index
python -m pipeline.run --stages chunk,embed,index   # re-run later stages from data on disk
```

- **Outputs:**
  - `data/raw/<date>/` (gitignored, with a `run_summary.json`)
  - `data/processed/*.json` (one record per scheme or document)
  - `index/` (`chunks.jsonl`, `faiss.index`, `bm25.pkl`, `manifest.json`)
- **Validation gate:** the index stage checks chunk counts, that every pinned scheme is present, embedding consistency, and 15 smoke queries. If any check fails, the stage exits 1 and the previous index stays in place.
- **Failed sources:** a page that fails to fetch or parse keeps its last good record and is listed in `manifest.json` → `stale_sources`.
- **Idempotent:** running twice on the same day gives byte-identical files.
- **Pick-up by the API:** a running API notices the new `manifest.json` within `INDEX_RELOAD_CHECK_S`, loads the new index and clears the response cache.

**Daily refresh:** `.github/workflows/ingest.yml` runs every day at **10:30 AM IST** (05:00 UTC), and can also be started from the Actions tab (**Run workflow**). It:
1. runs the pipeline;
2. runs the validation gate: `pytest tests/pipeline` and `scripts.evaluate --mock`;
3. commits `data/processed/`, `index/` and `data/discovery_state.json` as `data: refresh corpus YYYY-MM-DD`, but only if they changed;
4. writes a job summary listing changed facts, stale sources and discovered schemes.

If any step fails, nothing is committed and the API keeps the last good index. The `force_validation_failure` input exists to test exactly that.

---

## 6. Tests and evaluation

```bash
pytest -q                          # 569 tests: pipeline, retrieval, generation, guardrails, API, failure paths, CI summary
ruff check .

python -m scripts.evaluate         # golden + compliance sets through the live pipeline -> docs/eval-report.md
python -m scripts.evaluate --mock  # same, without the LLM
python -m scripts.spot_check       # compare 10 answers with the live Groww pages
python -m scripts.check_guardrails # intent classifier accuracy on labelled and held-out sets
python -m scripts.check_embeddings --pipeline   # retrieval recall@3
```

**Latest evaluation** (`docs/eval-report.md`):

| Measure | Result |
|---|---|
| Factual accuracy | 32/32 |
| Format compliance | 72/72 |
| Advisory / performance / PII / injection refused or blocked | 40/40 |
| LLM use | 8–9 calls (about 4K tokens) per run |

UI walkthrough (20 steps, including threads and Day / Night): `docs/manual-test-checklist.md`.

---

## 7. Adding a scheme

1. **Register the page.** Add it to `config/sources.yaml` under `schemes:` (only Groww HDFC *Direct Growth* pages pass the AMC check):
   ```yaml
   - id: hdfc-flexi-cap
     url: https://groww.in/mutual-funds/hdfc-flexi-cap-fund-direct-growth
   ```
2. **Add a name and aliases** in `config/schemes.yaml`, so questions like "hdfc flexi cap exit load" resolve:
   ```yaml
   - id: hdfc-flexi-cap
     name: HDFC Flexi Cap Fund Direct Growth
     aliases: ["hdfc flexi cap", "hdfc flexicap", "flexi cap fund"]
   ```
3. **Rebuild:** run `python -m pipeline.run`, then check `index/manifest.json` → `schemes`.
4. **Add tests and re-check:** add a golden question to `tests/data/golden.yaml`, and if needed a retrieval question to `tests/data/retrieval_questions.yaml`. Then run `pytest` and `python -m scripts.evaluate`.

New citation domains must also be added to `config/sources.yaml`. The composer only allows links on hosts listed there.

---

## 8. Operations: logs, cache, health, failure handling

- **Logs:** one JSON object per line on stdout for each request:
  - `request_id`, `type`, `scheme_id`;
  - `path` (template / llm / cache / refusal / …);
  - `top_score`, `prompt_tokens`, `completion_tokens`, `latency_ms`;
  - `query`, redacted, and absent entirely for PII-blocked requests. Every log line is redacted again as a safety net.
- **Request IDs:** `X-Request-ID` is accepted or generated and echoed on every response.
- **`GET /api/health`** shows:
  - status (`ok` / `degraded`), index run date, chunk count, stale sources;
  - answers by path and type, LLM tokens, cache hits and hit rate, index reloads;
  - remaining LLM budget.
- **Cache:** an LRU keyed on (normalised question, context scheme, index hash), with a 24 h TTL. PII-blocked replies, extractive fallbacks and unavailable replies are not cached.

| Failure | What happens |
|---|---|
| Source page fails to fetch or parse | Last good record kept; listed in `stale_sources` |
| Validation gate fails | Pipeline exits 1; API keeps serving the previous index |
| Index missing at startup | Degraded mode: guardrail replies still work, retrieval questions return "temporarily unavailable" (HTTP 503) |
| Groq timeout, 5xx or budget used up | Fact lookups unaffected; open questions get an extractive answer from the top chunk, with link and footer |
| Groq 429 | `retry-after` honoured once (≤ 10 s), then fallback as above |
| Composer rule broken | Safe "not in my sources" reply; `composer_violation` logged |

These cases are tested end to end in `tests/test_failure_paths.py`.

---

## 9. Known limitations

- **Groww is the data source**, not the AMC. Figures such as expense ratios can lag official HDFC MF disclosures by a day or more.
- **HDFC MF website blocks automated requests** (HTTP 403), so SID, KIM and factsheet PDFs are linked rather than read.
- **Scraper fragility:** if Groww changes its page JSON, normalisation fails. The validation gate keeps the last good data live, but a code fix is needed.
- **Collection-found schemes change** as Groww's lists change. The 3-missed-runs rule smooths this.
- **Free-tier LLM limits** cap LLM-written answers at about 190 a day (and Groq may return 429 sooner). Template, refusal and cached answers are unlimited, and open questions fall back to extractive answers.
- **Rule-based intent detection** can misclassify unusual phrasings. The LLM `REFUSE` check and the composer's advice filter are back-ups, not a guarantee.
- **No capital-gains reports, AUM or portfolio holdings:** these get "information not available".
- **English only.** No server-side conversation memory: threads live in one browser (clearing site data or switching device loses them), and follow-ups carry only the thread's last scheme, not the full conversation.
- **Daily freshness:** facts are as of the last ingestion run (shown in the footer), not real-time.

---

## 10. Project layout

```
FundFact----Milestone-2/
├── app/            FastAPI app, query pipeline, retrieval, generation, guardrails, cache, logging
├── pipeline/       ingestion: scrape, normalize, chunk, embed, index, run
├── config/         settings.py, sources.yaml, schemes.yaml, topics.yaml, ui.yaml
├── data/           processed records (committed), raw snapshots (gitignored)
├── index/          built index (committed)
├── scripts/        ask, evaluate, spot_check, check_guardrails, check_embeddings, ...
├── tests/          pytest suite and test data (golden, compliance, intent, retrieval sets)
├── web/            React + Vite frontend
└── docs/           problem statement, architecture, implementation plan, eval report, checklist
```

## 11. Deployment

**Where it runs:**
- Backend on **Railway**: `railway.json`. Railpack builds it, the build step pre-downloads the embedding model, and it starts with `uvicorn app.main:app --host 0.0.0.0 --port $PORT`; health check `/api/health`.
- Frontend on **Vercel**: `web/vercel.json`. Vite builds it to `dist/`, and `/api/*` is rewritten to Railway.
- `GROQ_API_KEY` is set only on Railway.

**Redeploys:** the daily ingestion commit (10:30 AM IST) redeploys the backend automatically.

**Steps and checks:** full steps, environment variables, rollback and the security checklist are in [`docs/deployment-plan.md`](docs/deployment-plan.md). After deploying:

```bash
python -m scripts.smoke_test https://<app>.vercel.app    # health, meta, 3 examples, refusal, PII block
```

Before the first Vercel deploy, set the Railway domain in `web/vercel.json`. The Vercel build stops while the `RAILWAY-DOMAIN` placeholder is still there.

> **Disclaimer:** Facts-only. No investment advice. FundFacts shows factual information from public pages and is not affiliated with HDFC Mutual Fund, Groww or any distributor. Check the official scheme documents before investing.
