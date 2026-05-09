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

# Load MCP server deps but disable the heavy sentence-transformers model in
# the hook subprocess — warmup_async() will start it in a detached daemon.
os.environ.setdefault("WIZARD_HOOK", "1")

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from claude_session_summary import load_latest_project_summary  # noqa: E402
from hook_utils import get_event_cwd  # noqa: E402


CORPUS_REFRESH_AGE_SECONDS = 6 * 3600   # refresh threshold for fast-moving repos
CORPUS_REFRESH_LOCK_SECONDS = 2 * 3600


def _latest_first_moves_source_mtime(max_files: int = 20000) -> int:
    roots = [
        Path.home() / ".claude" / "projects",
        Path.home() / ".codex" / "sessions",
        Path.home() / ".codex" / "archived_sessions",
    ]
    latest = 0
    seen = 0
    for root in roots:
        if not root.is_dir():
            continue
        try:
            iterator = root.rglob("*.jsonl")
            for path in iterator:
                seen += 1
                if seen > max_files:
                    return latest
                try:
                    latest = max(latest, int(path.stat().st_mtime))
                except OSError:
                    continue
        except OSError:
            continue
    return latest


def _write_first_moves_refresh_status(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"updated_at": int(time.time()), **payload}
        path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    except Exception:
        pass


def _corpus_refresh_age_seconds() -> int:
    raw = os.environ.get("WIZARD_FIRST_MOVES_REFRESH_AGE_SECONDS")
    if raw is None or not raw.strip():
        return CORPUS_REFRESH_AGE_SECONDS
    try:
        value = int(raw)
    except Exception:
        return CORPUS_REFRESH_AGE_SECONDS
    return max(0, value)


def _logic_overlay_refresh_timeout_seconds() -> int:
    raw = os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH_TIMEOUT_SECONDS")
    if raw is None or not raw.strip():
        return 900
    try:
        value = int(raw)
    except Exception:
        return 900
    return max(1, value)


def _logic_overlay_refresh_swi_timeout_seconds() -> int:
    raw = os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH_SWI_TIMEOUT_SECONDS")
    if raw is None or not raw.strip():
        return 30
    try:
        value = int(raw)
    except Exception:
        return 30
    return max(1, value)


def _logic_overlay_refresh_problog_timeout_seconds() -> int:
    raw = os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH_PROBLOG_TIMEOUT_SECONDS")
    if raw is None or not raw.strip():
        return 15
    try:
        value = int(raw)
    except Exception:
        return 15
    return max(1, value)


def _acquire_first_moves_refresh_lock(lock_path: Path) -> int | None:
    try:
        now = time.time()
        try:
            age = now - lock_path.stat().st_mtime
            if age < CORPUS_REFRESH_LOCK_SECONDS:
                return None
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        return os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except Exception:
        return None


def _first_moves_refresh_chain(
    lock_path: Path,
    status_path: Path,
    miner: Path,
    indexer: Path,
) -> str:
    # Generated child process body. Keep this in one helper so tests can
    # compile it; syntax errors here otherwise only appear after detach.
    return (
        "import json, pathlib, subprocess, sys, time\n"
        f"lock = pathlib.Path({str(lock_path)!r})\n"
        f"status = pathlib.Path({str(status_path)!r})\n"
        "def write(payload):\n"
        "    payload = {'updated_at': int(time.time()), **payload}\n"
        "    status.write_text(json.dumps(payload, sort_keys=True), encoding='utf-8')\n"
        "try:\n"
        "    write({'status': 'running'})\n"
        f"    rc1 = subprocess.run([sys.executable, {str(miner)!r}, '--quiet']).returncode\n"
        "    if rc1 != 0:\n"
        "        write({'status': 'failed', 'stage': 'corpus', 'returncode': rc1})\n"
        "        raise SystemExit(rc1)\n"
        + (
            f"    rc2 = subprocess.run([sys.executable, {str(indexer)!r}, '--quiet']).returncode\n"
            "    if rc2 != 0:\n"
            "        write({'status': 'failed', 'stage': 'embedding', 'returncode': rc2})\n"
            "        raise SystemExit(rc2)\n"
            if indexer.is_file() else "    rc2 = 0\n"
        )
        + "    write({'status': 'completed', 'corpus_returncode': rc1, 'embedding_returncode': rc2})\n"
        "finally:\n"
        "    try:\n"
        "        lock.unlink(missing_ok=True)\n"
        "    except Exception:\n"
        "        pass\n"
    )


