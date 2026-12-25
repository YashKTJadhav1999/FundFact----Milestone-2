"""Rule-based intent classifier (Task 5.2, Arch §7.2).

Order of checks (first match wins):
  1. unavailable   - topic listed in config/topics.yaml (capital gains, AUM, holdings)
  2. advisory      - asks for advice, opinions, recommendations or "which is better"
  3. performance   - returns, CAGR, past performance, "how much will I earn"
  4. nav           - NAV questions (no live NAV in the corpus -> AMFI NAV page)
  5. out_of_scope  - other AMCs, account / service requests, unrelated topics
  6. factual       - everything else (goes to retrieval)

Fast, free and testable. Cases the rules miss are caught by the LLM's REFUSE
sentinel (Arch §7.6) and the composer's advice/performance wording check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.guardrails.topics import UnavailableTopic, match_unavailable

IntentKind = Literal["unavailable", "advisory", "performance", "nav", "out_of_scope", "factual"]


def _rx(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.IGNORECASE)


ADVISORY = _rx(
    r"\b(should|shall) (i|we|one)\b(?! do\b)",    # "what should I do?" is a support question
    r"\b(pick|choose|select|prefer|opt for|go for|go with)\b",
    r"\b(rank|ranking)\b|\brate (the|these|them|this|hdfc|my)\b",   # not "FD rate" / "interest rate"
    # suitability for a kind of investor
    r"\b(suit|suits|suited|suitable|suitability|right for|good for|ideal for|appropriate for|meant for)\b",
    r"\b(conservative|aggressive|risk[- ]averse|beginners?|first[- ]time|retirees?|retirement|senior citizens?|"
    r"young investors?|my (kids|child|children|daughter|son|wife|husband|parents))\b",
    r"\bhelp me (decide|choose|pick|select)\b|\b(decide|choosing|deciding) between\b",
    r"\b(safest|riskiest|most profitable|best[- ]performing|top[- ]performing)\b",
    r"\b(will|would|could|can)\b.{0,50}\b(go up|go down|rise|fall|crash|grow|double|increase|decrease|recover)\b",
    r"\b(is|are|was) (it|this|that|they|hdfc\b.{0,40}?) (a )?(good|bad|safe|wise|worth|right|smart|risky enough)\b",
    r"\b(good|bad|right|best|ideal) (time|moment|idea) to (invest|buy|sell|redeem|exit|enter|switch)\b",
    r"\bworth (it|investing|buying|holding|the risk)\b",
    r"\b(recommend|recommendation|suggest|suggestion|advice|advise|advisable)\b",
    # "top" excludes "HDFC Top 100" (former name of HDFC Large Cap Fund)
    r"\b(best|top(?! ?100)|ideal|safest|good|great|right)\b.{0,20}\b(fund|funds|scheme|schemes|option|choice|pick|sip|"
    r"mutual funds?|investment)\b",
    r"\b(better|worse|superior|safer)\b",
    r"\bwhich (one|fund|scheme|of (these|them|the two))\b.{0,40}\b(choose|pick|buy|invest|go for|prefer|select)\b",
    r"\b(vs\.?|versus|compare|comparison|comparing)\b",
    r"\bhow much (should|must) i (invest|put|allocate|keep)\b",
    r"\b(where|what) should i (invest|put my money)\b",
    r"\b(will|would|could) (it|this|the fund|the nav|they)\b.{0,30}\b(go up|rise|fall|crash|grow|double)\b",
    r"\b(buy|sell|hold|redeem|exit|switch|stop)\b.{0,20}\b(now|today|or (hold|sell|wait|continue))\b",
    r"\bportfolio (allocation|mix|advice)\b",
    r"\bsafe to invest\b",
    # "tell me if I should buy it" (subject before the modal); "is it a great buy"
    r"\b(i|we) (should|ought to) (buy|invest|sell|hold|redeem|exit|switch|go for|pick|choose|stay)\b",
    r"\b(good|great|bad|smart|wise|safe) (buy|bet|pick)\b",
)

PERFORMANCE = _rx(
    r"\breturns?\b(?! index)",
    r"\bcagr\b|\bxirr\b|\babsolute return",
    r"\bperform(ance|ed|ing)?\b",
    r"\bhow much (will|would|can|could|did) (i|my money|it)\b.{0,30}\b(earn|make|get|grow|gain|become)\b",
    r"\b(grown|growth) (of|in) (my|the) (money|investment|nav)\b",
    r"\b(past|last|previous) (\d+|one|two|three|five|ten) (years?|months?)\b",
    r"\b(1|3|5|10|one|three|five|ten)[- ]?(year|yr)s? (return|performance|growth|gain)\b",
    r"\bhistorical (data|returns?|performance|nav)\b",
    r"\b(profit|gain|loss)(es|s)? (from|in|on|of)\b",
    r"\b(profit|money|gains?) (can|will|would|could|did) (i|we|you) (make|earn|get)\b",
    # "growth" alone is part of every scheme name ("Direct Growth", "Growth option"), so only growth *of* something
    r"\b(grown|grew|gained|appreciated)\b",
    r"(?<!direct )(?<!plan )\bgrowth (of|in|over|since|during)\b",
    r"\bgains?\b",                                   # "capital gains" is caught earlier as an unavailable topic
    r"\btrack record\b",
    r"\bhow (has|have|did|is|are|was)\b.{0,40}\b(done|fared|doing|been doing|gone)\b",
    r"\b(turn(ed)? into|would (it |that )?become|be worth (now|today))\b",
    r"\b(beat|beaten|outperform|underperform)\w*\b",
    r"\byield\b",
)

NAV = _rx(r"\bnav\b", r"\bnet asset value\b", r"\bunit price\b", r"\bprice per unit\b")

OTHER_AMCS = (
    "sbi", "icici", "axis", "nippon", "kotak", "aditya birla", "absl", "birla sun life", "uti", "mirae",
    "parag parikh", "ppfas", "quant", "dsp", "tata", "franklin", "templeton", "motilal", "edelweiss",
    "invesco", "canara", "robeco", "bandhan", "idfc", "sundaram", "hsbc", "baroda", "bnp", "lic mf",
    "lic mutual", "pgim", "navi", "whiteoak", "white oak", "360 one", "mahindra", "manulife", "union mutual",
    "jm financial", "iti mutual", "bajaj finserv", "samco", "zerodha", "quantum", "trust mutual", "helios",
    "old bridge", "unifi",
)
OUT_OF_SCOPE = _rx(
    r"\b(" + "|".join(re.escape(a) for a in OTHER_AMCS) + r")\b",
    # account / service requests
    r"\b(log ?in|sign ?in|password|pin|username|user ?id)\b",
    r"\bkyc\b",
    r"\b(change|update|modify|link|add|correct|reset|register)\b.{0,20}\b(bank|mobile|phone|email|e-mail|"
    r"address|nominee|nomination|mandate|pan|name|signature|details)\b",
    r"\b(nominee|nomination|bank mandate|auto ?debit|e-?mandate)\b",
    r"\b(my|the) (transaction|order|payment|refund|redemption request|sip instalment|sip installment)\b",
    r"\b(cancel|stop|pause|modify) (my )?sip\b",
    r"\b(transaction|payment|order|sip|redemption|purchase)\b.{0,15}\b(failed|pending|not (received|processed|"
    r"credited|reflecting))\b",
    r"\b(complaint|grievance|customer care|helpline|support team|contact number|toll[- ]free)\b",
    r"\b(app|website|portal) (is )?(not working|down|crash|error)\b",
    # people at the AMC
    r"\b(ceo|cfo|chairman|chairperson|md|managing director|founder|owner|employees?|staff|salary|hiring)\b",
    # unrelated topics
    r"\b(weather|cricket|football|movie|film|song|recipe|joke|poem|bitcoin|crypto\w*|ethereum|"
    r"lottery|horoscope|election|politics)\b",
    r"\b(stock|share) price\b|\b(sensex|nifty) (today|now|level|close)\b",
    r"\b(fixed deposit|fd rate|savings account interest|loan|credit card|insurance premium)\b",
)


@dataclass(frozen=True)
class Intent:
    kind: IntentKind
    reason: str = ""
    topic: UnavailableTopic | None = None


# With 2+ schemes named, these words turn a question into a choice between them (Arch §7.2).
CHOICE_WORDS = _rx(r"\b(which|between|either|neither|or|than|over|instead)\b")


def classify(query: str, schemes: list[str] | None = None) -> Intent:
    """`schemes`: schemes the resolver found in the query (enables the 2+-scheme choice rule)."""
    q = query or ""
    topic = match_unavailable(q)
    if topic is not None:
        return Intent("unavailable", topic.id, topic)
    if schemes and len(schemes) >= 2:
        m = CHOICE_WORDS.search(q)
        if m:
            return Intent("advisory", f"choice between {len(schemes)} schemes ({m.group(0)})")
    for kind, rx in (("advisory", ADVISORY), ("performance", PERFORMANCE), ("nav", NAV),
                     ("out_of_scope", OUT_OF_SCOPE)):
        m = rx.search(q)
        if m:
            return Intent(kind, m.group(0).strip())
    return Intent("factual")
