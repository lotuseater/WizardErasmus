#!/usr/bin/env python3
"""PreToolUse:Glob|Grep hook — gate broad searches behind a discovery-tool call.

Forensic context (2026-05-09): in session 9be0d686-…, the main agent made
5,621 tool_use blocks and ZERO calls to any of:
  - mcp__wizard__first_moves_predict
  - mcp__wizard__recall_memories
  - mcp__wizard__cross_project_search
  - mcp__wizard__prepare_context
  - mcp__wizard__error_diagnosis
  - mcp__repomix__pack_codebase
graphify_scout_hook fired ~86 advisory <context_pack> blocks; all were ignored.

This hook provides the structural enforcement the advisory hooks can't.
On a broad Glob/Grep, it checks the session_state for prior discovery
calls (recorded by session_tracker_hook). If none in the last 30 minutes,
it either nags (hint mode) or denies the call (deny mode) with a redirect
to mcp__wizard__first_moves_predict.

Modes via WIZARD_SMART_GATE_MODE:
  off   — disable entirely
  hint  — emit additionalContext nag, allow the call
  deny  — block with permissionDecision=deny (DEFAULT — the only mode
          that actually changes behaviour; advisory hooks have ~0%
          effectiveness per Cognos memory)

Fail-open: any exception emits empty stdout (passthrough) and exits 0 so it
cannot block legitimate searches.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
_HOOKS_DIR = os.path.join(_HERE, "hooks")
if _HOOKS_DIR not in sys.path:
    sys.path.insert(0, _HOOKS_DIR)

# UTF-8 stdout — Windows default cp1251 can't encode em-dashes etc.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

# Discovery tools whose presence in session_state satisfies the gate.
# Keys are the form session_tracker_hook stores them under (short name
# after stripping mcp__wizard__ prefix; full name otherwise).
PREREQUISITE_KEYS = {
    "first_moves_predict",
    "recall_memories",
    "cross_project_search",
    "prepare_context",
    "search_symbols",
    "memory_hygiene_report",
    "codex_history_report",
    # Repomix tools — session_tracker stores them under their full name
    # because the prefix-strip only handles mcp__wizard__.
    "mcp__repomix__pack_codebase",
    "mcp__repomix__grep_repomix_output",
}

# How recently a discovery call must have happened to satisfy the gate.
PREREQUISITE_WINDOW_SECONDS = 30 * 60

# A pattern is considered "broad" if it has 3+ characters of literal
# alphanumeric/underscore content with no anchor and matches the heuristics
# in _is_broad_pattern below.
MIN_BROAD_PATTERN_LEN = 3
MAX_NARROW_HEAD_LIMIT = 25

# Text-like extensions allowed when narrowed via Grep `glob:` filter.
TEXT_LIKE_EXTENSIONS = {
    ".py", ".pyi", ".pyx",
    ".cpp", ".cc", ".cxx", ".c", ".h", ".hpp", ".hh", ".hxx", ".inl",
    ".rs", ".go", ".java", ".kt", ".swift",
    ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".rb", ".php", ".lua", ".pl", ".sh", ".bash", ".zsh", ".ps1",
    ".md", ".rst", ".txt",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".html", ".css", ".scss", ".less",
    ".sql",
}


def _mode() -> str:
    val = (os.environ.get("WIZARD_SMART_GATE_MODE") or "deny").strip().lower()
    if val in ("off", "0", "false", "no", "disabled"):
        return "off"
    if val in ("hint", "warn", "warning"):
        return "hint"
    return "deny"


def _project_root_candidates(cwd: str) -> list[str]:
    if not cwd:
        return []
    norm = os.path.normcase(os.path.abspath(cwd))
    return [norm, norm.rstrip(os.sep)]


def _path_is_scoped(path: str | None, cwd: str) -> bool:
    """True if `path` is a meaningful subdirectory of cwd (depth >= 2)
    or any specific file. False if path is empty or equals project root."""
    if not path:
        return False
    norm_path = os.path.normcase(os.path.abspath(path))
    norm_cwd = os.path.normcase(os.path.abspath(cwd)) if cwd else ""
    if not norm_cwd:
        # If we don't know cwd, treat any path as scoped.
        return True
    if norm_path == norm_cwd or norm_path == norm_cwd.rstrip(os.sep):
        return False
    if not norm_path.startswith(norm_cwd):
        # Path outside the project root — caller knows what they're doing.
        return True
    rel = norm_path[len(norm_cwd):].lstrip(os.sep)
    parts = [p for p in rel.split(os.sep) if p]
    # Depth >= 2 (subfolder/anything) or it points at a single file.
    if len(parts) >= 2:
        return True
    if len(parts) == 1 and "." in parts[0]:
        # Single file — scoped enough.
        return True
    return len(parts) >= 1 and not os.path.isdir(norm_path)


def _glob_filter_is_narrow(glob_filter: str | None) -> bool:
    """True if the `glob:` filter narrows to <= 1 text-like extension."""
    if not glob_filter:
        return False
    matches = re.findall(r"\.[a-zA-Z0-9]{1,6}", glob_filter)
    if not matches:
        return False
    exts = {m.lower() for m in matches}
    if len(exts) > 1:
        return False
    only = next(iter(exts))
    return only in TEXT_LIKE_EXTENSIONS


def _is_broad_pattern(tool_name: str, tool_input: dict, cwd: str) -> tuple[bool, str]:
    """Return (is_broad, reason). Reason is short, used in hint text."""
    pattern = (tool_input.get("pattern") or "").strip() if isinstance(tool_input, dict) else ""
    path = tool_input.get("path") if isinstance(tool_input, dict) else None

    if not pattern:
        return False, "no pattern"

    # Trivial pattern length — Bash-style filters like "//" or "rb".
    if len(pattern) < MIN_BROAD_PATTERN_LEN:
        return False, "pattern too short to gate"

    head_limit = tool_input.get("head_limit") if isinstance(tool_input, dict) else None
    try:
        if head_limit is not None and int(head_limit) <= MAX_NARROW_HEAD_LIMIT:
            return False, "head_limit small"
    except (TypeError, ValueError):
        pass

    if _path_is_scoped(path, cwd):
        return False, "scoped path"

    if tool_name == "Grep":
        glob_filter = tool_input.get("glob") if isinstance(tool_input, dict) else None
        if _glob_filter_is_narrow(glob_filter):
            return False, "narrow glob filter"
        # Anchored regex ($ ^ \b alone do not unbroaden if the pattern still
        # matches free identifiers, but if pattern contains a path separator
        # like "src/" or a quoted file extension we accept it as scoped-ish.
        if "/" in pattern or "\\" in pattern:
            return False, "pattern includes path separator"
        return True, "broad Grep against project root"

    if tool_name == "Glob":
        # ** anywhere in pattern is broad unless the path is scoped (already checked).
        if "**" in pattern or "*" * 3 in pattern:
            return True, "broad Glob (** at project root)"
        # *.ext at project root is broad.
        if pattern.startswith("*.") or pattern.startswith("**/*."):
            return True, "Glob *.ext at project root"
        return False, "narrow Glob"

    return False, "unknown tool"


def _has_recent_prerequisite(state: dict) -> tuple[bool, str | None]:
    """Return (satisfied, key) — key is the name of the most recent
    prerequisite call, useful for the hint text."""
    if not isinstance(state, dict):
        return False, None
    now = time.time()
    most_recent_key = None
    most_recent_ts = 0.0
    for key in PREREQUISITE_KEYS:
        ts = state.get(key)
        if isinstance(ts, (int, float)) and ts > most_recent_ts:
            most_recent_ts = ts
            most_recent_key = key
    if most_recent_key and (now - most_recent_ts) <= PREREQUISITE_WINDOW_SECONDS:
        return True, most_recent_key
    return False, None


def _predicted_paths(state: dict) -> list[str]:
    """Read graphify_scout's last predicted paths if present and fresh."""
    if not isinstance(state, dict):
        return []
    pp = state.get("predicted_paths")
    if not isinstance(pp, dict):
        return []
    paths = pp.get("paths")
    ts = pp.get("ts")
    if not isinstance(paths, list) or not isinstance(ts, (int, float)):
        return []
    if (time.time() - ts) > PREREQUISITE_WINDOW_SECONDS:
        return []
    return [str(p) for p in paths[:8]]


