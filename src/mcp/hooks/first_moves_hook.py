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

After the first fire, explicit whole-repo explore/study prompts still receive a
lightweight prediction block. That path does not pre-read files again; it only
lists suggested reads so the model can avoid broad exploratory sweeps.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
# UTF-8 stdout — Windows default cp1251 can't encode em-dashes etc.
# Without this, `print()` raises UnicodeEncodeError → bare-except swallows
# it → the hook silently emits NOTHING. See commit eb5f0cd for context.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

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

# D2 (token_reduction_audit_2026_05_04.md §1a): the cache_stats audit found 92
# Claude Read entries with 1 total hit. The most-stored entries — CLAUDE.md,
# AGENTS.md, README.md, CMakeLists.txt — were prefetched as "project baseline"
# moves but never re-read because the harness already loads them. CLAUDE.md is
# in the Claude Code system prompt; AGENTS.md is the equivalent for Codex.
# Skipping those frees up to 3 of the 5 prefetch slots for files the model
# actually calls Read on. Filtering only applies when the predictor's reason
# starts with "project baseline" — explicit user-mentioned files still prefetch.
_HARNESS_LOADED_BASENAMES_BY_AGENT: dict[str, frozenset[str]] = {
    "claude": frozenset({"claude.md"}),
    "codex": frozenset({"agents.md"}),
}


def _harness_already_loads(path: str, reason: str, agent: str) -> bool:
    """Return True if the harness-loaded basename + baseline-class reason
    indicates the prefetch would be wasted (file already in system prompt).
    """
    if not path:
        return False
    if not (reason or "").lower().startswith("project baseline"):
        return False
    skip = _HARNESS_LOADED_BASENAMES_BY_AGENT.get(agent.lower(), frozenset())
    if not skip:
        return False
    try:
        return os.path.basename(path).lower() in skip
    except Exception:
        return False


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


def _live_logic_enabled() -> bool:
    val = os.environ.get("WIZARD_FIRST_MOVES_LIVE_LOGIC")
    if val is None:
        return False
    return val.strip().lower() not in ("0", "false", "no", "off", "")


def _live_logic_mode() -> str:
    raw = os.environ.get("WIZARD_FIRST_MOVES_LIVE_LOGIC", "cached").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return "auto"
    if raw in {"cached", "live_bounded", "live_relaxed", "auto"}:
        return raw
    return "auto"


def _live_logic_timeout_ms() -> int:
    try:
        return max(100, min(5000, int(os.environ.get("WIZARD_FIRST_MOVES_LIVE_LOGIC_TIMEOUT_MS", "1500"))))
    except Exception:
        return 1500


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


# Per-prompt-hash gating: after the canonical first-of-session fire, allow a
# lightweight prediction emit on each NEW prompt in the same session. Without
# this gate the hook goes dark for follow-up prompts in the same repo —
# topdown's 1422-turn session fired 0 first_moves after the initial turn
# because every subsequent prompt routed to the secondary-repo path which
# requires a different directory mention.
_MAX_PROMPT_HASHES_PER_SESSION = 32


def _prompts_seen_path(session_id: str) -> Path | None:
    if not session_id:
        return None
    return _FIRED_DIR / f"{session_id}.prompts.json"


def _load_prompts_seen(session_id: str) -> dict:
    path = _prompts_seen_path(session_id)
    if path is None:
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _save_prompts_seen(session_id: str, seen: dict) -> None:
    path = _prompts_seen_path(session_id)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _already_fired_for_prompt(session_id: str, prompt_sha: str) -> bool:
    if not prompt_sha:
        return False
    seen = _load_prompts_seen(session_id)
    return prompt_sha in seen


def _mark_fired_for_prompt(session_id: str, prompt_sha: str) -> None:
    if not session_id or not prompt_sha:
        return
    seen = _load_prompts_seen(session_id)
    seen[prompt_sha] = int(time.time())
    # Trim to the most recent N entries so the file doesn't grow unbounded
    # across a long session.
    if len(seen) > _MAX_PROMPT_HASHES_PER_SESSION:
        ordered = sorted(seen.items(), key=lambda kv: kv[1])
        keep = ordered[-_MAX_PROMPT_HASHES_PER_SESSION:]
        seen = dict(keep)
    _save_prompts_seen(session_id, seen)


