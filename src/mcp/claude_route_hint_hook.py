#!/usr/bin/env python3
"""UserPromptSubmit hook that writes short-lived Claude route hints."""

from __future__ import annotations

import json
import os
import sys
import time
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

os.environ["WIZARD_HOOK"] = "1"

WIZARD_DIR = os.path.dirname(os.path.abspath(__file__))
if WIZARD_DIR not in sys.path:
    sys.path.insert(0, WIZARD_DIR)

import task_family_store
from claude_route_hints import helper_kind_for_family, prompt_hash, save_route_hint


def _read_event() -> dict:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def main() -> int:
    event = _read_event()
    prompt = str(event.get("prompt") or "").strip()
    if not prompt or len(prompt) < 3 or prompt.startswith("/"):
        return 0
    cwd = str(event.get("cwd") or "")
    session_id = str(event.get("session_id") or event.get("sessionId") or "")

    classification = task_family_store.classify_prompt(prompt, provider="claude")
    route_class = str(classification.get("class") or "standard")
    confidence = float(classification.get("confidence") or 0.0)
    family_id = str(classification.get("family_id") or "")
    if route_class != "safe-cheap" or not family_id or confidence < 0.6:
        return 0

    helper_kind = helper_kind_for_family(family_id)
    now = time.time()
    payload = {
        "source_hook": "UserPromptSubmit",
        "session_id": session_id,
        "cwd": cwd,
        "prompt_hash": prompt_hash(prompt),
        "suggested_class": route_class,
        "suggested_family": family_id,
        "confidence": confidence,
        "match_kind": str(classification.get("match_kind") or ""),
        "promotion_source": str(classification.get("promotion_source") or ""),
        "reason_codes": list(classification.get("reasons") or []),
        "helper_candidate": bool(helper_kind),
        "helper_kind": helper_kind,
        "created_at": now,
        "expires_at": now + 180,
    }
    written = save_route_hint(payload, cwd=cwd, session_id=session_id)
    if written and os.environ.get("WIZARD_HOOK_DEBUG_STDOUT") == "1":
        print(json.dumps({"hint_written": True, "paths": written}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
