#!/usr/bin/env python3
"""PostToolUse cache-population hook.

After a cacheable tool runs, record (canonical_input, output_text, file_deps)
in the global tool_cache so the next identical call hits. Supports MCP tools
(project_detect, symbol resolution) in addition to built-in Claude Code tools.

Periodically exports cache statistics to the runtime artifact directory.

Fail-open: any exception is swallowed and the hook exits silently.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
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

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE))
try:
    import tool_cache  # type: ignore
except ImportError:
    tool_cache = None

try:
    from hook_utils import runtime_artifact_path  # type: ignore
except ImportError:
    def runtime_artifact_path(filename: str) -> str:
        data_dir = _HERE.parent.parent.parent / "data" / "runtime"
        return str(data_dir / Path(filename).name)

from cache_config import (  # type: ignore
    _MCP_CACHEABLE, _agent_from_env, _cache_miss_tag, _classify_bash, _describe_input,
    _extract_tool_event_fields, _log, _ttl_for,
)


def _project_dir_env() -> str:
    return (
        os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )


def _should_cache(tool_name: str, tool_input: dict) -> bool:
    if tool_name == "Read":
        return bool(tool_input.get("file_path"))
    if tool_name == "Grep":
        return bool(tool_input.get("pattern"))
    if tool_name == "Glob":
        return bool(tool_input.get("pattern"))
    if tool_name == "Bash":
        return _classify_bash(tool_input.get("command", ""))
    if tool_name in _MCP_CACHEABLE:
        return True
    return False


def _file_deps(tool_name: str, tool_input: dict) -> list[str]:
    if tool_name == "Read":
        p = tool_input.get("file_path")
        return [p] if p else []
    if tool_name == "Grep":
        p = tool_input.get("path")
        if p and os.path.isfile(p):
            return [p]
    if tool_name in _MCP_CACHEABLE:
        return []
    return []


def _extract_output(event: dict) -> str:
    """Accept several output-shape variants Claude Code uses."""
    r = event.get("tool_response")
    if r is None:
        r = event.get("toolResponse")
    if isinstance(r, str):
        return r
    if isinstance(r, dict):
        for key in ("content", "output", "text", "stdout"):
            val = r.get(key)
            if isinstance(val, str):
                return val
            if isinstance(val, list):
                out = []
                for item in val:
                    if isinstance(item, dict):
                        t = item.get("text") or item.get("content")
                        if isinstance(t, str):
                            out.append(t)
                    elif isinstance(item, str):
                        out.append(item)
                if out:
                    return "\n".join(out)
        # Fallback: json-dump the whole thing
        try:
            return json.dumps(r, ensure_ascii=False)
        except Exception:
            return ""
    # Last resort: string-coerce
    return str(r) if r else ""


_STATS_EXPORT_INTERVAL = 60
_last_stats_export = 0.0


def _maybe_export_stats() -> None:
    global _last_stats_export
    now = time.time()
    if now - _last_stats_export < _STATS_EXPORT_INTERVAL:
        return
    _last_stats_export = now
    try:
        stats = tool_cache.stats(since_days=7)
        stats["exported_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        stats_path = Path(runtime_artifact_path("cache_stats.json"))
        data_dir = stats_path.parent
        data_dir.mkdir(parents=True, exist_ok=True)
        import tempfile
        fd, tmp = tempfile.mkstemp(dir=str(data_dir), suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(stats, f, indent=2, ensure_ascii=False)
            os.replace(tmp, str(stats_path))
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except Exception:
        pass


def _succeeded(event: dict) -> bool:
    r = event.get("tool_response")
    if r is None:
        r = event.get("toolResponse")
    if isinstance(r, dict):
        if r.get("is_error") is True:
            return False
        if r.get("error"):
            return False
    return True


_READ_FULL_FILE_MAX_BYTES = 1024 * 1024  # 1 MB ceiling; matches Read tool.


def _maybe_cache_full_file(tool_input: dict, project_dir: str, ttl: int, agent: str) -> None:
    """When Read was called with offset/limit, also cache the *whole* file
    under the full-file key so subsequent partial reads of the same path
    can slice it in-process (T1.3).

    Bounded to 1 MB (the Read tool's own ceiling) so we don't blow the
    cache on large logs/binaries. Skipped when the full-file entry is
    already present and fresh.
    """
    path = tool_input.get("file_path")
    if not path or not os.path.isfile(path):
        return
    offset = tool_input.get("offset")
    limit = tool_input.get("limit")
    if offset in (None, 0, 1) and limit in (None, 0):
        # Already a whole-file read — the normal put() covered it.
        return
    try:
        size = os.path.getsize(path)
    except OSError:
        return
    if size <= 0 or size > _READ_FULL_FILE_MAX_BYTES:
        return
    full_key = tool_cache.canonical_key("Read", {"file_path": path})
    existing = tool_cache.probe(full_key, tool_name_hint="Read")
    if existing is not None:
        return  # Already cached and deps are fresh; skip the disk read.
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception:
        return
    envelope = {
        "type": "text",
        "file": {"filePath": path, "content": raw},
    }
    full_output = json.dumps(envelope, ensure_ascii=False)
    full_canonical_input = json.dumps({"file_path": path}, sort_keys=True, ensure_ascii=False)
    tool_cache.put(
        key=full_key,
        tool_name="Read",
        canonical_input=full_canonical_input,
        output_text=full_output,
        file_deps=[path],
        project_dir=project_dir,
        ttl=ttl,
        source_agent=agent,
    )
    _log(f"[cache-store-full] {agent} Read {path} size={len(full_output)}B")


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        return

    if tool_cache is None:
        return

    try:
        tool_name, tool_input = _extract_tool_event_fields(event)
        if not _should_cache(tool_name, tool_input):
            return
        key = tool_cache.canonical_key(tool_name, tool_input)
        miss_tag = _cache_miss_tag(tool_name, tool_input)
        if not _succeeded(event):
            tool_cache.record_miss_reason(tool_name, "skip_error", tag=miss_tag, key=key)
            return
        output = _extract_output(event)
        if not output:
            tool_cache.record_miss_reason(tool_name, "skip_empty", tag=miss_tag, key=key)
            return
        # Skip tiny outputs — overhead not worth it.
        if len(output) < 64:
            tool_cache.record_miss_reason(tool_name, "skip_tiny", tag=miss_tag, key=key)
            return

        canonical_input = json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
        project_dir = _project_dir_env()
        ttl = _ttl_for(tool_name)

        # Phase C (2026-04-19) — size-aware write gate. For outputs
        # above _SIZE_CEILING_BYTES (256 KB) only store when this
        # (tool, project) has accumulated enough reuse evidence that
        # the posterior hit probability clears _HIT_PROB_THRESHOLD
        # (0.25). New combos sit exactly on the prior and pass, so
        # evidence can build. Oversized outputs from combos that
        # have produced many entries and zero hits get dropped here
        # instead of crowding the DB and thrashing eviction.
        bytes_out = len(output.encode("utf-8"))
        allow, gate_reason = tool_cache.should_store(
            tool_name, bytes_out, project_dir=project_dir
        )
        if not allow:
            tool_cache.record_miss_reason(tool_name, "skip_size_gate", tag="size_gate", key=key)
            _log(
                f"[cache-skip-size] {tool_name} "
                f"{_describe_input(tool_name, tool_input)} "
                f"size={bytes_out}B reason={gate_reason}"
            )
            return

        # The Claude posttool hook always runs from a Claude session, but defer
        # to _agent_from_env so the user can override via WIZARD_AGENT (handy for
        # testing). Default falls back to "claude" so the per-agent stats split
        # is meaningful even when env markers aren't set.
        agent = _agent_from_env()
        if agent == "unknown":
            agent = "claude"
        stored = tool_cache.put(
            key=key,
            tool_name=tool_name,
            canonical_input=canonical_input,
            output_text=output,
            file_deps=_file_deps(tool_name, tool_input),
            project_dir=project_dir,
            ttl=ttl,
            source_agent=agent,
        )
        if not stored:
            return
        tool_cache.record_miss_reason(tool_name, "stored", tag=miss_tag, key=key)
        _log(
            f"[cache-store] {agent} {tool_name} {_describe_input(tool_name, tool_input)}"
            f" size={len(output)}B ttl={ttl}s"
        )
        if tool_name == "Read":
            _maybe_cache_full_file(tool_input, project_dir, ttl, agent)
        _maybe_export_stats()
    except Exception:
        pass


if __name__ == "__main__":
    main()
