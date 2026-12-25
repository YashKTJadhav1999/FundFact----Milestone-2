// Client-side PII hint (Arch §11). Mirrors app/guardrails/pii.py so the user is
// warned BEFORE sending; the server check is still the one that counts.

export type PIIKind = "PAN" | "Aadhaar" | "phone number" | "email address" | "OTP" | "account number";

const PATTERNS: [PIIKind, RegExp][] = [
  ["PAN", /\b[A-Z]{5}\d{4}[A-Z]\b/gi],
  ["Aadhaar", /(?<![\d.])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\d.])/g],
  ["phone number", /(?<![\d.])(?:\+?91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?![\d.])/g],
  ["email address", /\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/gi],
  [
    "OTP",
    /\b(?:otp|one[- ]time (?:password|code|pin)|verification code)\b\D{0,25}\b\d{4,8}\b|\b\d{4,8}\b\D{0,15}\b(?:is (?:my|the) )?(?:otp|one[- ]time password|verification code)\b/gi,
  ],
  [
    "account number",
    /\b(?:account|a\/c|acct|folio)\b(?:\s*(?:no\.?|number|num|#))?\s*(?:is|:|-)?\s*[A-Z]{0,4}\d[\d /-]{4,20}\d\b/gi,
  ],
];

/** Kinds of personal data found in `text` (no values are returned). */
export function detectPII(text: string): PIIKind[] {
  return PATTERNS.filter(([, rx]) => {
    rx.lastIndex = 0;
    return rx.test(text);
  }).map(([kind]) => kind);
}

/** Mask personal data for display, keeping the last 5 characters: "ABCPE1234F" -> "•••••1234F". */
export function maskPII(text: string): string {
  let out = text;
  for (const [, rx] of PATTERNS) {
    out = out.replace(rx, (m) => (m.length <= 5 ? "•".repeat(m.length) : "•".repeat(m.length - 5) + m.slice(-5)));
  }
  return out;
}
