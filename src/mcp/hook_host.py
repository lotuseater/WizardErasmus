# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.
#
# Persistent hook host invoked by the wizard_power_shell fork's
# WizardControlServer.HookHost.cs (Phase 6). The C# side spawns one of these
# children per pwsh process and reuses it for every `hook.invoke` request,
# eliminating the ~14 cold Python spawns per agent turn.
#
# Protocol (NDJSON over stdin/stdout):
#   in  : {"id": <int>, "verb": "invoke", "name": "<hook>", "payload": <obj|null>}
#   out : {"id": <int>, "status": "ok",    "result": <obj|null>}
#         {"id": <int>, "status": "error", "error":  "<msg>"}
#
# Each hook is a Python module under `src/mcp/` (or `src/mcp/hooks/`) whose
# `main()` reads JSON from stdin and prints JSON to stdout. We import the
# module exactly once (paying the import cost) and on every invoke redirect
# sys.stdin / sys.stdout so its existing main() runs unchanged. SystemExit is
# treated as a normal completion signal (hooks call sys.exit(0)).

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, Optional


_HOOK_ROOT = Path(__file__).resolve().parent
_HOOKS_SUBDIR = _HOOK_ROOT / "hooks"

# Map hook-name → (module-path, optional callable). When the path is given but no
# callable, we fall back to the redirect-stdin/stdout shim.
HOOK_PATHS: Dict[str, Path] = {
    "cognitive_pulse": _HOOK_ROOT / "cognitive_pulse_hook.py",
    "pretool_cache":   _HOOKS_SUBDIR / "pretool_cache_hook.py",
}

# Cached module references — populated lazily on first invoke for each name.
_module_cache: Dict[str, Any] = {}


def _load_module(name: str, path: Path):
    if name in _module_cache:
        return _module_cache[name]
    if not path.is_file():
        raise FileNotFoundError(f"Hook module not found: {path}")
    spec = importlib.util.spec_from_file_location(f"_warm_{name}", path)
    module = importlib.util.module_from_spec(spec)
    # Make sure relative imports inside the hook can resolve (e.g. `from . import ...`).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _module_cache[name] = module
    return module


def _invoke_via_stdin_shim(module, payload: Any) -> Optional[Dict[str, Any]]:
    """Run the hook's main() with payload-as-stdin and capture stdout."""
    payload_json = json.dumps(payload if payload is not None else {})

    fake_stdin = io.StringIO(payload_json)
    fake_stdout = io.StringIO()
    fake_stderr = io.StringIO()

    saved_stdin, saved_stdout, saved_stderr = sys.stdin, sys.stdout, sys.stderr
    try:
        sys.stdin = fake_stdin
        sys.stdout = fake_stdout
        sys.stderr = fake_stderr
        try:
            module.main()
        except SystemExit as exit_event:
            code = exit_event.code
            if code not in (0, None):
                raise RuntimeError(f"hook exited with code {code}; stderr={fake_stderr.getvalue().strip()!r}")
    finally:
        sys.stdin, sys.stdout, sys.stderr = saved_stdin, saved_stdout, saved_stderr

    out = fake_stdout.getvalue().strip()
    if not out:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError as ex:
        raise RuntimeError(f"hook produced non-JSON stdout: {ex}; raw={out!r}")


def _invoke_hook(name: str, payload: Any) -> Optional[Dict[str, Any]]:
    if name not in HOOK_PATHS:
        raise ValueError(f"unknown hook: {name}")
    module = _load_module(name, HOOK_PATHS[name])
    return _invoke_via_stdin_shim(module, payload)


def _reply_ok(rid: int, result: Any) -> None:
    sys.stdout.write(json.dumps({"id": rid, "status": "ok", "result": result}) + "\n")
    sys.stdout.flush()


def _reply_err(rid: int, msg: str) -> None:
    sys.stdout.write(json.dumps({"id": rid, "status": "error", "error": msg}) + "\n")
    sys.stdout.flush()


def main() -> int:
    # Make sure WizardErasmus's src/mcp is importable for hooks that do
    # `from wizard_db import ...` etc. without a package prefix.
    if str(_HOOK_ROOT) not in sys.path:
        sys.path.insert(0, str(_HOOK_ROOT))

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as ex:
            _reply_err(0, f"bad_frame: {ex}")
            continue

        rid = int(req.get("id", 0) or 0)
        verb = req.get("verb") or req.get("op")

        try:
            if verb == "invoke":
                name = req.get("name", "")
                payload = req.get("payload")
                result = _invoke_hook(name, payload)
                _reply_ok(rid, result)
            elif verb == "warmup":
                # β3: eagerly import named modules so the first hook.invoke pays only
                # the dispatch cost, not the import cost.
                names = req.get("names") or []
                loaded: Dict[str, str] = {}
                for n in names:
                    if not isinstance(n, str) or not n:
                        continue
                    if n not in HOOK_PATHS:
                        loaded[n] = "unknown_hook"
                        continue
                    try:
                        _load_module(n, HOOK_PATHS[n])
                        loaded[n] = "warm"
                    except Exception as ex:  # noqa: BLE001
                        loaded[n] = f"error: {type(ex).__name__}: {ex}"
                _reply_ok(rid, {"warmed": loaded})
            elif verb == "ping":
                _reply_ok(rid, "pong")
            elif verb == "list":
                _reply_ok(rid, sorted(HOOK_PATHS.keys()))
            else:
                _reply_err(rid, f"unknown_verb:{verb}")
        except FileNotFoundError as ex:
            _reply_err(rid, f"hook_missing: {ex}")
        except ValueError as ex:
            _reply_err(rid, str(ex))
        except Exception as ex:  # noqa: BLE001 — surface any hook failure
            tb = traceback.format_exc(limit=5)
            _reply_err(rid, f"{type(ex).__name__}: {ex}\n{tb}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
