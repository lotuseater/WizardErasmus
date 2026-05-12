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
from cache_config import (  # type: ignore
    _extract_tool_event_fields,
)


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

# PowerShell mutators that Codex emits on Windows. Codex round-trips through
# pwsh.exe for Set-Content / Out-File / Remove-Item / etc.; these never reach
# the redirect regex or the unix-shell parsers, so we need a dedicated head
# match. Names are case-insensitive (_is_pwsh_mutator_head lowercases tokens).
# Keep the set tight: only cmdlets we have actual session hits for + the
# obviously-destructive aliases. Expanding this list blindly risks churning
# the cache on read-only commands that happen to share a prefix.
_PWSH_MUTATOR_CMDLETS = frozenset({
    "set-content", "add-content", "clear-content",
    "out-file",
    "remove-item", "move-item", "copy-item", "rename-item", "new-item",
    # Short aliases PowerShell ships with
    "ri", "rm", "mi", "mv", "cpi", "cp", "rni", "ni",
    # `sc` is both Set-Content and the service-control exe — we stay
    # conservative and DO NOT list it (false positives on service-control).
})

# Named parameters on pwsh mutators that carry the target path. Order matters
# for readability only; the parser looks them up as a set.
_PWSH_PATH_PARAMS = frozenset({
    "-path", "-literalpath", "-filepath", "-destination",
    "-newname",  # Rename-Item / Move-Item rename target
})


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
    """Windows-safe shell tokenizer.

    POSIX mode eats backslashes in Windows paths (``C:\\foo\\bar`` →
    ``C:foobar``), which breaks every downstream path extractor on pwsh
    commands. We tokenize with ``posix=False`` to keep backslashes, then
    manually strip matched outer quotes so downstream code gets the
    unquoted path.
    """
    try:
        raw = shlex.split(command, posix=False)
    except Exception:
        try:
            raw = shlex.split(command, posix=True)
        except Exception:
            return None
    out: list[str] = []
    for tok in raw:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
            tok = tok[1:-1]
        out.append(tok)
    return out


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


def _extract_pwsh_mutator_targets(command: str) -> list[str]:
    """Extract target paths from PowerShell mutator cmdlets.

    Positional binding in PowerShell:
      Set-Content / Add-Content / Clear-Content  : pos0=Path  pos1=Value (content, NOT a path)
      Out-File / Remove-Item / New-Item          : pos0=Path  (rest ignored)
      Move-Item / Copy-Item / Rename-Item        : pos0=Path  pos1=Destination (BOTH paths)
      ri / rm / ni                               : single-path aliases
      mi / mv / cpi / cp / rni                   : two-path aliases

    We keep:
      - any `-Path` / `-LiteralPath` / `-FilePath` / `-Destination` / `-NewName` value
      - positional tokens bounded by the cmdlet's positional-arity
    We drop:
      - `-Value` / `-InputObject` / `-Encoding` / `-ItemType` / filters etc. with their value
      - switches like `-Force` / `-Recurse`
    """
    tokens = _try_shlex(command)
    if not tokens:
        return []
    # Classify each cmdlet by how many positional slots are paths.
    content_cmdlets = {"set-content", "add-content", "clear-content"}  # pos0 path
    single_path_cmdlets = {
        "out-file", "remove-item", "new-item",
        "ri", "rm", "ni",
    }
    two_path_cmdlets = {
        "move-item", "copy-item", "rename-item",
        "mi", "mv", "cpi", "cp", "rni",
    }
    out: list[str] = []
    # PS parameters whose NEXT token is value-to-drop (content, filters, etc.)
    drop_next = frozenset({
        "-value", "-inputobject", "-encoding", "-itemtype",
        "-filter", "-include", "-exclude", "-stream",
    })
    # PS switches with no value — drop the token itself only.
    drop_flag = frozenset({
        "-force", "-recurse", "-confirm", "-whatif", "-passthru",
        "-append", "-noclobber", "-notypeinformation",
        "-erroraction", "-warningaction",
        "-verbose", "-debug", "-nonewline",
    })
    for sub in _split_subcommands(tokens):
        if not sub:
            continue
        head = sub[0].lower()
        if head not in _PWSH_MUTATOR_CMDLETS:
            continue
        if head in content_cmdlets:
            path_slots = 1
        elif head in two_path_cmdlets:
            path_slots = 2
        else:
            path_slots = 1
        positional_seen = 0
        i = 1
        while i < len(sub):
            t = sub[i]
            tl = t.lower()
            if tl in _PWSH_PATH_PARAMS:
                if i + 1 < len(sub):
                    out.append(sub[i + 1])
                    i += 2
                    continue
                i += 1
                continue
            if tl in drop_next:
                i += 2 if i + 1 < len(sub) else 1
                continue
            if tl in drop_flag:
                i += 1
                continue
            if t.startswith("-"):
                # Unknown named param — skip conservatively. If it happens to
                # carry a path we miss it, but a miss just means the Read
                # entry for that file survives until its mtime tick moves.
                i += 1
                continue
            if positional_seen < path_slots:
                out.append(t)
            positional_seen += 1
            i += 1
    return out


