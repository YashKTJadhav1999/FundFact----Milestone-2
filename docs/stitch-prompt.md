# Stitch prompt: Facts-only Mutual Fund FAQ Assistant

Paste everything inside the box below into Stitch. It describes every screen and state the backend can produce (Arch §9, §11; response types from `app/generation/composer.py`).

---

```text
Design a clean, trustworthy web app called "FundFacts": a facts-only FAQ assistant that answers
questions about 8 HDFC Mutual Fund schemes using official public sources. It is an independent tool,
not an official HDFC or Groww product: do NOT use any bank, AMC or broker logos or brand colours.
Tone: calm, precise, compliance-first, like a well-designed government or banking help centre.
It never gives investment advice, and the UI must make that obvious at all times.

Design both DESKTOP (1440 px) and MOBILE (390 px) versions of every screen.

────────────────────────────────────────
VISUAL STYLE
────────────────────────────────────────
- Light theme first; also show a dark-theme version of the main conversation screen.
- Palette: deep navy primary (#1E3A5F) for header and primary actions, teal accent (#0F766E) for
  source links, warm amber (#B45309 on #FEF3C7) for refusal / caution states, soft red (#B91C1C on
  #FEE2E2) only for the PII warning, neutral slate greys for text, white / #F8FAFC surfaces.
  All text must meet WCAG AA contrast.
- Typography: Inter (or similar humanist sans). Body 16 px, line height 1.5. Numbers in answers
  (0.73%, ₹100, 3 years) use tabular figures.
- Rounded corners 12 px on cards and bubbles, 999 px on chips. Subtle 1 px borders, very light
  shadows. Generous whitespace. Max content width 760 px, centred on desktop.
- Icons: simple outline icons (shield-check for "facts only", link, info, alert-triangle, lock).

────────────────────────────────────────
LAYOUT (one single-page chat app)
────────────────────────────────────────
1. HEADER (sticky)
   - Left: product name "FundFacts" with a small shield-check icon, subtitle
     "HDFC Mutual Fund scheme facts from official sources".
   - Right: a persistent pill badge "Facts-only. No investment advice." (shield icon). This badge
     must be visible on every screen and state, including mobile (shorten to "Facts only · No advice"
     only if space requires, with the full text in a tooltip).
   - A small "New chat" text button that clears the conversation.

2. WELCOME PANEL (shown before the first message, centred)
   - Heading: "Hi! I answer factual questions about HDFC Mutual Fund schemes, using official sources."
   - One line below: "Ask about expense ratios, exit loads, minimum SIP, lock-in periods, riskometer,
     benchmarks, fund managers or how to get your account statement."
   - Three EXAMPLE QUESTION chips (clickable, keyboard-focusable, send the question when clicked):
       • "What is the expense ratio of HDFC Mid Cap Fund?"
       • "What is the lock-in period of HDFC ELSS Tax Saver Fund?"
       • "How do I get my consolidated account statement?"
   - A small "Schemes covered" row of 8 neutral tags: HDFC Defence Fund, HDFC ELSS Tax Saver Fund,
     HDFC Large Cap Fund, HDFC Mid Cap Fund, HDFC Multi Cap Fund, HDFC Pharma And Healthcare Fund,
     HDFC Silver ETF FoF, HDFC Small Cap Fund.

3. CONVERSATION AREA
   - User messages: right-aligned, navy bubble, white text.
   - Assistant messages: left-aligned cards on white with a thin border. EVERY assistant card has the
     same three parts, in this order:
       a) Answer text (at most 3 short sentences).
       b) Exactly ONE source link, shown as a teal link chip with a link icon and the domain plus a
          short label, e.g. "Source: groww.in · HDFC Mid Cap Fund". Opens in a new tab.
       c) Footer in small grey text: "Last updated from sources: 25 Dec 2026".
   - A small type label at the top-left of each assistant card (see response types below), so users
     can tell a fact from a refusal at a glance.

4. INPUT BAR (sticky bottom)
   - Multiline text field, placeholder "Ask a factual question about an HDFC Mutual Fund scheme…".
   - Character counter "0 / 500" (turns amber above 450, blocks sending above 500).
   - Send button (navy, arrow icon), disabled while empty or while a reply is loading.
   - Helper text under the field: "Please don't enter PAN, Aadhaar, account numbers, OTPs, email or
     phone numbers."

5. FOOTER (always visible at the bottom of the page / below the input on mobile)
   - "Facts-only. No investment advice." · "Sources: scheme pages, AMFI, SEBI, KFintech" ·
     "Answers may lag official disclosures by a day."

────────────────────────────────────────
ASSISTANT RESPONSE TYPES (design a card for EACH, with this exact sample content)
────────────────────────────────────────
1. FACT ANSWER (label "Fact", neutral/teal)
   Q: "What is the expense ratio of HDFC Mid Cap Fund?"
   A: "The expense ratio (TER) of HDFC Mid Cap Fund is 0.73% as on 22 Dec 2026."
   Source chip: "groww.in · HDFC Mid Cap Fund"
   Footer: "Last updated from sources: 25 Dec 2026"

2. LONGER FACT ANSWER (3 sentences, label "Fact")
   Q: "Tell me about HDFC Small Cap Fund"
   A: "HDFC Small Cap Fund is a small-cap equity scheme from HDFC Mutual Fund (Direct Plan, Growth
   option). It aims for long-term capital appreciation by investing mainly in small-cap companies.
   Its benchmark is the BSE 250 SmallCap Total Return Index (TRI) and its riskometer is Very High."
   Source chip: "groww.in · HDFC Small Cap Fund"

3. PROCESS ANSWER (label "How to")
   Q: "How do I get my consolidated account statement?"
   A: "Request the Mailback Service on the KFintech investor portal using your registered email
   address. The consolidated statement is emailed to you as a password-protected PDF."
   Source chip: "mfs.kfintech.com · Consolidated Account Statement"

4. ADVICE REFUSAL (label "Facts only", amber caution style, shield icon)
   Q: "Should I invest in HDFC Small Cap Fund?"
   A: "I can only share factual information about mutual fund schemes, not investment advice or
   recommendations. For guidance on choosing funds, please refer to investor education resources or
   a SEBI-registered investment adviser."
   Source chip: "amfiindia.com · Investor education"
   Add a subtle secondary line: "Try asking about a fact instead, e.g. its exit load or expense ratio."

5. PERFORMANCE REDIRECT (label "Performance", amber-light)
   Q: "What are the 5 year returns of HDFC Multi Cap Fund?"
   A: "I can't share or compare fund returns. Please see the official factsheet on the HDFC Mutual
   Fund website for the latest performance data of HDFC Multi Cap Fund."
   Source chip: "hdfcfund.com · HDFC Multi Cap Fund"

6. NAV REDIRECT (label "NAV", amber-light)
   Q: "What is the NAV of HDFC Mid Cap Fund today?"
   A: "I don't provide live NAVs. The latest official NAV of HDFC Mid Cap Fund is published every
   business day by AMFI."
   Source chip: "amfiindia.com · Daily NAV"

7. CLARIFY (label "Which scheme?", neutral)
   Q: "What is the minimum SIP amount?"
   A: "Which HDFC Mutual Fund scheme do you mean? I can answer for: …"
   Show the 8 scheme names as clickable chips inside the card; clicking one re-asks the question for
   that scheme. Source chip: "hdfcfund.com".

8. NOT FOUND / NOT AVAILABLE (label "Not in my sources", grey)
   Q: "What is the AUM of HDFC Large Cap Fund?"
   A: "Information about a scheme's assets under management (AUM) is not available in my verified
   sources."
   Source chip: "hdfcfund.com · HDFC Mutual Fund"
   (Same style is used for "capital-gains reports are not available" and "I couldn't find this in my
   verified sources".)

9. OUT OF SCOPE (label "Out of scope", grey)
   Q: "What is the exit load of SBI Small Cap Fund?"
   A: "I can only answer factual questions about these HDFC Mutual Fund schemes: …" followed by the 8
   scheme names as small tags. Source chip: "hdfcfund.com".

10. PERSONAL DATA BLOCKED (label "Privacy", soft-red, lock icon)
    Q (show the user's own bubble with the sensitive part masked as "••••••1234F"):
    "My PAN is ••••••1234F, what is the exit load of HDFC ELSS?"
    A: "Please don't share personal details such as PAN, Aadhaar, account numbers, OTPs, email
    addresses, or phone numbers. I don't need them to answer factual questions."
    Source chip: "investor.sebi.gov.in · Investor website"

11. SERVICE UNAVAILABLE (label "Temporarily unavailable", grey with info icon)
    A: "I can't look this up right now because my data is temporarily unavailable. Please try again
    shortly or check the official HDFC Mutual Fund website."
    Source chip: "hdfcfund.com", plus a small "Try again" button.

────────────────────────────────────────
OTHER STATES (design each)
────────────────────────────────────────
- LOADING: assistant card skeleton with three animated dots and the text "Checking official
  sources…"; send button disabled.
- CLIENT-SIDE PII WARNING (before sending): if the typed text looks like a PAN, phone number, email
  or Aadhaar, show an inline soft-red banner above the input: "This looks like personal information
  (PAN). Please remove it: I don't need it to answer." with the send button disabled until removed.
- RATE LIMITED (HTTP 429): toast at the top: "You're asking quickly! Please wait a few seconds and
  try again."
- NETWORK ERROR: inline card "Couldn't reach the server. Check your connection and try again." with
  a "Retry" button.
- INPUT TOO LONG: counter in amber/red "512 / 500" and helper "Please keep questions under 500
  characters."
- EMPTY CONVERSATION AFTER "New chat": returns to the welcome panel.

────────────────────────────────────────
SCREENS TO DELIVER
────────────────────────────────────────
1. Desktop: welcome / empty state.
2. Desktop: a conversation showing, in order, the FACT ANSWER, PROCESS ANSWER, ADVICE REFUSAL,
   CLARIFY and PERFORMANCE REDIRECT cards.
3. Desktop: a conversation showing NAV REDIRECT, NOT FOUND, OUT OF SCOPE and PERSONAL DATA BLOCKED.
4. Desktop: loading state + client-side PII warning in the input.
5. Desktop: dark theme of screen 2.
6. Mobile: welcome state.
7. Mobile: conversation with FACT ANSWER, ADVICE REFUSAL and CLARIFY (chips wrap).
8. Mobile: error + rate-limit toast.
9. A small component sheet: header, disclaimer badge, example chip, scheme tag, user bubble, each
   assistant card type, source link chip, footer line, input bar (empty / typing / too long /
   PII warning / disabled), toast, skeleton loader.

────────────────────────────────────────
ACCESSIBILITY & BEHAVIOUR NOTES (show as annotations)
────────────────────────────────────────
- Example and scheme chips are real buttons: visible focus ring, operable with Enter/Space.
- New assistant messages are announced politely to screen readers (aria-live="polite").
- The input has a visible label (can be visually hidden) "Your question".
- Source links open in a new tab and show an external-link icon; link text names the source.
- Never rely on colour alone: every response type also has its text label and icon.
- No charts, no return numbers, no "best fund" lists, no ratings or stars anywhere in the UI.
```

---

**Notes for using the design afterwards (Phase 8):**
- Map each card to the API's `type`: `answer` → Fact / How to (use "How to" when the source domain is `mfs.kfintech.com`), `refusal` → Advice refusal, `performance_redirect` → Performance or NAV (NAV when the citation is the AMFI NAV page), `clarify`, `not_found`, `out_of_scope`, `pii_blocked`, `unavailable`.
- Welcome text, example questions, disclaimer and scheme list come from `GET /api/meta`, so the copy in the design can change without code changes.
- The source chip label can be derived from the citation URL (domain) plus the scheme name from `scheme_id`.
