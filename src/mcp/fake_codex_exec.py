#!/usr/bin/env python3
"""Fake Codex executor for integration-testing the tool-cache bridge.

Simulates Codex's `tools/call` dispatch end-to-end without spawning the real
Codex CLI. Each dispatched event flows through the same `codex_cache_bridge`
pretool-lookup / posttool-store pair that `codex_bridge_server` wires up
in production, so:

  1. Cache hits short-circuit the real execution (no disk read).
  2. Cache misses execute the tool natively (`Path.read_text`, `rg`, `glob`)
     and then seed the cache, tagged `source_agent="codex"`.
  3. Stats track cache-hit vs real-execution counts for tests to assert on.

Supported event shapes (matches what Codex emits):

    # PowerShell-style shell command (Codex on Windows)
    {"tool_name": "shell_command",
     "arguments": {"command": "Get-Content -Path src/main.cpp"}}

    # Direct Read/Grep/Glob events (Codex-native tool names)
    {"tool_name": "Read", "arguments": {"file_path": "src/main.cpp"}}
    {"tool_name": "Grep", "arguments": {"pattern": "foo", "path": "src/"}}

Used by `test_xproj_cache.py` to prove the Codex bridge actually short-circuits
repeat reads. Can also be driven manually as a CLI for debugging:

    echo '{"tool_name":"Read","arguments":{"file_path":"src/main.cpp"}}' | \
        python src/mcp/fake_codex_exec.py

Fail-open design: bridge exceptions never propagate out of dispatch(), so a
broken cache cannot block a simulated Codex call. This mirrors the bridge's
own fail-open contract.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE / "hooks"
for _p in (_HERE, _HOOKS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import codex_cache_bridge as bridge  # type: ignore  # noqa: E402


@dataclass
class ExecStats:
    """Counters mutated in-place as events are dispatched.

    `events` is incremented once per `dispatch` call (total throughput).
    `cache_hits` + `real_executions` must always sum to `events` — that's the
    invariant tests assert on. `store_calls` is informational: it lags
    `real_executions` when output was too small or the tool errored.
    """
    events: int = 0
    cache_hits: int = 0
    real_executions: int = 0
    store_calls: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "events": self.events,
            "cache_hits": self.cache_hits,
            "real_executions": self.real_executions,
            "store_calls": self.store_calls,
        }


class FakeCodexExec:
    """Simulate Codex tools/call dispatch with the cache bridge engaged.

    The class is cheap to construct — tests can spin up one per test case
    without cross-contamination (the shared `tool_cache.sqlite` is keyed on
    file path, which tests already scope to `tmp_path`).
    """

    def __init__(self) -> None:
        self.stats = ExecStats()
        self.last_result: Optional[dict[str, Any]] = None

    # ------------------------------------------------------------------
    # Public dispatch loop
    # ------------------------------------------------------------------

    def dispatch(self, event: dict[str, Any]) -> dict[str, Any]:
        """Process one Codex-shaped tools/call event.

        Returns the Codex tools/call result dict. Carries the bridge's
        `_cache_hit` / `_cache_age_s` / `_cache_key` diagnostic fields when
        the call was served from cache (same as codex_bridge_server's
        behavior in production).
        """
        self.stats.events += 1

        # PRE-tool: short-circuit on hit.
        try:
            hit = bridge.pretool_lookup(event)
        except Exception:
            hit = None
        if hit is not None:
            self.stats.cache_hits += 1
            self.last_result = hit
            return hit

        # MISS: execute the tool natively.
        result = self._execute(event)
        self.stats.real_executions += 1

        # POST-tool: store successful, non-empty outputs for next time.
        # Mirror the bridge's _MIN_CACHEABLE_BYTES gate so `store_calls`
        # reflects entries that would actually land in the cache, not bare
        # call attempts. Without the size check the counter overcounts on
        # tiny outputs that the bridge silently drops.
        try:
            if not result.get("isError", False):
                text = bridge.extract_text_output(result)
                if text:
                    bridge.posttool_store(event, text, success=True)
                    if len(text) >= bridge._MIN_CACHEABLE_BYTES:
                        self.stats.store_calls += 1
        except Exception:
            # Store failures never block the call — match bridge contract.
            pass

        self.last_result = result
        return result

    # ------------------------------------------------------------------
    # Native tool simulation — only the three tools Codex repeats most
    # ------------------------------------------------------------------

    def _execute(self, event: dict[str, Any]) -> dict[str, Any]:
        """Run the tool without the bridge — used on cache miss."""
        tool_name = str(event.get("tool_name") or event.get("name") or "")
        raw_args = event.get("arguments")
        if raw_args is None:
            raw_args = event.get("input") or {}
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except Exception:
                args = {}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            args = {}

        # 1. Direct Read / Grep / Glob events (Codex-native tool names)
        if tool_name == "Read":
            return self._read_file(str(args.get("file_path") or ""))
        if tool_name == "Grep":
            return self._grep(
                str(args.get("pattern") or ""),
                str(args.get("path") or ""),
            )
        if tool_name == "Glob":
            return self._glob(str(args.get("pattern") or ""))

        # 2. shell_command wrapping one of the read-only probes
        if tool_name.lower() in {"shell_command", "shell", "bash", "exec", "execute"}:
            return self._exec_shell(str(args.get("command") or ""))

        return {
            "content": [{"type": "text", "text": f"unsupported tool: {tool_name}"}],
            "isError": True,
        }

    def _read_file(self, path: str) -> dict[str, Any]:
        if not path:
            return {
                "content": [{"type": "text", "text": "missing file_path"}],
                "isError": True,
            }
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            return {"content": [{"type": "text", "text": text}], "isError": False}
        except Exception as exc:
            return {
                "content": [{"type": "text", "text": f"read failed: {exc}"}],
                "isError": True,
            }

    def _grep(self, pattern: str, path: str) -> dict[str, Any]:
        if not pattern:
            return {
                "content": [{"type": "text", "text": "missing pattern"}],
                "isError": True,
            }
        root = Path(path) if path else Path.cwd()
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            return {
                "content": [{"type": "text", "text": f"bad regex: {exc}"}],
                "isError": True,
            }
        matches: list[str] = []
        try:
            if root.is_file():
                files = [root]
            else:
                files = [p for p in root.rglob("*") if p.is_file()]
            for f in files:
                try:
                    for i, line in enumerate(
                        f.read_text(encoding="utf-8", errors="replace").splitlines(),
                        start=1,
                    ):
                        if rx.search(line):
                            matches.append(f"{f}:{i}:{line}")
                            if len(matches) >= 500:
                                break
                except Exception:
                    continue
                if len(matches) >= 500:
                    break
        except Exception as exc:
            return {
                "content": [{"type": "text", "text": f"grep failed: {exc}"}],
                "isError": True,
            }
        return {
            "content": [{"type": "text", "text": "\n".join(matches)}],
            "isError": False,
        }

    def _glob(self, pattern: str) -> dict[str, Any]:
        if not pattern:
            return {
                "content": [{"type": "text", "text": "missing pattern"}],
                "isError": True,
            }
        try:
            results = sorted(str(p) for p in Path.cwd().glob(pattern))
        except Exception as exc:
            return {
                "content": [{"type": "text", "text": f"glob failed: {exc}"}],
                "isError": True,
            }
        return {
            "content": [{"type": "text", "text": "\n".join(results)}],
            "isError": False,
        }

    def _exec_shell(self, command: str) -> dict[str, Any]:
        """Handle the read-only PowerShell probes Codex uses on Windows.

        `Get-Content` and its `gc` alias are routed through the file-read
        path. Every other shell command is stubbed with its canonical literal
        output so tests can still exercise Bash caching without requiring a
        real shell on the test host.
        """
        stripped = command.strip()
        lower = stripped.lower()
        if lower.startswith(("get-content ", "get-content\t", "gc ", "gc\t")):
            target = self._first_path_after_get_content(stripped)
            if target:
                return self._read_file(target)
        # Stub for git status / rg --files / whoami etc — return a
        # deterministic payload so tests can still assert cache hits on
        # identical invocations.
        return {
            "content": [
                {"type": "text", "text": f"simulated: {stripped}"}
            ],
            "isError": False,
        }

    @staticmethod
    def _first_path_after_get_content(command: str) -> str:
        """Extract the target path from `Get-Content` / `gc` shell forms."""
        try:
            tokens = shlex.split(command, posix=False)
        except ValueError:
            tokens = command.split()
        if not tokens:
            return ""
        # Skip leading `Get-Content` / `gc`
        idx = 1
        while idx < len(tokens):
            tok = tokens[idx]
            lo = tok.lower()
            if lo in {"-path", "-literalpath", "-filepath"}:
                idx += 1
                if idx < len(tokens):
                    return tokens[idx].strip('"\'')
                return ""
            if lo.startswith("-"):
                # Consume flag + arg conservatively
                idx += 2
                continue
            return tok.strip('"\'')
        return ""


# ---------------------------------------------------------------------------
# CLI entrypoint — optional, for manual verification
# ---------------------------------------------------------------------------

def main() -> None:
    exe = FakeCodexExec()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except Exception as exc:
            sys.stdout.write(json.dumps({"error": f"bad json: {exc}"}) + "\n")
            sys.stdout.flush()
            continue
        result = exe.dispatch(event)
        sys.stdout.write(
            json.dumps(
                {
                    "result": _strip_cache_diagnostics(result),
                    "cache_hit": bool(result.get("_cache_hit")),
                    "stats": exe.stats.as_dict(),
                }
            )
            + "\n"
        )
        sys.stdout.flush()


def _strip_cache_diagnostics(result: dict[str, Any]) -> dict[str, Any]:
    """Drop bridge-internal `_cache_*` keys before printing (match prod)."""
    if not isinstance(result, dict):
        return result
    out = {k: v for k, v in result.items() if not k.startswith("_cache_")}
    return out


if __name__ == "__main__":
    main()