def _all_predicted_are_large(predicted_paths: list[str], threshold: int = 1500) -> bool:
    """True only if EVERY readable predicted path is a "large hub" file
    (> ``threshold`` lines), and at least one path was readable.

    Rationale: a god-module / dependency hub (e.g. game-runtime.js, ~8.5k
    lines) gets predicted by graphify for almost every prompt in its repo,
    even for unrelated tasks. Force-binding the first Read to such a file
    just to consume the gate is pure context burn with no signal. When the
    ONLY fresh predictions are large hubs, the Read gate passes through
    instead of denying — we never force a god-module detour just to consume
    the gate.

    Fail-open: any exception → return False so normal gating still applies.
    Missing/unreadable paths are treated as NOT large (they don't count
    toward "all large"), so a missing prediction can't spuriously pass the
    gate. Returns False unless there is at least one readable path AND every
    readable path exceeds ``threshold`` lines.
    """
    try:
        saw_readable = False
        for path in predicted_paths:
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                    line_count = sum(1 for _ in fh)
            except Exception:
                # Unreadable / missing — not large, doesn't count.
                continue
            saw_readable = True
            if line_count <= threshold:
                return False
        return saw_readable
    except Exception:
        return False


def _graphify_consumed(state: dict) -> bool:
    """True if a graphify-predicted path has been read since the last
    graphify fire — set by session_tracker_hook when Read targets a
    predicted path. Reset by graphify_scout_hook on each new fire."""
    if not isinstance(state, dict):
        return False
    ts = state.get("graphify_path_consumed")
    if not isinstance(ts, (int, float)) or ts <= 0:
        return False
    return (time.time() - ts) <= PREREQUISITE_WINDOW_SECONDS


