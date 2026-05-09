#!/usr/bin/env python3
"""hook_output_dedup — suppress repeated identical hook emissions.

UserPromptSubmit hooks (graphify_scout, smart_tool_autorun, cognitive_pulse,
ben_route_hint, …) fire on every user prompt and frequently emit
identical-or-near-identical ``<context_pack>`` / ``<orchestrator-preflight>``
blocks turn after turn on a stable task. Each repeat costs ~500–2000 chars
of cache_read on every subsequent turn (the conversation context grows and
gets re-cached). Across a 60-turn session, identical re-emissions accumulate
into MB of wasted cache_read.

Fix: per-hook last-emission sha8 cache. If a hook is about to emit content
whose hash matches its last fire (within ``DEFAULT_TTL_SECONDS``), suppress
the emit and return False. The hook still ran (state writes, etc.) — only
the *displayed* additionalContext is suppressed. The orchestrator already
has the prior emission in conversation history; re-emitting identical
content adds nothing to its context but adds bytes to its cache_read.

Usage from a hook::

    from hook_output_dedup import should_emit
    block = build_my_block(...)
    if not should_emit("graphify_scout", block):
        return 0  # silent — same content as last fire
    print(json.dumps({"additionalContext": block}))

Cache file: ``~/.claude/cache/hook_emit_dedup.json``
Format: ``{ "hook_name": {"sha8": "...", "ts": <epoch>, "content_len": N}, ... }``
LRU bounded to ``MAX_HOOKS_TRACKED`` distinct hook names.

Bypass: ``WIZARD_HOOK_DEDUP_DISABLE=1`` in env — always emit (debug aid).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

DEFAULT_TTL_SECONDS = 300        # 5 min — typical task-shape stability window
MAX_HOOKS_TRACKED = 16           # LRU cap on distinct hook names

_CACHE_PATH = Path.home() / ".claude" / "cache" / "hook_emit_dedup.json"


def _disabled() -> bool:
    val = (os.environ.get("WIZARD_HOOK_DEDUP_DISABLE") or "").strip().lower()
    return val in {"1", "true", "yes", "on"}


def _sha8(content: str) -> str:
    return hashlib.sha1(content.encode("utf-8", "ignore")).hexdigest()[:8]


def _load() -> dict:
    try:
        return json.loads(_CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(cache: dict) -> None:
    try:
        _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        # LRU prune: keep most-recent MAX_HOOKS_TRACKED.
        if len(cache) > MAX_HOOKS_TRACKED:
            ordered = sorted(
                cache.items(),
                key=lambda kv: kv[1].get("ts", 0),
                reverse=True,
            )[:MAX_HOOKS_TRACKED]
            cache = dict(ordered)
        _CACHE_PATH.write_text(
            json.dumps(cache, ensure_ascii=False), encoding="utf-8",
        )
    except Exception:
        pass


def should_emit(hook_name: str, content: str,
                ttl_seconds: float = DEFAULT_TTL_SECONDS) -> bool:
    """Return True if ``content`` should be emitted; False if it duplicates
    the previous emit from the same hook within ``ttl_seconds``.

    On True, also records the new sha8 + timestamp so the next call sees
    this as the most-recent emission.

    Fail-open: any exception → True (emit). Better to over-emit than to
    silently drop the hook output and confuse downstream consumers.
    """
    if _disabled() or not content:
        return True
    try:
        cache = _load()
        prev = cache.get(hook_name) or {}
        now = time.time()
        prev_sha = prev.get("sha8")
        prev_ts = prev.get("ts", 0)
        new_sha = _sha8(content)
        if prev_sha == new_sha and (now - prev_ts) <= ttl_seconds:
            # Identical re-emission within window → suppress.
            return False
        cache[hook_name] = {
            "sha8": new_sha,
            "ts": now,
            "content_len": len(content),
        }
        _save(cache)
        return True
    except Exception:
        return True


def reset(hook_name: str | None = None) -> None:
    """Test/debug helper: drop all dedup state, or just one hook's slot."""
    try:
        if hook_name is None:
            try:
                _CACHE_PATH.unlink()
            except FileNotFoundError:
                pass
            return
        cache = _load()
        cache.pop(hook_name, None)
        _save(cache)
    except Exception:
        pass


__all__ = ["should_emit", "reset", "DEFAULT_TTL_SECONDS"]
