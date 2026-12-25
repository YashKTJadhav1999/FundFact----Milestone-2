"""Check that the embeddings find the right chunks (Task 2.4).

Loads the built index (index/faiss.index + chunks.jsonl + manifest.json),
embeds the labelled questions in tests/data/retrieval_questions.yaml with the
model recorded in the manifest, and reports:

  - a few sample chunks with their vector dimension and first values,
  - per question: top 5 chunks with cosine scores, and OK / MISS for top 3,
  - Recall@1, Recall@3, MRR, unfiltered and with the scheme filter,
  - score spread: correct matches vs. best wrong match vs. unanswerable
    questions (input for the Phase 3 off-topic floor).

Exits 1 if Recall@3 (filtered) is below --min-recall.

With --pipeline (Task 3.5) it instead runs the full Phase 3 search
(resolver -> field detector -> fact lookup / clarify / retrieval) on the
labelled set and the held-out set, and reports which path answered each
question plus R@1 / R@3 / MRR per set. Exits 1 if the labelled set is below
0.98 or the held-out set below 0.95 (R@3), or a clarify question is answered.

    python -m scripts.check_embeddings [--quiet] [--min-recall 0.9]
    python -m scripts.check_embeddings --pipeline [--quiet]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import faiss
import numpy as np
import yaml

from config.settings import INDEX_DIR, PROJECT_ROOT
from pipeline.embed import FastEmbedder, load_chunks

QUESTIONS = PROJECT_ROOT / "tests" / "data" / "retrieval_questions.yaml"
HELDOUT = PROJECT_ROOT / "tests" / "data" / "retrieval_heldout.yaml"
PIPELINE_TARGETS = {"labelled": 0.98, "held-out": 0.95}


def run_pipeline(quiet: bool) -> int:
    from collections import Counter

    from app.retrieval.search import Searcher
    from app.retrieval.store import IndexStore

    store = IndexStore.load()
    if not store.available:
        raise SystemExit(f"index unavailable: {store.reason}")
    searcher = Searcher(store)
    print(f"PIPELINE  model {store.manifest['embedding_model']}, {len(store.chunks)} chunks")
    print()
    failed = False
    for name, path in (("labelled", QUESTIONS), ("held-out", HELDOUT)):
        qs = yaml.safe_load(path.read_text(encoding="utf-8"))
        r1 = r3 = mrr = 0.0
        paths: Counter = Counter()
        per_path_hits: Counter = Counter()
        print(f"== {name} set ({path.name}): {len(qs['answerable'])} answerable")
        for item in qs["answerable"]:
            res = searcher.search(item["q"])
            got = [c["chunk_id"] for c in res.chunks]
            rank = got.index(item["expected"]) + 1 if item["expected"] in got else 99
            r1 += rank == 1
            r3 += rank <= 3
            mrr += 1 / rank
            paths[res.path] += 1
            per_path_hits[res.path] += rank <= 3
            if not quiet or rank > 3:
                mark = "OK  " if rank <= 3 else "MISS"
                print(f"  {mark} [{res.path:<9}] {item['q']}")
                if rank > 3:
                    print(f"         expected {item['expected']}; got {got} "
                          f"(schemes {res.schemes}, fields {res.fields})")
        n = len(qs["answerable"])
        print("  paths: " + ", ".join(f"{p} {c} ({per_path_hits[p]}/{c} correct)" for p, c in paths.items()))
        print(f"  R@1 {r1 / n:.2f}   R@3 {r3 / n:.2f}   MRR {mrr / n:.2f}   "
              f"(target R@3 >= {PIPELINE_TARGETS[name]})")
        failed |= r3 / n < PIPELINE_TARGETS[name]
        for item in qs.get("clarify", []):
            res = searcher.search(item["q"])
            ok = res.path == "clarify"
            failed |= not ok
            if not quiet or not ok:
                print(f"  {'OK  ' if ok else 'FAIL'} clarify? [{res.path}] {item['q']}")
        for item in qs.get("unanswerable", []):
            res = searcher.search(item["q"])
            best = res.retrieval.best_dense_score if res.retrieval else 0.0
            print(f"  unanswerable [{res.path:<9}] best {best:.3f}"
                  f"  off_topic={item['off_topic']}  {item['q']}")
        print()
    print("FAIL" if failed else "PASS", "- pipeline targets")
    return 1 if failed else 0


def load_index(index_dir: Path):
    chunks = load_chunks(index_dir)
    manifest = json.loads((index_dir / "manifest.json").read_text(encoding="utf-8"))
    index = faiss.read_index(str(index_dir / "faiss.index"))
    if index.ntotal != len(chunks):
        raise SystemExit(f"index has {index.ntotal} rows but chunks.jsonl has {len(chunks)}; "
                         "rebuild the index")
    vectors = index.reconstruct_n(0, index.ntotal)
    return chunks, manifest, vectors


def rank_of(scores: np.ndarray, ids: list[str], expected: str) -> tuple[int, list[int]]:
    order = list(np.argsort(-scores))
    return order.index(ids.index(expected)) + 1, order


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true", help="only print misses and the summary")
    parser.add_argument("--min-recall", type=float, default=0.9, help="fail below this filtered Recall@3")
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--index-dir", type=Path, default=INDEX_DIR)
    parser.add_argument("--pipeline", action="store_true", help="evaluate the full Phase 3 search (Task 3.5)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.pipeline:
        return run_pipeline(args.quiet)

    chunks, manifest, vectors = load_index(args.index_dir)
    ids = [c["chunk_id"] for c in chunks]
    qs = yaml.safe_load(args.questions.read_text(encoding="utf-8"))
    embedder = FastEmbedder(manifest["embedding_model"])

    print(f"model {manifest['embedding_model']} (dim {manifest['dim']}), {len(chunks)} chunks, "
          f"{len(qs['answerable'])} answerable + {len(qs['unanswerable'])} unanswerable questions\n")
    if not args.quiet:
        print("SAMPLE CHUNKS")
        for i in (0, len(chunks) // 2, len(chunks) - 1):
            v = vectors[i]
            print(f"  {ids[i]:<36} dim={len(v)} |v|={np.linalg.norm(v):.3f} "
                  f"[{', '.join(f'{x:+.3f}' for x in v[:5])}, ...]")
        print()

    stats = {m: {"r1": 0, "r3": 0, "mrr": 0.0, "correct": [], "best_wrong": []}
             for m in ("unfiltered", "filtered")}
    for item in qs["answerable"]:
        if item["expected"] not in ids:
            raise SystemExit(f"expected chunk {item['expected']!r} is not in the index")
        qv = embedder.embed_query(item["q"])
        raw = vectors @ qv
        lines = []
        for mode in ("unfiltered", "filtered"):
            scores = raw
            if mode == "filtered" and item.get("scheme"):
                mask = np.array([c["scheme_id"] in (item["scheme"], None) for c in chunks])
                scores = np.where(mask, raw, -1.0)
            rank, order = rank_of(scores, ids, item["expected"])
            s = stats[mode]
            s["r1"] += rank == 1
            s["r3"] += rank <= 3
            s["mrr"] += 1 / rank
            s["correct"].append(float(scores[ids.index(item["expected"])]))
            s["best_wrong"].append(float(max(scores[i] for i in order[:5] if ids[i] != item["expected"])))
            if mode == "filtered":
                mark = "OK  " if rank <= 3 else "MISS"
                lines.append(f"{mark} [rank {rank}] {item['q']}  (expected {item['expected']})")
                lines += [f"       {scores[i]:.3f}  {ids[i]}"
                          + ("  <-" if ids[i] == item["expected"] else "")
                          for i in order[:5]]
        if not args.quiet or rank > 3:
            print("\n".join(lines))

    un_scores = []
    print("\nUNANSWERABLE (top match; scheme-named ones are expected to score high)")
    for item in qs["unanswerable"]:
        raw = vectors @ embedder.embed_query(item["q"])
        i = int(raw.argmax())
        un_scores.append((float(raw[i]), item))
        kind = "off-topic " if item["off_topic"] else "scheme    "
        print(f"  {raw[i]:.3f}  {kind} {item['q']}  -> {ids[i]}")

    n = len(qs["answerable"])
    print("\nSUMMARY")
    for mode, s in stats.items():
        print(f"  {mode:<10}  R@1 {s['r1'] / n:.2f}   R@3 {s['r3'] / n:.2f}   MRR {s['mrr'] / n:.2f}")
    f = stats["filtered"]
    margins = np.array(f["correct"]) - np.array(f["best_wrong"])
    off = [sc for sc, it in un_scores if it["off_topic"]]
    named = [sc for sc, it in un_scores if not it["off_topic"]]
    print(f"  correct-match score   min {min(f['correct']):.3f}  median {np.median(f['correct']):.3f}")
    print(f"  margin over best wrong  median {np.median(margins):+.3f}  min {margins.min():+.3f}")
    print(f"  unanswerable top score  off-topic max {max(off):.3f}   "
          f"scheme-named min {min(named):.3f} / max {max(named):.3f}")

    recall3 = f["r3"] / n
    if recall3 < args.min_recall:
        print(f"\nFAIL: filtered Recall@3 {recall3:.2f} < {args.min_recall}")
        return 1
    print(f"\nPASS: filtered Recall@3 {recall3:.2f} >= {args.min_recall}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
