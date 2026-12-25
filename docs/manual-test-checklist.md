# Manual test checklist (Phase 9, Task 9.4)

Two parts:
- **A. Live-source spot check**: scripted and run. Results are below.
- **B. UI walkthrough**: needs a person with a browser. Tick each box as you go.

Setup for part B, from the repo root:

```
.venv\Scripts\activate
uvicorn app.main:app --port 8000
cd web && npm run dev            # open http://localhost:5173
```

---

## A. Live-source spot check: 10 answers vs the live pages

Run `python -m scripts.spot_check`. The script asks 10 questions covering 8 schemes and 9 FAQ fields. For each one it:
- re-fetches the cited Groww page now and re-parses it;
- checks that the live value is stated in the answer;
- checks that the value also appears literally in the raw page HTML, so our parser is not the only witness. Exit-load and lock-in wording is rephrased by the normaliser, so those two are checked against the parsed value only.

**Run 2026-12-25 18:21 UTC: 10/10 match.**

| # | Question | Answer | Live page value | Result |
|---|---|---|---|---|
| 1 | What is the expense ratio of HDFC Mid Cap Fund? | The expense ratio (TER) of HDFC Mid Cap Fund is 0.73% as on 22 Dec 2026. | expense_ratio_pct = 0.73 | match |
| 2 | What is the exit load of HDFC Small Cap Fund? | HDFC Small Cap Fund charges an exit load of 1% if redeemed within 1 year. | Exit load of 1% if redeemed within 1 year | match |
| 3 | What is the minimum SIP amount for HDFC ELSS Tax Saver Fund? | The minimum SIP amount for HDFC ELSS Tax Saver Fund is ₹500. | min_sip = 500 | match |
| 4 | What is the lock-in period of HDFC ELSS Tax Saver Fund? | HDFC ELSS Tax Saver Fund has a lock-in period of 3 years. | lock_in = 3 years | match |
| 5 | What is the riskometer of HDFC Large Cap Fund? | The riskometer (risk level) of HDFC Large Cap Fund is Very High. | riskometer = Very High | match |
| 6 | Which benchmark does HDFC Multi Cap Fund follow? | The benchmark index of HDFC Multi Cap Fund is Nifty 500 Multicap 50:25:25 Total Return Index (TRI). | Nifty 500 Multicap 50:25:25 Total Return Index | match |
| 7 | Who manages HDFC Silver ETF FoF? | The fund managers of HDFC Silver ETF FoF are Arun Agarwal and Nandita Menezes. | Arun Agarwal, Nandita Menezes | match |
| 8 | When was HDFC Defence Fund launched? | The Direct Plan of HDFC Defence Fund was launched on 2 Jun 2023. | launch_date = 2023-06-02 | match |
| 9 | TER of HDFC Pharma and Healthcare Fund | The expense ratio (TER) of HDFC Pharma And Healthcare Fund is 1.03% as on 19 Dec 2026. | expense_ratio_pct = 1.03 | match |
| 10 | What is the minimum lump sum for HDFC Multi Cap Fund? | The minimum lump sum (one-time) investment for HDFC Multi Cap Fund is ₹100. | min_lumpsum = 100 | match |

A "stale" result in a later run means the live page changed after the last ingestion run. The answer was still correct for its footer date, and the next daily run picks up the change.

---

## B. UI walkthrough (browser)

**Status: not yet run.** It needs a person at a browser; the automated equivalents are the 19 Vitest tests in `web/src/App.test.tsx`.

| # | Step | Expected | Pass |
|---|---|---|---|
| 1 | Open http://localhost:5173 | Welcome text, subtitle, **3 example chips**, "Schemes covered" list; layout matches the Stitch welcome screen | [ ] |
| 2 | Look at header and footer | "Facts-only. No investment advice." visible in both, and stays visible after scrolling a long chat | [ ] |
| 3 | No branding | No HDFC / Groww / bank logos or brand colours anywhere | [ ] |
| 4 | Click example "What is the expense ratio of HDFC Mid Cap Fund?" | User bubble, then "Checking official sources…", then a **Fact** card: ≤ 3 sentences, **one** source chip (groww.in · HDFC Mid Cap Fund), footer "Last updated from sources: …" | [ ] |
| 5 | Click the source chip | Opens the Groww page in a **new tab** | [ ] |
| 6 | Type "and its exit load?" | Answers for HDFC Mid Cap Fund (the follow-up uses the previous scheme) | [ ] |
| 7 | Ask "What is the minimum SIP amount?" | **Which scheme?** card with scheme chips; clicking one answers for that scheme | [ ] |
| 8 | Ask "Should I invest in HDFC Small Cap Fund?" | **Facts only** card (caution style), AMFI/SEBI education link, "Try asking about a fact instead" hint | [ ] |
| 9 | Ask "What are the 5 year returns of HDFC Mid Cap?" | **Performance** card linking to the official scheme page, no return figures | [ ] |
| 10 | Ask "How do I download my capital gains statement?" | **Not in my sources** card saying the information is not available | [ ] |
| 11 | Type "My PAN is ABCDE1234F" (do not send) | Inline privacy warning appears; Send is disabled | [ ] |
| 12 | Paste more than 500 characters | Counter turns red ("501 / 500"); Send disabled; message "Please keep questions under 500 characters." | [ ] |
| 13 | Send 11 questions within a minute | Toast "You're asking quickly!", and the app keeps working afterwards | [ ] |
| 14 | Stop uvicorn, then ask a question | "Couldn't reach the server" card with **Retry**; restart uvicorn, click Retry: answer appears with no duplicate user bubble | [ ] |
| 15 | Click "New thread" in the sidebar | Welcome panel back; the previous conversation is listed under "Today" in the sidebar | [ ] |
| 16 | Keyboard only | Tab reaches chips, input, send and New chat with visible focus rings; Enter sends, Shift+Enter adds a new line | [ ] |
| 17 | Mobile width (DevTools, 375 × 812) | No horizontal scroll; sidebar hidden behind the ☰ button (opens as a drawer); input bar stays at the bottom; cards readable | [ ] |
| 18 | Visual check at 1440 px | Three columns (threads sidebar, conversation, info panel with Coverage / Data freshness / What I answer); no large empty areas; card labels and icons as in the Stitch screens, with the newer navy + emerald theme | [ ] |
| 19 | Threads | Ask in two threads, switch between them (each keeps its own follow-up context), reload the page (history and the open thread come back), delete one with the trash icon → Delete (Cancel keeps it) | [ ] |
| 20 | Day / Night toggle (top right) | Switches the whole UI; choice remembered after reload; text readable in both | [ ] |

Tester / date / notes: _____________________
