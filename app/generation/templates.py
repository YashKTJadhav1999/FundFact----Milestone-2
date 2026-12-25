"""Fixed response texts (Arch §7.8). Every response type that does not come
from a fact chunk or the LLM uses one of these, so wording lives in one place."""

ADVISORY_REFUSAL = (
    "I can only share factual information about mutual fund schemes, not investment advice or "
    "recommendations. For guidance on choosing funds, please refer to investor education resources "
    "or a SEBI-registered investment adviser."
)
PERFORMANCE_REDIRECT = (
    "I can't share or compare fund returns. Please see the official factsheet on the HDFC Mutual Fund "
    "website for the latest performance data of {scheme}."
)
NAV_REDIRECT = (
    "I don't provide live NAVs. The latest official NAV of {scheme} is published every business day by AMFI."
)
NOT_FOUND = (
    "I couldn't find this in my verified sources for HDFC Mutual Fund schemes. "
    "Please check the official HDFC Mutual Fund website."
)
OUT_OF_SCOPE = "I can only answer factual questions about these HDFC Mutual Fund schemes: {schemes}."
PII_REFUSAL = (
    "Please don't share personal details such as PAN, Aadhaar, account numbers, OTPs, email addresses, "
    "or phone numbers. I don't need them to answer factual questions."
)
CLARIFY = "Which HDFC Mutual Fund scheme do you mean? I can answer for: {schemes}."
# Used when the LLM is unavailable and the top chunk may not answer the exact question.
EXTRACTIVE_PREFIX = (
    "I can't give a specific answer right now, but this is the closest information in my sources:"
)
SERVICE_UNAVAILABLE = (
    "I can't look this up right now because my data is temporarily unavailable. "
    "Please try again shortly or check the official HDFC Mutual Fund website."
)