# Read targets that ALWAYS pass the graphify gate. These are paths the
# orchestrator routinely needs (memory, agent definitions, plans, settings)
# regardless of what graphify predicted for the user's task. Without this
# allowlist the gate would deny prosaic reads like ben-memory/MEMORY.md.
_READ_ALLOW_PREFIXES = [
    str(Path.home() / ".claude" / "ben-memory").lower(),
    str(Path.home() / ".claude" / "agents").lower(),
    str(Path.home() / ".claude" / "skills").lower(),
    str(Path.home() / ".claude" / "plans").lower(),
    str(Path.home() / ".claude" / "rules").lower(),
    str(Path.home() / ".claude" / "settings.json").lower(),
    str(Path.home() / ".claude" / "settings.local.json").lower(),
]


def _read_target_allowlisted(file_path: str) -> bool:
    if not file_path:
        return True
    norm = str(Path(file_path)).lower()
    for prefix in _READ_ALLOW_PREFIXES:
        if norm.startswith(prefix):
            return True
    # Tiny config files (~< 200 lines) — let plan-mode and harness use them
    # without graphify pressure. We don't have the line count here cheaply,
    # so just allow common config suffixes by extension.
    ext = os.path.splitext(norm)[1]
    if ext in (".gitignore", ".gitattributes", ".editorconfig"):
        return True
    # Prosaic in-repo config / launcher scripts — small, self-contained, and
    # rarely the thing graphify predicted; let them pass without graphify
    # pressure (e.g. a PowerShell launcher unrelated to the predicted hub).
    if ext in (".ps1", ".psm1", ".psd1", ".toml", ".cfg", ".ini"):
        return True
    # Images / binaries: the Read tool renders these specially (images are
    # downscaled to a fixed token cost; graphify path predictions don't apply
    # to a screenshot or crop), so the read-gate must never block them.
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico",
               ".svg", ".pdf", ".mp4", ".mov", ".webm",
               ".woff", ".woff2", ".ttf", ".otf"):
        return True
    return False


def _read_target_matches_predicted(file_path: str, predicted_paths: list[str]) -> bool:
    if not file_path or not predicted_paths:
        return False
    norm_target = str(Path(file_path)).lower()
    for predicted in predicted_paths:
        norm_pred = str(Path(predicted)).lower()
        if norm_target == norm_pred:
            return True
    return False


