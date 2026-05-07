import time

from scripts import inspect_instances
from scripts import visual_agent_harness


def test_inspect_instances_uses_microsecond_sequence_floor():
    if hasattr(inspect_instances.get_seq, "_counters"):
        delattr(inspect_instances.get_seq, "_counters")

    before = int(time.time() * 1_000_000)
    seq = inspect_instances.get_seq({"pid": 12345})
    after = int(time.time() * 1_000_000) + 100

    assert before <= seq <= after


def test_team_app_visual_harness_uses_microsecond_sequence_floor():
    before = int(time.time() * 1_000_000)
    seq = visual_agent_harness.team_app_sequence_base({"last_request_seq": 17})
    after = int(time.time() * 1_000_000) + 100

    assert before <= seq <= after


def test_team_app_visual_harness_preserves_higher_recorded_sequence():
    high_seq = int(time.time() * 1_000_000) + 10_000_000

    assert visual_agent_harness.team_app_sequence_base({"last_request_seq": high_seq}) == high_seq


def test_inspect_instance_marks_dead_beacon_entry_stale(tmp_path):
    dead_pid = 999_999_937

    result = inspect_instances.inspect_instance(
        {
            "pid": dead_pid,
            "session_id": "dead-session",
            "instance_id": "dead-instance",
            "automation_prefix": "dead-prefix",
            "cmd_path": str(tmp_path / "cmd.json"),
            "resp_path": str(tmp_path / "resp.jsonl"),
        },
        include_terminals=True,
    )

    assert result["pid"] == dead_pid
    assert result["stale"] is True
    assert result["stale_reason"] == "process_not_running"
    assert result["snapshot"] is None
