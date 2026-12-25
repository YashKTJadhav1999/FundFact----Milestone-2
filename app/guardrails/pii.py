"""PII guard (Task 5.1, Arch §7.1).

Runs before anything else. A query with PII is never sent to retrieval or the
LLM, never stored, and never logged raw: only the PII *types* are reported.

Detects: PAN, Aadhaar, Indian mobile numbers, email addresses, OTPs (a code
next to "OTP"/"one-time password"/"verification code"), and account / folio
numbers (a 6-18 digit number next to "account", "a/c" or "folio").

Look-alikes that must pass: scheme codes (118989), ISINs (INF179K01XQ0),
amounts (₹5000), years, dates, percentages, index names (Nifty 500 50:25:25).
"""

from __future__ import annotations

import re
from enum import StrEnum


class PIIType(StrEnum):
    PAN = "pan"
    AADHAAR = "aadhaar"
    PHONE = "phone"
    EMAIL = "email"
    OTP = "otp"
    ACCOUNT = "account_number"


_PATTERNS: dict[PIIType, re.Pattern[str]] = {
    # 5 letters, 4 digits, 1 letter. The holder-type letter is NOT checked: blocking a
    # mistyped or sample PAN (e.g. ABCDE1234F) is better than letting a real one through.
    PIIType.PAN: re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE),
    # 12 digits, first 2-9, optionally grouped 4-4-4.
    PIIType.AADHAAR: re.compile(r"(?<![\d.])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\d.])"),
    # Indian mobile: optional +91 / 91 / 0, then 10 digits starting 6-9.
    PIIType.PHONE: re.compile(r"(?<![\d.])(?:\+?91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?![\d.])"),
    PIIType.EMAIL: re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE),
    PIIType.OTP: re.compile(
        r"\b(?:otp|one[- ]time (?:password|code|pin)|verification code)\b\D{0,25}\b\d{4,8}\b"
        r"|\b\d{4,8}\b\D{0,15}\b(?:is (?:my|the) )?(?:otp|one[- ]time password|verification code)\b",
        re.IGNORECASE,
    ),
    PIIType.ACCOUNT: re.compile(
        r"\b(?:account|a/c|acct|folio)\b(?:\s*(?:no\.?|number|num|#))?\s*(?:is|:|-)?\s*"
        r"[A-Z]{0,4}\d[\d /-]{4,20}\d\b",
        re.IGNORECASE,
    ),
}

_REDACTION = {t: f"[{t.value.upper()}]" for t in PIIType}


def detect(text: str) -> list[PIIType]:
    """PII types found in `text`, in a stable order (no values are returned)."""
    return [t for t, rx in _PATTERNS.items() if rx.search(text or "")]


def contains_pii(text: str) -> bool:
    return bool(detect(text))


def redact(text: str) -> str:
    """Replace every PII value with a placeholder such as [PAN] (for logs / thread storage)."""
    out = text or ""
    # Specific patterns first so an OTP or account number is not half-matched as a phone number.
    for t in (PIIType.EMAIL, PIIType.OTP, PIIType.ACCOUNT, PIIType.PAN, PIIType.AADHAAR, PIIType.PHONE):
        out = _PATTERNS[t].sub(_REDACTION[t], out)
    return out
