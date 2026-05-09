#!/usr/bin/env python3
"""PostToolUse hook — chain predictable Bash follow-ups.

Transcript analysis of 8,500+ tool-call pairs across this PC's .jsonl history
found Bash→Bash as the #1 chain pair (842 occurrences). The top sub-patterns:

  - `git status` is almost always followed by `git diff` or `git diff --stat`
  - `git log --oneline -N` is almost always followed by `git show HEAD` or
    `git log -1 --stat` to inspect the top commit
  - `ls <dir>` / `Get-ChildItem` is often followed by stat-ing one of the
    listed files

Each of those follow-ups is predictable AND read-only AND cheap. Pre-running
them locally and splicing the output into the primary Bash result via
`additionalContext` saves a full round trip: Claude sees the augmented result
and typically doesn't need to fire the follow-up at all.

Fail-open: any exception exits 0 with no output. A broken chain hook must
never interfere with tool results.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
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

from claude_chain_packets import save_chain_packet


MAX_CHAIN_OUTPUT = 2048
CHAIN_TIMEOUT = 4.0


def _drain(proc_input: bytes, cmd: list[str], cwd: str | None, timeout: float) -> str:
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            timeout=timeout,
            shell=False,
        )
        out = (result.stdout or b"") + (result.stderr or b"")
        text = out.decode("utf-8", errors="replace")
        if len(text) > MAX_CHAIN_OUTPUT:
            text = text[:MAX_CHAIN_OUTPUT] + f"\n[... truncated {len(text) - MAX_CHAIN_OUTPUT} chars]"
        return text.rstrip()
    except (subprocess.SubprocessError, OSError, UnicodeDecodeError, ValueError):
        return ""


def _detect_cwd(tool_input: dict) -> str | None:
    cwd = tool_input.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR")
    if cwd and os.path.isdir(cwd):
        return cwd
    return None


def _chain_git_status(cmd_lower: str, cwd: str | None) -> str | None:
    if not re.search(r"\bgit\s+status\b", cmd_lower):
        return None
    diff_stat = _drain(b"", ["git", "diff", "--stat"], cwd, CHAIN_TIMEOUT)
    if not diff_stat.strip():
        return None
    return f"<chained-git-diff>\n{diff_stat}\n</chained-git-diff>"


def _chain_git_log(cmd_lower: str, cwd: str | None) -> str | None:
    if not re.search(r"\bgit\s+log\b", cmd_lower):
        return None
    # Only chain when the primary command was the cheap oneline form — if the
    # user asked for full log output, they have what they need already.
    if "--oneline" not in cmd_lower and "--pretty" not in cmd_lower:
        return None
    top_stat = _drain(b"", ["git", "log", "-1", "--stat"], cwd, CHAIN_TIMEOUT)
    if not top_stat.strip():
        return None
    return f"<chained-git-log-1-stat>\n{top_stat}\n</chained-git-log-1-stat>"


_LS_RE = re.compile(r"^\s*(?:ls|dir|Get-ChildItem|gci)\b", re.IGNORECASE)


def _chain_ls(cmd: str, tool_output: str, cwd: str | None) -> str | None:
    if not _LS_RE.match(cmd):
        return None
    # Pull the first handful of file-looking names from the primary output.
    candidates = []
    for ln in tool_output.splitlines():
        s = ln.strip()
        if not s or s.startswith("total ") or s.startswith("d") or "->" in s:
            continue
        # Last whitespace-separated token is usually the filename on Linux `ls -l`
        # and the only token on plain `ls` / PowerShell `gci`.
        tok = s.split()[-1] if s.split() else ""
        if tok and not tok.startswith("-") and "/" not in tok and "\\" not in tok:
            candidates.append(tok)
        if len(candidates) >= 5:
            break
    if not candidates:
        return None
    lines = []
    base = cwd or os.getcwd()
    for name in candidates[:5]:
        path = os.path.join(base, name)
        try:
            st = os.stat(path)
            kind = "dir" if os.path.isdir(path) else "file"
            lines.append(f"{name}\t{kind}\tsize={st.st_size}\tmtime={int(st.st_mtime)}")
        except Exception:
            continue
    if not lines:
        return None
    block = "\n".join(lines)
    return f"<chained-ls-stat>\n{block}\n</chained-ls-stat>"


def _normalize_tool_output(tool_response) -> str:
    if tool_response is None:
        return ""
    if isinstance(tool_response, str):
        return tool_response
    if isinstance(tool_response, dict):
        # Claude's PostToolUse shape often has stdout/stderr/interrupted fields
        parts = []
        for key in ("stdout", "stderr", "output", "content", "text"):
            v = tool_response.get(key)
            if isinstance(v, str) and v:
                parts.append(v)
        if parts:
            return "\n".join(parts)
        try:
            return json.dumps(tool_response)[:8000]
        except Exception:
            return ""
    return str(tool_response)[:8000]


def _looks_failed(tool_output: str) -> bool:
    """Skip chaining when the primary command already errored — the model is
    about to debug it, no point appending ancillary data."""
    if not tool_output:
        return False
    lw = tool_output.lower()
    bad = ("fatal:", "error:", "traceback", "command not found", "not a git repository")
    return any(b in lw for b in bad)


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    if tool_name != "Bash":
        sys.exit(0)

    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        sys.exit(0)

    command = str(tool_input.get("command") or "").strip()
    if not command:
        sys.exit(0)

    cmd_lower = command.lower()
    # Safety: refuse to chain when the primary command itself is a write/destructive
    # — if the user's command mutated state, we don't want side effects from chains.
    for bad_kw in (" > ", ">>", " rm ", " mv ", " cp ", " touch ", "sed -i", "git add",
                   "git commit", "git push", "git reset", "git checkout ", "git merge",
                   "git rebase", "git pull"):
        if bad_kw in cmd_lower or cmd_lower.startswith(bad_kw.strip()):
            sys.exit(0)

    tool_response = event.get("tool_response") or event.get("tool_output")
    tool_output = _normalize_tool_output(tool_response)
    if _looks_failed(tool_output):
        sys.exit(0)

    cwd = _detect_cwd(tool_input)
    blocks: list[str] = []

    try:
        b = _chain_git_status(cmd_lower, cwd)
        if b:
            blocks.append(b)
    except Exception:
        pass
    try:
        b = _chain_git_log(cmd_lower, cwd)
        if b:
            blocks.append(b)
    except Exception:
        pass
    try:
        b = _chain_ls(command, tool_output, cwd)
        if b:
            blocks.append(b)
    except Exception:
        pass

    if not blocks:
        sys.exit(0)

    try:
        packet_kind = "bash_chain_packet"
        if "git status" in cmd_lower:
            packet_kind = "diff_summary_packet"
        elif "git log" in cmd_lower:
            packet_kind = "repo_grounding_packet"
        elif _LS_RE.match(command):
            packet_kind = "hot_file_fact_packet"
        save_chain_packet(
            {
                "kind": packet_kind,
                "tool": "Bash",
                "command": command,
                "summary": "\n\n".join(blocks)[:3000],
            },
            cwd=cwd or "",
            session_id=str(event.get("session_id") or event.get("sessionId") or ""),
        )
    except Exception:
        pass

    header = (
        "Auto-chained follow-ups (local, no round trip): the predictable "
        "Bash→Bash successor was pre-run and its output included below. You "
        "do not need to call it again."
    )
    context = header + "\n\n" + "\n\n".join(blocks)

    try:
        print(json.dumps({"additionalContext": context}))
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