def _starts_with_any(command: str, prefixes: tuple[str, ...]) -> bool:
    c = command.strip().lower()
    for p in prefixes:
        if c.startswith(p):
            return True
    return False


_PWSH_WRAPPER_PREFIXES = (
    "pwsh ", "pwsh.exe", "pwsh -", "powershell ", "powershell.exe",
    "powershell -",
)


def _strip_pwsh_wrapper(command: str) -> str:
    """If the command is `pwsh -Command "<inner>"`, return `<inner>`.

    Codex on Windows routinely wraps scriptlets in pwsh.exe -Command / -c.
    The outer wrapper isn't itself a mutator, but the inner command may be.
    Returning the unwrapped script lets every parser below run against the
    actual Set-Content / Remove-Item invocation.
    """
    if not command:
        return command
    head = command.lstrip().lower()
    if not any(head.startswith(p) for p in _PWSH_WRAPPER_PREFIXES):
        return command
    tokens = _try_shlex(command)
    if not tokens:
        return command
    # Find -Command / -c position; the next token is the script.
    for i, t in enumerate(tokens):
        tl = t.lower()
        if tl in ("-command", "-c", "-encodedcommand"):
            if i + 1 < len(tokens):
                return tokens[i + 1]
            break
    return command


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

    # Codex wraps shell scripts as `pwsh -Command "<inner>"`. Unwrap so the
    # inner `Set-Content ...` / `Remove-Item ...` is visible to every parser.
    # We analyze BOTH the wrapper string and the inner script so redirects
    # in either layer get caught.
    effective = command
    inner = _strip_pwsh_wrapper(command)
    if inner != command:
        effective = inner

    paths: list[str] = []
    paths.extend(_extract_redirect_targets(effective))
    paths.extend(_extract_sed_inplace_targets(effective))
    paths.extend(_extract_formatter_targets(effective))
    paths.extend(_extract_file_op_targets(effective))
    paths.extend(_extract_pwsh_mutator_targets(effective))
    if effective is not command:
        # Also scan the outer command — Codex sometimes redirects the pwsh
        # output with a trailing `>out.txt` which lives in the wrapper layer.
        paths.extend(_extract_redirect_targets(command))

    seen: set[str] = set()
    deduped: list[str] = []
    for p in paths:
        if p not in seen:
            seen.add(p)
            deduped.append(p)
    paths = deduped

    if _starts_with_any(command, _FULL_PROJECT_MUTATORS):
        return paths, "all"
    if _starts_with_any(effective, _FULL_PROJECT_MUTATORS):
        return paths, "all"
    if (
        paths
        or _starts_with_any(command, _TREE_MUTATORS)
        or _starts_with_any(effective, _TREE_MUTATORS)
    ):
        return paths, "tree"
    return [], "none"


# ---------------------------------------------------------------------------
# Project attribution
# ---------------------------------------------------------------------------

def _project_dir_for(path: str) -> str:
    explicit_project = (
        os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CLAUDE_PROJECT_DIR")
    )
    try:
        p = Path(path).resolve()
        if explicit_project:
            explicit = Path(explicit_project).resolve()
            if p == explicit or explicit in p.parents:
                return str(explicit)
        for ancestor in [p] + list(p.parents):
            if (ancestor / ".git").exists():
                return str(ancestor)
    except Exception:
        pass
    return explicit_project or os.getcwd()


def _project_dir_default() -> str:
    return (
        os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )


_LOG_ENABLED = (
    os.environ.get("WIZARD_AGENT_CACHE_LOG")
    or os.environ.get("WIZARD_CLAUDE_CACHE_LOG")
    or "1"
) != "0"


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
        tool_name, tool_input = _extract_tool_event_fields(event)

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
                # A normal Edit/Write changes tree-observable state. Purge
                # pathless project entries (such as `git status`) and any
                # path-scoped Grep/Glob entries whose path overlaps the
                # edited file's parent directory. Crucially, do NOT
                # invalidate_by_project unconditionally: that wipes sibling
                # directories' Grep entries that have nothing to do with
                # the edit and was the C3 regression test_sibling_dir_grep_survives
                # is locking in (pre-C3 behaviour drove 44% of cache churn,
                # per docs/research/token_usage_patterns_2026_04_20.md §C3).
                # invalidate_by_dir already handles pathless entries
                # (tool_cache.py:1552-1554 — "Entries without a discoverable
                # path are conservatively purged"), so the loop below covers
                # both pathless and path-scoped entries.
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
