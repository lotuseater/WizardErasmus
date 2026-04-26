"""
Tool Dispatch and Integration Tests
=====================================
Tests for DAB tools, VS Code tools, instance management, and MagicHat
communication through the MCP server layer with mocked subprocess calls.

Run: python -m pytest test_tool_dispatch*.py -v
"""

import json
import os
import sys
import tempfile
import pytest
from unittest.mock import patch, MagicMock

# Use a temp DB for tests
TEST_DB = os.path.join(tempfile.gettempdir(), "wizard_test_dispatch.db")
os.environ["WIZARD_DB"] = TEST_DB
os.environ["WIZARD_DISABLE_DAB_INLINE"] = "1"

if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

import wizard_db as db
import wizard_mcp_server as mcp

# Pin both modules to the temp DB even when this file is imported after other
# test modules that already initialized wizard_db.
db.DEFAULT_DB_PATH = TEST_DB
mcp._db = db

# Force subprocess path even if dab_inline was loaded by a prior test module
mcp._HAS_DAB_INLINE = False


@pytest.fixture(autouse=True)
def clean_db():
    """Reset DB between tests."""
    os.environ["WIZARD_DB"] = TEST_DB
    db.DEFAULT_DB_PATH = TEST_DB
    mcp._db = db
    db.init_db()
    with db.get_db() as conn:
        conn.execute("DELETE FROM structured_memory")
        conn.execute("DELETE FROM instances")
        conn.execute("DELETE FROM magichat_messages")
        conn.execute("DELETE FROM instance_tasks")
        conn.execute("DELETE FROM progress_snapshots")
    yield


# ═══════════════════════════════════════════════════════════════════════
#  HELPER: Mock DAB subprocess responses
# ═══════════════════════════════════════════════════════════════════════

def mock_dab_result(result_dict):
    """Create a mock subprocess.run result that returns JSON."""
    mock = MagicMock()
    mock.stdout = json.dumps(result_dict).encode("utf-8")
    mock.stderr = b""
    mock.returncode = 0
    return mock


def mock_dab_error(msg):
    """Create a mock subprocess.run result that returns an error."""
    mock = MagicMock()
    mock.stdout = b""
    mock.stderr = msg.encode("utf-8")
    mock.returncode = 1
    return mock


def mock_text_json_result(result_dict, returncode=0):
    """Create a text-mode subprocess result for non-DAB helpers."""
    mock = MagicMock()
    mock.stdout = json.dumps(result_dict)
    mock.stderr = ""
    mock.returncode = returncode
    return mock
