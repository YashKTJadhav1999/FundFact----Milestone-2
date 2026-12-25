# Problem Statement: Mutual Fund FAQ Assistant (Facts-Only Q&A)

> **Disclaimer:** Facts-only. No investment advice.

## 1. Overview

The objective of this project is to build a **facts-only FAQ assistant for mutual fund schemes**, using **Groww** as the reference product context. The assistant answers objective, verifiable queries related to mutual funds by retrieving information exclusively from **official public sources**, such as AMC (Asset Management Company) websites, **AMFI**, and **SEBI**.

The system must strictly avoid providing investment advice, opinions, or recommendations. Every response must include a single, clear source link and follow the constraints on clarity, accuracy, and compliance below.

## 2. Objective

Design and implement a lightweight **Retrieval-Augmented Generation (RAG)** assistant that:

- Answers factual queries about mutual fund schemes
- Uses a curated corpus of official documents
- Provides concise, source-backed responses

## 3. Target Users

- **Retail investors** comparing mutual fund schemes
- **Customer support and content teams** handling repetitive mutual fund queries

## 4. Scope of Work

### 4.1 Corpus Definition

- Select **one** Asset Management Company (AMC). **Selected AMC: HDFC Mutual Fund**
- Use the following Groww URLs for scheme data (covering large-cap, mid-cap, small-cap, multi-cap, FoF, and ELSS via the tax-saving collection):

| # | Scheme | Category | URL |
|---|--------|----------|-----|
| 1 | HDFC Mid Cap Fund – Direct Growth | Mid Cap | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth |
| 2 | HDFC Small Cap Fund – Direct Growth | Small Cap | https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth |
| 3 | HDFC Large Cap Fund – Direct Growth | Large Cap | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth |
| 4 | HDFC Silver ETF FoF – Direct Growth | Fund of Funds (Silver ETF) | https://groww.in/mutual-funds/hdfc-silver-etf-fof-direct-growth |
| 5 | HDFC Multi Cap Fund – Direct Growth | Multi Cap | https://groww.in/mutual-funds/hdfc-multi-cap-fund-direct-growth |

**Groww collection pages** (category-level context, e.g. ELSS / tax-saving schemes):

| # | Collection | Purpose in corpus | URL |
|---|------------|-------------------|-----|
| 6 | Best High Return Funds | Category listing; use for scheme facts only | https://groww.in/mutual-funds/collections/best-high-return |
| 7 | Best Tax Saving (ELSS) Funds | ELSS facts such as the 3-year lock-in and Section 80C eligibility | https://groww.in/mutual-funds/collections/best-tax-saving |

> **Note:** These collection pages rank funds by returns. The assistant must **not** repeat rankings, "best" labels, or return comparisons from them (see §5.3). They are used only to extract objective scheme facts.

### 4.1.1 Official Reference URLs

Official sources used for citations, refusal links, and statement/report processes:

| Source | Purpose | URL |
|--------|---------|-----|
| HDFC Mutual Fund (AMC) | Official scheme information, factsheets, SID/KIM, TER disclosures | https://www.hdfcfund.com/ |
| AMFI | Industry body homepage | https://www.amfiindia.com/ |
| AMFI Investor Corner | Investor education link for refusal responses | https://www.amfiindia.com/investor |
| AMFI NAV | Official daily NAV data | https://www.amfiindia.com/net-asset-value |
| SEBI | Regulator homepage | https://www.sebi.gov.in/ |
| SEBI Investor Website | Investor education link for refusal responses | https://investor.sebi.gov.in/ |
| KFintech – Consolidated Account Statement | How to request a Consolidated Account Statement (CAS) | https://mfs.kfintech.com/investor/General/ConsolidatedAccountStatement |
| MF Central | Registrar-run portal for statements and service requests | https://www.mfcentral.com/ |

### 4.2 FAQ Assistant Requirements

The assistant must answer **facts-only** queries, such as:

- Expense ratio of a scheme
- Exit load details
- Minimum SIP amount
- ELSS lock-in period
- Riskometer classification
- Benchmark index
- Process to download account statements (Consolidated Account Statement)

