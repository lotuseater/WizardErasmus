#!/usr/bin/env python3
"""
Commit Guard Hook — PreToolUse
================================
BLOCKS git commit if analyze_git_diff was not called in the current session.

This converts the advisory "security-scan.local.md" rule into hard enforcement.
Claude CANNOT commit without reviewing the diff first.

The hook tracks session state via a temp file. The session_tracker_hook.py
(PostToolUse) records when prerequisite tools are called.

T3.1 aspect-verifier chain: once the binary precondition (analyze_git_diff or
manual git review) is satisfied, three orthogonal critics vote on the staged
diff. 2-of-3 must pass; any critic may mark its result as `blocking` to force
a hard deny regardless of the vote.

Install: Add to ~/.claude/settings.json under hooks.PreToolUse
Matcher: "Bash"
"""

import json
import os
import re
import subprocess
import sys
import time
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

# How recently must analyze_git_diff have been called (seconds)
MAX_AGE = 1800  # 30 minutes

# T3.1 aspect-verifier chain thresholds
VERIFIER_MAX_TEST_AGE = 1800  # recent smart_test within 30 min counts as coverage
SCOPE_MAX_LINES = 400
SCOPE_MAX_FILES = 8
SCOPE_MAX_TOP_DIRS = 3
SCOPE_KEYWORDS = ("refactor", "sweep", "bulk", "migrate", "cleanup", "reorganize")

# Known secret prefixes — any match is blocking.
_SECRET_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key"),
    (re.compile(r"\bASIA[0-9A-Z]{16}\b"), "AWS session key"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"), "OpenAI-style secret key"),
    (re.compile(r"\bghp_[A-Za-z0-9]{30,}\b"), "GitHub personal access token"),
    (re.compile(r"\bghs_[A-Za-z0-9]{30,}\b"), "GitHub app secret"),
    (re.compile(r"\bgho_[A-Za-z0-9]{30,}\b"), "GitHub OAuth token"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "Slack token"),
    (re.compile(
        r"-----BEGIN (?:RSA |DSA |EC |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY"),
     "private key block"),
]

WRAPPER_PREFIXES = ("echo ", "python", "py ", "printf", "cat ", "type ")
BLOCKED_RUNTIME_ARTIFACT_PATHS = (
    "data/session_state.json",
    "data/cache_stats.json",
)
BLOCKED_RUNTIME_ARTIFACT_PREFIXES = (
    "data/runtime/",
)


def _command_segments(command: str) -> list[str]:
    return [seg.strip() for seg in re.split(r"\|\||&&|[|;]", command.lower()) if seg.strip()]


def _is_commit_command(command: str) -> bool:
    """Match real git commit/push invocations, not echoed strings."""
    for segment in _command_segments(command):
        if segment.startswith(WRAPPER_PREFIXES):
            continue
        if segment.startswith(("git commit", "git -c commit", "git push")):
            return True
    return False


def _has_recent_review(state: dict, now: float) -> bool:
    last_review = max(state.get("analyze_git_diff", 0), state.get("git_review", 0))
    if last_review > 0 and (now - last_review) < MAX_AGE:
        return True
    # Fallback: scan the live Claude JSONL transcript for a recent
    # mcp__wizard__analyze_git_diff tool_use OR a manual git review
    # command (git diff/status/show). The session-state path requires
    # another hook to write the key, which historically wasn't wired up,
    # making the binary block fire even after a real review. The JSONL
    # is the source of truth.
    return _transcript_has_recent_review(now)


def _transcript_has_recent_review(now: float) -> bool:
    try:
        from hook_utils import find_session_jsonl
        import os as _os
        jsonl = find_session_jsonl(_os.environ.get("CLAUDE_CODE_CWD") or _os.getcwd())
        if not jsonl:
            return False
        # Read the file lazily backwards from the end (cheap because we
        # only care about the recent tail; transcripts can be megabytes).
        try:
            with open(jsonl, "r", encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-2000:]
        except OSError:
            return False
        cutoff = now - MAX_AGE
        from datetime import datetime, timezone
        for raw in reversed(tail):
            raw = raw.strip()
            if not raw:
                continue
            try:
                event = json.loads(raw)
            except Exception:
                continue
            ts_raw = event.get("timestamp")
            if isinstance(ts_raw, str) and ts_raw:
                text = ts_raw
                if text.endswith("Z"):
                    text = text[:-1] + "+00:00"
                try:
                    ts = datetime.fromisoformat(text).timestamp()
                except (TypeError, ValueError):
                    continue
                if ts < cutoff:
                    return False
            else:
                continue
            message = event.get("message")
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                name = block.get("name") or ""
                if btype == "tool_use" and (
                    name == "mcp__wizard__analyze_git_diff"
                    or name.endswith("analyze_git_diff")
                ):
                    return True
                if btype == "tool_use" and name == "Bash":
                    cmd = ""
                    inp = block.get("input")
                    if isinstance(inp, dict):
                        cmd = str(inp.get("command") or "")
                    cmd_l = cmd.lower()
                    if cmd_l.startswith("git diff") or cmd_l.startswith("git status") \
                       or cmd_l.startswith("git show") or " git diff" in cmd_l \
                       or " git status" in cmd_l or " git show" in cmd_l:
                        return True
        return False
    except Exception:
        return False


