#!/usr/bin/env python3
"""Pre-compute embeddings for every session in the first_moves corpus.

Runs offline (sentence-transformers model load takes 5-30s — far too slow for
hooks). Output: a numpy float32 matrix saved as `data/first_moves_embeddings.npy`
plus a sidecar JSON `data/first_moves_embedding_meta.json` mapping matrix row
index back to the corpus row's session_id + project_root + tool_calls.

The predictor's optional embedding-NN path (controlled by
`WIZARD_FIRST_MOVES_EMBED=1`) loads this matrix and treats it as a read-only
nearest-neighbor index over user prompts. A query at predict time embeds
the current prompt, runs a single matrix-vector multiply, takes top-k by
cosine similarity, and surfaces the matching sessions' first 5 file reads
as additional candidate moves.

Re-run after every corpus rebuild.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CORPUS = REPO / "data" / "first_moves_corpus.jsonl"
DEFAULT_MATRIX = REPO / "data" / "first_moves_embeddings.npy"
DEFAULT_META = REPO / "data" / "first_moves_embedding_meta.json"

# Allow embedding model load even though we're in a Python script context.
# The session_start hooks set WIZARD_HOOK=1 to suppress the model load —
# we explicitly clear it here because this script is the legitimate offline
# indexer.
import os
os.environ.pop("WIZARD_HOOK", None)


def _load_corpus(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    parser.add_argument("--meta", type=Path, default=DEFAULT_META)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    sys.path.insert(0, str(REPO / "src" / "mcp"))
    try:
        import numpy as np
        from sentence_transformers import SentenceTransformer  # noqa: F401
    except ImportError as exc:
        print(f"missing deps: {exc}", file=sys.stderr)
        return 2

    rows = _load_corpus(args.corpus)
    if not rows:
        print(f"no rows in {args.corpus}", file=sys.stderr)
        return 1

    if not args.quiet:
        print(f"loading embedding model (~5-30s cold)...", file=sys.stderr, flush=True)
    started = time.time()
    import embedding_utils  # type: ignore
    model = embedding_utils.get_model()
    if model is None:
        print("embedding model unavailable", file=sys.stderr)
        return 3
    if not args.quiet:
        print(f"model loaded in {time.time()-started:.1f}s; "
              f"embedding {len(rows)} prompts...", file=sys.stderr)

    # Encode in batches so memory stays bounded.
    BATCH = 64
    texts = [r.get("first_user_text") or "" for r in rows]
    matrices: list = []
    for i in range(0, len(texts), BATCH):
        chunk = texts[i:i + BATCH]
        vecs = model.encode(chunk, normalize_embeddings=True, show_progress_bar=False)
        matrices.append(vecs.astype(np.float32))
        if not args.quiet and (i // BATCH) % 10 == 0:
            print(f"... {i+len(chunk)}/{len(texts)}", file=sys.stderr)
    matrix = np.vstack(matrices) if matrices else np.zeros((0, embedding_utils.EMBEDDING_DIM), dtype=np.float32)

    args.matrix.parent.mkdir(parents=True, exist_ok=True)
    np.save(args.matrix, matrix)

    meta = {
        "generated_at": int(time.time()),
        "rows": len(rows),
        "embedding_dim": int(matrix.shape[1]) if matrix.size else embedding_utils.EMBEDDING_DIM,
        "model": "all-MiniLM-L6-v2",
        "entries": [
            {
                "session_id": r.get("session_id"),
                "project_root": r.get("project_root"),
                "source_agent": r.get("source_agent"),
                "intent_text_head": (r.get("first_user_text") or "")[:120],
                "tool_calls": r.get("tool_calls") or [],
            }
            for r in rows
        ],
    }
    with args.meta.open("w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False)
    if not args.quiet:
        print(f"wrote matrix shape={matrix.shape} → {args.matrix}", file=sys.stderr)
        print(f"wrote meta {len(meta['entries'])} entries → {args.meta}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