def _persist_followup_predicted_paths(cwd: str, session_id: str,
                                       reads: list) -> None:
    """Mirror graphify_scout's predicted_paths convention so the next
    short anaphoric prompt can re-surface these predictions via
    graphify_scout_hook._maybe_emit_anaphora. Without this bridge, the
    anaphora gate has nothing to re-surface unless graphify_scout itself
    fired on a prior turn — many sessions never trigger graphify (no
    verb-trigger prompts). Closing the loop here means first_moves
    predictions ALSO feed anaphora.
    """
    if not reads:
        return
    paths = []
    base = Path(cwd) if cwd else None
    for m in reads[:8]:
        p = m.payload.get("file_path") or ""
        if not p:
            continue
        # Absolutise to match the smart_tool_gate's compare-shape.
        try:
            pp = Path(p)
            if not pp.is_absolute() and base is not None:
                pp = base / p
            paths.append(str(pp))
        except Exception:
            paths.append(p)
    if not paths:
        return
    try:
        parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)
        from hook_utils import (  # type: ignore
            load_session_state, save_session_state,
        )
        state = load_session_state(cwd, session_id) or {}
        state["predicted_paths"] = {
            "ts": time.time(),
            "paths": paths,
            "source": "first_moves_followup",
        }
        # Reset graphify's consumption flag so the gate re-engages on the
        # next Read in this session.
        state["graphify_path_consumed"] = 0
        save_session_state(state, cwd, session_id)
    except Exception:
        pass


def _emit_lightweight_prediction(cwd: str, prompt: str, session_id: str) -> dict | None:
    """Run predict() and emit suggested reads WITHOUT pre-caching contents.

    Used on second-and-later prompts in the same session. The first-fire
    path does the expensive prefetch (pre-reading files into tool_cache);
    follow-up prompts just surface predictions as advisory hints. Returns
    a hookSpecificOutput payload or None when prediction yields nothing.

    Also persists predicted_paths in session_state so graphify_scout's
    anaphora gate can re-surface these predictions on the next short
    follow-up prompt (closing the prediction → re-surface loop).
    """
    if move_predictor is None:
        return None
    try:
        bundle = move_predictor.predict(cwd, prompt)
    except Exception:
        return None
    if not bundle.moves or bundle.confidence < 0.30:
        return None
    reads = [m for m in bundle.moves if m.kind == "read"]
    other = [m for m in bundle.moves if m.kind in {"glob", "grep", "bash"}]
    # Persist predictions BEFORE building the body so the state write
    # happens even if the body assembly raises.
    _persist_followup_predicted_paths(cwd, session_id, reads)
    lines = [
        f"first_moves follow-up prediction (intent={bundle.intent}, "
        f"confidence={bundle.confidence:.2f}). New prompt hash this "
        f"session — not pre-cached, call Read directly if useful:",
        "",
    ]
    for m in reads[:5]:
        path = m.payload.get("file_path") or ""
        if path:
            lines.append(f"  - read {path}  (conf {m.confidence:.2f}; {m.reason})")
    if other:
        lines.append("")
        for m in other[:3]:
            try:
                payload_str = json.dumps(m.payload, ensure_ascii=False)
            except Exception:
                payload_str = str(m.payload)
            lines.append(f"  - {m.kind} {payload_str}  (conf {m.confidence:.2f}; {m.reason})")
    body = "\n".join(lines)
    if len(body) > MAX_CONTEXT_CHARS:
        body = body[: MAX_CONTEXT_CHARS - 60] + "\n... (truncated)"
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": body,
        }
    }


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


def _warm_project_context(project_dir: str, prompt: str) -> dict | None:
    """Warm shared per-project baseline Reads. Fail-open for hook safety."""
    if tool_cache is None:
        return None
    try:
        return tool_cache.warm_project_context(
            project_dir,
            prompt=prompt,
            source_agent=_agent_from_env() or "claude",
        )
    except Exception:
        return None


