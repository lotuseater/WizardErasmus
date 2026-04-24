"""Locks the invariant that ``claude_cli_wrapper_v2.py`` starts life as a
byte-identical copy of the production wrapper except for the single-line
path shim (``_HERE.parents[2]`` → ``_HERE.parents[1]``).

This test will deliberately fail the first time real V2 routing changes are
introduced — at that point it must be replaced by ``test_claude_cli_wrapper_v2.py``
that pins the new behavior directly. Until then, it guards the initial commit.
"""
from __future__ import annotations

from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
PROD = REPO_ROOT / "src" / "mcp" / "claude_cli_wrapper.py"
V2 = REPO_ROOT / "ai_wrappers" / "claude_cli_wrapper_v2.py"


def test_v2_is_identity_copy_of_production_except_path_shim():
    prod = PROD.read_bytes()
    v2 = V2.read_bytes()
    assert prod != v2, "v2 must at minimum patch the path shim"
    patched = prod.replace(
        b"_REPO_ROOT = _HERE.parents[2]",
        b"_REPO_ROOT = _HERE.parents[1]",
    )
    assert patched == v2, (
        "v2 must be byte-identical to production except for the single path-shim line; "
        "real V2 behavior changes belong in a follow-up commit + a replacement test."
    )
