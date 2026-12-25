---
name: "FundFacts — Compliance-First Mutual Fund FAQ"
description: "Calm, trustworthy, compliance-first design system for an independent, facts-only HDFC Mutual Fund FAQ assistant."
---

## Overview

FundFacts is an independent, facts-only FAQ assistant for 8 HDFC Mutual Fund schemes using official public sources. The visual language is calm, precise, and compliance-first—resembling a well-designed government or banking help centre. It avoids all bank, AMC, or broker branding, charts, return comparisons, or promotional elements.

- **Brand Personality:** Calm, neutral, verifiable, transparent.
- **Design Style:** Minimalist editorial utility with subtle 1px borders, generous whitespace, and clear semantic separation between verified facts, procedural answers, scope boundaries, and compliance refusals.
- **Strict Negative Constraints:**
  - Never use HDFC, Groww, bank, AMC, or broker logos or brand colours.
  - Never render charts, return numbers, "best fund" lists, ratings, or stars.
  - Never rely on colour alone for response types; every assistant card must pair its tint with an explicit text label and outline icon.
  - Use crisp inline outline `<svg>` icons (`stroke="currentColor"`, `stroke-width="1.75"`, `stroke-linecap="round"`, `stroke-linejoin="round"`) for `shield-check`, `link`, `external-link`, `info`, `alert-triangle`, `lock`, `arrow-up`, `refresh`, and `plus`. Do not use Material Symbols or emoji as icons.

## Colors

The palette anchors trust in deep navy (`#1E3A5F`) for the header and primary actions, paired with muted teal (`#0F766E`) for verifiable source links, warm amber (`#B45309` on `#FEF3C7`) for advice refusals and redirect cautions, and soft red (`#B91C1C` on `#FEE2E2`) reserved exclusively for personal data (PII) warnings. Light mode is the primary experience, with a deliberate dark mode for the conversation view.

```yaml
colors:
  light:
    surface: "#F8FAFC"
    surface-card: "#FFFFFF"
    surface-subtle: "#F1F5F9"
    on-surface: "#0F172A"
    on-surface-muted: "#475569"
    on-surface-subtle: "#627188"
    border: "#E2E8F0"
    border-strong: "#CBD5E1"
    primary: "#1E3A5F"
    on-primary: "#FFFFFF"
    primary-hover: "#172E4D"
    teal: "#0F766E"
    on-teal: "#FFFFFF"
    teal-container: "#F0FDFA"
    on-teal-container: "#0F766E"
    teal-border: "#99F6E4"
    caution-container: "#FEF3C7"
    on-caution-container: "#B45309"
    caution-border: "#FDE68A"
    caution-soft-container: "#FFFBEB"
    on-caution-soft-container: "#92400E"
    caution-soft-border: "#FDE68A"
    pii-container: "#FEE2E2"
    on-pii-container: "#B91C1C"
    pii-border: "#FECACA"
  dark:
    surface: "#0F172A"
    surface-card: "#1E293B"
    surface-subtle: "#162032"
    on-surface: "#F1F5F9"
    on-surface-muted: "#CBD5E1"
    on-surface-subtle: "#94A3B8"
    border: "#334155"
    border-strong: "#475569"
    primary: "#2A4D7A"
    on-primary: "#FFFFFF"
    primary-hover: "#355E94"
    teal: "#2DD4BF"
    on-teal: "#042F2E"
    teal-container: "#0F2E2B"
    on-teal-container: "#5EEAD4"
    teal-border: "#115E59"
    caution-container: "#2D1E07"
    on-caution-container: "#FCD34D"
    caution-border: "#78350F"
    caution-soft-container: "#261A08"
    on-caution-soft-container: "#FDE68A"
    caution-soft-border: "#78350F"
    pii-container: "#3B1115"
    on-pii-container: "#FCA5A5"
    pii-border: "#7F1D1D"
```

## Typography

**Inter** is used across all roles for clean, neutral legibility at 16px body size (`1.5` line height). Numbers in answers (`0.73%`, `₹100`, `3 years`) and character counters (`0 / 500`) must apply `tabular-nums` (`font-variant-numeric: tabular-nums`).

```yaml
typography:
  headline-lg:
    fontFamily: "Inter"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 32px
    letterSpacing: -0.02em
  headline-lg-mobile:
    fontFamily: "Inter"
    fontSize: 20px
    fontWeight: 600
    lineHeight: 28px
    letterSpacing: -0.015em
  title-md:
    fontFamily: "Inter"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 26px
    letterSpacing: -0.01em
  body-md:
    fontFamily: "Inter"
    fontSize: 16px
    fontWeight: 400
    lineHeight: 24px
    letterSpacing: 0em
  body-sm:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0em
  label-md:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 500
    lineHeight: 20px
    letterSpacing: 0em
  label-sm:
    fontFamily: "Inter"
    fontSize: 12px
    fontWeight: 600
    lineHeight: 16px
    letterSpacing: 0.01em
  caption-xs:
    fontFamily: "Inter"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 16px
    letterSpacing: 0em
```

## Layout & Spacing

A single-column centred layout with a maximum content width of **760px** on desktop (`1440px` viewport) and full-width padded containers (`16px` horizontal padding) on mobile (`390px` viewport). Built on a 4px/8px grid.

```yaml
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
  2xl: 32px
  3xl: 48px
```

## Elevation & Depth

Flat, border-led hierarchy with subtle `1px` borders and very light ambient shadows (`0 1px 2px rgba(15, 23, 42, 0.04)`) on cards and the sticky input bar. No heavy drop shadows, no glassmorphism, and no `backdrop-blur`.

## Shapes

Cards and message bubbles use `12px` rounded corners (`rounded-card`). Chips, scheme tags, and the persistent compliance badge use full pill rounding (`999px`, `rounded-pill`).

```yaml
rounded:
  sm: 6px
  DEFAULT: 8px
  card: 12px
  pill: 999px
```

## Motion & Micro-interaction

Subtle, calm state transitions (`150ms ease-out`) on hover, focus rings, and button states. Loading skeletons use three gentle animated dots. Honour `prefers-reduced-motion`.

```yaml
motion:
  state-change:
    duration: 150ms
    delay: 0ms
    timingFunction: ease-out
  toast-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

- **Tone:** Calm, precise, compliance-first. Never promotional, never advisory.
- **Capitalisation:** Sentence case for headings, buttons, labels, and chips.
- **Numbers & Dates:** Tabular figures (`tabular-nums`) for percentages (`0.73%`), currency (`₹100`), durations (`3 years`), and dates (`22 Dec 2026`, `25 Dec 2026`).
- **Assistant Card Structure:** Every assistant card strictly follows: (1) top-left type label with icon, (2) answer text (max 3 short sentences), (3) exactly one teal source link chip opening in a new tab, and (4) muted footer `"Last updated from sources: 25 Dec 2026"`.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Chip** → `@components/chip.html` — `chip-action`, `chip-input`, `chip-with-icon`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
- **Toast** → `@components/toast.html` — `toast-success`