> **Scope decision (2026-12-25):** capital-gains reports are **out of scope**. The official CAMS pages only render in a browser, so no verified source could be collected. Questions about capital-gains reports or statements get a fixed "information not available" answer (with the HDFC MF homepage as its one citation) instead of a generated one.

Every response must:

- Be **at most 3 sentences** long
- Include **exactly one citation link**
- End with the footer: `Last updated from sources: <date>`

### 4.3 Refusal Handling

The assistant must refuse non-factual or advisory queries, such as:

- "Should I invest in this fund?"
- "Which fund is better?"

Refusal responses should:

- Be polite and clearly worded
- Restate that the assistant answers facts only
- Provide a relevant educational link (e.g., an AMFI or SEBI investor-education resource)

### 4.4 User Interface (Minimal)

A simple interface with:

- A welcome message
- Three example questions
- A visible disclaimer: **"Facts-only. No investment advice."**

## 5. Constraints

### 5.1 Data and Sources

- Use only official public sources (AMC, AMFI, SEBI), plus the Groww scheme pages listed in §4.1 as the defined corpus
- Do **not** use third-party blogs or other aggregator websites

### 5.2 Privacy and Security

Do **not** collect, store, or process:

- PAN or Aadhaar numbers
- Account numbers
- OTPs
- Email addresses or phone numbers

### 5.3 Content Restrictions

- No investment advice or recommendations
- No performance comparisons or return calculations
- For performance-related queries, provide a link to the **official factsheet only**

### 5.4 Transparency

- Responses must be short, factual, and verifiable
- Every answer must include a source link and a last-updated date

## 6. Expected Deliverables

1. **README document** containing:
   - Setup instructions
   - Selected AMC and schemes
   - Architecture overview (RAG approach)
   - Known limitations
2. **Disclaimer snippet:** "Facts-only. No investment advice."

## 7. Success Criteria

- Accurate retrieval of factual mutual fund information
- Strict adherence to facts-only responses
- Consistent inclusion of valid source citations
- Proper refusal of advisory queries
- Clean, minimal, and user-friendly interface

## 8. High-Level System Flow

The reference diagram splits the system into an **offline ingestion pipeline** (triggered by a scheduler) and an **online retrieval pipeline**, both inside the backend. The frontend reaches the backend through an API.

```mermaid
flowchart LR
    S[Scheduler] --> ING

    subgraph BACKEND["Backend (RAG)"]
        direction LR
        subgraph ING["Offline: Ingestion"]
            direction TB
            A["Scraping<br/>(get data)"] --> B["Normalization<br/>(clean data)"]
            B --> C["Chunking<br/>(break data)"]
            C --> D["Embedding<br/>(convert into numbers)"]
            D --> E[("Vector DB<br/>(store embeddings)")]
        end

        subgraph RET["Online: Retrieval"]
            direction TB
            R1[Receive User Query] --> R2[Embed the Query]
            R2 --> R3[Retrieve Chunks]
            R3 --> R4["LLM (user query + retrieved chunks)<br/>GENERATE"]
        end

        R3 -. similarity search .-> E
    end

    SRC[(Original source data)] --> A
    U["User<br/>e.g. 'How do I get my consolidated account statement?'"] -->|Frontend → API| R1
    R4 -->|Answer + 1 citation + last-updated footer| U
```

**Offline ingestion (scheduled):**

1. **Scraping**: fetch the source pages
2. **Normalization**: clean and standardize the raw data
3. **Chunking**: split the content into retrievable pieces
4. **Embedding**: convert chunks into vectors
5. **Vector DB**: store the embeddings with metadata (scheme, source URL, scrape date)

**Online retrieval (per query):**

1. **Receive user query** from the frontend through the API
2. **Embed the query** with the same embedding model used at ingestion
3. **Retrieve chunks**: similarity search against the vector DB
4. **Generate**: the LLM answers from the query and retrieved chunks only, applying the facts-only, 3-sentence, one-citation, and footer rules (or refuses)

## 9. Summary

The goal is to build a **trustworthy, transparent, and compliant** mutual fund FAQ assistant that **prioritizes accuracy over intelligence**. Users should receive only verified, source-backed financial information, with no advisory bias or speculative content.