def _build_read_gate_block(file_path: str, predicted_paths: list[str]) -> str:
    """Deny / hint message for a Read that ignores graphify's predictions."""
    body = "\n".join(f"    - {p}" for p in predicted_paths[:6])
    return (
        f"<smart-tool-gate>\n"
        f"This Read targets {file_path}, but graphify_scout_hook just\n"
        f"emitted a <context_pack> with these candidate paths for the current\n"
        f"prompt — none of which has been Read yet:\n"
        f"{body}\n"
        f"\n"
        f"Read one of those first. Once you do, this gate lifts for the next\n"
        f"30 minutes (you can then Read whatever else you need).\n"
        f"\n"
        f"Why: in past sessions the orchestrator ignored graphify hints in\n"
        f"the typical ~0%-effective advisory pattern. This gate makes the\n"
        f"first Read after a graphify fire structurally bind to the\n"
        f"prediction. To bypass: set WIZARD_SMART_GATE_MODE=hint (advisory\n"
        f"only) or =off (disabled).\n"
        f"</smart-tool-gate>"
    )


_BEN_REDIRECT = (
    "delegate to Ben — Agent(subagent_type=\"ben\", model=\"haiku\",\n"
    "       description=\"<3-5 words>\", prompt=\"<self-contained brief>\").\n"
    "       If a Ben thread is already warm in this session\n"
    "       (session_state.ben_agent_id), reuse it via SendMessage(to=<id>,\n"
    "       prompt=...) — saves the ~12K-token cold-start cost."
)

_PREDICT_REDIRECT = (
    "mcp__wizard__first_moves_predict(project_root=\"{project_dir}\","
    " prompt=<your goal>) —\n"
    "       returns ranked-by-relevance Reads from per-repo session history."
)
_RECALL_REDIRECT = (
    "mcp__wizard__recall_memories(query=<your goal>) — searches the wizard\n"
    "       memory store for prior facts."
)
_PREPARE_REDIRECT = (
    "mcp__wizard__prepare_context(task=<goal>, domain=<domain>) — surfaces\n"
    "       compiled procedures and past impasses for this task class."
)
_REPOMIX_REDIRECT = (
    "For genuinely broad open-ended exploration:\n"
    "       mcp__repomix__pack_codebase once + mcp__repomix__grep_repomix_output\n"
    "       as many times as you want."
)


def _build_block_text(tool_name: str, reason: str, predicted_paths: list[str],
                      project_dir: str, loop_mode_active: bool = False) -> str:
    """Build the deny/hint redirect message.

    In **loop mode**, Ben is alternative #1 — loop sessions accumulate
    ``cache_read`` fast and Ben's warm-thread reuse is the biggest lever.
    Outside loop mode, the discovery tools (first_moves, recall, prepare)
    come first because they're often the right answer for non-survey tasks.
    """
    if loop_mode_active:
        alts = [
            ("Ben (loop-mode default)", _BEN_REDIRECT),
            ("first_moves_predict", _PREDICT_REDIRECT.format(project_dir=project_dir)),
            ("recall_memories", _RECALL_REDIRECT),
            ("prepare_context", _PREPARE_REDIRECT),
            ("repomix", _REPOMIX_REDIRECT),
        ]
        loop_note = (
            f"  ** LOOP MODE DETECTED: Ben should usually be your first move\n"
            f"     because warm-thread reuse keeps per-iteration cache_read flat.\n"
        )
    else:
        # Ben elevated to #1 (2026-05-11). The three-session forensic
        # audit (codex 474t / topdown 1422t / applehedge) found Ben was
        # spawned <=2x per session despite hundreds of read-heavy moves
        # the orchestrator made inline. Cognos rule: the FIRST listed
        # alternative gets picked. With Ben last (#5) it was effectively
        # invisible. With Ben #1 and a "warm-thread reuse via SendMessage"
        # explicit nudge, read-heavy survey work routes through Ben.
        alts = [
            ("Ben — read-heavy survey / triage / inventory", _BEN_REDIRECT),
            ("first_moves_predict", _PREDICT_REDIRECT.format(project_dir=project_dir)),
            ("recall_memories", _RECALL_REDIRECT),
            ("prepare_context", _PREPARE_REDIRECT),
            ("repomix", _REPOMIX_REDIRECT),
        ]
        loop_note = (
            f"  ** Tip: Ben + warm-thread reuse keeps per-iteration\n"
            f"     cache_read flat. If session_state.ben_agent_id is set,\n"
            f"     SendMessage(to=<id>, ...) saves the ~12K cold-start cost.\n"
        )

    body_lines = []
    for i, (label, body) in enumerate(alts, start=1):
        body_lines.append(f"  {i}. {label}: {body}")

    head = (
        f"<smart-tool-gate>\n"
        f"This {tool_name} call looks broad ({reason}) and no discovery tool has\n"
        f"been called in the last {PREREQUISITE_WINDOW_SECONDS // 60} minutes.\n"
        f"\n"
        f"{loop_note}"
        f"Cheaper first moves on this PC's repos:\n"
        + "\n".join(body_lines)
        + "\n"
    )
    if predicted_paths:
        body = "\n".join(f"    - {p}" for p in predicted_paths)
        head += (
            f"\nALSO: graphify_scout_hook already predicted these candidate paths\n"
            f"this session — read one of them first if it covers your goal:\n{body}\n"
        )
    head += (
        f"\nForensic note: in session 9be0d686 (2026-05-09), the orchestrator\n"
        f"made 5,621 tool calls and 0 of these discovery calls. Don't repeat that.\n"
        f"</smart-tool-gate>"
    )
    return head


