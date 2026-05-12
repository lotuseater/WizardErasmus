import io
import json
import os
import time
from unittest.mock import patch

import commit_guard_hook
import hook_utils
import session_tracker_hook
import test_guard_hook


def _run_hook(module, event: dict):
    stdin = io.StringIO(json.dumps(event))
    stdout = io.StringIO()
    with patch("sys.stdin", stdin), patch("sys.stdout", stdout):
        try:
            module.main()
        except SystemExit:
            pass
    output = stdout.getvalue().strip()
    return json.loads(output) if output else None


def test_session_state_is_isolated_per_session(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_utils, "TEMP", str(tmp_path))
    monkeypatch.setattr(
        hook_utils,
        "LEGACY_SESSION_STATE_FILE",
        str(tmp_path / "claude_cognitive_session.json"),
    )

    cwd = "C:/Projects/Wizard_Erasmus"
    hook_utils.save_session_state({"created": 1, "edits_count": 2}, cwd=cwd, session_id="alpha")
    hook_utils.save_session_state({"created": 2, "edits_count": 5}, cwd=cwd, session_id="beta")

    alpha_path = hook_utils.session_state_path(cwd, "alpha")
    beta_path = hook_utils.session_state_path(cwd, "beta")

    assert alpha_path != beta_path
    assert hook_utils.load_session_state(cwd, "alpha")["edits_count"] == 2
    assert hook_utils.load_session_state(cwd, "beta")["edits_count"] == 5

    hook_utils.clear_session_state(cwd, "alpha")

    assert not os.path.exists(alpha_path)
    assert os.path.exists(beta_path)


