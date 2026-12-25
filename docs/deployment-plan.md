# Deployment plan: FundFacts (Phase 12)

> Facts-only. No investment advice.

How the backend runs on **Railway** and the frontend on **Vercel**, with the daily GitHub Actions refresh (Phase 11) reaching production automatically. Architecture: `docs/architecture.md` §14.2.

```mermaid
flowchart LR
    U[Browser] -->|https://&lt;app&gt;.vercel.app| VC["Vercel<br/>static web/dist"]
    VC -->|"/api/* rewrite (server side)"| RW["Railway<br/>uvicorn app.main:app"]
    RW -->|LLM calls| GQ[Groq API]
    GH[(GitHub main)] -->|push: auto-deploy| VC
    GH -->|push: auto-deploy| RW
    GA["GitHub Actions<br/>ingest.yml 10:30 IST"] -->|"data: refresh corpus"| GH
```

---

## 1. Services

| | Railway (backend) | Vercel (frontend) |
|---|---|---|
| Source | GitHub repo, branch `main` | same repo, branch `main` |
| Root directory | repo root (`/`) | `web` |
| Config file | `railway.json` | `vercel.json` at the repo root (builds `web/`, serves `web/dist`), or `web/vercel.json` if Root Directory is set to `web`. The two are kept identical; a test checks this. |
| Builder | Railpack: Python version from `.python-version` (3.12); installs `requirements.txt` | Framework preset **Vite** |
| Build command | `python -m scripts.prefetch_model` (downloads the ~65 MB embedding model into the image and checks it matches `index/manifest.json`) | `npm ci` then `npm run build`. The build first runs `scripts/check-vercel.mjs`, which **fails the build while the `/api` rewrite still points at the placeholder domain**. |
| Start / output | `uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log` | `dist/` |
| Health check | `/api/health`, timeout 120 s | – |
| Restart | on failure, 3 retries | – |
| Redeploys on | every push to `main`, including the daily data commit | every push to `main` |
| State | none: index and data are in the image; threads live in the browser | none |

Access logs are off (`--no-access-log`) because uvicorn's access log records client IPs. The app's own JSON request log has no IP and no raw PII.

## 2. Environment variables

**Railway** (Service → Variables). `GROQ_API_KEY` exists **only here**, never in git or Vercel.

| Variable | Value | Notes |
|---|---|---|
| `GROQ_API_KEY` | your Groq key | **Secret.** Rotate the key that was pasted in chat during development before using it here. |
| `CORS_ORIGINS` | `["https://<app>.vercel.app"]` | JSON list. Only needed for direct browser calls; normal traffic goes through the Vercel rewrite (same origin). |
| `CORS_ORIGIN_REGEX` | optional, e.g. `https://fundfacts-[a-z0-9-]+\.vercel\.app` | Lets Vercel preview URLs call the API directly. |
| `TRUST_FORWARDED_FOR` | `true` (default) | The per-IP chat limit uses the first `X-Forwarded-For` entry, which Vercel sets to the real client IP. |
| `LOG_LEVEL` / `LOG_JSON` | `INFO` / `true` (defaults) | JSON logs show in Railway → Deployments → Logs. |
| Others | defaults from `config/settings.py` | Model, budgets, retrieval, cache: see README §4. Leave `EMBED_MODEL` unchanged; it must match the index. |

Railway sets `PORT` itself.

**Vercel:** none needed. `VITE_API_BASE` defaults to `/api`, which the rewrite forwards to Railway.

**GitHub Actions:** none. Ingestion reads public pages only; `GITHUB_TOKEN` pushes the data commit.

## 3. First deployment (step by step)

0. **Push the code to GitHub** (`main`) at https://github.com/YashKTJadhav1999/FundFact----Milestone-2, with `.github/workflows/ci.yml` and `ingest.yml`. Check the CI workflow is green.
1. **Railway: create the backend.**
   1. New Project → Deploy from GitHub repo → choose the repo.
   2. Service → Settings → **Root Directory**: leave empty (the repo root).
   3. `railway.json` at the root is picked up automatically, so the build, start command and health check come from the file.
   4. Variables: add `GROQ_API_KEY` (and `CORS_ORIGINS` after step 2).
   5. Settings → Networking → **Generate Domain**, for example `fundfacts-api-production.up.railway.app`.
   6. Deploy, and wait for the health check to pass. The build log should show `model BAAI/bge-small-en-v1.5 ready …`.
   7. Check it: `python -m scripts.smoke_test https://<railway-domain>` gives 10/10 (no frontend page on Railway).
2. **Point the frontend at Railway.**
   1. In `web/vercel.json`, replace `RAILWAY-DOMAIN.up.railway.app` with the domain from step 1.5.
   2. Commit and push.
