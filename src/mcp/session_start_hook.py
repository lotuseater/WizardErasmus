#!/usr/bin/env python3
"""SessionStart hook — structurally runs the session_start workflow.

Before this hook existed, CLAUDE.md told Claude: "call
`run_cognitive_workflow(workflow='session_start')` at the start of every
session." That is advisory — the model sees the instruction, decides whether
to comply, and usually ignores it when the user's first message competes for
attention.

This hook makes it structural. On SessionStart it:
- clears stale working memory
- fires embedding model warmup (daemon thread)
- seeds self-knowledge memories (idempotent)
- checks MagicHat messages
- enumerates open impasses
- reports compiled procedure counts
- emits a compact additionalContext block so the model sees the results
  without having to call the MCP tool itself

Fail-open: any exception exits 0 with no output. A broken hook must never
block session startup.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# Load MCP server deps but disable the heavy sentence-transformers model in
# the hook subprocess — warmup_async() will start it in a detached daemon.
os.environ.setdefault("WIZARD_HOOK", "1")

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from claude_session_summary import load_latest_project_summary  # noqa: E402
from hook_utils import get_event_cwd  # noqa: E402


CORPUS_REFRESH_AGE_SECONDS = 24 * 3600   # daily refresh threshold


def _maybe_refresh_first_moves_corpus() -> None:
    """If the first_moves corpus manifest is older than CORPUS_REFRESH_AGE_SECONDS
    (24 hours), detach-spawn a fresh mining + embedding-index rebuild so the
    predictor stays current with new transcripts. Fire-and-forget — the
    SessionStart hook returns immediately while the rebuild runs in the
    background. Both spawns are silent on failure.
    """
    if os.environ.get("WIZARD_FIRST_MOVES", "").strip().lower() in (
        "0", "false", "no", "off"
    ):
        return
    repo_root = Path(__file__).resolve().parent.parent.parent
    manifest = repo_root / "data" / "first_moves_corpus.manifest.json"
    try:
        age = time.time() - manifest.stat().st_mtime
    except OSError:
        # Manifest doesn't exist yet — first run; trigger a build.
        age = float("inf")
    if age < CORPUS_REFRESH_AGE_SECONDS:
        return
    try:
        import subprocess
        miner = repo_root / "scripts" / "build_first_moves_corpus.py"
        indexer = repo_root / "scripts" / "build_first_moves_embedding_index.py"
        if not miner.is_file():
            return
        # Two detached children, one chained after the other via a tiny shell
        # script wrapper would be cleaner — but spawning them sequentially in
        # a single python -c keeps platform behaviour consistent.
        chain = (
            f"import subprocess, sys; "
            f"subprocess.run([sys.executable, r'{miner}', '--quiet']); "
            + (f"subprocess.run([sys.executable, r'{indexer}', '--quiet'])"
               if indexer.is_file() else "pass")
        )
        creationflags = 0
        if sys.platform == "win32":
            DETACHED_PROCESS = 0x00000008
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            CREATE_NO_WINDOW = 0x08000000
            creationflags = (
                DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
            )
        subprocess.Popen(
            [sys.executable, "-c", chain],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creationflags,
        )
    except Exception:
        pass


def _maybe_warm_embed_service() -> None:
    """Detach-spawn the warm embedding daemon if first_moves embedding-NN
    is enabled. ON by default — the daemon is loopback-only and idle-exits
    after 30 min, so the cost when nothing uses it is bounded. Disable
    via WIZARD_FIRST_MOVES_EMBED=0. Also disabled when first_moves itself
    is off (WIZARD_FIRST_MOVES=0).
    """
    if os.environ.get("WIZARD_FIRST_MOVES", "").strip().lower() in (
        "0", "false", "no", "off"
    ):
        return
    val = os.environ.get("WIZARD_FIRST_MOVES_EMBED")
    if val is not None and val.strip().lower() in ("0", "false", "no", "off", ""):
        return
    try:
        import embed_client  # type: ignore
        if embed_client.is_alive(timeout=0.2) is not None:
            return  # already running — no-op
        # Fire-and-forget detached spawn; do NOT wait for the daemon to
        # finish booting (model load is 5-30s). The SessionStart hook
        # returns immediately; first_moves_hook fails open if the daemon
        # hasn't finished loading yet.
        from embed_service import detach_and_serve  # type: ignore
        detach_and_serve(port=0)
    except Exception:
        pass


def _safe_dump(obj, max_chars: int = 1200) -> str:
    try:
        text = json.dumps(obj, indent=2, default=str)
    except Exception:
        text = str(obj)
    if len(text) > max_chars:
        return text[: max_chars - 40] + "\n... (truncated)"
    return text


def _build_context(results: dict, elapsed_ms: int, recent_compact_context: str = "") -> str:
    lines = [
        "Session start hook fired — the following was executed automatically,",
        "you don't need to call `run_cognitive_workflow(session_start)` again:",
        "",
    ]

    if results.get("self_knowledge", {}).get("status") == "ok":
        sk = results["self_knowledge"]
        lines.append(
            f"- self_knowledge: seeded (tools={sk.get('tools_seeded', 0)}, "
            f"projects={sk.get('projects_seeded', 0)}, "
            f"antipatterns={sk.get('antipatterns_seeded', 0)})"
        )
    elif results.get("self_knowledge", {}).get("status") == "skipped":
        lines.append("- self_knowledge: already seeded this session")

    warm = results.get("embedding_warmup") or {}
    if warm.get("started"):
        lines.append("- embedding model: warmup thread started (first recall will be warm)")

    mh = results.get("magichat") or {}
    msgs = mh.get("messages") or []
    if msgs:
        lines.append(f"- MagicHat: {len(msgs)} unread message(s). "
                     f"Check via `check_magichat_messages()`.")
    else:
        lines.append("- MagicHat: no unread messages")

    impasses = results.get("open_impasses") or []
    if impasses:
        lines.append(f"- open impasses ({len(impasses)}):")
        for imp in impasses:
            lines.append(f"    - {imp.get('goal', '?')} — stuck on: {imp.get('stuck', '?')}")

    procs = results.get("compiled_procedures")
    if isinstance(procs, int):
        lines.append(f"- compiled procedures in DB: {procs}")

    rm = results.get("recent_memories") or {}
    recent = rm.get("memories") or []
    if recent:
        lines.append(f"- recent episodic memories ({len(recent)}):")
        for m in recent[:3]:
            title = m.get("title") or "(untitled)"
            lines.append(f"    - {title[:80]}")

    if recent_compact_context:
        lines.append("")
        lines.extend(recent_compact_context.splitlines())

    lines.append("")
    lines.append(f"(hook took {elapsed_ms}ms — structural, not advisory)")
    return "\n".join(lines)


def _run() -> dict:
    try:
        import wizard_mcp_server as wms  # type: ignore
    except Exception as exc:
        return {"error": f"wizard_mcp_server import failed: {exc}"}

    try:
        return wms.tool_run_cognitive_workflow({
            "workflow": "session_start",
            "task_description": "session_start hook",
        })
    except Exception as exc:
        return {"error": f"session_start workflow failed: {exc}"}


def main() -> None:
    try:
        raw = sys.stdin.read()
    except Exception:
        raw = ""

    try:
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        event = {}

    started = time.time()
    # Warm the embedding daemon so first_moves_hook can do hot-path
    # embedding-NN. Fire-and-forget; never blocks the session start.
    try:
        _maybe_warm_embed_service()
    except Exception:
        pass
    # Daily corpus refresh — keeps the predictor current with new transcripts.
    # Fire-and-forget; runs in a detached child while the user reads the
    # session banner.
    try:
        _maybe_refresh_first_moves_corpus()
    except Exception:
        pass
    try:
        results = _run()
    except Exception:
        sys.exit(0)

    elapsed_ms = int((time.time() - started) * 1000)
    if results.get("error"):
        sys.exit(0)

    cwd = get_event_cwd(event)
    compact_context = ""
    try:
        recent_summary = load_latest_project_summary(cwd)
        if recent_summary:
            compact_context = str(recent_summary.get("compact_context") or "").strip()
    except Exception:
        compact_context = ""

    context = _build_context(results, elapsed_ms, compact_context)
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": context,
        }
    }
    try:
        print(json.dumps(payload))
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
