"""Shared configuration for pretool/posttool cache hooks.

Centralizes Bash whitelist, dangerous-substring detection, MCP cacheable
tool set, input description, classification, and logging so the two hooks
stay in sync without duplicating constants.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import shlex
import re
import sys

# ---------------------------------------------------------------------------
# Phase C — size-aware cache-write policy knobs (2026-04-19)
# ---------------------------------------------------------------------------
# Centralized so Worker-2 audits (telemetry review) and anyone tuning the
# gate can see the two numbers in one place rather than hunting for them
# inside tool_cache.py. tool_cache.put() imports the same values so we never
# drift between the hook-level pre-check (should_store) and the core gate.
#
# SIZE_POLICY_THRESHOLD_BYTES = 262 144 (= 256 KiB):
#   Matches the existing _CONTENT_HASH_BYTES_CAP in tool_cache.py. Above
#   256 KiB we're already outside the sha256 content-hash fallback lane,
#   and telemetry (Cache_MissReason_Telemetry_2026_04_19.md) shows only
#   Read averages >1 KiB at all (30.7 KB avg). Grep/Glob/Bash outputs are
#   << 1 KB so the gate almost never fires on them. The ceiling therefore
#   protects against rare one-shot oversized Read results from thrashing
#   LRU eviction and crowding out many small high-hit-rate entries.
#
# HIT_PROB_FLOOR = 0.25:
#   The Laplace-smoothed posterior hit probability (α=1, β=3) for a
#   brand-new (tool, project) combo is exactly 0.25 — the uninformed
#   prior. Gate compares with `>=` so fresh combos sit ON the threshold
#   and pass; only after many entries with zero hits does the posterior
#   drop strictly below 0.25 and the gate fires. Tied to the doc's
#   "quarter-hit-rate" argument: we accept one-in-four reuse as the
#   break-even for storing an oversized payload. Mirrors worker brief.
SIZE_POLICY_THRESHOLD_BYTES = 262_144
HIT_PROB_FLOOR = 0.25

_BASH_WHITELIST = (
    "git status", "git log", "git show", "git diff", "git branch",
    "git stash list", "git worktree list", "git remote -v",
    "git config --list", "git config --get",
    "git describe", "git rev-parse", "git tag",
    # B1 (telemetry row 1 — Bash disabled_for_tool 732/43.2%): pure read-only
    # enumeration, analogous to `ls` but Git-scoped; used in code archaeology
    # workflows. No path escape because the output is git's index view only.
    "git ls-files", "git ls-tree",
    # C1 (cache_hit_rate_audit_2026_04_20.md): additional git read-only forms
    # identified during the 842-miss Bash audit. All strictly read-only: no
    # tree mutation, no network write, no ambiguity with destructive variants.
    "git blame", "git show-ref", "git rev-list", "git cat-file",
    "git shortlog", "git cherry", "git name-rev",
    "git fetch --dry-run",   # --dry-run forces the safe subset
    # GitHub CLI read-only views — heavily used for PR archaeology.
    "gh pr view", "gh pr list", "gh pr diff", "gh pr status",
    "gh issue view", "gh issue list", "gh repo view", "gh run view",
    "gh run list", "gh release view", "gh release list", "gh auth status",
    # Windows-specific read-only process/file probes.
    "tasklist", "where ", "which ",
    # cmd.exe / PowerShell file peek (already handled as Read in
    # _shell_to_canonical but whitelist the raw Bash form too).
    "type ",
    "ls ", "dir ", "pwd", "pwd\n",
    "rg ", "rg --files", "grep ",
    # PowerShell read-only probes — Codex uses these heavily on Windows
    # (data/codex_cache_hints.json: 603 `rg -n`, 573 `get-content`, 134
    # `get-childitem` hits). Include both casings since Codex round-trips
    # through multiple shell layers.
    "get-content ", "get-childitem ",
    "Get-Content ", "Get-ChildItem ",
    "gci ", "Get-Item ", "get-item ",
    "Test-Path ", "test-path ",
    "Select-String ", "select-string ",
    # D1 (token_reduction_audit_2026_05_04.md row "by_tag"):
    # `bash:get-aicontext:not-whitelisted` 78, `bash:invoke-bounded:not-whitelisted` 75
    # are Wizard cmdlets — Get-AIContext returns line-numbered file slices
    # (read-only by design); Find-Code is an ignore-aware ripgrep wrapper.
    # Get-WizardLog reads bounded log slices (read-only). Invoke-Bounded
    # EXECUTES a process so it stays blocked.
    "Get-AIContext ", "get-aicontext ",
    "Find-Code ", "find-code ",
    "Get-WizardLog ", "get-wizardlog ",
    # D1 (telemetry row "by_tag" totals): `bash:get-process:operator` 57,
    # `bash:get-psdrive:operator` 36, `bash:get-ciminstance:operator` 9,
    # `bash:get-item:operator` 17, `bash:get-itemproperty:operator` 1,
    # `bash:get-filehash:operator` 2, `bash:get-module:operator` 1,
    # `bash:get-command:operator` 8, `bash:get-location:operator` 1,
    # `bash:compare-object:operator` 1. All are pure read-only PowerShell
    # cmdlets that Codex pipes through Where-Object/Format-Table/Out-String —
    # the operator suffix blocks them today. Whitelisting the head form
    # makes them cacheable when invoked alone or with the safe-pipe suffix.
    "Get-Process", "get-process",
    "Get-PSDrive", "get-psdrive",
    "Get-CimInstance ", "get-ciminstance ",
    "Get-ItemProperty ", "get-itemproperty ",
    "Get-FileHash ", "get-filehash ",
    "Get-Module", "get-module",
    "Get-Command ", "get-command ",
    "Get-Location", "get-location",
    "Compare-Object ", "compare-object ",
    # Additional git read-only forms that show in `bash:git:operator` (172):
    # for-each-ref enumerates refs without mutation; remote get-url is the
    # safe read-only counterpart of `git remote -v`; verify-pack and
    # count-objects only inspect packed refs.
    "git for-each-ref",
    "git remote get-url",
    "git count-objects",
    "git verify-pack",
    "git submodule status",
    "git reflog",
    # Other safe-by-design probes seen in telemetry tags:
    "Get-Date", "get-date",
    "python --version", "python3 --version", "cmake --version", "cmake -L",
    "node --version", "npm --version",
    "pytest --collect-only", "ctest -N",
    "ctest --test-dir build -N",
    "npm ls", "npm config list",
    "cat /etc/os-release", "whoami", "hostname", "date",
    "env", "printenv",
    "find ",  # restricted by _find_has_mutating_flag (no -exec / -delete)
    "file ",
    "head ", "tail ", "wc ",
)

_BASH_WHITELIST_EXACT = {
    "pwd", "whoami", "hostname", "date", "python --version",
    "python3 --version", "cmake --version", "node --version",
    "npm --version", "rg --files", "get-childitem", "Get-ChildItem",
    "gci", "py --version",
    # D1 — bare-cmdlet exact forms used as session probes.
    "Get-Process", "get-process",
    "Get-PSDrive", "get-psdrive",
    "Get-Module", "get-module",
    "Get-Location", "get-location",
    "Get-Date", "get-date",
}

_MCP_CACHEABLE = {
    # Wizard — deterministic project-level info
    "mcp__wizard__project_detect",
    "mcp__wizard__get_taxonomy",
    # Wizard — read-only memory/cache introspection. Short TTLs mean these
    # refresh quickly when we're actively writing, but a single session that
    # calls recall_memories twice on the same query no longer pays twice.
    "mcp__wizard__recall_memories",
    "mcp__wizard__memory_stats",
    "mcp__wizard__enhanced_memory_stats",
    "mcp__wizard__cache_stats",
    "mcp__wizard__check_magichat_messages",
    "mcp__wizard__list_instances",
    "mcp__wizard__list_instance_dbs",
    "mcp__wizard__calibration_stats",
    "mcp__wizard__spaced_review",
    "mcp__wizard__session_context",
    # C2 (cache_hit_rate_audit_2026_04_20.md): session-start hot path. Both
    # tools resolve deterministically from project state; 5-min TTL gives
    # restarts and mid-session re-queries a chance to hit.
    "mcp__wizard__smart_context",
    "mcp__wizard__search_symbols",
    # Serena — symbol/file/tree lookups (edit_invalidate_hook purges these on
    # Edit/Write/MultiEdit/NotebookEdit + Bash mutators, so stale reads are
    # bounded by TTL only on pure-read sessions)
    "mcp__plugin_serena_serena__find_symbol",
    "mcp__plugin_serena_serena__get_symbols_overview",
    "mcp__plugin_serena_serena__list_dir",
    "mcp__plugin_serena_serena__find_file",
    "mcp__plugin_serena_serena__search_for_pattern",
    # Context7 — library doc fetches are extremely deterministic and expensive;
    # a library ID lookup hits the same answer for weeks, and `query-docs` is
    # immutable within a session. These are the biggest token savings on the
    # MCP side for both Codex and Claude.
    "mcp__plugin_context7_context7__resolve-library-id",
    "mcp__plugin_context7_context7__query-docs",
}

# Single source of truth for how long a cached entry is considered fresh.
# Extracted here so codex_cache_bridge.py (Codex path) and
# posttool_cache_hook.py (Claude path) both import the same table — adding an
# entry here propagates to both agents without manual sync. 0 = rely on
# file-dep mtime only (no time-based expiry); positive = seconds.
_TTL_BY_TOOL: dict[str, int] = {
    # Built-in tools
    "Read": 0,       # deps: the file itself — mtime invalidates
    "Grep": 600,     # pattern search; no precise deps
    "Glob": 1200,    # directory listing; purged by edit_invalidate on mutation.
                     # Raised 300→1200 (2026-04-17): tree_mutated invalidation
                     # covers correctness, so the TTL is only a belt for edge
                     # cases. 20 min gives repeated Glob in the same session
                     # a real chance to hit.
    "Bash": 60,      # whitelisted read-only shell; short TTL guards against
                     # tree mutations the whitelist can't see
    # Wizard MCP
    "mcp__wizard__project_detect": 600,
    "mcp__wizard__get_taxonomy": 1800,
    "mcp__wizard__recall_memories": 300,
    "mcp__wizard__memory_stats": 60,
    "mcp__wizard__enhanced_memory_stats": 60,
    "mcp__wizard__cache_stats": 30,
    "mcp__wizard__check_magichat_messages": 30,
    "mcp__wizard__list_instances": 30,
    "mcp__wizard__list_instance_dbs": 120,
    "mcp__wizard__calibration_stats": 300,
    "mcp__wizard__spaced_review": 120,
    "mcp__wizard__session_context": 120,
    "mcp__wizard__smart_context": 300,    # C2 — deterministic project scan
    "mcp__wizard__search_symbols": 300,   # C2 — deterministic symbol lookup
    # Serena MCP — symbol/file inspection
    "mcp__plugin_serena_serena__find_symbol": 300,
    "mcp__plugin_serena_serena__get_symbols_overview": 300,
    "mcp__plugin_serena_serena__list_dir": 300,
    "mcp__plugin_serena_serena__find_file": 300,
    "mcp__plugin_serena_serena__search_for_pattern": 600,
    # Context7 MCP — library docs (biggest TTLs, content is highly stable)
    "mcp__plugin_context7_context7__resolve-library-id": 3600,
    "mcp__plugin_context7_context7__query-docs": 1800,
}


def _ttl_for(tool_name: str) -> int:
    """Return the configured TTL (seconds) for ``tool_name``. 0 = no TTL gate.

    Every cache write goes through this helper so Codex and Claude stay
    synchronized: expanding ``_TTL_BY_TOOL`` above automatically updates both
    Codex bridge and Claude posttool storage paths, because both read TTLs via
    this helper.
    """
    return _TTL_BY_TOOL.get(tool_name, 0)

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


# B1 (telemetry row 1 — Bash disabled_for_tool 732/43.2%): accept both
# ``cd X && cmd`` and ``cd X ; cmd`` separators. The capture is applied
# once, so `cd X ; cmd ; rm` → `cmd ; rm` — and the residual `;` keeps
# the command in ``_BASH_DANGEROUS_SUBSTR``'s blocked set. Safety
# unchanged; cacheable surface widens to the semicolon form.
_CD_PREFIX_RE = re.compile(
    r'^cd\s+(?:"[^"]*"|\'[^\']*\'|\S+)\s*(?:&&|;)\s*(.+)$'
)

# Safe read-only pipe suffixes: ` | head|tail|wc <flags/nums>`. We don't
# widen the whitelist itself — if the LEFT side of the pipe is already
# read-only (git status, cat, rg, etc.), appending one of these tools is
# still read-only. Anything else stays blocked by _BASH_DANGEROUS_SUBSTR.
_SAFE_PIPE_RE = re.compile(
    r'^(.+?)\s*\|\s*(?:head|tail|wc)(?:\s+[\-\w]+)*\s*$'
)

# PowerShell's read-only truncation form. Treat it like `head`/`tail` so
# common `rg ... | Select-Object -First N` and `git ... | Select-Object -First N`
# probes collapse to the same cache key as the underlying read-only command.
_SAFE_SELECT_OBJECT_PIPE_RE = re.compile(
    r'^(.+?)\s*\|\s*select-object(?:\s+-skip\s+\d+)?(?:\s+-first\s+\d+)?\s*$',
    re.IGNORECASE,
)

_GIT_C_PREFIX_RE = re.compile(
    r'^git\s+-C\s+(?:"([^"]*)"|\'([^\']*)\'|(\S+))\s+(.+)$',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class BashCacheDecision:
    cacheable: bool
    tag: str
    normalized: str


def _tag_part(value: object, default: str = "unknown", max_len: int = 32) -> str:
    text = str(value or "").strip().lower()
    if not text:
        text = default
    out = []
    for ch in text:
        if ch.isalnum() or ch in ("-", "_"):
            out.append(ch)
        elif ch in (".", "/", "\\"):
            out.append("-")
        else:
            out.append("-")
    compact = "-".join(part for part in "".join(out).split("-") if part)
    return (compact or default)[:max_len]


def _bash_family(command: str) -> str:
    c = (command or "").strip().lower()
    if not c:
        return "empty"
    if c.startswith("git "):
        return "git"
    if c.startswith("gh "):
        return "gh"
    if c.startswith("rg "):
        return "rg"
    if c.startswith("grep "):
        return "grep"
    if c.startswith("find "):
        return "find"
    if c.startswith("cmake --build"):
        return "cmake-build"
    head = c.split(None, 1)[0]
    if head in ("get-content", "gc", "cat", "type", "head", "tail", "more", "less", "nl"):
        return "read"
    if head in ("get-childitem", "gci", "ls", "dir"):
        return "list"
    if head in ("select-string", "sls"):
        return "grep"
    if head in ("python", "python3", "py", "pytest", "ctest", "npm", "node", "cmake"):
        return head
    return _tag_part(head, "shell")


def _bash_tag(command: str, reason: str | None = None, *, piped: bool = False) -> str:
    parts = ["bash", _bash_family(command)]
    if piped:
        parts.append("pipe")
    if reason:
        parts.append(reason)
    return ":".join(_tag_part(part, max_len=40) for part in parts)


def _find_has_mutating_flag(command: str) -> bool:
    lower = f" {(command or '').lower()} "
    return any(
        flag in lower
        for flag in (" -delete", " -exec", " -execdir", " -ok", " -okdir")
    )


def _ctest_is_collect_only(command: str) -> bool:
    tokens = (command or "").lower().split()
    return bool(tokens and tokens[0] == "ctest" and ("-n" in tokens or "--show-only" in tokens))


def _danger_reason(command: str) -> str | None:
    if any(op in command for op in ("|", "&&", "||", ";", "&", ">")):
        return "operator"
    lower = f" {(command or '').lower()} "
    mutating = {
        " rm ": "blocked-mutating",
        " mv ": "blocked-mutating",
        " cp ": "blocked-mutating",
        " touch ": "blocked-mutating",
        " sed -i": "blocked-mutating",
        " echo > ": "operator",
    }
    for needle, reason in mutating.items():
        if needle in lower:
            return reason
    return None


def _normalize_fs_path(path: str) -> str:
    text = (path or "").strip()
    if not text:
        return text
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1]
    try:
        return os.path.normcase(os.path.abspath(os.path.expanduser(text)))
    except Exception:
        return text


def _git_c_parts(command: str) -> tuple[str, str] | None:
    m = _GIT_C_PREFIX_RE.match((command or "").strip())
    if not m:
        return None
    path = next((group for group in m.groups()[:3] if group is not None), "")
    rest = m.group(4).strip()
    if not rest:
        return None
    return _normalize_fs_path(path), rest


def _normalize_bash_for_cache(command: str) -> str:
    """Fold out read-only shell idioms that produce different command strings
    for semantically identical cache outputs.

    1. ``cd <dir> && <rest>`` → ``<rest>`` (the hook runs in the
       active project dir already; cd into a peer dir is a read-only
       relocation for probes like ``git status``).
    2. Trailing ``| head -N`` / ``| tail -N`` / ``| wc -l`` → dropped.
       Claude_Cache_Audit identified these as the single biggest source
       of distinct-but-equivalent Bash keys.

    Stripping runs before the danger-substring scan so the trailing
    ``&&`` / ``|`` that triggered the normalization aren't also counted
    as danger evidence. Idempotent; we apply each rule at most once per
    call.
    """
    c = (command or "").strip()
    if not c:
        return c
    m = _CD_PREFIX_RE.match(c)
    if m:
        c = m.group(1).strip()
    m2 = _SAFE_PIPE_RE.match(c)
    if m2:
        c = m2.group(1).strip()
    m3 = _SAFE_SELECT_OBJECT_PIPE_RE.match(c)
    if m3:
        c = m3.group(1).strip()
    git_c = _git_c_parts(c)
    if git_c:
        repo_path, rest = git_c
        current_project = _normalize_fs_path(_project_dir_from_env() or os.getcwd())
        if repo_path == current_project:
            c = f"git {rest}"
        else:
            c = f"git -C {shlex.quote(repo_path)} {rest}"
    return c


def _classify_bash_with_tag(command: str) -> BashCacheDecision:
    """Classify a shell command and return a privacy-safe telemetry tag."""
    raw = (command or "").strip()
    if not raw:
        return BashCacheDecision(False, "bash:empty:missing-command", "")

    after_cd = raw
    m = _CD_PREFIX_RE.match(after_cd)
    if m:
        after_cd = m.group(1).strip()
    pipe_match = _SAFE_PIPE_RE.match(after_cd)
    piped = bool(pipe_match)
    c = pipe_match.group(1).strip() if pipe_match else after_cd
    if not piped:
        select_pipe_match = _SAFE_SELECT_OBJECT_PIPE_RE.match(after_cd)
        if select_pipe_match:
            piped = True
            c = select_pipe_match.group(1).strip()
    if not c:
        return BashCacheDecision(False, _bash_tag(raw, "missing-command"), c)

    lower = c.lower()
    if lower.startswith("find ") and _find_has_mutating_flag(lower):
        return BashCacheDecision(False, _bash_tag(c, "blocked-mutating", piped=piped), c)
    if lower.startswith("cmake --build"):
        if "--list-targets" in lower:
            return BashCacheDecision(True, _bash_tag(c, piped=piped), c)
        return BashCacheDecision(False, _bash_tag(c, "blocked-exec", piped=piped), c)
    if lower.startswith("ctest "):
        if _ctest_is_collect_only(c):
            return BashCacheDecision(True, _bash_tag(c, piped=piped), c)
        return BashCacheDecision(False, _bash_tag(c, "blocked-exec", piped=piped), c)
    if lower.startswith("npm run"):
        return BashCacheDecision(False, _bash_tag(c, "blocked-exec", piped=piped), c)
    if lower.startswith(("python ", "python3 ", "py ")) and "--version" not in lower:
        return BashCacheDecision(False, _bash_tag(c, "blocked-exec", piped=piped), c)
    if lower.startswith("pytest ") and "--collect-only" not in lower:
        return BashCacheDecision(False, _bash_tag(c, "blocked-exec", piped=piped), c)

    danger = _danger_reason(c)
    if danger:
        return BashCacheDecision(False, _bash_tag(c, danger, piped=piped), c)

    git_body = c
    git_c = _git_c_parts(c)
    if git_c:
        _, rest = git_c
        git_body = f"git {rest}"

    if git_body in _BASH_WHITELIST_EXACT:
        return BashCacheDecision(True, _bash_tag(c, piped=piped), c)
    for prefix in _BASH_WHITELIST:
        if git_body.startswith(prefix):
            return BashCacheDecision(True, _bash_tag(c, piped=piped), c)
    return BashCacheDecision(False, _bash_tag(c, "not-whitelisted", piped=piped), c)


def _classify_bash(command: str) -> bool:
    """Return True if this Bash invocation is safe to memoize."""
    return _classify_bash_with_tag(command).cacheable


def _cache_miss_tag(tool_name: str, tool_input: dict, *, disabled: bool = False) -> str | None:
    """Return a privacy-safe miss-shape tag for cache telemetry.

    Tags intentionally encode command/tool shape, not paths or search patterns.
    """
    if tool_name == "Bash":
        return _classify_bash_with_tag(str(tool_input.get("command") or "")).tag
    if tool_name == "Read":
        if disabled and not tool_input.get("file_path"):
            return "read:missing-file-path"
        parts = ["read"]
        has_offset = tool_input.get("offset") not in (None, 0, 1)
        has_limit = tool_input.get("limit") not in (None, 0)
        if has_offset and has_limit:
            parts.append("offset-limit")
        elif has_offset:
            parts.append("offset")
        elif has_limit:
            parts.append("limit")
        else:
            parts.append("whole")
        return ":".join(parts)
    if tool_name == "Grep":
        if disabled and not tool_input.get("pattern"):
            return "grep:missing-pattern"
        parts = ["grep"]
        parts.append("path" if tool_input.get("path") else "no-path")
        if tool_input.get("glob"):
            parts.append("glob")
        if tool_input.get("head_limit"):
            parts.append("head-limit")
        if tool_input.get("context") or tool_input.get("-C"):
            parts.append("context")
        mode = tool_input.get("output_mode")
        if mode:
            parts.append("mode-" + _tag_part(mode, max_len=24))
        if tool_input.get("-n") is False:
            parts.append("no-line-numbers")
        return ":".join(parts)
    if tool_name == "Glob":
        if disabled and not tool_input.get("pattern"):
            return "glob:missing-pattern"
        return "glob:path" if tool_input.get("path") else "glob:pattern-only"
    return None


def _describe_input(tool_name: str, tool_input: dict) -> str:
    if tool_name == "Read":
        return str(tool_input.get("file_path") or "?")
    if tool_name == "Grep":
        pat = str(tool_input.get("pattern") or "?")
        path = str(tool_input.get("path") or "")
        return f"{pat!r}" + (f" in {path}" if path else "")
    if tool_name == "Glob":
        return str(tool_input.get("pattern") or "?")
    if tool_name == "Bash":
        return (str(tool_input.get("command") or ""))[:80]
    if tool_name == "mcp__wizard__project_detect":
        return str(tool_input.get("project_path") or "?")
    if tool_name.startswith("mcp__plugin_serena_serena__"):
        name = tool_input.get("name_path") or tool_input.get("symbol_name") or ""
        path = tool_input.get("relative_path") or ""
        return f"{name}" + (f" in {path}" if path else "")
    return ""


def _project_dir_from_env() -> str:
    """Resolve active project dir for either Codex or Claude runtime."""
    return (
        os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )


def _extract_tool_event_fields(event: dict) -> tuple[str, dict]:
    """Parse compatible tool event schemas from Codex/Claude hooks.

    Codex emits `arguments` as either a JSON-encoded string (the shape we see
    in rollouts for `function_call`) or a dict (some wrappers pre-parse it).
    Claude emits `tool_input` / `toolInput` as a dict. This helper flattens
    both shapes into a (name, dict) tuple so the hook logic is schema-agnostic.
    """
    tool_name = (
        event.get("tool_name")
        or event.get("toolName")
        or event.get("name")
        or ""
    )
    raw_input = (
        event.get("tool_input")
        if event.get("tool_input") is not None
        else event.get("toolInput")
        if event.get("toolInput") is not None
        else event.get("input")
        if event.get("input") is not None
        else event.get("arguments")
    )
    tool_input: dict
    if isinstance(raw_input, str):
        # Codex `function_call` arguments arrive as a JSON string.
        try:
            import json as _json
            parsed = _json.loads(raw_input)
            tool_input = parsed if isinstance(parsed, dict) else {}
        except Exception:
            tool_input = {}
    elif isinstance(raw_input, dict):
        tool_input = raw_input
    else:
        tool_input = {}
    return str(tool_name), tool_input


# ---------------------------------------------------------------------------
# Agent detection
# ---------------------------------------------------------------------------

def _agent_from_env() -> str:
    """Identify the calling agent ("codex" / "claude" / "unknown") from env.

    Priority: explicit WIZARD_AGENT overrides, then Codex/Claude session
    markers, then "unknown". Never raises — treat as best-effort tagging.
    """
    explicit = (os.environ.get("WIZARD_AGENT") or "").strip().lower()
    if explicit in ("claude", "codex", "unknown"):
        return explicit
    if (
        os.environ.get("CODEX_HOME")
        or os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CODEX_SESSION_ID")
    ):
        return "codex"
    if (
        os.environ.get("CLAUDE_PROJECT_DIR")
        or os.environ.get("CLAUDE_SESSION_ID")
    ):
        return "claude"
    return "unknown"


# ---------------------------------------------------------------------------
# Codex shell_command → Claude canonical Read/Grep/Bash
# ---------------------------------------------------------------------------
# Codex's tool surface collapses Read/Grep/Glob/Bash into a single
# `shell_command` function call whose `command` arg is a shell string like
# "Get-Content -Path src/main.cpp" or "rg -n pattern src/". To make Codex's
# cache entries *collide* with Claude's (same sha256 key), we translate
# well-known command shapes back into the (tool_name, tool_input) tuple the
# Claude hooks emit, then let canonical_key() derive the shared key.
#
# Conservative design: only translate shapes we recognize. Anything else
# stays as Bash with the verbatim command, which still works — just won't
# share the key with a Claude `Read(file_path=X)` call.

import re
import shlex

# `Get-Content` / `gc` (PS), `cat FILE`, `type FILE`, `head FILE`, `tail FILE`, `nl FILE`.
_READ_HEADS = (
    "get-content", "gc", "type", "cat", "head", "tail", "nl", "more", "less",
)

# `rg ...` for grep, `Select-String` / `sls` for PS grep.
_GREP_HEADS = ("rg", "select-string", "sls", "grep")

# `Get-ChildItem`, `gci`, `ls`, `dir` for globbing / listing.
_GLOB_HEADS = ("get-childitem", "gci", "ls", "dir")


def _strip_ps_param_prefix(tokens: list[str]) -> list[str]:
    """Drop PowerShell named-param flags, keep the value.

    `Get-Content -Path src/main.cpp` → ['src/main.cpp']
    `Get-Content src/main.cpp`        → ['src/main.cpp']
    `Get-Content -Raw src/main.cpp`   → ['src/main.cpp']  (-Raw is a switch)

    PowerShell allows both named (`-Path X`) and positional (`X`) args;
    for keying purposes we keep only the positional value so both forms
    hash identically. Value-params drop the flag; switch-params drop
    themselves entirely.
    """
    if not tokens:
        return tokens
    out: list[str] = []
    i = 0
    # Params whose next non-flag token IS the value we want to keep.
    value_params = {
        "-path", "-literalpath", "-filter", "-include", "-exclude",
        "-pattern", "-simplematch",
    }
    # Params whose next non-flag token is a cache-key-irrelevant scalar
    # (encoding, read count, tail count). Drop BOTH.
    value_params_drop = {
        "-encoding", "-readcount", "-totalcount", "-tail", "-head",
        "-allmatches",
    }
    # Switches take no value — drop just the flag.
    switch_params = {
        "-force", "-raw", "-wait", "-recurse", "-file", "-directory",
        "-hidden", "-caseinsensitive", "-casesensitive", "-list",
        "-quiet", "-notmatch",
    }
    while i < len(tokens):
        t = tokens[i]
        tl = t.lower()
        if tl in value_params:
            # Skip the flag; keep the value by letting the loop visit it.
            i += 1
            continue
        if tl in value_params_drop:
            if i + 1 < len(tokens) and not tokens[i + 1].startswith("-"):
                i += 2
            else:
                i += 1
            continue
        if tl in switch_params:
            i += 1
            continue
        out.append(t)
        i += 1
    return out


def _tokenize_shell_command(command: str) -> list[str]:
    """Windows-safe shell tokenizer.

    POSIX mode (``shlex.split(..., posix=True)``) eats backslashes, which
    destroys Windows paths like ``C:\\Users\\Oleh\\file.py`` — a fatal bug
    when Codex's ``Get-Content -Path C:\\Users\\...`` needs to hash to the
    same key as Claude's ``Read(file_path=C:\\Users\\...)``.

    We default to ``posix=False`` so backslashes survive, then manually peel
    off matched outer single/double quotes. Falls back to whitespace split
    if shlex chokes on malformed input.
    """
    if not command:
        return []
    try:
        raw = shlex.split(command, posix=False)
    except Exception:
        try:
            raw = shlex.split(command, posix=True)
        except Exception:
            raw = command.split()
    out: list[str] = []
    for tok in raw:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
            tok = tok[1:-1]
        out.append(tok)
    return out


def _parse_positive_int(token: str) -> int | None:
    try:
        value = int(str(token).strip(), 10)
    except Exception:
        return None
    return value if value > 0 else None


def _parse_select_object_slice(tokens: list[str]) -> dict | None:
    """Parse the narrow Select-Object forms that behave like Read slices.

    Supported:
      - ``Select-Object -First N``
      - ``Select-Object -Skip M``
      - ``Select-Object -Skip M -First N``

    Unsupported flags (for example ``-Last`` or ``-Unique``) return ``None``
    so the caller falls back to exact-shell Bash keying instead of pretending
    the result is a Claude Read slice when it is not.
    """
    if not tokens or tokens[0].lower() != "select-object":
        return None
    first: int | None = None
    skip = 0
    i = 1
    while i < len(tokens):
        t = tokens[i]
        tl = t.lower()
        if tl in ("-first", "-skip"):
            if i + 1 >= len(tokens):
                return None
            if tl == "-first":
                n = _parse_positive_int(tokens[i + 1])
                if n is None:
                    return None
                first = n
            else:
                try:
                    n = int(str(tokens[i + 1]).strip(), 10)
                except Exception:
                    return None
                if n < 0:
                    return None
                skip = n
            i += 2
            continue
        # Any other flag changes semantics beyond a simple Read slice.
        if t.startswith("-") and t != "-":
            return None
        return None
    out: dict[str, int] = {}
    if skip > 0:
        out["offset"] = skip + 1
    if first is not None:
        out["limit"] = first
    return out


def _parse_get_content_read(tokens: list[str]) -> tuple[str, dict] | None:
    """Map common PowerShell Get-Content / gc forms onto Claude's Read surface.

    This preserves slice semantics instead of collapsing everything to the
    whole-file key, which would let a truncated shell read poison the full-file
    Read cache entry.
    """
    pipe_idx = tokens.index("|") if "|" in tokens else -1
    left = tokens[1:pipe_idx] if pipe_idx >= 0 else tokens[1:]
    right = tokens[pipe_idx + 1:] if pipe_idx >= 0 else []

    path: str | None = None
    limit: int | None = None
    i = 0
    while i < len(left):
        t = left[i]
        tl = t.lower()
        if tl in ("-path", "-literalpath"):
            if i + 1 >= len(left):
                return None
            path = left[i + 1]
            i += 2
            continue
        if tl in ("-totalcount", "-head"):
            if i + 1 >= len(left):
                return None
            limit = _parse_positive_int(left[i + 1])
            if limit is None:
                return None
            i += 2
            continue
        # `-Tail` is a suffix-from-end view. Claude's Read tool has no
        # equivalent without reading the whole file first, so keep it out of
        # the shared Read keyspace and let the caller fall back to Bash.
        if tl == "-tail":
            return None
        if tl in ("-encoding", "-readcount"):
            if i + 1 < len(left) and not left[i + 1].startswith("-"):
                i += 2
            else:
                i += 1
            continue
        if tl in ("-raw", "-wait", "-force"):
            i += 1
            continue
        if t.startswith("-") and t != "-":
            return None
        if path is not None:
            return None
        path = t
        i += 1

    if not path:
        return None

    out: dict[str, int | str] = {"file_path": path}
    if limit is not None:
        out["limit"] = limit

    if right:
        slice_args = _parse_select_object_slice(right)
        if slice_args is None:
            return None
        if limit is not None:
            return None
        out.update(slice_args)

    return ("Read", out)


def _take_flag_value(tokens: list[str], index: int, token: str, *names: str) -> tuple[str | None, int, bool]:
    lower = token.lower()
    for name in names:
        lname = name.lower()
        if lower == lname:
            if index + 1 >= len(tokens):
                return None, index + 1, True
            return tokens[index + 1], index + 2, False
        prefix = lname + "="
        if lower.startswith(prefix):
            return token[len(prefix):], index + 1, False
    return None, index, False


def _parse_grep_like(tokens: list[str]) -> tuple[str, dict] | None:
    """Map safe rg/grep shapes to Claude Grep.

    Unsupported search/output modifiers fall back to Bash so we do not produce
    a misleading shared Grep key. This parser intentionally handles only the
    repeated high-signal shapes used by agents: pattern + optional path, glob,
    context, and files-with-matches/content mode.
    """
    if not tokens:
        return None
    head = tokens[0].lower()
    if head == "rg" and any(t.lower() == "--files" or t.lower().startswith("--files=") for t in tokens[1:]):
        return None

    pipe_idx = tokens.index("|") if "|" in tokens else -1
    right = tokens[pipe_idx + 1:] if pipe_idx >= 0 else []
    end_idx = pipe_idx if pipe_idx >= 0 else len(tokens)

    pattern: str | None = None
    path: str | None = None
    glob: str | None = None
    context: int | None = None
    output_mode = "content"
    positionals: list[str] = []
    i = 1
    while i < end_idx:
        t = tokens[i]
        tl = t.lower()
        if tl in ("-l", "--files-with-matches"):
            output_mode = "files_with_matches"
            i += 1
            continue
        if tl in ("-n", "--line-number", "--no-heading", "--heading", "-h", "-H", "--with-filename", "--no-messages"):
            i += 1
            continue
        if head == "grep" and tl in ("-r", "-R", "--recursive"):
            i += 1
            continue

        value, next_i, malformed = _take_flag_value(tokens, i, t, "-e", "--regexp")
        if malformed:
            return None
        if next_i != i:
            if pattern is not None:
                return None
            pattern = value
            i = next_i
            continue
        if tl.startswith("-e") and len(t) > 2 and not tl.startswith("--"):
            if pattern is not None:
                return None
            pattern = t[2:]
            i += 1
            continue

        value, next_i, malformed = _take_flag_value(tokens, i, t, "-g", "--glob", "--iglob")
        if malformed:
            return None
        if next_i != i:
            if glob is not None:
                return None
            glob = value
            i = next_i
            continue
        if tl.startswith("-g") and len(t) > 2 and not tl.startswith("--"):
            if glob is not None:
                return None
            glob = t[2:]
            i += 1
            continue

        value, next_i, malformed = _take_flag_value(tokens, i, t, "-C", "--context")
        if malformed:
            return None
        if next_i != i:
            context = _parse_positive_int(value or "")
            if context is None:
                return None
            i = next_i
            continue

        # Flags that materially change search semantics or output shape do not
        # have a direct Claude Grep equivalent. Keep them as exact Bash keys.
        if tl in {
            "-i", "--ignore-case", "-F", "--fixed-strings", "-v", "--invert-match",
            "-o", "--only-matching", "-c", "--count", "-A", "-B",
            "--before-context", "--after-context", "-m", "--max-count",
            "-f", "--file", "-t", "--type", "-T", "--type-not",
            "--replace", "-r",
        }:
            return None
        if any(tl.startswith(prefix + "=") for prefix in (
            "--before-context", "--after-context", "--max-count", "--file",
            "--type", "--type-not", "--replace",
        )):
            return None
        if t.startswith("-") and t != "-":
            return None
        positionals.append(t)
        i += 1

    if pattern is None:
        if not positionals:
            return None
        pattern = positionals.pop(0)
    if positionals:
        if len(positionals) > 1:
            return None
        path = positionals[0]
    if not pattern:
        return None
    out: dict[str, object] = {"pattern": pattern, "output_mode": output_mode}
    if path:
        out["path"] = path
    if glob:
        out["glob"] = glob
    if context is not None:
        out["context"] = context
    if right:
        slice_args = _parse_select_object_slice(right)
        if slice_args is None:
            return None
        if "offset" in slice_args:
            out["offset"] = slice_args["offset"]
        if "limit" in slice_args:
            out["head_limit"] = slice_args["limit"]
    return ("Grep", out)


def _parse_select_string_grep(tokens: list[str]) -> tuple[str, dict] | None:
    pattern: str | None = None
    path: str | None = None
    positionals: list[str] = []
    pipe_idx = tokens.index("|") if "|" in tokens else -1
    right = tokens[pipe_idx + 1:] if pipe_idx >= 0 else []
    end_idx = pipe_idx if pipe_idx >= 0 else len(tokens)
    i = 1
    while i < end_idx:
        t = tokens[i]
        tl = t.lower()
        if tl in ("-pattern", "-simplematch"):
            if i + 1 >= len(tokens) or pattern is not None:
                return None
            pattern = tokens[i + 1]
            i += 2
            continue
        if tl in ("-path", "-literalpath"):
            if i + 1 >= len(tokens) or path is not None:
                return None
            path = tokens[i + 1]
            i += 2
            continue
        if tl in ("-caseinsensitive", "-allmatches", "-list", "-noprofile"):
            i += 1
            continue
        if tl in ("-casesensitive", "-notmatch", "-quiet"):
            return None
        if t.startswith("-") and t != "-":
            return None
        positionals.append(t)
        i += 1
    if pattern is None and positionals:
        pattern = positionals.pop(0)
    if path is None and positionals:
        if len(positionals) > 1:
            return None
        path = positionals[0]
    if not pattern:
        return None
    out: dict[str, object] = {"pattern": pattern, "output_mode": "content"}
    if path:
        out["path"] = path
    if right:
        slice_args = _parse_select_object_slice(right)
        if slice_args is None:
            return None
        if "offset" in slice_args:
            out["offset"] = slice_args["offset"]
        if "limit" in slice_args:
            out["head_limit"] = slice_args["limit"]
    return ("Grep", out)


def _parse_git_grep(tokens: list[str]) -> tuple[str, dict] | None:
    """Map read-only `git grep` to the shared Grep cache keyspace.

    Only the narrow search forms that behave like a deterministic grep are
    supported. Mutating git commands and search shapes with unsupported flags
    still fall back to Bash.
    """
    if len(tokens) < 3 or tokens[0].lower() != "git" or tokens[1].lower() != "grep":
        return None
    inner = tokens[2:]
    if not inner:
        return None
    if "--help" in (t.lower() for t in inner):
        return None
    if "--" in inner:
        sep_idx = inner.index("--")
        left = inner[:sep_idx]
        right = inner[sep_idx + 1:]
    else:
        left = inner
        right = []
    return _parse_grep_like(["grep", *left, *right])


def _shell_to_canonical(command: str) -> tuple[str, dict] | None:
    """Translate a Codex shell_command to a Claude-equivalent (tool, args) pair.

    Returns None if the command doesn't match a cacheable read shape — the
    caller should then fall back to treating it as a Bash command and
    applying _classify_bash().
    """
    if not command:
        return None
    tokens = _tokenize_shell_command(command)
    if not tokens:
        return None

    head = tokens[0].lower()

    if head in ("get-content", "gc"):
        return _parse_get_content_read(tokens)

    # Read-like: collapse to Read{file_path}
    if head in _READ_HEADS:
        args = _strip_ps_param_prefix(tokens[1:])
        # `head -n 20 FILE`, `tail -n 50 FILE`: skip numeric flag + count
        filtered: list[str] = []
        i = 0
        while i < len(args):
            t = args[i]
            if t in ("-n", "--lines") and i + 1 < len(args):
                i += 2
                continue
            if t.startswith("-") and t != "-":
                i += 1
                continue
            filtered.append(t)
            i += 1
        if len(filtered) == 1:
            return ("Read", {"file_path": filtered[0]})
        return None  # ambiguous; leave as Bash

    if head in ("rg", "grep"):
        return _parse_grep_like(tokens)
    if head == "git" and len(tokens) > 3 and tokens[1].lower() == "-c":
        repo_path = _normalize_fs_path(tokens[2])
        current_project = _normalize_fs_path(_project_dir_from_env() or os.getcwd())
        if repo_path == current_project and tokens[3].lower() == "grep":
            return _parse_git_grep(["git", *tokens[3:]])
    if head == "git" and len(tokens) > 1 and tokens[1].lower() == "grep":
        return _parse_git_grep(tokens)
    if head in ("select-string", "sls"):
        return _parse_select_string_grep(tokens)

    # Glob-like: collapse to Glob{pattern}
    if head in _GLOB_HEADS:
        pipe_idx = tokens.index("|") if "|" in tokens else -1
        right = tokens[pipe_idx + 1:] if pipe_idx >= 0 else []
        args = _strip_ps_param_prefix(tokens[1:pipe_idx] if pipe_idx >= 0 else tokens[1:])
        positionals = [t for t in args if not t.startswith("-")]
        if positionals:
            out: dict[str, object] = {"pattern": positionals[0]}
            if right:
                slice_args = _parse_select_object_slice(right)
                if slice_args is None or slice_args:
                    return None
            return ("Glob", out)
        return None

    return None
