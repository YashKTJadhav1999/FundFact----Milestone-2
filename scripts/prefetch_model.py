"""Download the embedding model at build time (Task 12.2).

    python -m scripts.prefetch_model

Railway runs this in the build step, so the ONNX model (~65 MB) is part of the
image under EMBED_CACHE_DIR and the API does not download it on every start.
It also checks that the configured model matches the one the index was built
with, so a mismatched deploy fails at build time instead of serving degraded.
"""

from __future__ import annotations

import json
import sys
import time

from config.settings import INDEX_DIR, get_settings
from pipeline.embed import FastEmbedder


def main() -> int:
    s = get_settings()
    manifest = json.loads((INDEX_DIR / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("embedding_model") != s.embed_model:
        print(f"EMBED_MODEL is {s.embed_model} but the index was built with {manifest.get('embedding_model')}",
              file=sys.stderr)
        return 1
    t0 = time.perf_counter()
    vec = FastEmbedder(s.embed_model).embed_query("warm up")
    print(f"model {s.embed_model} ready in {s.embed_cache_dir} (dim {len(vec)}, {time.perf_counter() - t0:.1f} s)")
    return 0 if len(vec) == manifest.get("dim") else 1


if __name__ == "__main__":
    sys.exit(main())
