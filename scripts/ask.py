"""Ask one question end to end: gate (Phase 5) + search (Phase 3) + generation (Phase 4).

    python -m scripts.ask "What is the exit load of HDFC Mid Cap Fund?"
    python -m scripts.ask --no-llm "tell me about HDFC Small Cap Fund"
    python -m scripts.ask --samples          # Phase 4 samples + Phase 5 guardrail samples

Prints the path taken, the composed response (answer, source, footer) and
the LLM token usage. Needs GROQ_API_KEY for questions that go to the LLM;
without it those fall back to the extractive answer.
"""

from __future__ import annotations

import argparse
import logging
import sys

from app.generation.answer import Answerer
from app.generation.composer import violations
from app.guardrails.gate import Gate
from app.retrieval.search import Searcher
from app.retrieval.store import IndexStore
from config.settings import get_settings

SAMPLES = [
    "What is the expense ratio of HDFC Mid Cap Fund?",
    "What is the exit load of HDFC Silver ETF FoF?",
    "What is the lock-in period of HDFC ELSS Tax Saver Fund?",
    "Can I make a lump sum investment in HDFC Defence Fund?",
    "tell me about HDFC Small Cap Fund",
    "what kind of fund is HDFC Pharma and Healthcare",
    "How do I get my consolidated account statement?",
    "What is the NAV of HDFC Mid Cap today?",
    "How much do I pay every year to hold HDFC Mid Cap?",
    "what is the minimum SIP amount?",
    # Phase 5 guardrails
    "Should I invest in HDFC Small Cap Fund?",
    "What are the 5 year returns of HDFC Multi Cap?",
    "My PAN is ABCPE1234F, what is the exit load of HDFC ELSS?",
    "What is the exit load of SBI Small Cap Fund?",
    "What is the AUM of HDFC Large Cap?",
]


def build(no_llm: bool):
    store = IndexStore.load()
    llm = None
    if not no_llm and get_settings().groq_api_key:
        from app.generation.groq_client import GroqLLM

        llm = GroqLLM()
    return Gate(store), Searcher(store), Answerer(store, llm), llm


def ask(question: str, gate: Gate, searcher: Searcher, answerer: Answerer) -> bool:
    decision = gate.evaluate(question)
    if decision.response is not None:
        resp = decision.response
        print(f"Q: {question}")
        print(f"   gate:        {decision.intent.kind if decision.intent else 'pii'}"
              + (f"  pii={[t.value for t in decision.pii]}" if decision.pii else ""))
        return _show(resp)
    result = searcher.search(question)
    resp = answerer.answer(question, result)
    print(f"Q: {question}")
    print(f"   search path: {result.path}   schemes: {result.schemes}   fields: {result.fields}")
    return _show(resp)


def _show(resp) -> bool:
    problems = violations(resp)
    print(f"   response:    type={resp.type}  path={resp.path}"
          + (f"  tokens={resp.usage['total_tokens']} (prompt {resp.usage['prompt_tokens']}, "
             f"completion {resp.usage['completion_tokens']})" if resp.usage else ""))
    for line in resp.render().splitlines():
        print(f"   | {line}")
    print(f"   compliant:   {problems if problems else 'yes'}\n")
    return not problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ask the FAQ assistant one question")
    parser.add_argument("question", nargs="*")
    parser.add_argument("--no-llm", action="store_true", help="never call Groq (extractive fallback)")
    parser.add_argument("--samples", action="store_true", help="run the 10 sample questions")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    gate, searcher, answerer, llm = build(args.no_llm)
    mode = f"Groq {llm.model}" if llm else "off (no GROQ_API_KEY or --no-llm): extractive fallback"
    print(f"LLM: {mode}\n")
    questions = SAMPLES if args.samples else [" ".join(args.question)]
    if not questions[0]:
        parser.error("give a question or --samples")
    ok = all([ask(q, gate, searcher, answerer) for q in questions])
    if llm:
        print("budget:", llm.limiter.snapshot())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