3. **Vercel: create the frontend.**
   1. Add New → Project → import the repo.
   2. **Root Directory** `web`, Framework **Vite**. Build and output come from `vercel.json`.
   3. Deploy. The build log shows `API rewrite -> https://<railway-domain>/api/:path*`.
   4. Note the production URL `https://<app>.vercel.app`.
4. **CORS:** set `CORS_ORIGINS=["https://<app>.vercel.app"]` on Railway. Railway redeploys automatically.
5. **Smoke test** (section 5).

**Separate repo:** FundFacts has its own repository, so daily data commits never redeploy the Milestone 1 projects.

## 4. Domains

| What | URL |
|---|---|
| Public app | `https://<app>.vercel.app` (Vercel → Domains to add a custom domain) |
| API, via the app | `https://<app>.vercel.app/api/...` (rewrite) |
| API, direct | `https://<railway-domain>/api/health`, `/docs` |

Keep using the `/api` rewrite from the browser. It avoids CORS, and keeps the Railway domain out of the frontend bundle.

## 5. Post-deploy smoke test (Task 12.5)

```bash
python -m scripts.smoke_test https://<app>.vercel.app
```

It checks, through the real rewrite:
- the page loads;
- `/api/health` is `ok` with the LLM configured and no stale sources;
- `/api/meta` has the disclaimer, 3 examples and 8 schemes;
- the 3 example questions are answered within the format rules (≤ 3 sentences, one allow-listed link, footer);
- an advisory question is refused and a PII question is blocked.

It uses at most 1 LLM call. Then, in a browser:
- the disclaimer is visible in the header and footer;
- source links open the official page in a new tab;
- the threads sidebar and the Day / Night toggle work. Steps 1–20 of `docs/manual-test-checklist.md` cover this.

**Daily refresh reaches production.** After the next 10:30 IST ingestion run that changes data:
1. GitHub shows a `data: refresh corpus <date>` commit.
2. Railway starts a new deployment for that commit.
3. `GET /api/health` → `index.run_date`, and the UI's "Data freshness" card, show the new date.

## 6. Rollback

| Problem | Action |
|---|---|
| Bad backend deploy | Railway → Deployments → previous successful deployment → **Redeploy** (instant). Then fix forward with a commit. |
| Bad frontend deploy | Vercel → Deployments → previous → **Promote to Production** (instant). |
| Bad data commit | `git revert <data commit>` and push. Railway redeploys with the previous index. To stop the schedule meanwhile: Actions → "Daily ingestion" → **Disable workflow**. |
| Groq key leaked or quota exhausted | Rotate the key in the Groq console, then update `GROQ_API_KEY` on Railway (it redeploys). While Groq is unavailable the app keeps working: fact lookups and refusals need no LLM, and open questions get extractive answers. |
| Railway down | The frontend still loads, and chat shows "Couldn't reach the server" with Retry. No data is lost: the service has no state. |

## 7. Security checklist

- [ ] `GROQ_API_KEY` set only on Railway. Verified 2026-12-26: `git grep --untracked` finds no key in any file git would push, and `.env` is gitignored.
- [ ] The key used in production is a new one, not the one shared during development.
- [ ] Vercel sends `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options: DENY` and `Permissions-Policy` (`vercel.json`).
- [ ] The API returns JSON errors only (no stack traces), has a per-IP chat limit of 10/min and no access log. PII is never logged or stored.
- [ ] No HDFC, Groww or bank branding anywhere; the disclaimer is always visible.

## 8. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Vercel shows **404 NOT_FOUND** although the deployment "succeeded" (seen 2026-12-26) | The project's Root Directory was the repo root, so Vercel built the Python backend and served no `index.html`. **Fix:** the root-level `vercel.json` now builds `web/` and serves `web/dist`. Setting Root Directory to `web` in Vercel also works; `web/vercel.json` is then used. |
| Vercel build fails: "set the /api rewrite destination to your Railway domain" | `web/vercel.json` still has the `RAILWAY-DOMAIN` placeholder. Put the real Railway domain in both `vercel.json` files. |
| Chat shows "Couldn't reach the server" on the deployed site | The Railway service is down or the rewrite domain is wrong. Check `https://<railway-domain>/api/health`. |
| Open questions always start with "I can't give a specific answer right now…" | `GROQ_API_KEY` is not set on Railway (`/api/health` → `llm.configured: false`), or Groq is rate-limiting. |
| `*-<team>.vercel.app` URLs ask for a Vercel login | Vercel Deployment Protection covers preview and team URLs. The production domain `https://<project>.vercel.app` is public. |