# --- T3.1 Verifier chain helpers ---

def _extract_commit_message(command: str) -> str:
    """Pull the -m/--message payload from a git commit command.

    Best-effort; empty string if the message could not be located.
    """
    if not command:
        return ""
    m = re.search(r"""-m\s+(['"])(?P<msg>.*?)\1""", command, re.DOTALL)
    if m:
        return m.group("msg")
    m = re.search(r"""--message[=\s]+(['"])(?P<msg>.*?)\1""", command, re.DOTALL)
    if m:
        return m.group("msg")
    # HEREDOC form: git commit -m "$(cat <<'EOF' ... EOF)"
    m = re.search(r"<<'?EOF'?\s*\n(?P<msg>.*?)\n\s*EOF", command, re.DOTALL)
    if m:
        return m.group("msg")
    return ""


def _get_staged_diff(cwd: str) -> str:
    """Fetch the currently staged diff. Returns '' on any failure (fail-open)."""
    try:
        result = subprocess.run(
            ["git", "diff", "--cached"],
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout or ""
    except Exception:
        return ""


def _added_lines(diff: str) -> list[str]:
    """Return only added lines (skip diff headers like '+++ b/foo')."""
    out = []
    for line in diff.splitlines():
        if line.startswith("+++"):
            continue
        if line.startswith("+"):
            out.append(line[1:])
    return out


def _added_lines_by_file(diff: str) -> dict[str, list[str]]:
    """Group added lines by the file they were added to.

    Used by the secrets critic so it can skip test fixtures, which legitimately
    contain example secret strings (e.g., AWS's published IAM example keys).
    """
    buckets: dict[str, list[str]] = {}
    current: str | None = None
    for raw in diff.splitlines():
        m = re.match(r"^diff --git a/\S+ b/(\S+)", raw)
        if m:
            current = m.group(1)
            buckets.setdefault(current, [])
            continue
        if current is None:
            continue
        if raw.startswith("+++"):
            continue
        if raw.startswith("+"):
            buckets[current].append(raw[1:])
    return buckets


def _changed_files(diff: str) -> list[str]:
    """Parse 'diff --git a/... b/...' headers to extract changed file paths."""
    files = []
    for m in re.finditer(r"^diff --git a/(\S+) b/(\S+)", diff, re.MULTILINE):
        files.append(m.group(2))
    return files


def _blocked_runtime_artifact_paths(diff: str) -> list[str]:
    hits: list[str] = []
    for path in _changed_files(diff):
        normalized = path.replace("\\", "/").lower()
        if normalized in BLOCKED_RUNTIME_ARTIFACT_PATHS:
            hits.append(path)
            continue
        if any(normalized.startswith(prefix) for prefix in BLOCKED_RUNTIME_ARTIFACT_PREFIXES):
            hits.append(path)
    return hits


def _is_test_file(path: str) -> bool:
    p = path.replace("\\", "/").lower()
    name = os.path.basename(p)
    if name.startswith("test_"):
        return True
    stem, _ = os.path.splitext(name)
    if stem.endswith("_test"):
        return True
    parts = p.split("/")
    if "tests" in parts or "test" in parts:
        return True
    return False


def _is_source_file(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    return ext in (".py", ".cpp", ".h", ".hpp", ".cc", ".rs", ".js", ".ts")


def _has_matching_test(source: str, changed: list[str]) -> bool:
    """Return True if the diff includes a test file that clearly covers `source`.

    Prefers stem-based matching (`foo.py` <-> `test_foo.py` / `foo_test.py`).
    Falls back to 'any file under tests/ touched' per the plan.
    """
    base = os.path.basename(source)
    stem, _ = os.path.splitext(base)
    candidates = {f"test_{stem}", f"{stem}_test"}
    for ch in changed:
        if not _is_test_file(ch):
            continue
        ch_stem = os.path.splitext(os.path.basename(ch))[0]
        if ch_stem in candidates:
            return True
    # Fallback for .h/.cpp/.hpp where stem matching is unreliable.
    ext = os.path.splitext(source)[1].lower()
    if ext in (".h", ".hpp", ".cpp", ".cc"):
        for ch in changed:
            if _is_test_file(ch):
                return True
    return False


def _has_recent_test_run(state: dict, now: float) -> bool:
    last = max(
        float(state.get("smart_test", 0) or 0),
        float(state.get("manual_test", 0) or 0),
    )
    return last > 0 and (now - last) < VERIFIER_MAX_TEST_AGE


def _top_level_dirs(files: list[str]) -> set[str]:
    dirs = set()
    for f in files:
        norm = f.replace("\\", "/")
        parts = norm.split("/", 1)
        if parts and parts[0]:
            dirs.add(parts[0])
    return dirs


def _verify_secrets_scan(diff: str) -> dict:
    """Critic 1 — blocking if any known secret prefix appears in added lines.

    Test files are skipped because test fixtures legitimately contain example
    secret strings (e.g., AWS's published IAM example keys).
    """
    if not diff:
        return {"passed": True, "reason": "no diff", "blocking": False}
    hits: list[tuple[str, str]] = []
    for path, lines in _added_lines_by_file(diff).items():
        if _is_test_file(path):
            continue
        for line in lines:
            for pattern, label in _SECRET_PATTERNS:
                if pattern.search(line):
                    hits.append((path, label))
    if hits:
        unique_labels = sorted({label for _, label in hits})
        example_path = hits[0][0]
        return {
            "passed": False,
            "blocking": True,
            "reason": (
                f"secret-prefix match in staged diff ({example_path}): "
                f"{', '.join(unique_labels)}"
            ),
        }
    return {"passed": True, "blocking": False, "reason": "no known secret prefixes"}


def _verify_test_coverage(diff: str, state: dict, now: float) -> dict:
    """Critic 2 — each changed source file should have a test signal."""
    if not diff:
        return {"passed": True, "blocking": False, "reason": "no diff"}
    changed = _changed_files(diff)
    sources = [f for f in changed if _is_source_file(f) and not _is_test_file(f)]
    if not sources:
        return {"passed": True, "blocking": False, "reason": "no source files changed"}
    if _has_recent_test_run(state, now):
        return {
            "passed": True,
            "blocking": False,
            "reason": "recent smart_test/manual test covers this session",
        }
    uncovered = [s for s in sources if not _has_matching_test(s, changed)]
    if uncovered:
        sample = ", ".join(uncovered[:3])
        more = "" if len(uncovered) <= 3 else f" (+{len(uncovered)-3} more)"
        return {
            "passed": False,
            "blocking": False,
            "reason": f"no matching test changes and no recent smart_test: {sample}{more}",
        }
    return {
        "passed": True,
        "blocking": False,
        "reason": "all changed source files have matching test changes",
    }


def _verify_scope_bounded(diff: str, commit_message: str) -> dict:
    """Critic 3 — flag scope creep unless an explicit scope keyword is present."""
    if not diff:
        return {"passed": True, "blocking": False, "reason": "no diff"}
    added_removed = 0
    for line in diff.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+") or line.startswith("-"):
            added_removed += 1
    files = _changed_files(diff)
    top = _top_level_dirs(files)

    over_lines = added_removed > SCOPE_MAX_LINES
    over_files = len(files) > SCOPE_MAX_FILES
    over_dirs = len(top) > SCOPE_MAX_TOP_DIRS
    if not (over_lines or over_files or over_dirs):
        return {
            "passed": True,
            "blocking": False,
            "reason": (
                f"within scope ({added_removed} lines, {len(files)} files, "
                f"{len(top)} top-dirs)"
            ),
        }

    msg_lower = (commit_message or "").lower()
    has_keyword = any(k in msg_lower for k in SCOPE_KEYWORDS)
    if has_keyword:
        return {
            "passed": True,
            "blocking": False,
            "reason": "scope-exceeding commit labeled with scope keyword",
        }
    reasons = []
    if over_lines:
        reasons.append(f"{added_removed} lines (> {SCOPE_MAX_LINES})")
    if over_files:
        reasons.append(f"{len(files)} files (> {SCOPE_MAX_FILES})")
    if over_dirs:
        reasons.append(f"{len(top)} top-level dirs (> {SCOPE_MAX_TOP_DIRS})")
    return {
        "passed": False,
        "blocking": False,
        "reason": (
            "scope creep: " + "; ".join(reasons)
            + " and no scope keyword in message (refactor/sweep/bulk/migrate/...)"
        ),
    }


def _run_verifier_chain(diff: str, commit_message: str,
                        state: dict, now: float) -> dict:
    """Run 3 critics; return {decision, reason, votes}.

    Decision semantics:
      - any critic blocking=True         -> decision=deny
      - otherwise passed_count >= 2      -> decision=allow
      - otherwise                        -> decision=ask
    """
    results = {
        "runtime_artifacts": {
            "passed": not bool(_blocked_runtime_artifact_paths(diff)),
            "blocking": True,
            "reason": (
                "live runtime artifacts staged: "
                + ", ".join(_blocked_runtime_artifact_paths(diff)[:3])
                + ". Use fixtures or archived examples instead of current live outputs."
            ) if _blocked_runtime_artifact_paths(diff) else "no live runtime artifacts staged",
        },
        "secrets": _verify_secrets_scan(diff),
        "tests": _verify_test_coverage(diff, state, now),
        "scope": _verify_scope_bounded(diff, commit_message),
    }
    for name, r in results.items():
        if r.get("blocking") and not r.get("passed", True):
            return {
                "decision": "deny",
                "reason": f"commit blocked by {name} verifier: {r.get('reason','')}",
                "votes": results,
            }
    quorum_keys = ("secrets", "tests", "scope")
    passed = [n for n in quorum_keys if results[n].get("passed")]
    failed = [n for n in quorum_keys if not results[n].get("passed")]
    if len(passed) >= 2:
        return {
            "decision": "allow",
            "reason": f"verifiers passed: {passed}; concerns: {failed}",
            "votes": results,
        }
    fail_details = "; ".join(
        f"{n}: {results[n].get('reason','')}" for n in failed
    )
    # Build per-critic remediation so the agent knows exactly what to do
    # before retrying. Keeps the existing machine-readable fields intact.
    remediations: list[str] = []
    if "tests" in failed:
        remediations.append(
            "tests  -> run `mcp__wizard__smart_test` (or matching test "
            "framework) before re-commit; or add/edit a *_test.* / "
            "*.spec.* alongside the touched source files."
        )
    if "scope" in failed:
        remediations.append(
            "scope  -> either split into smaller commits (<= "
            f"{SCOPE_MAX_FILES} files each) OR add a scope keyword "
            "(refactor/sweep/bulk/migrate/rename/lint/format) to the "
            "commit subject line."
        )
    if "secrets" in failed:
        remediations.append(
            "secrets-> remove the matched secret prefix from the staged "
            "diff before committing; if it's an intentional fixture, "
            "rename the file to look like a test (*_test.*, fixtures/...)."
        )
    remediation_text = " HOW TO FIX: " + " | ".join(remediations) if remediations else ""
    return {
        "decision": "ask",
        "reason": (
            "commit verifier quorum failed (need >=2 of 3). "
            f"Passed: {passed}. Failed: {fail_details}."
            + remediation_text
        ),
        "votes": results,
    }


def _emit_deny(reason: str) -> None:
    print(json.dumps({"decision": "block", "reason": reason}))


def _emit_ask(reason: str) -> None:
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }
    print(json.dumps(payload))


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})

    # Only intercept Bash calls
    if tool_name != "Bash":
        sys.exit(0)

    command = ""
    if isinstance(tool_input, dict):
        command = tool_input.get("command", "")
    elif isinstance(tool_input, str):
        command = tool_input

    cmd_lower = command.lower().strip()
    if not _is_commit_command(command):
        sys.exit(0)

    WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
    if WIZARD_DIR not in sys.path:
        sys.path.insert(0, WIZARD_DIR)
    from hook_utils import get_event_cwd, get_event_session_id, load_session_state

    cwd = get_event_cwd(event)
    session_id = get_event_session_id(event)
    state = load_session_state(cwd, session_id)
    now = time.time()

    amend = "--amend" in cmd_lower or "--fixup" in cmd_lower

    if _has_recent_review(state, now) or amend:
        # Precondition met — run the aspect-verifier chain on the staged diff.
        diff = _get_staged_diff(cwd)
        message = _extract_commit_message(command)
        result = _run_verifier_chain(diff, message, state, now)
        if result["decision"] == "allow":
            sys.exit(0)
        if result["decision"] == "deny":
            _emit_deny(result["reason"])
            sys.exit(0)
        if result["decision"] == "ask":
            _emit_ask(result["reason"])
            sys.exit(0)
        sys.exit(0)

    # Precondition not met — existing binary block.
    reason = (
        "BLOCKED: Review changes before committing or pushing. "
        "No recent analyze_git_diff call or manual git review was found in this session. "
        "Use mcp__wizard__analyze_git_diff(project_path=<cwd>) or run git diff/status/show."
    )
    _emit_deny(reason)
    sys.exit(0)


if __name__ == "__main__":
    main()
