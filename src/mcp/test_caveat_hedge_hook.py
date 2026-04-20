from __future__ import annotations

import io
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import caveat_hedge_hook


def _write_transcript(tmp_path: Path, assistant_text: str) -> Path:
    transcript = tmp_path / "session.jsonl"
    entries = [
        {"role": "user", "content": "please finish the task yourself"},
        {"role": "assistant", "content": assistant_text},
    ]
    with transcript.open("w", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry) + "\n")
    return transcript


def _run_main(payload: dict[str, str]) -> tuple[int, str]:
    stdin = io.StringIO(json.dumps(payload))
    stderr = io.StringIO()
    with patch("sys.stdin", stdin), patch("sys.stderr", stderr):
        try:
            code = caveat_hedge_hook.main()
        except SystemExit as exc:
            return int(exc.code), stderr.getvalue()
    return int(code or 0), stderr.getvalue()


def test_blocks_residual_issue_wording_in_tail():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            "I fixed the launch path and verified the host startup. One residual issue remains: "
            "the Team App session opens but the initial prompt still needs follow-up work.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 2
    assert "residual issue remains" in stderr.lower() or "still needs follow-up" in stderr.lower()


def test_quoted_residual_example_does_not_block():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            'The hook should block text like "one residual issue remains" in final answers. '
            "I updated the matcher and added tests for that example.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 0
    assert stderr == ""


def test_blocks_remaining_gap_follow_up_wording():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            "The host default is fixed and the visual harness now captures the GUI. "
            "The remaining automation gap still needs concrete follow-up.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 2
    assert "remaining automation gap" in stderr.lower() or "still needs follow-up" in stderr.lower()


def test_blocks_next_step_trailer():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            "The host launch path is fixed and verified. Next step is straightforward: "
            "expand the query execution path so fewer requests fall back.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 2
    assert "next step is" in stderr.lower()


def test_blocks_generic_step_is_straightforward_trailer():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            "The host launch path is fixed and verified. Step is straightforward: "
            "expand the query execution path so fewer requests fall back.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 2
    assert "step is straightforward" in stderr.lower()


def test_blocks_next_highest_value_step_trailer():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            "DuckDB measure filters are now working. Next highest-value step is "
            "broadening the projection semantics for imported multidimensional data.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 2
    assert "next highest-value step" in stderr.lower()


def test_blocks_next_step_i_would_take_trailer():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            "The verification is clean. The next step I would take is to "
            "expand the query matrix and rerun the real dataset flow.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 2
    assert "next concrete action" in stderr.lower() or "next step i would take" in stderr.lower()


def test_blocks_if_you_want_ill_do_x_next_trailer():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            "The import flow is stable now. If you want, I'll expand the OLAP "
            "projection coverage next.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 2
    assert "if you want, i'll" in stderr.lower() or "next concrete action" in stderr.lower()


def test_quoted_next_step_example_does_not_block():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            'The matcher should also catch "Next step is straightforward" when it appears '
            "as a final trailer, and this test documents that behavior.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 0
    assert stderr == ""


def test_quoted_generic_step_example_does_not_block():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            'The matcher should also catch "Step is straightforward" when it appears '
            "as a final trailer, and this test documents that behavior.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 0
    assert stderr == ""


def test_quoted_if_you_want_ill_example_does_not_block():
    with tempfile.TemporaryDirectory(prefix="caveat_hook_") as tmp:
        transcript = _write_transcript(
            Path(tmp),
            'The matcher should catch "If you want, I\'ll expand the projection next" '
            "when it is used as a closing trailer, and this test documents that behavior.",
        )
        code, stderr = _run_main({"transcript_path": str(transcript)})
    assert code == 0
    assert stderr == ""


def test_blocks_direct_assistant_text_payload_without_transcript():
    code, stderr = _run_main({
        "assistant_text": "The import flow is stable now. If you want, I'll expand the OLAP projection coverage next.",
    })
    assert code == 2
    assert "if you want, i'll" in stderr.lower() or "next concrete action" in stderr.lower()
