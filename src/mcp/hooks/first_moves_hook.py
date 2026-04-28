#!/usr/bin/env python3
"""UserPromptSubmit hook — predict & pre-warm the first 5–10 moves.

The hook fires on every user prompt but acts only on the FIRST turn of a
session (idempotency flag stored as a file under
~/.claude/cache/first_moves_fired/<session_id>). On first turn it:

  1. calls move_predictor.predict() with (cwd, prompt) to rank likely reads /
     greps / bash commands;
  2. speculatively executes the predicted Reads (capped MAX_BYTES_PER_FILE
     each, MAX_FILES total) and writes the results into tool_cache.sqlite
     under the canonical Read keys — so the next time the model (or any
     spawned Explore subagent) calls Read on those paths the global cache
     short-circuits and no tokens are spent;
  3. emits a compact additionalContext (~≤ 1.5k tokens) listing what's been
     warmed and a 60-line excerpt of the highest-confidence file.

Gated by env var WIZARD_FIRST_MOVES (set to "0" to disable). Fail-open: any
exception exits 0 with no output. The hook never blocks user input.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))      # src/mcp
sys.path.insert(0, str(_HERE))              # src/mcp/hooks

try:
    import tool_cache  # type: ignore
except ImportError:
    tool_cache = None
try:
    import move_predictor  # type: ignore
except ImportError:
    move_predictor = None
try:
    import first_moves_db  # type: ignore
except ImportError:
    first_moves_db = None
try:
    import embed_client  # type: ignore
except ImportError:
    embed_client = None
try:
    from cache_config import _ttl_for, _agent_from_env  # type: ignore
except ImportError:
    def _ttl_for(_tool: str) -> int: return 0
    def _agent_from_env() -> str: return "claude"

import hashlib


MAX_BYTES_PER_FILE = 64_000
MAX_FILES_TO_PREREAD = 5
MAX_CONTEXT_CHARS = 6_000   # ≈ 1.5k tokens
EXCERPT_LINES = 60

_FIRED_DIR = Path.home() / ".claude" / "cache" / "first_moves_fired"


def _enabled() -> bool:
    val = os.environ.get("WIZARD_FIRST_MOVES")
    if val is None:
        return True
    return val.strip() not in ("0", "false", "no", "off", "")


def _embedding_enabled() -> bool:
    """Embedding-NN: ON by default. The hook fails open if the embedding
    index is missing or the daemon hasn't spawned yet — predictor still
    runs the heuristic layers and returns a useful bundle. Disable
    explicitly via WIZARD_FIRST_MOVES_EMBED=0."""
    val = os.environ.get("WIZARD_FIRST_MOVES_EMBED")
    if val is None:
        return True
    return val.strip().lower() not in ("0", "false", "no", "off", "")


def _already_fired(session_id: str) -> bool:
    if not session_id:
        return False
    try:
        marker = _FIRED_DIR / f"{session_id}.flag"
        return marker.exists()
    except OSError:
        return False


def _mark_fired(session_id: str) -> None:
    if not session_id:
        return
    try:
        _FIRED_DIR.mkdir(parents=True, exist_ok=True)
        marker = _FIRED_DIR / f"{session_id}.flag"
        marker.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass


def _read_file_capped(path: str) -> str | None:
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    if size <= 0:
        return None
    cap = min(size, MAX_BYTES_PER_FILE)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(cap)
    except OSError:
        return None


def _store_read_in_cache(path: str, raw: str, project_dir: str) -> bool:
    """Mirror the envelope shape posttool_cache_hook writes for Read so a
    later cache-hit lookup returns identical bytes. Returns True on success."""
    if tool_cache is None:
        return False
    try:
        full_key = tool_cache.canonical_key("Read", {"file_path": path})
        existing = tool_cache.probe(full_key, tool_name_hint="Read")
        if existing is not None:
            return True   # already cached; nothing to do
        envelope = {"type": "text", "file": {"filePath": path, "content": raw}}
        full_output = json.dumps(envelope, ensure_ascii=False)
        canonical_input = json.dumps({"file_path": path}, sort_keys=True, ensure_ascii=False)
        tool_cache.put(
            key=full_key,
            tool_name="Read",
            canonical_input=canonical_input,
            output_text=full_output,
            file_deps=[path],
            project_dir=project_dir,
            ttl=_ttl_for("Read"),
            source_agent=_agent_from_env() or "claude",
            source_trust="prefetch",
        )
        return True
    except Exception:
        return False


def _build_context_block(bundle, prefetched: list[tuple[str, int]],
                         excerpt_path: str | None, excerpt_text: str | None,
                         elapsed_ms: int) -> str:
    lines = [
        f"first_moves_hook fired (intent={bundle.intent}, "
        f"confidence={bundle.confidence:.2f}, took {elapsed_ms}ms).",
        "",
    ]
    for note in (getattr(bundle, "notes", None) or []):
        lines.append(f"  · {note}")
    if getattr(bundle, "notes", None):
        lines.append("")
    if prefetched:
        lines.append("Pre-read into the global tool_cache (any subsequent Read on")
        lines.append("these paths is a free cache hit, including from spawned subagents):")
        for path, nbytes in prefetched:
            lines.append(f"  - {path}  ({nbytes} bytes)")
        lines.append("")
    other_hints = [
        m for m in bundle.moves
        if m.kind in {"glob", "grep", "bash"}
    ]
    if other_hints:
        lines.append("Predicted further moves (not pre-executed; do them only if useful):")
        for m in other_hints[:6]:
            payload = json.dumps(m.payload, ensure_ascii=False)
            lines.append(f"  - {m.kind} {payload}  -- {m.reason}")
        lines.append("")
    if excerpt_path and excerpt_text:
        lines.append(f"Excerpt of {excerpt_path} (first {EXCERPT_LINES} lines):")
        lines.append("```")
        lines.extend(excerpt_text.splitlines()[:EXCERPT_LINES])
        lines.append("```")
        lines.append("")
    if bundle.intent == "explore" and any(m.kind == "glob" for m in bundle.moves):
        lines.append("If you were about to spawn parallel Explore subagents to survey")
        lines.append("these directories, the most-relevant files are already cached —")
        lines.append("a single direct Read pass is usually faster and cheaper.")
    block = "\n".join(lines)
    if len(block) > MAX_CONTEXT_CHARS:
        block = block[: MAX_CONTEXT_CHARS - 80] + "\n... (truncated)"
    return block


def _emit(payload: dict | None) -> None:
    if not payload:
        sys.exit(0)
    try:
        print(json.dumps(payload, ensure_ascii=False))
    except Exception:
        pass
    sys.exit(0)


def _maybe_predict_secondary_repo(prompt: str, session_cwd: str) -> dict | None:
    """When the user prompt mentions an absolute path to a *different* on-disk
    directory and the intent looks exploratory, run the predictor against that
    path and emit its suggested moves as a hint. Returns a hookSpecificOutput
    payload or None when nothing should be added.

    Does NOT pre-execute reads — secondary repos may be unrelated to the
    session's actual cwd, so writing into tool_cache could mislead later turns.
    Strict caps: at most 2 secondary repos surfaced, at most 4 moves each.
    """
    if move_predictor is None:
        return None
    intent = move_predictor.classify_intent(prompt)
    if intent not in {"explore", "research", "review", "audit", "explain"}:
        return None
    # Catch absolute paths AND relative paths that resolve under session cwd.
    paths = move_predictor.extract_paths(prompt, project_root=session_cwd)
    # Fall back: if the user said "explore the repo" / "survey both repos" but
    # didn't name a path, target the session cwd itself (the canonical
    # once-per-session fire is over, but a fresh exploratory turn deserves a
    # repeat).
    if not paths and session_cwd and os.path.isdir(session_cwd):
        paths = [session_cwd]
    if not paths:
        return None
    session_norm = os.path.normcase(os.path.normpath(session_cwd or ""))
    blocks: list[str] = []
    for raw in paths[:2]:
        try:
            target_dir = raw if os.path.isdir(raw) else os.path.dirname(raw)
            if not target_dir or not os.path.isdir(target_dir):
                continue
        except OSError:
            continue
        norm = os.path.normcase(os.path.normpath(target_dir))
        # Allow re-firing for the session cwd ONLY when the user explicitly
        # asked to re-explore — i.e. the prompt names the cwd as a path or
        # we fell back to it because no other paths were found.
        try:
            bundle = move_predictor.predict(target_dir, prompt)
        except Exception:
            continue
        reads = [m for m in bundle.moves if m.kind == "read"][:4]
        if not reads:
            continue
        blocks.append(f"Predictor for `{target_dir}` (intent={bundle.intent}, "
                      f"conf={bundle.confidence:.2f}):")
        for m in reads:
            blocks.append(
                f"  - read {m.payload.get('file_path')}  "
                f"(conf {m.confidence:.2f}; {m.reason})"
            )
        blocks.append("")
    if not blocks:
        return None
    header = (
        "first_moves secondary prediction — the user's prompt mentions a "
        "different repo than this session's cwd. Suggested reads (NOT "
        "pre-cached; call Read directly if you decide to follow them):"
    )
    context = header + "\n\n" + "\n".join(blocks).rstrip()
    if len(context) > MAX_CONTEXT_CHARS:
        context = context[: MAX_CONTEXT_CHARS - 60] + "\n... (truncated)"
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    }


def main() -> None:
    if not _enabled():
        sys.exit(0)
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    session_id = (
        event.get("session_id")
        or event.get("sessionId")
        or os.environ.get("CLAUDE_SESSION_ID")
        or ""
    )
    cwd = (
        event.get("cwd")
        or event.get("project_dir")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )
    prompt = event.get("prompt") or event.get("user_input") or ""
    if not prompt or len(prompt.strip()) < 3:
        sys.exit(0)
    # Skip slash commands (they have their own routing).
    if prompt.lstrip().startswith("/"):
        sys.exit(0)
    if move_predictor is None:
        sys.exit(0)

    # If the canonical session-start fire has already happened but the user is
    # now asking us to study a *different* repo (mid-session), still emit a
    # secondary prediction targeted at the mentioned repo. Detected by intent
    # being "explore" + at least one explicit absolute path that is a real
    # directory and is NOT the session's own cwd. We do NOT pre-cache file
    # contents in this path (the user's prompt isn't necessarily about the
    # session's repo, so writing into tool_cache could mislead later turns);
    # we just emit the predictor's suggested moves as a hint.
    if _already_fired(session_id):
        secondary = _maybe_predict_secondary_repo(prompt, cwd)
        if secondary:
            _emit(secondary)
        sys.exit(0)

    started = time.time()
    # Try the warm embedding daemon for embedding-NN. Strict 250ms budget so
    # a slow / missing daemon never blocks the hook. None on any failure ->
    # the predictor falls back to the heuristic-only path.
    query_embedding = None
    if embed_client is not None and _embedding_enabled():
        try:
            import numpy as np  # type: ignore
            raw = embed_client.embed_query(prompt, timeout=0.25, auto_spawn=True)
            if raw and len(raw) >= 4:
                query_embedding = np.frombuffer(raw, dtype=np.float32)
        except Exception:
            query_embedding = None
    try:
        bundle = move_predictor.predict(cwd, prompt, query_embedding=query_embedding)
    except Exception:
        _mark_fired(session_id)
        sys.exit(0)

    if not bundle.moves or bundle.confidence < 0.30:
        _mark_fired(session_id)
        sys.exit(0)

    # Pre-execute Reads, write results into tool_cache.
    prefetched: list[tuple[str, int]] = []
    excerpt_path: str | None = None
    excerpt_text: str | None = None
    reads = [m for m in bundle.moves if m.kind == "read"][:MAX_FILES_TO_PREREAD]
    for move in reads:
        path = move.payload.get("file_path")
        if not path:
            continue
        raw = _read_file_capped(path)
        if raw is None:
            continue
        ok = _store_read_in_cache(path, raw, cwd)
        if not ok:
            continue
        prefetched.append((path, len(raw)))
        if excerpt_path is None:
            excerpt_path = path
            excerpt_text = raw

    _mark_fired(session_id)

    # Record this fire in the per-repo .first_moves.db so the predictor can
    # learn over time which paths actually matter for this project.
    if first_moves_db is not None and prefetched:
        try:
            prompt_hash = hashlib.sha256(prompt.encode("utf-8", errors="ignore")).hexdigest()
            first_moves_db.record_prefetch(
                project_root=cwd,
                session_id=session_id,
                prompt_sha256=prompt_hash,
                intent=bundle.intent,
                paths=[p for p, _ in prefetched],
                confidence=bundle.confidence,
            )
        except Exception:
            pass

    elapsed_ms = int((time.time() - started) * 1000)
    context = _build_context_block(bundle, prefetched, excerpt_path, excerpt_text, elapsed_ms)

    _emit({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    })


if __name__ == "__main__":
    main()