def _build_context_block(bundle, prefetched: list[tuple[str, int]],
                         excerpt_path: str | None, excerpt_text: str | None,
                         elapsed_ms: int,
                         project_warm: dict | None = None) -> str:
    lines = [
        f"first_moves_hook fired (intent={bundle.intent}, "
        f"confidence={bundle.confidence:.2f}, took {elapsed_ms}ms).",
        "",
    ]
    for note in (getattr(bundle, "notes", None) or []):
        lines.append(f"  · {note}")
    if getattr(bundle, "notes", None):
        lines.append("")
    if project_warm and project_warm.get("status") == "ok":
        action = "created" if project_warm.get("first_warm") else "refreshed"
        lines.append(
            "Project cache "
            f"{action}: {project_warm.get('stored', 0)} stored, "
            f"{project_warm.get('existing', 0)} already hot."
        )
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
    """Emit lightweight suggestions for post-start whole-repo exploration.

    If the prompt names another on-disk directory, predict against that target.
    If it asks to study/explore the current repo as a whole, predict against
    session_cwd again even after the canonical once-per-session prefetch.
    Returns a hookSpecificOutput payload or None when nothing should be added.

    Does NOT pre-execute reads — secondary repos may be unrelated to the
    session's actual cwd, so writing into tool_cache could mislead later turns.
    Strict caps: at most 2 secondary repos surfaced, at most 4 moves each.
    """
    if move_predictor is None:
        return None
    intent = move_predictor.classify_intent(prompt)
    whole_repo_explore = move_predictor.is_whole_repo_explore_prompt(prompt)
    if intent not in {"explore", "research", "review", "audit", "explain"}:
        return None
    # Catch absolute paths AND relative paths that resolve under session cwd.
    paths = move_predictor.extract_paths(prompt, project_root=session_cwd)
    # Fall back: if the user said "explore the repo" / "study the project" but
    # didn't name a path, target the session cwd itself.
    if not paths and whole_repo_explore and session_cwd and os.path.isdir(session_cwd):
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
        "first_moves whole-repo prediction — suggested reads for this "
        "study/explore turn (NOT pre-cached; call Read directly if you "
        "decide to follow them):"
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
        # First, check if the prompt names a DIFFERENT repo — that path
        # is unchanged. Same-repo follow-ups fall through to the
        # per-prompt-hash lightweight predictor below.
        secondary = _maybe_predict_secondary_repo(prompt, cwd)
        if secondary:
            _emit(secondary)
            sys.exit(0)
        # Per-prompt-hash gating: emit a lightweight prediction (no
        # pre-cache writes) for prompts we haven't seen this session.
        # Topdown forensic (2026-05-11): 1422-turn session fired 0
        # first_moves after the initial turn because every subsequent
        # prompt routed to the secondary-repo path (which requires a
        # different directory mention) and same-repo follow-ups got
        # nothing. This gate keeps prediction available across follow-ups.
        try:
            prompt_sha = hashlib.sha1(
                prompt.encode("utf-8", "ignore")
            ).hexdigest()[:12]
        except Exception:
            prompt_sha = ""
        if prompt_sha and not _already_fired_for_prompt(session_id, prompt_sha):
            light = _emit_lightweight_prediction(cwd, prompt, session_id)
            if light:
                _mark_fired_for_prompt(session_id, prompt_sha)
                _emit(light)
        sys.exit(0)

    project_warm = _warm_project_context(cwd, prompt)

    started = time.time()
    # Try the warm embedding daemon for embedding-NN only if it is already
    # running. Spawning can wait several seconds, which is too much for a
    # prompt hook; scheduled/session-start warmup owns that path.
    query_embedding = None
    if embed_client is not None and _embedding_enabled():
        try:
            import numpy as np  # type: ignore
            raw = embed_client.embed_query(prompt, timeout=0.25, auto_spawn=False)
            if raw and len(raw) >= 4:
                query_embedding = np.frombuffer(raw, dtype=np.float32)
        except Exception:
            query_embedding = None
    try:
        bundle = move_predictor.predict(cwd, prompt, query_embedding=query_embedding)
    except Exception:
        _mark_fired(session_id)
        sys.exit(0)

    if _live_logic_enabled():
        try:
            existing_reads = [
                m.payload.get("file_path")
                for m in bundle.moves
                if m.kind == "read" and m.payload.get("file_path")
            ]
            advice = move_predictor.logic_advice(
                cwd,
                prompt,
                existing_read_paths=existing_reads,
                logic_overlay_path=(
                    Path(os.environ["WIZARD_FIRST_MOVES_LOGIC_OVERLAY"])
                    if os.environ.get("WIZARD_FIRST_MOVES_LOGIC_OVERLAY")
                    else None
                ),
                logic_mode=_live_logic_mode(),
                max_additions=1,
                min_score=0.85,
                started_at=started,
                timeout_ms=_live_logic_timeout_ms(),
            )
            existing_keys = {move_predictor._path_key(path) for path in existing_reads if path}
            accepted = 0
            for candidate in advice.get("candidates") or []:
                path = candidate.get("path")
                if not path:
                    continue
                key = move_predictor._path_key(path)
                if key in existing_keys:
                    continue
                move = move_predictor.Move(
                    kind="read",
                    payload={
                        "file_path": path,
                        "source_layer": str(
                            candidate.get("source_layer") or "cached_overlay"
                        ),
                        "logic_mode": str(advice.get("mode") or ""),
                    },
                    confidence=min(0.84, 0.50 + 0.34 * float(candidate.get("score") or 0.0)),
                    reason=str(candidate.get("reason") or "live cached logic advice"),
                )
                reads_before = [m for m in bundle.moves if m.kind == "read"]
                if len(reads_before) < MAX_FILES_TO_PREREAD:
                    bundle.moves.append(move)
                else:
                    replace_idx = None
                    replace_conf = move.confidence
                    read_seen = 0
                    for idx, existing_move in enumerate(bundle.moves):
                        if existing_move.kind != "read":
                            continue
                        read_seen += 1
                        if read_seen > MAX_FILES_TO_PREREAD:
                            break
                        if str(existing_move.reason or "").startswith("project baseline") and existing_move.confidence >= 0.9:
                            continue
                        if existing_move.confidence < replace_conf:
                            replace_idx = idx
                            replace_conf = existing_move.confidence
                    if replace_idx is not None:
                        old = bundle.moves[replace_idx].payload.get("file_path")
                        if old:
                            existing_keys.discard(move_predictor._path_key(old))
                        bundle.moves[replace_idx] = move
                    elif sum(1 for m in bundle.moves if m.kind == "read") < move_predictor.MAX_FILE_READS:
                        bundle.moves.append(move)
                    else:
                        continue
                existing_keys.add(key)
                accepted += 1
            bundle.notes.append(
                f"live logic advice: {advice.get('status')} mode={advice.get('mode')} ({accepted} accepted)"
            )
            if first_moves_db is not None:
                try:
                    first_moves_db.record_logic_advice(
                        cwd,
                        mode=str(advice.get("mode") or ""),
                        status=str(advice.get("status") or ""),
                        elapsed_ms=advice.get("elapsed_ms"),
                        candidates=len(advice.get("candidates") or []),
                        accepted=accepted,
                        sources=advice.get("sources") or [],
                        timeout=move_predictor._logic_advice_has_timeout(advice),
                    )
                except Exception:
                    pass
        except Exception:
            bundle.notes.append("live logic advice: failed-open")

    if not bundle.moves or bundle.confidence < 0.30:
        _mark_fired(session_id)
        sys.exit(0)

    # Pre-execute Reads, write results into tool_cache.
    # D2: filter harness-loaded baselines (CLAUDE.md for Claude, AGENTS.md for
    # Codex) BEFORE the slot cap so we don't waste 3-of-5 slots on files the
    # harness already loaded into the system prompt.
    agent = _agent_from_env() or "claude"
    skipped_harness: list[str] = []
    candidate_reads = []
    for m in bundle.moves:
        if m.kind != "read":
            continue
        path = m.payload.get("file_path")
        if path and _harness_already_loads(path, m.reason or "", agent):
            skipped_harness.append(path)
            continue
        candidate_reads.append(m)
    reads = candidate_reads[:MAX_FILES_TO_PREREAD]
    prefetched: list[tuple[str, int]] = []
    prefetched_metadata: dict[str, dict] = {}
    excerpt_path: str | None = None
    excerpt_text: str | None = None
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
        move_meta = {}
        for key in ("source_layer", "logic_mode"):
            value = move.payload.get(key)
            if value:
                move_meta[key] = value
        if move_meta:
            prefetched_metadata[path] = move_meta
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
                path_metadata=prefetched_metadata,
            )
        except Exception:
            pass

    if skipped_harness:
        bundle.notes.append(
            "skipped harness-loaded baselines (already in system prompt): "
            + ", ".join(os.path.basename(p) for p in skipped_harness)
        )

    elapsed_ms = int((time.time() - started) * 1000)
    context = _build_context_block(
        bundle, prefetched, excerpt_path, excerpt_text, elapsed_ms, project_warm,
    )

    _emit({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    })


if __name__ == "__main__":
    main()