def main() -> int:
    mode = _mode()
    if mode == "off":
        return 0

    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    tool_name = event.get("tool_name") or ""
    if tool_name not in ("Glob", "Grep", "Read"):
        return 0

    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return 0

    cwd = (
        event.get("cwd")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )

    # ----- Read branch: gate on graphify_scout's predicted_paths --------------
    if tool_name == "Read":
        file_path = tool_input.get("file_path") or ""
        if _read_target_allowlisted(file_path):
            return 0
        try:
            from hook_utils import load_session_state, get_event_session_id  # type: ignore
            session_id = get_event_session_id(event)
            state = load_session_state(cwd, session_id)
        except Exception:
            return 0
        predicted_paths = _predicted_paths(state)
        if not predicted_paths:
            return 0  # no fresh graphify predictions to enforce
        if _graphify_consumed(state):
            return 0  # gate already consumed this window; let everything through
        if _read_target_matches_predicted(file_path, predicted_paths):
            return 0  # the orchestrator IS reading a predicted path; let it
        if _all_predicted_are_large(predicted_paths):
            # Every fresh prediction is a large "hub" file (god-module /
            # dependency hub like an 8k-line game-runtime.js) that graphify
            # surfaces for almost any prompt in its repo. Don't force-march
            # the orchestrator into reading one just to consume the gate —
            # that's pure context burn with no signal. Pass through.
            return 0
        # Otherwise: a non-predicted Read while graphify predictions are fresh
        # and unconsumed — deny (or hint) with redirect.
        block = _build_read_gate_block(file_path, predicted_paths)
        if mode == "deny":
            payload = {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": block,
                }
            }
        else:
            payload = {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "additionalContext": block,
                }
            }
        try:
            print(json.dumps(payload, ensure_ascii=False))
        except Exception:
            return 0
        return 0
    # --------------------------------------------------------------------------

    is_broad, reason = _is_broad_pattern(tool_name, tool_input, cwd)
    if not is_broad:
        return 0

    # Load session state to check prerequisites.
    try:
        from hook_utils import load_session_state, get_event_session_id  # type: ignore
        session_id = get_event_session_id(event)
        state = load_session_state(cwd, session_id)
    except Exception:
        state = {}

    satisfied, _key = _has_recent_prerequisite(state)
    if satisfied:
        return 0

    # Loop-mode reorders the redirect so Ben comes first.
    try:
        from loop_mode import is_loop_mode  # type: ignore
        loop_active = bool(is_loop_mode(state))
    except Exception:
        loop_active = False

    predicted_paths = _predicted_paths(state)
    block = _build_block_text(tool_name, reason, predicted_paths, cwd,
                              loop_mode_active=loop_active)

    if mode == "deny":
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": block,
            }
        }
    else:
        payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": block,
            }
        }

    try:
        print(json.dumps(payload, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
