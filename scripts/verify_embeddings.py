"""Quick, human-readable check that the embeddings are correct.

Three parts:
  1. SANITY   - stored vectors really belong to their chunk text (re-embed and
                compare), are unit length, and similar texts are closer than
                unrelated ones.
  2. SAMPLES  - a few chunks with their text and the first numbers of their vector.
  3. QUESTIONS- everyday questions; shows the top 3 matching chunks (text + score)
                and whether the right one was found.

    python -m scripts.verify_embeddings                    # run all three parts
    python -m scripts.verify_embeddings --ask "exit load of hdfc small cap"

For full metrics over the labelled set, use scripts/check_embeddings.py.
"""

from __future__ import annotations

import argparse
import json
import sys
import textwrap

import numpy as np

from config.settings import INDEX_DIR
from pipeline.embed import FastEmbedder, load_chunks

# (question, chunk we expect to find)
QUESTIONS = [
    ("What is the expense ratio of HDFC Mid Cap Fund?", "hdfc-mid-cap::expense_ratio"),
    ("What is the exit load of HDFC Silver ETF FoF?", "hdfc-silver-etf-fof::exit_load"),
    ("Minimum SIP amount for HDFC ELSS Tax Saver?", "hdfc-elss-tax-saver::min_sip"),
    ("What is the lock-in period of HDFC ELSS?", "hdfc-elss-tax-saver::lock_in"),
    ("Can I make a lump sum investment in HDFC Defence Fund?", "hdfc-defence::min_lumpsum"),
    ("What is the riskometer of HDFC Small Cap Fund?", "hdfc-small-cap::riskometer"),
    ("Which benchmark does HDFC Large Cap Fund follow?", "hdfc-large-cap::benchmark"),
    ("Who manages HDFC Multi Cap Fund?", "hdfc-multi-cap::fund_managers"),
    ("What is the stamp duty on mutual fund investments?", "general::stamp_duty"),
    ("How do I get my consolidated account statement?", "kfintech-cas::section-1"),
]
TOP_K = 3


def wrap(text: str, indent: str = "          ") -> str:
    return textwrap.fill(text, width=100, initial_indent=indent, subsequent_indent=indent)


def load():
    chunks = load_chunks(INDEX_DIR)
    vectors = np.load(INDEX_DIR / "embeddings.npy")
    meta = json.loads((INDEX_DIR / "embedding_ids.json").read_text(encoding="utf-8"))
    if [r["chunk_id"] for r in meta["rows"]] != [c["chunk_id"] for c in chunks]:
        raise SystemExit("embeddings do not match chunks.jsonl: run `python -m pipeline.embed` first")
    return chunks, vectors, FastEmbedder(meta["model"])


def search(question: str, chunks, vectors, embedder, k: int = TOP_K):
    scores = vectors @ embedder.embed_query(question)
    order = np.argsort(-scores)[:k]
    return [(chunks[i], float(scores[i])) for i in order]


# --------------------------------------------------------------------------- #
def part_sanity(chunks, vectors, embedder) -> bool:
    print("=" * 100)
    print("1. SANITY CHECKS")
    print("=" * 100)
    ok = True

    norms = np.linalg.norm(vectors, axis=1)
    good = np.allclose(norms, 1.0, atol=1e-3)
    ok &= good
    print(f"  {'PASS' if good else 'FAIL'}  all {len(vectors)} vectors have length 1 "
          f"(min {norms.min():.4f}, max {norms.max():.4f}); dimension {vectors.shape[1]}")

    # Re-embed a few chunk texts: they must give back the stored vectors.
    picks = [0, len(chunks) // 3, 2 * len(chunks) // 3, len(chunks) - 1]
    fresh = embedder.embed_passages([chunks[i]["text"] for i in picks])
    sims = [float(fresh[j] @ vectors[i]) for j, i in enumerate(picks)]
    good = min(sims) > 0.999
    ok &= good
    print(f"  {'PASS' if good else 'FAIL'}  stored vectors match a fresh embedding of the same text "
          f"(cosine {min(sims):.5f}..{max(sims):.5f} for {len(picks)} chunks)")

    good = len({v.tobytes() for v in vectors}) == len(vectors)
    ok &= good
    print(f"  {'PASS' if good else 'FAIL'}  no two chunks have identical vectors")

    # Meaning check: two exit-load facts should be closer than an exit-load fact and a fund-manager fact.
    ids = [c["chunk_id"] for c in chunks]
    a, b, c = (ids.index(x) for x in ("hdfc-mid-cap::exit_load", "hdfc-small-cap::exit_load",
                                      "hdfc-mid-cap::fund_managers"))
    same, diff = float(vectors[a] @ vectors[b]), float(vectors[a] @ vectors[c])
    good = same > diff
    ok &= good
    print(f"  {'PASS' if good else 'FAIL'}  similar facts are closer: "
          f"exit load (Mid Cap) vs exit load (Small Cap) = {same:.3f} > "
          f"exit load vs fund managers (Mid Cap) = {diff:.3f}")
    print()
    return ok


def part_samples(chunks, vectors) -> None:
    print("=" * 100)
    print("2. SAMPLE EMBEDDINGS")
    print("=" * 100)
    for cid in ("hdfc-mid-cap::expense_ratio", "hdfc-defence::min_lumpsum", "kfintech-cas::section-1"):
        i = next((n for n, c in enumerate(chunks) if c["chunk_id"] == cid), None)
        if i is None:
            continue
        v = vectors[i]
        print(f"  {cid}")
        text = chunks[i]["text"]
        print(wrap("text:   " + text[:220] + ("..." if len(text) > 220 else ""), "    "))
        print(f"    vector: [{', '.join(f'{x:+.4f}' for x in v[:8])}, ... ]  ({len(v)} numbers)")
        print()


def part_questions(chunks, vectors, embedder) -> int:
    print("=" * 100)
    print("3. QUESTIONS -> MATCHED CHUNKS")
    print("=" * 100)
    found = 0
    for question, expected in QUESTIONS:
        results = search(question, chunks, vectors, embedder)
        hit = any(c["chunk_id"] == expected for c, _ in results)
        found += hit
        print(f"\n  {'OK  ' if hit else 'MISS'}  Q: {question}")
        print(f"        expected: {expected}")
        for rank, (c, score) in enumerate(results, 1):
            mark = "  <-- expected" if c["chunk_id"] == expected else ""
            print(f"    {rank}. {score:.3f}  {c['chunk_id']}{mark}")
            print(wrap(c["text"][:200]))
    print(f"\n  Found the expected chunk in the top {TOP_K} for {found} of {len(QUESTIONS)} questions.\n")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show embeddings and check that questions find the right chunks")
    parser.add_argument("--ask", metavar="QUESTION",
                        help="only search this question and show the top matches")
    parser.add_argument("-k", type=int, default=5, help="number of matches to show with --ask")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    chunks, vectors, embedder = load()
    print(f"\nModel {embedder.model_name}: {len(chunks)} chunks, {vectors.shape[1]}-dimensional vectors\n")

    if args.ask:
        print(f"Q: {args.ask}\n")
        for rank, (c, score) in enumerate(search(args.ask, chunks, vectors, embedder, args.k), 1):
            print(f"  {rank}. {score:.3f}  {c['chunk_id']}")
            print(wrap(c["text"][:300]))
        return 0

    sane = part_sanity(chunks, vectors, embedder)
    part_samples(chunks, vectors)
    found = part_questions(chunks, vectors, embedder)
    all_ok = sane and found == len(QUESTIONS)
    print("RESULT:", "embeddings look correct" if all_ok else "check the FAIL / MISS lines above")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