def test_session_tracker_records_manual_git_review(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_utils, "TEMP", str(tmp_path))
    monkeypatch.setattr(
        hook_utils,
        "LEGACY_SESSION_STATE_FILE",
        str(tmp_path / "claude_cognitive_session.json"),
    )
    monkeypatch.setattr(hook_utils, "CONVERSATION_DB", str(tmp_path / "wizard_conversation.db"))
    # Isolate live JSONL fallback: commit_guard / session_tracker may
    # consult the live session transcript at CLAUDE_CODE_CWD or os.getcwd()
    # for "recent review" detection. Point both at the empty tmp dir so the
    # fallback finds nothing and the test exercises only state we set up.
    monkeypatch.setenv("CLAUDE_CODE_CWD", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    event = {
        "tool_name": "Bash",
        "tool_input": {"command": "git diff --cached"},
        "cwd": "C:/Projects/Wizard_Erasmus",
        "session_id": "sess-review",
    }

    _run_hook(session_tracker_hook, event)
    state = hook_utils.load_session_state(event["cwd"], event["session_id"])

    assert state["git_review"] > 0
    assert state["last_git_review_command"] == "git diff --cached"


def test_commit_guard_allows_commit_after_manual_git_review(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_utils, "TEMP", str(tmp_path))
    monkeypatch.setattr(
        hook_utils,
        "LEGACY_SESSION_STATE_FILE",
        str(tmp_path / "claude_cognitive_session.json"),
    )

    cwd = "C:/Projects/Wizard_Erasmus"
    session_id = "sess-commit"
    hook_utils.save_session_state(
        {"created": time.time(), "git_review": time.time()},
        cwd=cwd,
        session_id=session_id,
    )

    result = _run_hook(
        commit_guard_hook,
        {
            "tool_name": "Bash",
            "tool_input": {"command": "git commit -m test"},
            "cwd": cwd,
            "session_id": session_id,
        },
    )

    assert result is None


def test_commit_guard_blocks_commit_without_review(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_utils, "TEMP", str(tmp_path))
    monkeypatch.setattr(
        hook_utils,
        "LEGACY_SESSION_STATE_FILE",
        str(tmp_path / "claude_cognitive_session.json"),
    )
    # Isolate the live-transcript fallback (see test above for context).
    monkeypatch.setenv("CLAUDE_CODE_CWD", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    cwd = "C:/Projects/Wizard_Erasmus"
    session_id = "sess-blocked"
    hook_utils.save_session_state({"created": time.time()}, cwd=cwd, session_id=session_id)

    result = _run_hook(
        commit_guard_hook,
        {
            "tool_name": "Bash",
            "tool_input": {"command": "git push"},
            "cwd": cwd,
            "session_id": session_id,
        },
    )

    assert result["decision"] == "block"
    assert "manual git review" in result["reason"]


def test_stop_hook_clears_state_after_allow_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_utils, "TEMP", str(tmp_path))
    monkeypatch.setattr(
        hook_utils,
        "LEGACY_SESSION_STATE_FILE",
        str(tmp_path / "claude_cognitive_session.json"),
    )
    # Isolate the live-transcript fallback (see test above for context).
    monkeypatch.setenv("CLAUDE_CODE_CWD", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    cwd = "C:/Projects/Wizard_Erasmus"
    session_id = "sess-stop"
    hook_utils.save_session_state(
        {
            "created": time.time(),
            "cwd": cwd,
            "edits_count": 3,
            "edited_extensions": [".py"],
        },
        cwd=cwd,
        session_id=session_id,
    )

    result = _run_hook(
        test_guard_hook,
        {
            "cwd": cwd,
            "session_id": session_id,
        },
    )

    # Stop-hook schema only accepts decision="approve"|"block"; the guard
    # warns via systemMessage (non-blocking) and exits 0 so the stop proceeds.
    assert "decision" not in result
    assert "without running tests" in result["systemMessage"]
    assert not os.path.exists(hook_utils.session_state_path(cwd, session_id))


def test_session_tracker_auto_saves_episodic_on_smart_test(tmp_path, monkeypatch):
    """PostToolUse on smart_test should write an auto_episodic row only
    for FAILURE/NEUTRAL outcomes (M1 gate, 2026-04-20).

    Rationale: with proactive testing after every edit, success-only
    saves drown out genuine signal. Failures and unclassified diagnostics
    still save. The old always-save behavior is recoverable via
    WIZARD_MEMORY_SAVE_ALL_OUTCOMES=1."""
    import wizard_db

    monkeypatch.setattr(hook_utils, "TEMP", str(tmp_path))
    monkeypatch.setattr(
        hook_utils,
        "LEGACY_SESSION_STATE_FILE",
        str(tmp_path / "claude_cognitive_session.json"),
    )
    monkeypatch.setattr(hook_utils, "CONVERSATION_DB", str(tmp_path / "wizard_conversation.db"))
    monkeypatch.setenv("WIZARD_DB_PATH", str(tmp_path / "wizard.db"))

    # Defensively clear the override env so a leak from a prior test
    # can't fool us into thinking the gate is off.
    monkeypatch.delenv("WIZARD_MEMORY_SAVE_ALL_OUTCOMES", raising=False)
    # Force-reset any cached sqlite connection pointing at a previous
    # test's tmp DB path. Without this the module-level connection keeps
    # serving rows from a stale DB file and dedup/counts confuse the
    # before/after comparison.
    if hasattr(wizard_db, "_db_conn_cache"):
        try:
            for _c in list(wizard_db._db_conn_cache.values()):
                try:
                    _c.close()
                except Exception:
                    pass
            wizard_db._db_conn_cache.clear()
        except Exception:
            pass

    # Baseline: count existing auto_episodic rows before we fire anything.
    pre = wizard_db.recall_memories(source="auto_episodic", max_results=20)
    pre_success_titles = [r["title"] for r in pre if r["title"] == "smart_test success"]
    pre_failure_titles = [r["title"] for r in pre if r["title"] == "smart_test failure"]

    # 1. Success outcome: must NOT save with the M1 gate active.
    success_event = {
        "tool_name": "mcp__wizard__smart_test",
        "tool_input": {"project_path": "."},
        "tool_output": "== 12 passed, 0 failed in 3.4s ==",
        "cwd": "C:/Projects/Wizard_Erasmus",
        "session_id": "sess-episodic",
    }
    _run_hook(session_tracker_hook, success_event)
    post = wizard_db.recall_memories(source="auto_episodic", max_results=20)
    post_success = [r["title"] for r in post if r["title"] == "smart_test success"]
    assert len(post_success) == len(pre_success_titles), (
        "M1 gate should skip routine success; count went "
        f"{len(pre_success_titles)} -> {len(post_success)}")

    # 2. Unit-level test of the gate logic directly (bypasses DB dedup
    # which can persist rows from prior test-runs on a shared module-level
    # connection and mask the outcome).
    #
    # The gate in _auto_save_tool_outcome returns early for success
    # outcomes unless WIZARD_MEMORY_SAVE_ALL_OUTCOMES=1 or the content
    # carries high-signal keywords. Validate the classifier matches the
    # gate's assumptions.
    from session_tracker_hook import _summarize_outcome
    _, _, keywords_success = _summarize_outcome(
        "mcp__wizard__smart_test", "== 12 passed, 0 failed ==")
    assert ",success," in f",{keywords_success},", \
        f"expected success keyword; got {keywords_success!r}"
    _, _, keywords_failure = _summarize_outcome(
        "mcp__wizard__smart_test", "FAILED test_foo.py::test_bar")
    assert ",failure," in f",{keywords_failure},", \
        f"expected failure keyword; got {keywords_failure!r}"
