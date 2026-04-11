"""Tests for hook_utils.py — session state, OCR cache, hook bus, conversation logging."""

import json
import os
import sys
import time
import tempfile
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Use isolated temp dir for all hook_utils state files
_test_temp = tempfile.mkdtemp(prefix="wizard_hook_test_")
os.environ["TEMP"] = _test_temp

import hook_utils


class TestOcrCache:
    def test_write_and_read(self):
        hook_utils.write_ocr_cache(12345, "hello world", ["pattern1"], ["line1", "line2"], "Test Window")
        result = hook_utils.read_ocr_cache(max_age=10)
        assert result is not None
        assert result["hwnd"] == 12345
        assert "hello world" in result["text"]
        assert result["window"] == "Test Window"
        assert "cache_age_seconds" in result

    def test_stale_cache_returns_none(self):
        hook_utils.write_ocr_cache(1, "old", [], [])
        # Fake staleness by writing a past timestamp
        with open(hook_utils.OCR_CACHE_FILE, "r") as f:
            data = json.load(f)
        data["timestamp"] = time.time() - 100
        with open(hook_utils.OCR_CACHE_FILE, "w") as f:
            json.dump(data, f)
        assert hook_utils.read_ocr_cache(max_age=5) is None

    def test_missing_cache_returns_none(self):
        try:
            os.unlink(hook_utils.OCR_CACHE_FILE)
        except OSError:
            pass
        assert hook_utils.read_ocr_cache() is None

    def test_text_truncated_to_2000(self):
        long_text = "x" * 5000
        hook_utils.write_ocr_cache(1, long_text, [], [])
        with open(hook_utils.OCR_CACHE_FILE, "r") as f:
            data = json.load(f)
        assert len(data["text"]) == 2000

    def test_terminal_lines_capped_at_10(self):
        lines = [f"line{i}" for i in range(20)]
        hook_utils.write_ocr_cache(1, "", [], lines)
        with open(hook_utils.OCR_CACHE_FILE, "r") as f:
            data = json.load(f)
        assert len(data["terminal_lines"]) == 10


class TestSessionState:
    def setup_method(self):
        self.session_id = f"test_{int(time.time() * 1000)}"

    def test_default_state(self):
        state = hook_utils.load_session_state(session_id="nonexistent_xyz")
        assert "created" in state
        assert state["edits_count"] == 0
        assert state["edited_extensions"] == []

    def test_save_and_load(self):
        state = {"created": time.time(), "edits_count": 5, "custom": "data"}
        hook_utils.save_session_state(state, session_id=self.session_id)
        loaded = hook_utils.load_session_state(session_id=self.session_id)
        assert loaded["edits_count"] == 5
        assert loaded["custom"] == "data"

    def test_update_session_state(self):
        hook_utils.save_session_state({"created": time.time(), "edits_count": 0}, session_id=self.session_id)
        hook_utils.update_session_state(session_id=self.session_id, edits_count=3, new_key="value")
        loaded = hook_utils.load_session_state(session_id=self.session_id)
        assert loaded["edits_count"] == 3
        assert loaded["new_key"] == "value"

    def test_clear_session_state(self):
        hook_utils.save_session_state({"created": time.time()}, session_id=self.session_id)
        hook_utils.clear_session_state(session_id=self.session_id)
        loaded = hook_utils.load_session_state(session_id=self.session_id)
        assert loaded["edits_count"] == 0  # fresh default

    def test_stale_session_resets(self):
        # Write stale state directly to file, bypassing save_session_state
        # which normalizes stale timestamps
        state_file = hook_utils.session_state_path(session_id=self.session_id)
        stale = {"created": time.time() - 10000, "edits_count": 99}
        with open(state_file, "w") as f:
            json.dump(stale, f)
        loaded = hook_utils.load_session_state(session_id=self.session_id)
        assert loaded["edits_count"] == 0  # reset because stale

    def test_session_state_path_uses_key(self):
        path = hook_utils.session_state_path(session_id="my-session")
        assert "my_session" in path or "my-session" in path

    def test_session_state_path_falls_back_to_legacy(self):
        path = hook_utils.session_state_path()
        assert path == hook_utils.LEGACY_SESSION_STATE_FILE


class TestEventParsing:
    def test_get_event_cwd_from_top_level(self):
        event = {"cwd": "/home/user/project"}
        assert hook_utils.get_event_cwd(event) == "/home/user/project"

    def test_get_event_cwd_from_tool_input(self):
        event = {"tool_input": {"cwd": "/tmp/work"}}
        assert hook_utils.get_event_cwd(event) == "/tmp/work"

    def test_get_event_cwd_workdir_key(self):
        event = {"tool_input": {"workdir": "/tmp/alt"}}
        assert hook_utils.get_event_cwd(event) == "/tmp/alt"

    def test_get_event_cwd_none_input(self):
        assert hook_utils.get_event_cwd(None) == ""

    def test_get_event_cwd_empty_event(self):
        assert hook_utils.get_event_cwd({}) == ""

    def test_get_event_session_id(self):
        assert hook_utils.get_event_session_id({"session_id": "abc"}) == "abc"

    def test_get_event_session_id_camel_case(self):
        assert hook_utils.get_event_session_id({"sessionId": "def"}) == "def"

    def test_get_event_session_id_missing(self):
        assert hook_utils.get_event_session_id({}) == ""

    def test_get_event_session_id_none(self):
        assert hook_utils.get_event_session_id(None) == ""


