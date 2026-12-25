"""Prompt templates (Task 4.3, Arch §7.6). Kept short: every token counts
against Groq's 8K tokens/minute. URLs are never put into the context, so the
model cannot copy a link; the citation is attached by the composer."""

from __future__ import annotations

import math
import re

SYSTEM_PROMPT = (
    "You are a facts-only assistant for HDFC Mutual Fund schemes.\n"
    "Rules:\n"
    "- Answer ONLY from the CONTEXT. If the answer is not in CONTEXT, reply exactly: NOT_FOUND\n"
    "- If the question asks for advice, opinions, recommendations, which is better, or whether a scheme "
    "suits someone, reply exactly: REFUSE\n"
    "- At most 3 sentences. Plain text. No links, no markdown, no greetings.\n"
    "- Never mention returns, performance, or predictions."
)

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)


def build_user_message(question: str, chunk_texts: list[str]) -> str:
    context = "\n".join(f"[{i}] {_URL_RE.sub('', t).strip()}" for i, t in enumerate(chunk_texts, 1))
    return f"CONTEXT:\n{context}\n\nQUESTION: {question.strip()}"


def estimate_tokens(text: str) -> int:
    """Rough upper estimate (~4 characters per token for English)."""
    return math.ceil(len(text) / 4) + 4


def build_messages(question: str, chunk_texts: list[str]) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_message(question, chunk_texts)},
    ]
