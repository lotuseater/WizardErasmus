#!/usr/bin/env python3
"""PostToolUse cache-invalidation hook for mutating operations.

Fires after Edit / Write / MultiEdit / NotebookEdit / Bash complete. Purges:

  1. Every cache entry whose file_deps includes the mutated path
     (via the cache_deps reverse index — O(log n + k)).
  2. Every Grep / Glob / Bash entry in the mutated path's project_dir.
     Those tools reflect broader tree state that the mtime+size check
     cannot see, so on any mutation we drop them and let them
     re-populate on demand.
  3. For full-project mutators (git checkout, git reset, git pull, etc.)
     also drop Read entries in the project — paths we didn't parse out
     of the command may still have changed.

Bash parsing is best-effort: when a command is clearly mutating but we
cannot extract target paths, we fall back to a project-scope purge so
stale Read/Grep/Glob/Bash results don't survive the mutation.

Fail-open: any exception is swallowed and the hook exits silently —
a broken cache invalidator must never block user work.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
try:
    import tool_cache  # type: ignore
except Exception:
    tool_cache = None


def _target_paths(tool_name: str, tool_input: dict) -> list[str]:
    """Paths mutated by Edit / Write / MultiEdit / NotebookEdit."""
    paths: list[str] = []
    fp = tool_input.get("file_path") or tool_input.get("notebook_path")
    if fp:
        paths.append(fp)
    for edit in tool_input.get("edits") or []:
        if isinstance(edit, dict):
            p = edit.get("file_path")
            if p and p not in paths:
                paths.append(p)
    return paths


# ---------------------------------------------------------------------------
# Bash mutation parser
# ---------------------------------------------------------------------------

# Commands that change project state unpredictably. After these, even Read
# cache entries for files we did NOT extract are suspect, so purge all.
_FULL_PROJECT_MUTATORS = (
    "git checkout", "git restore", "git stash apply", "git stash pop",
    "git pull", "git merge", "git reset", "git rebase", "git switch",
    "git am", "git cherry-pick", "git revert", "git clone",
    "git apply",
)

# Commands that touch many files but we can't name them individually.
# Purges Grep/Glob/Bash tree entries; Read entries are left to the
# mtime+size check (which WILL catch real file edits).
_TREE_MUTATORS = (
    "npm install", "npm ci", "yarn install", "yarn add", "pnpm install",
    "pip install", "pip uninstall",
    "cargo build", "cargo update", "cargo install",
    "cmake --build", "cmake --install", "cmake --preset",
    "make ", "ninja ", "msbuild",
)

# In-place formatters: positional args after flags are files
_INPLACE_FORMATTERS = (
    "black ", "black\t",
    "ruff format", "ruff check --fix", "ruff --fix",
    "prettier -w", "prettier --write",
    "clang-format -i",
    "gofmt -w",
    "rustfmt ",
    "cmake-format -i",
    "isort ",
    "yapf -i",
    "autopep8 -i", "autopep8 --in-place",
)

# File-op commands (first non-flag args are file targets)
_FILE_OP_COMMANDS = {"mv", "cp", "rm", "touch", "chmod", "chown", "ln"}


def _strip_quotes(s: str) -> str:
    if len(s) >= 2 and s[0] in "\"'" and s[-1] == s[0]:
        return s[1:-1]
    return s


# Matches `>` or `>>` redirection: captures the target filename.
# Avoids `2>&1`, `>&2`, and `|` (pipe, not redirect to file).
_REDIR_RE = re.compile(
    r'(?<!\|)(?:^|[\s;&])(?:\d+)?>{1,2}\s*([^\s&|;<>`()]+)'
)
# Matches tee targets: `tee file`, `tee -a file`.
_TEE_RE = re.compile(
    r'\btee\b(?:\s+-[aA]\b)?\s+([^\s&|;<>`()]+)'
)


def _extract_redirect_targets(command: str) -> list[str]:
    out: list[str] = []
    for m in _REDIR_RE.finditer(command):
        tgt = _strip_quotes(m.group(1))
        if not tgt:
            continue
        if tgt.startswith("&"):  # >&1, >&2
            continue
        low = tgt.lower()
        if low.startswith("/dev/") or low == "nul" or low.startswith("con:"):
            continue
        out.append(tgt)
    for m in _TEE_RE.finditer(command):
        tgt = _strip_quotes(m.group(1))
        if tgt and not tgt.lower().startswith("/dev/"):
            out.append(tgt)
    return out


def _try_shlex(command: str) -> list[str] | None:
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        try:
            return shlex.split(command, posix=False)
        except Exception:
            return None


def _split_subcommands(tokens: list[str]) -> list[list[str]]:
    """Split on pipe/and-or/semicolon to get each sub-command."""
    out: list[list[str]] = []
    cur: list[str] = []
    for t in tokens:
        if t in ("|", "||", "&&", ";", "&"):
            if cur:
                out.append(cur)
                cur = []
            continue
        cur.append(t)
    if cur:
        out.append(cur)
    return out


def _extract_sed_inplace_targets(command: str) -> list[str]:
    if not re.search(r'\bsed\b[^|;&]*\s-i\b', command):
        return []
    tokens = _try_shlex(command)
    if not tokens:
        return []
    targets: list[str] = []
    for sub in _split_subcommands(tokens):
        if not sub or sub[0] != "sed":
            continue
        if not any(t == "-i" or t.startswith("-i") or t.startswith("--in-place")
                   for t in sub[1:]):
            continue
        i = 1
        saw_script = False
        while i < len(sub):
            t = sub[i]
            if t.startswith("-"):
                if t in ("-e", "-f", "--expression", "--file"):
                    # -e/-f consumes next arg AND counts as the script
                    i += 2
                    saw_script = True
                    continue
                i += 1
                continue
            if not saw_script:
                saw_script = True
                i += 1
                continue
            targets.append(t)
            i += 1
    return targets


def _is_formatter_head(sub: list[str]) -> bool:
    head = " ".join(sub[:4]).lower()
    for prefix in _INPLACE_FORMATTERS:
        if head.startswith(prefix.rstrip().lower()):
            return True
    return False


def _extract_formatter_targets(command: str) -> list[str]:
    tokens = _try_shlex(command)
    if not tokens:
        return []
    out: list[str] = []
    for sub in _split_subcommands(tokens):
        if not sub:
            continue
        if not _is_formatter_head(sub):
            continue
        for t in sub[1:]:
            if t.startswith("-"):
                continue
            out.append(t)
    return out


def _extract_file_op_targets(command: str) -> list[str]:
    tokens = _try_shlex(command)
    if not tokens:
        return []
    out: list[str] = []
    for sub in _split_subcommands(tokens):
        if not sub:
            continue
        cmd = sub[0]
        if cmd not in _FILE_OP_COMMANDS:
            continue
        positional = [t for t in sub[1:] if not t.startswith("-")]
        if not positional:
            continue
        if cmd in ("chmod", "chown") and len(positional) >= 2:
            # first positional is mode/owner spec; rest are files
            out.extend(positional[1:])
        else:
            out.extend(positional)
    return out


def _starts_with_any(command: str, prefixes: tuple[str, ...]) -> bool:
    c = command.strip().lower()
    for p in prefixes:
        if c.startswith(p):
            return True
    return False


def _bash_mutation_scope(command: str) -> tuple[list[str], str]:
    """Analyze a Bash command.

    Returns (paths, scope):
        scope ∈ {"none", "tree", "all"}
          "none" — not a mutation; skip.
          "tree" — invalidate paths + project Grep/Glob/Bash entries.
          "all"  — invalidate paths + project Read entries too.
    """
    if not command or not command.strip():
        return [], "none"

    paths: list[str] = []
    paths.extend(_extract_redirect_targets(command))
    paths.extend(_extract_sed_inplace_targets(command))
    paths.extend(_extract_formatter_targets(command))
    paths.extend(_extract_file_op_targets(command))

    seen: set[str] = set()
    deduped: list[str] = []
    for p in paths:
        if p not in seen:
            seen.add(p)
            deduped.append(p)
    paths = deduped

    if _starts_with_any(command, _FULL_PROJECT_MUTATORS):
        return paths, "all"
    if paths or _starts_with_any(command, _TREE_MUTATORS):
        return paths, "tree"
    return [], "none"


# ---------------------------------------------------------------------------
# Project attribution
# ---------------------------------------------------------------------------

def _project_dir_for(path: str) -> str:
    try:
        p = Path(path).resolve()
        for ancestor in [p] + list(p.parents):
            if (ancestor / ".git").exists():
                return str(ancestor)
    except Exception:
        pass
    return os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def _project_dir_default() -> str:
    return os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


_LOG_ENABLED = os.environ.get("WIZARD_CLAUDE_CACHE_LOG", "1") != "0"


def _log(msg: str) -> None:
    if not _LOG_ENABLED:
        return
    try:
        sys.stderr.write(msg.rstrip("\n") + "\n")
        sys.stderr.flush()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        return
    if tool_cache is None:
        return
    try:
        tool_name = event.get("tool_name", "")
        tool_input = event.get("tool_input", {}) or {}

        paths: list[str] = []
        scope = "tree"  # default for Edit/Write/etc.

        if tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            paths = _target_paths(tool_name, tool_input)
            if not paths:
                return
            scope = "tree"
        elif tool_name == "Bash":
            cmd = tool_input.get("command") or ""
            paths, scope = _bash_mutation_scope(cmd)
            if scope == "none":
                return
        else:
            return

        total_direct = 0
        for p in paths:
            total_direct += tool_cache.invalidate_by_path(p)

        # Project-scope purge
        total_project = 0
        proj = None
        for p in paths:
            proj = _project_dir_for(p)
            if proj:
                break
        if proj is None:
            proj = _project_dir_default()
        if proj:
            if scope == "all":
                total_project = tool_cache.invalidate_by_project(proj, tool_names=None)
            elif paths:
                dirs_seen: set[str] = set()
                for p in paths:
                    try:
                        parent = str(Path(p).resolve().parent)
                    except Exception:
                        parent = ""
                    if parent and parent not in dirs_seen:
                        dirs_seen.add(parent)
                        total_project += tool_cache.invalidate_by_dir(proj, parent)
            else:
                total_project = tool_cache.invalidate_by_project(proj)

        if total_direct or total_project:
            if paths:
                marker = paths[0]
            elif tool_name == "Bash":
                marker = (tool_input.get("command", "") or "")[:40]
            else:
                marker = ""
            _log(
                f"[cache-invalidate] {tool_name} {marker}"
                f" direct={total_direct} project={total_project} scope={scope}"
            )
    except Exception:
        pass


if __name__ == "__main__":
    main()