def _first_moves_logic_overlay_refresh_chain(
    lock_path: Path,
    status_path: Path,
    builder: Path,
    project_root: Path,
    overlay_path: Path,
    *,
    process_timeout_seconds: int,
    swi_timeout_seconds: int,
    problog_timeout_seconds: int,
) -> str:
    return (
        "import json, pathlib, subprocess, sys, time\n"
        f"lock = pathlib.Path({str(lock_path)!r})\n"
        f"status = pathlib.Path({str(status_path)!r})\n"
        "def write(payload):\n"
        "    payload = {'updated_at': int(time.time()), **payload}\n"
        "    status.write_text(json.dumps(payload, sort_keys=True), encoding='utf-8')\n"
        "try:\n"
        f"    project_root = {str(project_root)!r}\n"
        f"    overlay_path = {str(overlay_path)!r}\n"
        "    write({'status': 'running', 'stage': 'logic_overlay', 'project_root': project_root})\n"
        "    try:\n"
        "        proc = subprocess.run([\n"
        f"            sys.executable, {str(builder)!r}, '--project-root', project_root,\n"
        "            '--out', overlay_path,\n"
        f"            '--swi-timeout-seconds', {str(swi_timeout_seconds)!r},\n"
        f"            '--problog-timeout-seconds', {str(problog_timeout_seconds)!r},\n"
        f"        ], timeout={int(process_timeout_seconds)})\n"
        "    except subprocess.TimeoutExpired:\n"
        "        write({'status': 'failed', 'stage': 'logic_overlay', 'returncode': 124, 'reason': 'timeout'})\n"
        "        raise SystemExit(124)\n"
        "    if proc.returncode != 0:\n"
        "        write({'status': 'failed', 'stage': 'logic_overlay', 'returncode': proc.returncode})\n"
        "        raise SystemExit(proc.returncode)\n"
        "    write({'status': 'completed', 'stage': 'logic_overlay', 'returncode': proc.returncode})\n"
        "finally:\n"
        "    try:\n"
        "        lock.unlink(missing_ok=True)\n"
        "    except Exception:\n"
        "        pass\n"
    )


def _maybe_refresh_first_moves_corpus() -> None:
    """If the first_moves corpus manifest is older than the refresh threshold,
    detach-spawn a fresh mining + embedding-index rebuild so the predictor stays
    current with new transcripts. Fire-and-forget — the SessionStart hook
    returns immediately while the rebuild runs in the background. Both spawns
    are silent on failure.
    """
    if os.environ.get("WIZARD_FIRST_MOVES", "").strip().lower() in (
        "0", "false", "no", "off"
    ):
        return
    repo_root = Path(__file__).resolve().parent.parent.parent
    manifest = repo_root / "data" / "first_moves_corpus.manifest.json"
    lock_path = repo_root / "data" / "first_moves_refresh.lock"
    status_path = repo_root / "data" / "first_moves_refresh_status.json"
    try:
        age = time.time() - manifest.stat().st_mtime
    except OSError:
        # Manifest doesn't exist yet — first run; trigger a build.
        age = float("inf")
    refresh_age_seconds = _corpus_refresh_age_seconds()
    if age < refresh_age_seconds:
        return
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        latest_seen = int(data.get("latest_source_mtime") or 0)
        latest_now = _latest_first_moves_source_mtime()
        if latest_now and latest_seen and latest_now <= latest_seen:
            # Avoid repeatedly rebuilding just because the manifest is older
            # than the refresh window; no transcript source changed.
            os.utime(manifest, None)
            _write_first_moves_refresh_status(status_path, {
                "status": "skipped_no_source_change",
                "latest_source_mtime": latest_now,
            })
            return
    except Exception:
        pass
    lock_fd = _acquire_first_moves_refresh_lock(lock_path)
    if lock_fd is None:
        _write_first_moves_refresh_status(status_path, {
            "status": "already_running",
        })
        return
    try:
        os.write(lock_fd, str(os.getpid()).encode("ascii", errors="ignore"))
    except Exception:
        pass
    finally:
        try:
            os.close(lock_fd)
        except Exception:
            pass
    _write_first_moves_refresh_status(status_path, {
        "status": "starting",
        "lock_path": str(lock_path),
    })
    try:
        import subprocess
        miner = repo_root / "scripts" / "build_first_moves_corpus.py"
        indexer = repo_root / "scripts" / "build_first_moves_embedding_index.py"
        if not miner.is_file():
            lock_path.unlink(missing_ok=True)
            _write_first_moves_refresh_status(status_path, {
                "status": "missing_miner",
                "miner": str(miner),
            })
            return
        # Two detached children, one chained after the other via a tiny shell
        # script wrapper would be cleaner — but spawning them sequentially in
        # a single python -c keeps platform behaviour consistent.
        chain = _first_moves_refresh_chain(lock_path, status_path, miner, indexer)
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
        try:
            lock_path.unlink(missing_ok=True)
        except Exception:
            pass
        _write_first_moves_refresh_status(status_path, {
            "status": "spawn_failed",
        })
        pass