class TestConversationLog:
    def setup_method(self):
        self.session = f"conv_test_{int(time.time() * 1000)}"

    def test_log_and_retrieve(self):
        hook_utils.log_conversation_turn("user", "Hello there", self.session)
        hook_utils.log_conversation_turn("assistant", "Hi!", self.session)
        turns = hook_utils.get_recent_turns(n=10, session_id=self.session)
        assert len(turns) == 2
        assert turns[0]["role"] == "user"
        assert turns[1]["role"] == "assistant"

    def test_content_truncated(self):
        long_content = "x" * 10000
        hook_utils.log_conversation_turn("user", long_content, self.session)
        turns = hook_utils.get_recent_turns(n=1, session_id=self.session)
        assert len(turns[0]["content"]) <= 5000

    def test_get_conversation_summary(self):
        hook_utils.log_conversation_turn("user", "What is 2+2?", self.session)
        hook_utils.log_conversation_turn("assistant", "The answer is 4.", self.session)
        summary = hook_utils.get_conversation_summary(n=10)
        assert "[user]" in summary or "[assistant]" in summary


class TestHookBus:
    def test_send_and_receive(self):
        hook_utils.hook_send("source_hook", "test_msg", {"key": "val"}, target="target_hook")
        results = hook_utils.hook_receive(target="target_hook", message_type="test_msg", max_age=10)
        assert len(results) >= 1
        assert results[-1]["payload"]["key"] == "val"
        assert results[-1]["source"] == "source_hook"

    def test_consumed_messages_not_reread(self):
        hook_utils.hook_send("a", "unique_type_xyz", {"n": 1})
        r1 = hook_utils.hook_receive(message_type="unique_type_xyz", max_age=10, consume=True)
        r2 = hook_utils.hook_receive(message_type="unique_type_xyz", max_age=10, consume=True)
        assert len(r1) >= 1
        assert len(r2) == 0

    def test_broadcast_to_all(self):
        hook_utils.hook_send("src", "broadcast_type", {"data": 1}, target="")
        results = hook_utils.hook_receive(target="any_hook", message_type="broadcast_type", max_age=10)
        assert len(results) >= 1


class TestLoadJsonlTurns:
    def test_loads_valid_jsonl(self, tmp_path):
        jsonl = tmp_path / "session.jsonl"
        lines = [
            json.dumps({"message": {"role": "user", "content": "Hello, how are you doing today?"}}),
            json.dumps({"message": {"role": "assistant", "content": "I am doing great, thanks for asking!"}}),
            json.dumps({"message": {"role": "system", "content": "system message ignored"}}),
        ]
        jsonl.write_text("\n".join(lines))
        turns = hook_utils.load_jsonl_turns(str(jsonl))
        assert len(turns) == 2
        assert turns[0]["role"] == "user"
        assert "great" in turns[1]["content"]

    def test_handles_list_content(self, tmp_path):
        jsonl = tmp_path / "session.jsonl"
        content = [{"type": "text", "text": "block content"}]
        jsonl.write_text(json.dumps({"message": {"role": "user", "content": content}}))
        turns = hook_utils.load_jsonl_turns(str(jsonl))
        assert len(turns) == 1
        assert turns[0]["content"] == "block content"

    def test_missing_file_returns_empty(self):
        assert hook_utils.load_jsonl_turns("/nonexistent/file.jsonl") == []

    def test_last_n_limit(self, tmp_path):
        jsonl = tmp_path / "session.jsonl"
        lines = [json.dumps({"message": {"role": "user", "content": f"msg {i}"}}) for i in range(50)]
        jsonl.write_text("\n".join(lines))
        turns = hook_utils.load_jsonl_turns(str(jsonl), last_n=5)
        assert len(turns) == 5


class TestTimer:
    def test_measures_elapsed(self):
        with hook_utils.Timer("test") as t:
            time.sleep(0.01)
        assert t.ms > 0
        assert t.label == "test"


class TestInstanceId:
    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("WIZARD_INSTANCE_ID", "worker-7")
        assert hook_utils.get_instance_id() == "worker-7"

    def test_default_wizard_main(self, monkeypatch):
        monkeypatch.delenv("WIZARD_INSTANCE_ID", raising=False)
        result = hook_utils.get_instance_id(session_id="fresh_instance_test")
        assert isinstance(result, str)
