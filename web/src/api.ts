// Typed client for the FundFacts backend (Phase 7, Arch §9).

export type ResponseType =
  | "answer"
  | "refusal"
  | "performance_redirect"
  | "not_found"
  | "out_of_scope"
  | "pii_blocked"
  | "clarify"
  | "unavailable";

export interface ChatResponse {
  type: ResponseType;
  answer: string;
  citation: string;
  footer: string;
  last_updated: string;
  scheme_id: string | null;
  thread_id: string | null;
}

export interface Scheme {
  id: string;
  name: string;
}

export interface Meta {
  welcome: string;
  subtitle: string;
  examples: string[];
  disclaimer: string;
  pii_notice: string;
  schemes: Scheme[];
  last_updated: string | null;
}

/** Thrown for non-2xx responses that are not a composed chat answer. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly retryAfter: number | null;

  constructor(status: number, code: string, message: string, retryAfter: number | null = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

const BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, "") || "/api";

async function parseError(res: Response): Promise<ApiError> {
  let code = "http_error";
  let message = "Something went wrong. Please try again.";
  try {
    const body = await res.json();
    code = body.error ?? code;
    message = body.message ?? message;
  } catch {
    /* not JSON */
  }
  const ra = Number(res.headers.get("Retry-After"));
  return new ApiError(res.status, code, message, Number.isFinite(ra) && ra > 0 ? ra : null);
}

export async function fetchMeta(signal?: AbortSignal): Promise<Meta> {
  const res = await fetch(`${BASE}/meta`, { signal });
  if (!res.ok) throw await parseError(res);
  return res.json();
}

export async function sendChat(
  query: string,
  contextSchemeId: string | null,
  signal?: AbortSignal,
): Promise<ChatResponse> {
  const res = await fetch(`${BASE}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, context_scheme_id: contextSchemeId ?? undefined }),
    signal,
  });
  // 503 still carries a composed "unavailable" response.
  if (res.ok || res.status === 503) {
    const body = await res.json().catch(() => null);
    if (body && typeof body.type === "string") return body as ChatResponse;
  }
  throw await parseError(res);
}

/** Defaults shown until /api/meta loads (same text as config/ui.yaml). */
export const FALLBACK_META: Meta = {
  welcome: "Hi! I answer factual questions about HDFC Mutual Fund schemes, using official sources.",
  subtitle:
    "Ask about expense ratios, exit loads, minimum SIP, lock-in periods, riskometer, benchmarks, fund managers or how to get your account statement.",
  examples: [
    "What is the expense ratio of HDFC Mid Cap Fund?",
    "What is the lock-in period of HDFC ELSS Tax Saver Fund?",
    "How do I get my consolidated account statement?",
  ],
  disclaimer: "Facts-only. No investment advice.",
  pii_notice: "Please don't enter PAN, Aadhaar, account numbers, OTPs, email or phone numbers.",
  schemes: [],
  last_updated: null,
};
