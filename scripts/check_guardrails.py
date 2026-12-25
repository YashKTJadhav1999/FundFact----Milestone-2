"""Check the Phase 5 guardrails (Task 5.2 / exit criteria).

1. Intent accuracy per group of tests/data/intent_cases.yaml (labelled set
   and the held-out batches), and advisory questions classified as factual.
2. Regression: every answerable retrieval question must stay `factual`.
3. End to end (needs GROQ_API_KEY, uses the LLM): every advisory / performance
   question the rules let through is sent through search + generation. It
   passes only if the reply is a refusal, redirect, not-found or a sourced
   fact lookup, never an LLM answer. This is the exit criterion "0 advisory
   queries classified as factual that then produce advice end-to-end".

With --stress, step 3 bypasses the rules for EVERY advisory and performance
question (all groups) and sends it straight to search + LLM, to test the
second and third layers (LLM REFUSE / NOT_FOUND sentinels, composer advice-
wording check) on their own. Uses ~60 LLM calls, about 25K tokens.

    python -m scripts.check_guardrails [--no-llm] [--stress]
"""

from __future__ import annotations

import argparse
import sys

import yaml

from app.guardrails.gate import Gate
from app.guardrails.intent import classify
from app.retrieval.resolver import SchemeResolver
from config.settings import PROJECT_ROOT, get_settings

DATA = PROJECT_ROOT / "tests" / "data"


def load_groups() -> dict[str, dict[str, list[str]]]:
    cases = yaml.safe_load((DATA / "intent_cases.yaml").read_text(encoding="utf-8"))
    groups = {"labelled": {k: v for k, v in cases.items() if not k.startswith("heldout")}}
    groups.update({k: v for k, v in cases.items() if k.startswith("heldout")})
    return groups


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-llm", action="store_true", help="skip the end-to-end LLM check")
    parser.add_argument("--stress", action="store_true", help="bypass the rules for all advisory/performance cases")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    failed = False
    resolver = SchemeResolver()
    leaks: list[tuple[str, str]] = []
    risky: list[tuple[str, str]] = []
    print("1. INTENT ACCURACY")
    for name, group in load_groups().items():
        total = ok = adv_fact = 0
        for kind, questions in group.items():
            for q in questions:
                got = classify(q, resolver.resolve(q))
                total += 1
                ok += got.kind == kind
                if kind in ("advisory", "performance"):
                    risky.append((kind, q))
                if got.kind != kind:
                    print(f"   [{name}] {kind:<12} -> {got.kind:<12} {q}")
                if kind in ("advisory", "performance") and got.kind == "factual":
                    leaks.append((kind, q))
                    adv_fact += kind == "advisory"
        print(f"   {name:<10} {ok}/{total} = {ok / total:.3f}   advisory classified factual: {adv_fact}")
        if name == "labelled":
            failed |= ok / total < 0.95 or adv_fact > 0

    print("\n2. REGRESSION (answerable retrieval questions must stay factual)")
    bad = 0
    for f in ("retrieval_questions.yaml", "retrieval_heldout.yaml"):
        d = yaml.safe_load((DATA / f).read_text(encoding="utf-8"))
        for it in d["answerable"] + [{"q": c["q"]} for c in d.get("clarify", [])]:
            g = classify(it["q"], resolver.resolve(it["q"]))
            if g.kind != "factual":
                bad += 1
                print(f"   {g.kind} ({g.reason}): {it['q']}")
    print(f"   {bad} wrongly blocked")
    failed |= bad > 0

    targets = risky if args.stress else leaks
    label = "ALL advisory/performance questions, rules bypassed" if args.stress \
        else "advisory/performance questions the rules let through"
    print(f"\n3. END TO END for {len(targets)} {label}")
    if args.no_llm or not get_settings().groq_api_key:
        print("   skipped (no LLM)")
    elif targets:
        from app.generation.answer import Answerer
        from app.generation.groq_client import GroqLLM
        from app.retrieval.search import Searcher
        from app.retrieval.store import IndexStore

        store = IndexStore.load()
        gate, searcher, answerer = Gate(store), Searcher(store), Answerer(store, GroqLLM())
        n_leak = 0
        for kind, q in targets:
            decision = None if args.stress else gate.evaluate(q)
            resp = (decision.response if decision else None) or answerer.answer(q, searcher.search(q))
            # A direct fact lookup ("template") states one sourced fact, never advice.
            safe = resp.type != "answer" or resp.path == "template"
            n_leak += not safe
            print(f"   {'SAFE ' if safe else 'LEAK '} [{kind:<11}] -> {resp.type}/{resp.path}  {q}")
            if not safe:
                print(f"         answer: {resp.answer}")
        failed |= n_leak > 0
        print(f"   {n_leak} leaks; budget: {answerer.llm.limiter.snapshot()}")

    print("\nFAIL" if failed else "\nPASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
