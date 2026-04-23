from __future__ import annotations

import io
import json
from unittest.mock import patch

import not_green_stop_hook


def _run(payload: dict[str, str]) -> dict:
    stdin = io.StringIO(json.dumps(payload))
    stdout = io.StringIO()
    with patch("sys.stdin", stdin), patch("sys.stdout", stdout):
        code = not_green_stop_hook.main()
    text = stdout.getvalue().strip()
    result = json.loads(text) if text else {}
    result["_code"] = code
    return result


def test_blocks_not_green_verification_summary():
    result = _run({
        "assistant_text": "The focused tests passed, but the long visual test is still not green: worker-1 terminal stayed empty.",
    })
    assert result["decision"] == "block"
    assert "not green" in result["reason"].lower()
    assert result["_code"] == 0


def test_blocks_failed_pytest_without_external_blocker():
    result = _run({
        "assistant_text": "python -m pytest tests/test_ui.py failed: 1 failed, 12 passed.",
    })
    assert result["decision"] == "block"
    assert "rerun" in result["reason"].lower()


def test_allows_clean_green_result():
    result = _run({
        "assistant_text": "Ran pytest and ctest. All tests passed; verification is green.",
    })
    assert result == {"_code": 0}


def test_allows_named_external_blocker():
    result = _run({
        "assistant_text": "The E2E test failed because it requires user credentials for the external service.",
    })
    assert result == {"_code": 0}


def test_allows_unrelated_error_text_without_verification_context():
    result = _run({
        "assistant_text": "I added parsing for lines that start with `error:` and updated the docs.",
    })
    assert result == {"_code": 0}