def _maybe_refresh_first_moves_logic_overlay(project_root: str | None = None) -> None:
    """Refresh the optional logic overlay when the current repo fingerprint changed.

    This is intentionally independent of the transcript-corpus age gate: a repo
    refactor can make cached Prolog/ProbLog priors stale even when no new chat
    transcript has arrived.
    """
    if os.environ.get("WIZARD_FIRST_MOVES", "").strip().lower() in (
        "0", "false", "no", "off"
    ):
        return
    if os.environ.get("WIZARD_FIRST_MOVES_LOGIC_REFRESH", "").strip().lower() in (
        "0", "false", "no", "off"
    ):
        return
    repo_root = Path(__file__).resolve().parent.parent.parent
    project = Path(project_root or os.getcwd())
    if not project.is_dir():
        return
    overlay_path = repo_root / "data" / "first_moves_logic_overlay.json"
    status_path = repo_root / "data" / "first_moves_logic_overlay_refresh_status.json"
    lock_path = repo_root / "data" / "first_moves_logic_overlay_refresh.lock"
    try:
        import first_moves_db  # type: ignore
        freshness = first_moves_db._logic_overlay_freshness(
            str(project),
            logic_overlay_path=overlay_path,
        )
    except Exception:
        return
    if not freshness.get("logic_overlay_refresh_due"):
        return
    lock_fd = _acquire_first_moves_refresh_lock(lock_path)
    if lock_fd is None:
        _write_first_moves_refresh_status(status_path, {
            "status": "already_running",
            "stage": "logic_overlay",
            "reason": freshness.get("logic_overlay_refresh_reason"),
            "project_root": str(project),
        })
        return
    try:
        os.write(lock_fd, str(os.getpid()).encode("ascii", errors="ignore"))
    except Exception:
        pass
    finally:
        try:
            os.close(lock_fd)
        except Exception:
            pass
    _write_first_moves_refresh_status(status_path, {
        "status": "starting",
        "stage": "logic_overlay",
        "reason": freshness.get("logic_overlay_refresh_reason"),
        "project_root": str(project),
        "lock_path": str(lock_path),
    })
    try:
        import subprocess
        builder = repo_root / "scripts" / "build_first_moves_logic_overlay.py"
        if not builder.is_file():
            lock_path.unlink(missing_ok=True)
            _write_first_moves_refresh_status(status_path, {
                "status": "missing_builder",
                "stage": "logic_overlay",
                "builder": str(builder),
            })
            return
        chain = _first_moves_logic_overlay_refresh_chain(
            lock_path,
            status_path,
            builder,
            project,
            overlay_path,
            process_timeout_seconds=_logic_overlay_refresh_timeout_seconds(),
            swi_timeout_seconds=_logic_overlay_refresh_swi_timeout_seconds(),
            problog_timeout_seconds=_logic_overlay_refresh_problog_timeout_seconds(),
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
        try:
            lock_path.unlink(missing_ok=True)
        except Exception:
            pass
        _write_first_moves_refresh_status(status_path, {
            "status": "spawn_failed",
            "stage": "logic_overlay",
        })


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

    cwd = get_event_cwd(event)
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
        _maybe_refresh_first_moves_logic_overlay(cwd)
    except Exception:
        pass
    try:
        results = _run()
    except Exception:
        sys.exit(0)

    elapsed_ms = int((time.time() - started) * 1000)
    if results.get("error"):
        sys.exit(0)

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
