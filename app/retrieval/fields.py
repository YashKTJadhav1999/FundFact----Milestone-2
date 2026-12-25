"""Detect which fact a question asks about (Task 3.3, Arch §7.4).

One regex per field. A field name equals the `field` of its chunks in
index/chunks.jsonl, so a detected field maps straight to `<scheme>::<field>`.
"""

from __future__ import annotations

import re

FIELD_PATTERNS: dict[str, str] = {
    # Held-out fix 1: yearly-cost phrasing ("pay every year", "yearly", "per annum").
    "expense_ratio": r"expense ratio|\bter\b|\bfees?\b|annual (fee|charge|cost)|\bcost of\b"
                     r"|charges? as expense|\bpay (every|each|per|a) year|\byearly (cost|charge|fee)"
                     r"|per annum|\bannually\b",
    "exit_load": r"exit\s*lo?a?d|exit laod|\bredeem|redemption|withdraw(al)?\s+(penalty|charge)"
                 r"|charge if i (sell|redeem|withdraw)",
    "min_sip": r"\bsip\b",
    "min_lumpsum": r"lump\s*-?sum|one[- ]time",
    "lock_in": r"lock[- ]?in|\blocked\b|\bstuck\b|can'?t (withdraw|take (my )?money out)",
    "riskometer": r"\brisk",
    "benchmark": r"benchmark|\bindex\b|\btri\b",
    "fund_managers": r"fund manager|\bmanages?\b|\bmanager\b|who runs",
    "launch_date": r"\blaunch|inception|\bstarted\b",
    # Held-out fix 2: "invest in" alone also appears in "if I invest in X..." / "can NRIs invest in X";
    # only "what does X invest in" asks about the objective.
    "objective": r"objective|\bgoal\b|\bwhat (does|do|will)\b.{0,60}\binvests? in\b",
    "stamp_duty": r"stamp duty",
}
_COMPILED = {f: re.compile(p, re.IGNORECASE) for f, p in FIELD_PATTERNS.items()}

# Fields whose chunk is shared across schemes (chunk id "general::<field>").
GENERAL_FIELDS = frozenset({"stamp_duty"})
PER_SCHEME_FIELDS = frozenset(FIELD_PATTERNS) - GENERAL_FIELDS


def detect_fields(query: str) -> list[str]:
    hits = [f for f, rx in _COMPILED.items() if rx.search(query)]
    if "min_lumpsum" in hits and "min_sip" in hits:       # "lump sum or SIP?" asks about lump sum
        hits.remove("min_sip")
    return hits
