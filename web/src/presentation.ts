// How each API response type is shown (labels, tone, icon, source chip text).
// Mapping from docs/stitch-prompt.md ("Notes for using the design").

import type { ChatResponse, Scheme } from "./api";
import type { IconName } from "./icons";

export type Tone = "fact" | "neutral" | "caution" | "caution-soft" | "pii";

export interface CardStyle {
  label: string;
  icon: IconName;
  tone: Tone;
}

const NAV_URL = "amfiindia.com/net-asset-value";

export function cardStyle(r: ChatResponse): CardStyle {
  switch (r.type) {
    case "answer":
      return r.citation.includes("kfintech.com")
        ? { label: "How to", icon: "info", tone: "neutral" }
        : { label: "Fact", icon: "shield-check", tone: "fact" };
    case "refusal":
      return { label: "Facts only", icon: "shield-check", tone: "caution" };
    case "performance_redirect":
      return r.citation.includes(NAV_URL)
        ? { label: "NAV", icon: "alert-triangle", tone: "caution-soft" }
        : { label: "Performance", icon: "alert-triangle", tone: "caution-soft" };
    case "clarify":
      return { label: "Which scheme?", icon: "help-circle", tone: "neutral" };
    case "not_found":
      return { label: "Not in my sources", icon: "info", tone: "neutral" };
    case "out_of_scope":
      return { label: "Out of scope", icon: "info", tone: "neutral" };
    case "pii_blocked":
      return { label: "Privacy", icon: "lock", tone: "pii" };
    case "unavailable":
      return { label: "Temporarily unavailable", icon: "info", tone: "neutral" };
  }
}

/** "groww.in · HDFC Mid Cap Fund" */
export function sourceLabel(r: ChatResponse, schemes: Scheme[]): string {
  let host = r.citation;
  let path = "";
  try {
    const u = new URL(r.citation);
    host = u.hostname.replace(/^www\./, "");
    path = u.pathname;
  } catch {
    /* keep raw */
  }
  const scheme = schemes.find((s) => s.id === r.scheme_id)?.name;
  let what: string | null;
  if (host === "investor.sebi.gov.in") what = "Investor website";
  else if (host === "amfiindia.com") what = path.includes("net-asset-value") ? "Daily NAV" : "Investor education";
  else if (host.includes("kfintech.com")) what = "Consolidated Account Statement";
  else if (host === "hdfcfund.com") what = scheme ?? (r.type === "not_found" ? "HDFC Mutual Fund" : null);
  else what = scheme ?? null;
  return what ? `${host} · ${what}` : host;
}

/**
 * Clarify and out-of-scope answers end with a scheme list ("…I can answer for: A, B, C.").
 * The design shows that list as chips, so split it off the sentence.
 */
export function splitSchemeList(answer: string): { lead: string; listed: boolean } {
  const i = answer.lastIndexOf(":");
  if (i < 0) return { lead: answer, listed: false };
  return { lead: answer.slice(0, i + 1), listed: true };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-12-25" -> "25 Dec 2026" (same style as the answer footer). */
export function formatDate(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]} ${m[1]}` : iso;
}

/** Icon and short label for an example question card. */
export function exampleTopic(q: string): { icon: IconName; label: string } {
  const s = q.toLowerCase();
  if (/expense|ter\b|cost/.test(s)) return { icon: "percent", label: "Costs" };
  if (/lock-?in|exit load/.test(s)) return { icon: "clock", label: "Lock-in & exit" };
  if (/statement|cas\b/.test(s)) return { icon: "file-text", label: "Statements" };
  if (/sip|lump/.test(s)) return { icon: "database", label: "Investing" };
  if (/risk|benchmark/.test(s)) return { icon: "gauge", label: "Risk" };
  if (/manager/.test(s)) return { icon: "users", label: "Managers" };
  return { icon: "info", label: "Scheme facts" };
}

/**
 * Split an answer so key figures (percentages, ₹ amounts, periods) can be emphasised.
 * Purely visual: the text itself is unchanged.
 */
export function figureParts(text: string): { text: string; figure: boolean }[] {
  const re = /(₹\s?[\d,]+(?:\.\d+)?|\d+(?:\.\d+)?%|\b\d+\s(?:years?|days?|months?)\b)/g;
  const out: { text: string; figure: boolean }[] = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    const i = m.index ?? 0;
    if (i > last) out.push({ text: text.slice(last, i), figure: false });
    out.push({ text: m[0], figure: true });
    last = i + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), figure: false });
  return out;
}
