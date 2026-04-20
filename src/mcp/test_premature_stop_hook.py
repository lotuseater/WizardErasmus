from __future__ import annotations

import io
import json
from unittest.mock import patch

import premature_stop_hook


def _run(payload: dict) -> dict:
    stdin = io.StringIO(json.dumps(payload))
    stdout = io.StringIO()
    with patch("sys.stdin", stdin), patch("sys.stdout", stdout):
        try:
            premature_stop_hook.main()
        except SystemExit:
            pass
    text = stdout.getvalue().strip()
    return json.loads(text) if text else {}


def test_direct_payload_blocks_partial_completion():
    result = _run({
        "assistant_text": "I finished the first part. Next step is to wire the remaining phase.",
        "last_user": "Please do the whole task end-to-end and do not stop after the first phase.",
        "earlier_user": "Implement all phases and verify them.",
    })
    assert result["decision"] == "block"
    assert "continue" in result["reason"].lower() or "stop blocked" in result["reason"].lower()


def test_direct_payload_allows_clean_completion():
    result = _run({
        "assistant_text": "Implemented all requested phases, ran the checks, and verified the final result.",
        "last_user": "Please do the whole task end-to-end and verify it.",
        "earlier_user": "",
    })
    assert result == {}
