#!/usr/bin/env python3
"""PreToolUse hook — Agent / Explore subagent context injection.

When the model dispatches an Agent tool call (especially with
subagent_type=Explore) it usually does so to "look around the codebase". The
companion `first_moves_hook` may already have warmed `tool_cache.sqlite`
with the most-relevant file contents on the first user turn — but the model
has no way of knowing the cache is hot for a particular query unless we
tell it.

This hook intercepts every Agent tool call and, when there is a meaningful
overlap between the Agent's prompt and the warmed paths, attaches an
additionalContext block listing them. The spawned subagent inherits the
same cache, so any Read/Grep/Glob it issues on those paths becomes a free
cache hit.

Modes (env var WIZARD_EXPLORE_INTERCEPT_MODE):
  off   — disable entirely
  hint  — pass through, attach context. SAFE DEFAULT.
  deny  — short-circuit the Agent call, return the cached findings as
          permissionDecisionReason. Aggressive — only enable after telemetry.

Fail-open: any exception emits empty stdout (passthrough) and exits 0.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# Hook output may contain non-ASCII chars (em-dash, smart quotes etc).
# Default Windows stdout encoding is often cp1251 which can't encode them
# → print() raises UnicodeEncodeError → bare-except swallows it →
# the hook silently emits NOTHING and the deny payload is lost. Force
# UTF-8 with replace-on-error so encoding can never fail.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE))

try:
    import tool_cache  # type: ignore
    from tool_cache import _normalize_path as _norm_path  # type: ignore
except ImportError:
    tool_cache = None
    def _norm_path(p: str) -> str:
        return p
try:
    import move_predictor  # type: ignore
except ImportError:
    move_predictor = None


MAX_CACHED_PATHS_LISTED = 10
MAX_CONTEXT_CHARS = 4_000


def _mode() -> str:
    """Default DENY (2026-04-28): the user explicitly asked us to block
    Explore agent dispatches and force callers through
    mcp__wizard__first_moves_predict instead. Set WIZARD_EXPLORE_INTERCEPT_MODE
    to `hint` for the older additive behaviour or `off` to disable entirely."""
    val = (os.environ.get("WIZARD_EXPLORE_INTERCEPT_MODE") or "deny").strip().lower()
    if val in ("off", "0", "false", "no", "disabled"):
        return "off"
    if val in ("hint", "warn", "warning"):
        return "hint"
    return "deny"


def _agent_summary(tool_input: dict) -> tuple[str, str, str]:
    """Return (subagent_type, description, prompt) of the Agent call."""
    return (
        str(tool_input.get("subagent_type") or ""),
        str(tool_input.get("description") or ""),
        str(tool_input.get("prompt") or ""),
    )


def _list_warmed_reads(project_dir: str) -> list[str]:
    """Read tool_cache for currently-warm Read entries scoped to project_dir.
    Cheap query; capped to MAX_CACHED_PATHS_LISTED."""
    if tool_cache is None:
        return []
    try:
        c = tool_cache._conn()  # noqa: SLF001 — cache exposes _conn intentionally
    except Exception:
        return []
    try:
        normalized = _norm_path(project_dir) if project_dir else project_dir
        rows = c.execute(
            """
            SELECT canonical_input
              FROM tool_cache
             WHERE tool_name = 'Read'
               AND (project_dir = ? OR project_dir IS NULL)
               AND last_hit_at >= ?
          ORDER BY last_hit_at DESC
             LIMIT ?
            """,
            (normalized, time.time() - 3600 * 6, MAX_CACHED_PATHS_LISTED * 2),
        ).fetchall()
    except Exception:
        return []
    paths: list[str] = []
    for (canonical_input,) in rows:
        try:
            obj = json.loads(canonical_input)
        except Exception:
            continue
        fp = obj.get("file_path")
        if fp and fp not in paths:
            paths.append(fp)
        if len(paths) >= MAX_CACHED_PATHS_LISTED:
            break
    return paths


def _relevant(paths: list[str], agent_text: str) -> list[str]:
    """Filter cached paths to those plausibly relevant to the Agent prompt.

    A path is considered relevant if any of these are true:
      - the prompt mentions a substring of the path's basename or a parent dir,
      - the prompt mentions one of the paths verbatim,
      - the prompt is short (≤ 60 words) — in which case all warmed paths are
        listed since the Agent will likely scan the whole project anyway.
    """
    if not paths:
        return []
    text_lower = (agent_text or "").lower()
    if not text_lower:
        return paths[:MAX_CACHED_PATHS_LISTED]
    word_count = len(text_lower.split())
    if word_count <= 60:
        return paths[:MAX_CACHED_PATHS_LISTED]
    keep: list[str] = []
    for p in paths:
        base = os.path.basename(p).lower()
        parent = os.path.basename(os.path.dirname(p)).lower()
        if (base and base in text_lower) or (parent and parent in text_lower):
            keep.append(p)
        elif p.lower() in text_lower:
            keep.append(p)
        if len(keep) >= MAX_CACHED_PATHS_LISTED:
            break
    return keep


def _build_hint(paths: list[str], subagent_type: str) -> str:
    head = (
        f"Cache pre-warmed by first_moves_hook. The following file(s) are "
        f"already in tool_cache.sqlite — any Read against them by this "
        f"{subagent_type or 'sub'}agent is a free cache hit (no tokens spent "
        f"on the file body):"
    )
    body = "\n".join(f"  - {p}" for p in paths[:MAX_CACHED_PATHS_LISTED])
    tail = (
        "\nIf one or two direct Reads cover what you need, prefer them over a "
        "broad Glob/Grep sweep."
    )
    msg = f"{head}\n{body}{tail}"
    if len(msg) > MAX_CONTEXT_CHARS:
        msg = msg[: MAX_CONTEXT_CHARS - 60] + "\n... (truncated)"
    return msg


def _build_deny_reason(paths: list[str], project_dir: str) -> str:
    """When mode=deny, return a denial reason that explicitly redirects the
    caller to `mcp__wizard__first_moves_predict` (and warm-cache hits) so the
    model doesn't burn 70k+ tokens spawning an Explore subagent for an
    opening-sweep task that the predictor already covers.
    """
    head = (
        "explore_intercept_hook: blocking Explore subagent dispatch.\n"
        "\n"
        "Explore agents historically consume 70k–80k tokens just surveying "
        "the codebase. Use one of these instead:\n"
        "  1. `mcp__wizard__first_moves_predict(project_root=..., prompt=...)` — "
        "returns the most-likely-relevant Reads ranked by intent + per-repo "
        "frequency + embedding-NN over historical sessions.\n"
        "  2. Call Read directly on the paths the predictor surfaces; for "
        "anything already in tool_cache.sqlite the call is a free cache hit.\n"
        "  3. For genuinely broad/open-ended exploration the predictor can't "
        "cover, use Repomix (~6.8× cheaper than an Explore subagent on this "
        "codebase per the 2026-05-04 benchmark): "
        "`mcp__repomix__pack_codebase(directory=<repo>, compress=True)` once, "
        "then `mcp__repomix__grep_repomix_output` / `read_repomix_output` "
        "against the pack. Schemas are deferred — load via "
        "`ToolSearch(query=\"select:mcp__repomix__pack_codebase,mcp__repomix__grep_repomix_output,mcp__repomix__read_repomix_output\")` first.\n"
        "  4. Last-resort escape hatch: set WIZARD_EXPLORE_INTERCEPT_MODE=off "
        "in the spawning env and retry."
    )
    if paths:
        body = "\n".join(f"  - {p}" for p in paths[:MAX_CACHED_PATHS_LISTED])
        head += f"\n\nAlready warm in tool_cache for `{project_dir}`:\n{body}"
    return head


def main() -> None:
    mode = _mode()
    if mode == "off":
        sys.exit(0)

    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    if (event.get("tool_name") or "") != "Agent":
        sys.exit(0)

    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        sys.exit(0)

    subagent_type, description, prompt = _agent_summary(tool_input)
    # Only act on Explore-style subagents; user-defined agents may have their
    # own context already.
    if subagent_type and subagent_type.lower() not in {"explore", "general-purpose"}:
        sys.exit(0)

    project_dir = (
        event.get("cwd")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )

    paths = _list_warmed_reads(project_dir)
    agent_text = " ".join(filter(None, [description, prompt]))
    if paths:
        paths = _relevant(paths, agent_text)

    # DENY mode: block dispatch unconditionally (whether or not the cache is
    # already warm). The deny reason redirects the caller to
    # mcp__wizard__first_moves_predict — that's the whole point of the policy.
    if mode == "hint":
        if not paths:
            sys.exit(0)

    if mode == "deny":
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": _build_deny_reason(paths, project_dir),
                "additionalContext": _build_hint(paths, subagent_type),
            }
        }
    else:
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": _build_hint(paths, subagent_type),
            }
        }
    try:
        print(json.dumps(payload, ensure_ascii=False))
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
