#!/usr/bin/env python3
"""
Wizard Erasmus MCP Server
==========================
MCP stdio server providing DAB automation, VS Code control,
instance management, and MagicHat communication tools to Claude Code.

Run as:  python wizard_mcp_server.py
Config via env vars:
    WIZARD_DB          - path to shared SQLite database
    DAB_SCRIPT         - path to dab.py
    DAB_VSCODE_SCRIPT  - path to dab_vscode.py
"""

import json
import math
import os
import random
import re
import subprocess
import sys
import signal
import threading
import time
from typing import Any

import codex_preflight as codex_preflight_module
import codex_workflow_audit
import pulse_core

# ── Infrastructure patterns (inspired by OpenClaw) ───────────────────

# ── Exponential backoff with jitter (from OpenClaw src/infra/backoff.ts)
def compute_backoff(attempt: int, initial_ms: int = 500, max_ms: int = 10000,
                    factor: float = 2.0, jitter: float = 0.3) -> float:
    """Compute backoff delay in seconds with jitter.
    Returns seconds to wait before next attempt."""
    delay_ms = min(initial_ms * (factor ** attempt), max_ms)
    jitter_range = delay_ms * jitter
    delay_ms += random.uniform(-jitter_range, jitter_range)
    return max(0.05, delay_ms / 1000.0)


def retry_with_backoff(fn, max_attempts: int = 5, check=None,
                       initial_ms: int = 500, max_ms: int = 10000):
    """Retry a function with exponential backoff.
    `check` is a predicate on the result — returns True if we should stop retrying."""
    last_result = None
    for attempt in range(max_attempts):
        last_result = fn()
        if check and check(last_result):
            return last_result
        if attempt < max_attempts - 1:
            delay = compute_backoff(attempt, initial_ms, max_ms)
            time.sleep(delay)
    return last_result


# ── Deep error classification (from OpenClaw failover-error.ts)
class ErrorClassification:
    """Classify errors by walking cause chains and inspecting codes."""
    CATEGORIES = {
        "timeout": ["timed out", "timeout", "ETIMEDOUT", "deadline exceeded"],
        "connection": ["ECONNRESET", "ECONNREFUSED", "ENETUNREACH", "connection refused",
                       "broken pipe", "connection reset"],
        "permission": ["permission denied", "access denied", "forbidden", "EACCES"],
        "not_found": ["not found", "no such file", "FileNotFoundError", "ENOENT"],
        "resource": ["out of memory", "MemoryError", "disk full", "ENOSPC"],
        "subprocess": ["non-zero exit", "returncode", "CalledProcessError"],
    }

    @classmethod
    def classify(cls, error: Exception) -> dict:
        """Classify an error by walking its cause chain."""
        chain = []
        current = error
        while current:
            chain.append({
                "type": type(current).__name__,
                "message": str(current),
            })
            current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)

        # Walk the full error text for category matching
        full_text = " ".join(e["message"].lower() for e in chain)
        category = "unknown"
        for cat, patterns in cls.CATEGORIES.items():
            if any(p.lower() in full_text for p in patterns):
                category = cat
                break

        return {
            "category": category,
            "error_type": chain[0]["type"] if chain else "Unknown",
            "message": chain[0]["message"] if chain else str(error),
            "chain_depth": len(chain),
            "retryable": category in ("timeout", "connection", "resource"),
        }


# ── Untrusted content wrapper (from OpenClaw internal-events.ts)
UNTRUSTED_BEGIN = "<<<BEGIN_UNTRUSTED_INSTANCE_OUTPUT>>>"
UNTRUSTED_END = "<<<END_UNTRUSTED_INSTANCE_OUTPUT>>>"

def wrap_untrusted(content: str, source: str = "instance") -> str:
    """Wrap content from external/child sources as untrusted."""
    return f"{UNTRUSTED_BEGIN}\n[Source: {source}]\n{content}\n{UNTRUSTED_END}"

def unwrap_untrusted(content: str) -> tuple[str, bool]:
    """Extract content and whether it was wrapped as untrusted."""
    if UNTRUSTED_BEGIN in content and UNTRUSTED_END in content:
        start = content.index(UNTRUSTED_BEGIN) + len(UNTRUSTED_BEGIN)
        end = content.index(UNTRUSTED_END)
        inner = content[start:end].strip()
        # Strip source tag if present
        if inner.startswith("[Source:"):
            inner = inner[inner.index("]") + 1:].strip()
        return inner, True
    return content, False


# ── Closure-based state machine (from OpenClaw run-state-machine.ts)
def create_instance_state_machine(instance_id: str, on_change=None):
    """Create a functional state machine for instance lifecycle tracking.
    Returns dict of closures: {get_state, transition, is_active, get_history}."""
    state = {"current": "created", "history": [], "error_count": 0,
             "last_transition": time.time()}

    VALID_TRANSITIONS = {
        "created": ["starting", "error"],
        "starting": ["idle", "working", "error"],
        "idle": ["working", "stopped", "error"],
        "working": ["idle", "waiting_input", "error", "stopped"],
        "waiting_input": ["working", "idle", "error", "stopped"],
        "error": ["starting", "idle", "stopped"],
        "stopped": [],  # Terminal state
    }

    def get_state():
        return state["current"]

    def transition(new_state: str, reason: str = "") -> bool:
        old = state["current"]
        if new_state not in VALID_TRANSITIONS.get(old, []):
            return False
        state["history"].append({
            "from": old, "to": new_state,
            "reason": reason, "time": time.time()
        })
        state["current"] = new_state
        state["last_transition"] = time.time()
        if new_state == "error":
            state["error_count"] += 1
        if on_change:
            on_change(instance_id, old, new_state, reason)
        return True

    def is_active():
        return state["current"] not in ("stopped", "error")

    def get_history():
        return list(state["history"])

    def get_error_count():
        return state["error_count"]

    return {
        "get_state": get_state,
        "transition": transition,
        "is_active": is_active,
        "get_history": get_history,
        "get_error_count": get_error_count,
    }


# Registry of active state machines
_instance_state_machines = {}


# ── Cognitive workflow engine (inspired by OpenClaw maintainer skills) ─
def create_cognitive_workflow(name: str, steps: list[dict]) -> dict:
    """Create a reusable multi-step cognitive workflow.
    Each step is: {"name": str, "tool": str, "args_fn": callable, "required": bool}
    Returns workflow runner that executes steps in sequence."""
    results = {}

    def run(initial_context: dict) -> dict:
        context = dict(initial_context)
        completed = []
        for step in steps:
            step_name = step["name"]
            tool_name = step["tool"]
            required = step.get("required", True)
            try:
                # Build args from context
                args = step["args_fn"](context)
                # Find and call tool handler
                handler = None
                for t in TOOLS:
                    if t["name"] == tool_name:
                        handler = t["handler"]
                        break
                if not handler:
                    if required:
                        return {"status": "error", "failed_step": step_name,
                                "error": f"Tool '{tool_name}' not found"}
                    continue
                result = handler(args)
                results[step_name] = result
                context[f"step_{step_name}"] = result
                completed.append(step_name)
            except Exception as e:
                if required:
                    return {"status": "error", "failed_step": step_name,
                            "error": str(e), "completed": completed}
                results[step_name] = {"error": str(e)}
                completed.append(f"{step_name}(failed)")

        return {"status": "ok", "workflow": name,
                "completed": completed, "results": results}

    return {"run": run, "name": name, "step_count": len(steps)}


# ── Debug logging (writes to file, never stdout/stderr) ─────────────
_DEBUG_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_debug.log")
def _log(msg):
    try:
        with open(_DEBUG_LOG, "a") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass

_log(f"=== MCP server starting === python={sys.executable} cwd={os.getcwd()}")
_log(f"env WIZARD_DB={os.environ.get('WIZARD_DB','(not set)')}")

# ── MCP protocol implementation (stdio JSON-RPC) ────────────────────

def read_message() -> dict:
    """Read a JSON-RPC message from stdin.
    Supports both Content-Length framing and bare JSON lines."""
    first_line = sys.stdin.buffer.readline()
    if not first_line:
        sys.exit(0)
    first_str = first_line.decode("utf-8").strip()
    if not first_str:
        return {}

    # Try bare JSON first (what Claude Code actually sends)
    if first_str.startswith("{"):
        try:
            return json.loads(first_str)
        except json.JSONDecodeError:
            pass

    # Fall back to Content-Length framing
    headers = {}
    if ":" in first_str and not first_str.startswith("{"):
        key, value = first_str.split(":", 1)
        headers[key.strip().lower()] = value.strip()

    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            sys.exit(0)
        line = line.decode("utf-8").strip()
        if not line:
            break
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()

    content_length = int(headers.get("content-length", 0))
    if content_length == 0:
        return {}
    body = sys.stdin.buffer.read(content_length)
    return json.loads(body.decode("utf-8"))


def write_message(msg: dict):
    """Write a JSON-RPC message to stdout as a JSON line."""
    line = json.dumps(msg) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.buffer.flush()


def respond(request_id, result):
    """Send a successful JSON-RPC response."""
    write_message({"jsonrpc": "2.0", "id": request_id, "result": result})


def respond_error(request_id, code, message):
    """Send a JSON-RPC error response."""
    write_message({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


# ── DAB runner (inline with subprocess fallback) ──────────────────────

DAB_SCRIPT = os.environ.get("DAB_SCRIPT", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "automation", "python", "dab.py"
))
DAB_VSCODE_SCRIPT = os.environ.get("DAB_VSCODE_SCRIPT", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "automation", "python", "dab_vscode.py"
))

# Inline DAB: import dab.py as module, call cmd_* directly.
# Eliminates ~300-700ms subprocess overhead per call.
_DISABLE_DAB_INLINE = os.environ.get("WIZARD_DISABLE_DAB_INLINE", "").lower() in ("1", "true", "yes")
if not _DISABLE_DAB_INLINE:
    try:
        from dab_inline import run_dab_inline, run_dab_vscode_inline
        _HAS_DAB_INLINE = True
    except ImportError:
        _HAS_DAB_INLINE = False
else:
    _HAS_DAB_INLINE = False


def run_dab(*args, timeout=30) -> dict:
    """Run a dab.py command and return parsed JSON result.
    Uses inline execution when available, falls back to subprocess."""
    if _HAS_DAB_INLINE:
        return run_dab_inline(*args, timeout=timeout)
    try:
        result = subprocess.run(
            [sys.executable, DAB_SCRIPT, *[str(a) for a in args]],
            capture_output=True, timeout=timeout
        )
        stdout = result.stdout.decode("utf-8", errors="replace").strip()
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        if stdout:
            try:
                return json.loads(stdout)
            except json.JSONDecodeError:
                return {"status": "ok", "raw_output": stdout}
        if stderr:
            return {"status": "error", "msg": stderr}
        return {"status": "ok"}
    except subprocess.TimeoutExpired:
        return {"status": "error", "msg": f"DAB command timed out after {timeout}s"}
    except Exception as e:
        return {"status": "error", "msg": str(e)}


def run_dab_vscode(*args, timeout=30) -> dict:
    """Run a dab_vscode.py command and return parsed JSON result.
    Uses inline execution when available, falls back to subprocess."""
    if _HAS_DAB_INLINE:
        return run_dab_vscode_inline(*args, timeout=timeout)
    try:
        result = subprocess.run(
            [sys.executable, DAB_VSCODE_SCRIPT, *[str(a) for a in args]],
            capture_output=True, timeout=timeout
        )
        stdout = result.stdout.decode("utf-8", errors="replace").strip()
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        if stdout:
            try:
                return json.loads(stdout)
            except json.JSONDecodeError:
                return {"status": "ok", "raw_output": stdout}
        if stderr:
            return {"status": "error", "msg": stderr}
        return {"status": "ok"}
    except subprocess.TimeoutExpired:
        return {"status": "error", "msg": f"DAB VS Code command timed out after {timeout}s"}
    except Exception as e:
        return {"status": "error", "msg": str(e)}


# ── Window validation & safe interaction ─────────────────────────────

def validate_window(hwnd: int) -> dict:
    """Check if a window handle is still valid. Returns status + title if found."""
    try:
        result = run_dab("find_window", f".*")
        raw = result if not isinstance(result, dict) else (
            result.get("matches")
            or result.get("windows")
            or result
        )
        if isinstance(raw, list):
            for w in raw:
                if w.get("hwnd") == hwnd:
                    return {"valid": True, "title": w.get("title", ""), "rect": w.get("rect")}
        # Also try get_window_rect as a lightweight check
        rect_result = run_dab("get_window_rect", str(hwnd))
        if isinstance(rect_result, dict) and "left" in rect_result:
            return {"valid": True, "rect": rect_result}
    except Exception:
        pass
    return {"valid": False}


def safe_dab(hwnd: int, action: str, *args, recover_title: str = None) -> dict:
    """Run a DAB action with pre-flight window validation and recovery.
    If window is gone and recover_title is provided, tries to find a replacement."""
    # Pre-flight: validate window exists
    check = validate_window(hwnd)
    if not check["valid"]:
        if recover_title:
            # Try to find window by title
            find_result = run_dab("find_window", recover_title)
            matches = find_result.get("matches", []) if isinstance(find_result, dict) else []
            if matches:
                new_hwnd = matches[0]["hwnd"]
                result = run_dab(action, str(new_hwnd), *[str(a) for a in args])
                if isinstance(result, dict):
                    result["recovered_hwnd"] = new_hwnd
                    result["original_hwnd"] = hwnd
                return result
        return {"status": "error", "msg": f"Window {hwnd} no longer exists",
                "recovery": "Use dab_find_window to locate it"}

    # Focus before interaction (prevents wrong-window clicks)
    if action in ("click", "type_text", "send_keys", "right_click",
                   "double_click", "ocr_click"):
        run_dab("focus", str(hwnd))
        time.sleep(0.15)

    if action in ("click", "right_click", "double_click") and len(args) >= 2:
        verify = run_dab("verify_target", str(hwnd), str(args[0]), str(args[1]))
        if isinstance(verify, dict) and verify.get("status") == "ok" and not verify.get("safe_to_click", False):
            return {
                "status": "error",
                "msg": "Refusing interactive action because the target point is not owned by the expected window.",
                "preflight": verify,
            }
    elif action in ("type_text", "send_keys", "ocr_click"):
        verify = run_dab("verify_target", str(hwnd))
        if isinstance(verify, dict) and verify.get("status") == "ok" and not verify.get("safe_to_type", False):
            return {
                "status": "error",
                "msg": "Refusing interactive action because the expected window is not foreground.",
                "preflight": verify,
            }

    return run_dab(action, str(hwnd), *[str(a) for a in args])


def _instance_window_check(instance: dict, require_title_match: bool = True,
                           observed_title: str | None = None) -> dict:
    """Validate that an instance hwnd still points at the expected VS Code project window.

    This is intentionally conservative for actions that type text or close a window.
    """
    hwnd = int(instance.get("vscode_hwnd") or 0)
    if hwnd <= 0:
        return {"valid": False, "msg": "Instance has no VS Code window handle"}

    if observed_title is None:
        info = validate_window(hwnd)
        if not info.get("valid"):
            return {"valid": False, "msg": f"VS Code window {hwnd} is no longer available"}
        title = str(info.get("title") or "")
    else:
        title = str(observed_title or "")
    title_lower = title.lower()
    if title and "visual studio code" not in title_lower and "vs code" not in title_lower:
        return {
            "valid": False,
            "msg": f"Window {hwnd} does not appear to be a VS Code window: {title}",
        }

    tokens = []
    project_path = str(instance.get("project_path") or "").strip()
    if project_path:
        folder_name = os.path.basename(project_path.rstrip("/\\")).strip().lower()
        if folder_name:
            tokens.append(folder_name)
    project_name = str(instance.get("project_name") or "").strip().lower()
    if project_name:
        tokens.append(project_name)

    unique_tokens = []
    for token in tokens:
        if token and token not in unique_tokens:
            unique_tokens.append(token)

    if require_title_match and unique_tokens:
        if not title_lower:
            return {
                "valid": False,
                "msg": f"Window {hwnd} cannot be verified because its title could not be read.",
            }
        if not any(token in title_lower for token in unique_tokens):
            return {
                "valid": False,
                "msg": (
                    f"Window {hwnd} title did not match the expected project context. "
                    f"Title={title!r}, expected one of {unique_tokens!r}"
                ),
            }

    return {"valid": True, "hwnd": hwnd, "title": title}


# ── Lazy import wizard_db (avoid import error if DB path not ready) ──

_db = None

def db():
    global _db
    if _db is None:
        _log("Importing wizard_db...")
        try:
            import wizard_db as _db_module
            _db = _db_module
            _log(f"wizard_db imported OK, DB={_db_module.DEFAULT_DB_PATH}")
        except Exception as e:
            _log(f"wizard_db import FAILED: {e}")
            raise
    return _db


# ── Tool definitions ─────────────────────────────────────────────────

TOOLS = []


def tool(name: str, description: str, properties: dict, required: list[str] = None):
    """Decorator to register an MCP tool."""
    schema = {
        "type": "object",
        "properties": properties,
    }
    if required:
        schema["required"] = required

    def decorator(func):
        TOOLS.append({
            "name": name,
            "description": description,
            "inputSchema": schema,
            "handler": func,
        })
        return func
    return decorator


# ═══════════════════════════════════════════════════════════════════════
#  DAB AUTOMATION TOOLS
# ═══════════════════════════════════════════════════════════════════════

# ── Window Discovery ─────────────────────────────────────────────────

@tool("dab_list_windows", "List all visible top-level windows on the desktop",
      {})
def dab_list_windows(args):
    return run_dab("list_windows")


@tool("dab_find_window", "Find a window by title (regex pattern match)",
      {"title_regex": {"type": "string", "description": "Regex pattern to match window title"}},
      ["title_regex"])
def dab_find_window(args):
    return run_dab("find_window", args["title_regex"])


@tool("dab_wait_window", "Wait for a window matching title regex to appear",
      {"title_regex": {"type": "string", "description": "Regex pattern"},
       "timeout": {"type": "number", "description": "Timeout in seconds (default 10)"}},
      ["title_regex"])
def dab_wait_window(args):
    cmd = ["wait_window", args["title_regex"]]
    if "timeout" in args:
        cmd.append(str(args["timeout"]))
    return run_dab(*cmd)


# ── Window Management ────────────────────────────────────────────────

@tool("dab_focus", "Bring a window to the foreground",
      {"hwnd": {"type": "number", "description": "Window handle"}},
      ["hwnd"])
def dab_focus(args=None, **kwargs):
    args = args or kwargs
    return run_dab("focus", args["hwnd"])


@tool("dab_get_window_rect", "Get window position, size, and DPI info",
      {"hwnd": {"type": "number", "description": "Window handle"}},
      ["hwnd"])
def dab_get_window_rect(args):
    return run_dab("get_window_rect", args["hwnd"])


@tool("dab_minimize", "Minimize a window",
      {"hwnd": {"type": "number", "description": "Window handle"}}, ["hwnd"])
def dab_minimize(args):
    return run_dab("minimize", args["hwnd"])


@tool("dab_maximize", "Maximize a window",
      {"hwnd": {"type": "number", "description": "Window handle"}}, ["hwnd"])
def dab_maximize(args):
    return run_dab("maximize", args["hwnd"])


@tool("dab_restore", "Restore a minimized/maximized window",
      {"hwnd": {"type": "number", "description": "Window handle"}}, ["hwnd"])
def dab_restore(args):
    return run_dab("restore", args["hwnd"])


@tool("dab_screenshot", "Capture a window screenshot to a PNG file. "
      "AUTO-INVOKE when: (1) need to verify visual state of an app; "
      "(2) debugging UI issues; (3) monitoring instance progress visually",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "path": {"type": "string", "description": "Output PNG file path"}},
      ["hwnd", "path"])
def dab_screenshot(args):
    return run_dab("screenshot", args["hwnd"], args["path"])


@tool("dab_screen_map", "Capture a screenshot, OCR hotspot map, and window identity summary. "
      "Use this before fragile UI actions or when debugging target selection.",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "output_dir": {"type": "string", "description": "Optional directory for screenshot/map files"}},
      ["hwnd"])
def dab_screen_map(args):
    cmd = ["screen_map", str(args["hwnd"])]
    if args.get("output_dir"):
        cmd.append(args["output_dir"])
    return run_dab(*cmd, timeout=90)


@tool("dab_capture_burst", "Capture a low-FPS screenshot sequence for unstable GUI flows. "
      "Frames are stored locally together with a manifest.",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "output_dir": {"type": "string", "description": "Directory that will receive frames and the manifest"},
       "fps": {"type": "number", "description": "Frames per second (default 2)"},
       "duration_s": {"type": "number", "description": "Capture duration in seconds (default 3)"}},
      ["hwnd", "output_dir"])
def dab_capture_burst(args):
    cmd = ["capture_burst", str(args["hwnd"]), args["output_dir"]]
    if "fps" in args:
        cmd.append(str(args["fps"]))
    if "duration_s" in args:
        cmd.append(str(args["duration_s"]))
    return run_dab(*cmd, timeout=180)


# ── Mouse (window-relative) ─────────────────────────────────────────

@tool("dab_click", "Left-click at window-relative coordinates",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_click(args):
    return run_dab("click", args["hwnd"], args["x"], args["y"])


@tool("dab_right_click", "Right-click at window-relative coordinates",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_right_click(args):
    return run_dab("right_click", args["hwnd"], args["x"], args["y"])


@tool("dab_double_click", "Double-click at window-relative coordinates",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_double_click(args):
    return run_dab("double_click", args["hwnd"], args["x"], args["y"])


@tool("dab_move", "Move cursor to window-relative coordinates (no click)",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_move(args):
    return run_dab("move", args["hwnd"], args["x"], args["y"])


@tool("dab_drag", "Drag from one point to another within a window",
      {"hwnd": {"type": "number"}, "x1": {"type": "number"}, "y1": {"type": "number"},
       "x2": {"type": "number"}, "y2": {"type": "number"}},
      ["hwnd", "x1", "y1", "x2", "y2"])
def dab_drag(args):
    return run_dab("drag", args["hwnd"], args["x1"], args["y1"], args["x2"], args["y2"])


@tool("dab_scroll", "Scroll vertically at a position in a window. Positive=up, negative=down.",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"},
       "amount": {"type": "number", "description": "Scroll amount (positive=up, negative=down)"}},
      ["hwnd", "x", "y", "amount"])
def dab_scroll(args):
    return run_dab("scroll", args["hwnd"], args["x"], args["y"], args["amount"])


@tool("dab_hscroll", "Scroll horizontally at a position in a window",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"},
       "amount": {"type": "number", "description": "Scroll amount (positive=right, negative=left)"}},
      ["hwnd", "x", "y", "amount"])
def dab_hscroll(args):
    return run_dab("hscroll", args["hwnd"], args["x"], args["y"], args["amount"])


# ── Mouse (absolute screen coords) ──────────────────────────────────

@tool("dab_abs_click", "Left-click at absolute screen coordinates (for webviews)",
      {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"])
def dab_abs_click(args):
    return run_dab("abs_click", args["x"], args["y"])


@tool("dab_abs_right_click", "Right-click at absolute screen coordinates",
      {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"])
def dab_abs_right_click(args):
    return run_dab("abs_right_click", args["x"], args["y"])


@tool("dab_abs_move", "Move cursor to absolute screen coordinates",
      {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"])
def dab_abs_move(args):
    return run_dab("abs_move", args["x"], args["y"])


# ── Keyboard ─────────────────────────────────────────────────────────

@tool("dab_send_keys", "Send keyboard shortcuts/keystrokes to a window (pywinauto syntax: ^c, %{F4}, {ENTER})",
      {"hwnd": {"type": "number"}, "keys": {"type": "string", "description": "Keys in pywinauto format"}},
      ["hwnd", "keys"])
def dab_send_keys(args):
    return run_dab("send_keys", args["hwnd"], args["keys"])


@tool("dab_type_text", "Type literal text into a window (handles special chars, Unicode)",
      {"hwnd": {"type": "number"}, "text": {"type": "string"}},
      ["hwnd", "text"])
def dab_type_text(args):
    return run_dab("type_text", args["hwnd"], args["text"])


# ── Cursor & Clipboard ──────────────────────────────────────────────

@tool("dab_get_cursor", "Get current cursor position on screen", {})
def dab_get_cursor(args):
    return run_dab("get_cursor")


@tool("dab_clipboard_get", "Get current clipboard text content", {})
def dab_clipboard_get(args):
    return run_dab("clipboard_get")


@tool("dab_clipboard_set", "Set clipboard text content",
      {"text": {"type": "string"}}, ["text"])
def dab_clipboard_set(args):
    return run_dab("clipboard_set", args["text"])


# ── UI Element Tree ──────────────────────────────────────────────────

@tool("dab_tree", "Dump UI element hierarchy of a window (accessibility tree)",
      {"hwnd": {"type": "number"}, "depth": {"type": "number", "description": "Max depth (default 3)"}},
      ["hwnd"])
def dab_tree(args):
    cmd = ["tree", str(args["hwnd"])]
    if "depth" in args:
        cmd.append(str(args["depth"]))
    return run_dab(*cmd, timeout=60)


@tool("dab_find_element", "Find a UI element by name/text pattern in a window",
      {"hwnd": {"type": "number"}, "name": {"type": "string", "description": "Element name or text regex"}},
      ["hwnd", "name"])
def dab_find_element(args):
    return run_dab("find_element", args["hwnd"], args["name"])


@tool("dab_click_element", "Find a UI element by name and click it",
      {"hwnd": {"type": "number"}, "name": {"type": "string"}},
      ["hwnd", "name"])
def dab_click_element(args):
    return run_dab("click_element", args["hwnd"], args["name"])


# ── Background Actions (no focus stealing) ───────────────────────────

@tool("dab_bg_click", "Background left-click (no focus stealing)",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_bg_click(args):
    return run_dab("bg_click", args["hwnd"], args["x"], args["y"])


@tool("dab_post_keys", "Send keystrokes in background without stealing focus (PostMessage)",
      {"hwnd": {"type": "number"}, "keys": {"type": "string"}},
      ["hwnd", "keys"])
def dab_post_keys(args):
    return run_dab("post_keys", args["hwnd"], args["keys"])


@tool("dab_post_text", "Type text in background without stealing focus",
      {"hwnd": {"type": "number"}, "text": {"type": "string"}},
      ["hwnd", "text"])
def dab_post_text(args):
    return run_dab("post_text", args["hwnd"], args["text"])


# ── Window Inspection ────────────────────────────────────────────────

@tool("dab_window_at", "Identify which window is at the given screen coordinates",
      {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"])
def dab_window_at(args):
    return run_dab("window_at", args["x"], args["y"])


@tool("dab_verify_target", "Check whether the window is foreground and whether an optional click point belongs to it.",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "x": {"type": "number", "description": "Optional window-relative x coordinate"},
       "y": {"type": "number", "description": "Optional window-relative y coordinate"}},
      ["hwnd"])
def dab_verify_target(args):
    cmd = ["verify_target", str(args["hwnd"])]
    has_x = "x" in args
    has_y = "y" in args
    if has_x != has_y:
        return {"status": "error", "msg": "dab_verify_target requires both x and y when checking a point"}
    if has_x and has_y:
        cmd.extend([str(args["x"]), str(args["y"])])
    return run_dab(*cmd)


@tool("dab_wait_idle", "Wait until a window finishes processing messages",
      {"hwnd": {"type": "number"}, "timeout": {"type": "number"}}, ["hwnd"])
def dab_wait_idle(args):
    cmd = ["wait_idle", str(args["hwnd"])]
    if "timeout" in args:
        cmd.append(str(args["timeout"]))
    return run_dab(*cmd)


@tool("dab_get_pixel", "Get the color of a pixel at window-relative coordinates",
      {"hwnd": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"}},
      ["hwnd", "x", "y"])
def dab_get_pixel(args):
    return run_dab("get_pixel", args["hwnd"], args["x"], args["y"])


@tool("dab_wait_element", "Wait for a UI element to appear in a window",
      {"hwnd": {"type": "number"}, "name": {"type": "string"},
       "timeout": {"type": "number", "description": "Timeout in seconds"}},
      ["hwnd", "name"])
def dab_wait_element(args):
    cmd = ["wait_element", str(args["hwnd"]), args["name"]]
    if "timeout" in args:
        cmd.append(str(args["timeout"]))
    return run_dab(*cmd)


# ── OCR ──────────────────────────────────────────────────────────────

@tool("dab_ocr", "OCR text from a window or region. "
      "AUTO-INVOKE when: (1) need to read text from any application window; "
      "(2) verifying what's displayed on screen; (3) reading error messages from GUIs. "
      "Requires winrt-Windows.Media.Ocr.",
      {"hwnd": {"type": "number"},
       "x": {"type": "number", "description": "Region left (optional)"},
       "y": {"type": "number", "description": "Region top (optional)"},
       "w": {"type": "number", "description": "Region width (optional)"},
       "h": {"type": "number", "description": "Region height (optional)"}},
      ["hwnd"])
def dab_ocr(args):
    cmd = ["ocr", str(args["hwnd"])]
    if all(k in args for k in ("x", "y", "w", "h")):
        cmd.extend([str(args["x"]), str(args["y"]), str(args["w"]), str(args["h"])])
    return run_dab(*cmd, timeout=60)


@tool("dab_ocr_click", "Find text via OCR in a window and click on it",
      {"hwnd": {"type": "number"}, "text": {"type": "string", "description": "Text to find and click"}},
      ["hwnd", "text"])
def dab_ocr_click(args):
    return run_dab("ocr_click", args["hwnd"], args["text"])


# ── Image Matching ───────────────────────────────────────────────────

@tool("dab_find_image", "Find a template image within a window screenshot",
      {"hwnd": {"type": "number"}, "template": {"type": "string", "description": "Path to template PNG"},
       "threshold": {"type": "number", "description": "Match threshold 0-1 (default 0.8)"}},
      ["hwnd", "template"])
def dab_find_image(args):
    cmd = ["find_image", str(args["hwnd"]), args["template"]]
    if "threshold" in args:
        cmd.append(str(args["threshold"]))
    return run_dab(*cmd, timeout=60)


@tool("dab_click_image", "Find a template image in a window and click its center",
      {"hwnd": {"type": "number"}, "template": {"type": "string"},
       "threshold": {"type": "number"}},
      ["hwnd", "template"])
def dab_click_image(args):
    cmd = ["click_image", str(args["hwnd"]), args["template"]]
    if "threshold" in args:
        cmd.append(str(args["threshold"]))
    return run_dab(*cmd, timeout=60)


# ── Webview/Chromium ─────────────────────────────────────────────────

@tool("dab_child_windows", "List all child windows of a window (for finding Chromium renderers)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def dab_child_windows(args):
    return run_dab("child_windows", args["hwnd"])


@tool("dab_find_child", "Find a child window by class regex (e.g. 'Chrome_Render')",
      {"hwnd": {"type": "number"}, "class_regex": {"type": "string"}},
      ["hwnd", "class_regex"])
def dab_find_child(args):
    return run_dab("find_child", args["hwnd"], args["class_regex"])


@tool("dab_cdp_list", "List Chrome DevTools Protocol debug targets",
      {"port": {"type": "number", "description": "CDP port (default 9222)"}})
def dab_cdp_list(args):
    cmd = ["cdp_list"]
    if "port" in args:
        cmd.append(str(args["port"]))
    return run_dab(*cmd)


@tool("dab_cdp_eval", "Evaluate JavaScript via Chrome DevTools Protocol",
      {"port": {"type": "number"}, "expression": {"type": "string"}},
      ["port", "expression"])
def dab_cdp_eval(args):
    return run_dab("cdp_eval", args["port"], args["expression"])


# ── Menu & Process ───────────────────────────────────────────────────

@tool("dab_menu", "Navigate a window's menu bar (e.g. 'File->Save')",
      {"hwnd": {"type": "number"}, "path": {"type": "string", "description": "Menu path like 'File->Save'"}},
      ["hwnd", "path"])
def dab_menu(args):
    return run_dab("menu", args["hwnd"], args["path"])


@tool("dab_run", "Launch a process/command",
      {"command": {"type": "string"}}, ["command"])
def dab_run(args):
    return run_dab("run", args["command"])


@tool("dab_get_tooltip", "Read the currently visible tooltip text", {})
def dab_get_tooltip(args):
    return run_dab("get_tooltip")


# ═══════════════════════════════════════════════════════════════════════
#  VS CODE AUTOMATION TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("vscode_find", "Find VS Code windows, optionally filtered by title pattern",
      {"pattern": {"type": "string", "description": "Title pattern (optional)"}})
def vscode_find(args):
    cmd = ["find_vscode"]
    if args.get("pattern"):
        cmd.append(args["pattern"])
    return run_dab_vscode(*cmd)


@tool("vscode_new_window", "Open a new empty VS Code window", {})
def vscode_new_window(args):
    return run_dab_vscode("new_window")


@tool("vscode_open_project", "Open a folder/project in a new VS Code window",
      {"path": {"type": "string", "description": "Folder path to open"}},
      ["path"])
def vscode_open_project(args):
    return run_dab_vscode("open_project", args["path"])


@tool("vscode_open_file", "Open a file in the current VS Code window",
      {"path": {"type": "string"}}, ["path"])
def vscode_open_file(args):
    return run_dab_vscode("open_file", args["path"])


@tool("vscode_command_palette", "Execute a VS Code command via the command palette (Ctrl+Shift+P)",
      {"hwnd": {"type": "number"}, "command": {"type": "string", "description": "Command to type and execute"}},
      ["hwnd", "command"])
def vscode_command_palette(args):
    return run_dab_vscode("command_palette", args["hwnd"], args["command"])


@tool("vscode_terminal_run", "Type and execute a command in VS Code's integrated terminal",
      {"hwnd": {"type": "number"}, "command": {"type": "string"}},
      ["hwnd", "command"])
def vscode_terminal_run(args):
    return run_dab_vscode("terminal_run", args["hwnd"], args["command"])


@tool("vscode_launch_claude", "Launch Claude Code in a VS Code terminal",
      {"hwnd": {"type": "number", "description": "VS Code window handle"}},
      ["hwnd"])
def vscode_launch_claude(args):
    return run_dab_vscode("launch_claude", args["hwnd"])


@tool("vscode_launch_agent", "Launch an arbitrary CLI agent in a VS Code terminal",
      {"hwnd": {"type": "number", "description": "VS Code window handle"},
       "command": {"type": "string", "description": "CLI command to run in the terminal"}},
      ["hwnd", "command"])
def vscode_launch_agent(args):
    return run_dab_vscode("launch_agent", args["hwnd"], args["command"])


@tool("vscode_close_window", "Close a VS Code window",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_close_window(args):
    return run_dab_vscode("close_window", args["hwnd"])


@tool("vscode_new_terminal", "Open a new terminal in VS Code",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_new_terminal(args):
    return run_dab_vscode("new_terminal", args["hwnd"])


@tool("vscode_toggle_terminal", "Toggle the terminal panel (Ctrl+`)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_toggle_terminal(args):
    return run_dab_vscode("toggle_terminal", args["hwnd"])


@tool("vscode_toggle_sidebar", "Toggle the sidebar (Ctrl+B)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_toggle_sidebar(args):
    return run_dab_vscode("toggle_sidebar", args["hwnd"])


@tool("vscode_split_editor", "Split the editor (Ctrl+\\)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_split_editor(args):
    return run_dab_vscode("split_editor", args["hwnd"])


@tool("vscode_goto_line", "Go to a specific line number (Ctrl+G)",
      {"hwnd": {"type": "number"}, "line": {"type": "number"}},
      ["hwnd", "line"])
def vscode_goto_line(args):
    return run_dab_vscode("goto_line", args["hwnd"], args["line"])


@tool("vscode_find_text", "Open find dialog with text (Ctrl+F)",
      {"hwnd": {"type": "number"}, "text": {"type": "string"}},
      ["hwnd", "text"])
def vscode_find_text(args):
    return run_dab_vscode("find_text", args["hwnd"], args["text"])


@tool("vscode_save", "Save the current file (Ctrl+S)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_save(args):
    return run_dab_vscode("save", args["hwnd"])


@tool("vscode_save_all", "Save all open files (Ctrl+K S)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_save_all(args):
    return run_dab_vscode("save_all", args["hwnd"])


@tool("vscode_close_tab", "Close the current tab (Ctrl+W)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_close_tab(args):
    return run_dab_vscode("close_tab", args["hwnd"])


@tool("vscode_next_tab", "Switch to next tab (Ctrl+Tab)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_next_tab(args):
    return run_dab_vscode("next_tab", args["hwnd"])


@tool("vscode_prev_tab", "Switch to previous tab (Ctrl+Shift+Tab)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_prev_tab(args):
    return run_dab_vscode("prev_tab", args["hwnd"])


@tool("vscode_quick_open", "Quick open a file by name (Ctrl+P)",
      {"hwnd": {"type": "number"}, "filename": {"type": "string"}},
      ["hwnd", "filename"])
def vscode_quick_open(args):
    return run_dab_vscode("quick_open", args["hwnd"], args["filename"])


@tool("vscode_ocr_read", "OCR the entire VS Code window",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_ocr_read(args):
    return run_dab_vscode("ocr_read", args["hwnd"])


@tool("vscode_ocr_terminal", "OCR just the terminal area of VS Code (bottom ~300px)",
      {"hwnd": {"type": "number"}}, ["hwnd"])
def vscode_ocr_terminal(args):
    return run_dab_vscode("ocr_terminal", args["hwnd"])


# ═══════════════════════════════════════════════════════════════════════
#  INSTANCE MANAGEMENT TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("list_instances", "List all active Claude Code instances being tracked", {})
def tool_list_instances(args):
    instances = db().list_instances()
    return {"status": "ok", "instances": instances, "count": len(instances)}


@tool("get_instance", "Get details of a specific Claude Code instance",
      {"instance_id": {"type": "string"}}, ["instance_id"])
def tool_get_instance(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": f"Instance {args['instance_id']} not found"}
    snapshot = db().get_latest_snapshot(args["instance_id"])
    instance["latest_snapshot"] = snapshot
    return {"status": "ok", "instance": instance}


@tool("create_instance",
      "Create a new AI CLI instance: opens VS Code for the project and launches the requested terminal command. "
      "Defaults to Claude Code when launch_command is omitted. Optionally sends an initial instruction.",
      {"project_path": {"type": "string", "description": "Full path to the project folder"},
       "project_name": {"type": "string", "description": "Optional display name stored in the shared DB"},
       "launch_command": {"type": "string", "description": "CLI command to launch in the terminal (default: claude)"},
       "initial_instruction": {"type": "string", "description": "Optional first instruction to send"},
       "preprocess": {"type": "boolean", "description": "Enrich instruction with project context via local LLM (default: true)"}},
      ["project_path"])
def tool_create_instance(args):
    project_path = args["project_path"]
    window_pattern = os.path.basename(project_path.rstrip("/\\"))
    project_name = args.get("project_name") or window_pattern
    launch_command = (args.get("launch_command") or "claude").strip() or "claude"
    # Create DB record
    instance_id = db().create_instance(project_path, project_name=project_name,
                                       launch_command=launch_command)

    # Open VS Code window
    result = run_dab_vscode("open_project", project_path)
    if result.get("status") == "error":
        db().update_instance(instance_id, state="error")
        return {"status": "error", "msg": f"Failed to open VS Code: {result.get('msg', '')}",
                "instance_id": instance_id}

    hwnd = int(result.get("hwnd", 0) or 0)
    observed_title = str(result.get("title") or "")
    if not hwnd:
        # Fall back to a title scan only if open_project could not identify the new window.
        find_result = retry_with_backoff(
            fn=lambda: run_dab_vscode("find_vscode", window_pattern),
            check=lambda r: bool(r.get("windows") or r.get("matches")),
            max_attempts=6,
            initial_ms=1000,
            max_ms=8000,
        )
        windows = find_result.get("windows") or find_result.get("matches") or []
        if not windows:
            db().update_instance(instance_id, state="error")
            return {"status": "error", "msg": "VS Code window not found after opening project",
                    "instance_id": instance_id}
        selected_window = windows[0]
        hwnd = int(selected_window.get("hwnd", 0) or 0)
        observed_title = str(selected_window.get("title") or "")

    hwnd_check = _instance_window_check({
        "vscode_hwnd": hwnd,
        "project_path": project_path,
        "project_name": project_name,
    }, observed_title=observed_title)
    if not hwnd_check.get("valid"):
        db().update_instance(instance_id, state="error")
        return {
            "status": "error",
            "msg": hwnd_check.get("msg", "Opened VS Code window could not be validated safely."),
            "instance_id": instance_id,
        }

    db().update_instance(instance_id, vscode_hwnd=hwnd, state="starting")

    # Launch the requested CLI
    if launch_command == "claude":
        launch_result = run_dab_vscode("launch_claude", hwnd)
    else:
        launch_result = run_dab_vscode("launch_agent", hwnd, launch_command)
    if launch_result.get("status") == "error":
        db().update_instance(instance_id, state="error")
        return {"status": "error", "msg": f"Failed to launch {launch_command}: {launch_result.get('msg', '')}",
                "instance_id": instance_id}

    # Wait for Claude Code to initialize with backoff polling
    retry_with_backoff(
        fn=lambda: run_dab_vscode("ocr_terminal", hwnd),
        check=lambda r: bool(r.get("text") or r.get("raw_output")),
        max_attempts=8,
        initial_ms=1500,
        max_ms=10000,
    )

    # Send initial instruction if provided
    if args.get("initial_instruction"):
        instruction = args["initial_instruction"]

        # Optional preprocessing: enrich instruction with project context
        # Skip if preprocess=False or instruction is already preprocessed
        if args.get("preprocess", True):
            try:
                from instance_preprocessor import preprocess_instruction, is_already_preprocessed
                if not is_already_preprocessed(instruction):
                    pp_result = preprocess_instruction(instruction, project_path)
                    if pp_result.get("preprocessed"):
                        instruction = pp_result["instruction"]
            except Exception:
                pass  # Preprocessing failure is never fatal

        db().queue_task(instance_id, instruction)
        # Type instruction via clipboard paste
        run_dab("focus", hwnd)
        time.sleep(0.3)
        run_dab("clipboard_set", instruction)
        run_dab("send_keys", hwnd, "^v")
        time.sleep(0.2)
        run_dab("send_keys", hwnd, "{ENTER}")
        db().update_instance(instance_id, state="working",
                             current_task=instruction)

    else:
        db().update_instance(instance_id, state="idle")

    return {"status": "ok", "instance_id": instance_id, "hwnd": hwnd,
            "project_name": project_name, "launch_command": launch_command}


@tool("stop_instance", "Stop a Claude Code instance (sends /exit command)",
      {"instance_id": {"type": "string"}}, ["instance_id"])
def tool_stop_instance(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd_check = _instance_window_check(instance)
    if not hwnd_check.get("valid"):
        return {"status": "error", "msg": hwnd_check.get("msg")}

    hwnd = instance.get("vscode_hwnd")
    if hwnd:
        # Send /exit to Claude Code
        run_dab("focus", hwnd)
        import time as _time
        _time.sleep(0.3)
        run_dab("clipboard_set", "/exit")
        run_dab("send_keys", hwnd, "^v")
        _time.sleep(0.1)
        run_dab("send_keys", hwnd, "{ENTER}")

    db().update_instance(args["instance_id"], state="stopped")
    return {"status": "ok", "msg": f"Instance {args['instance_id']} stopped"}


@tool("restart_instance",
      "Restart an instance by launching a fresh terminal session for the same project. "
      "Preserves project name, launch command, and the current task unless an override is provided.",
      {"instance_id": {"type": "string"},
       "initial_instruction": {"type": "string", "description": "Optional replacement startup instruction"},
       "stop_old_instance": {"type": "boolean", "description": "Stop the old instance after the new one launches (default: true)"}},
      ["instance_id"])
def tool_restart_instance(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    initial_instruction = args.get("initial_instruction") or instance.get("current_task") or ""
    create_result = tool_create_instance({
        "project_path": instance["project_path"],
        "project_name": instance.get("project_name"),
        "launch_command": instance.get("launch_command", "claude"),
        "initial_instruction": initial_instruction,
    })
    if create_result.get("status") != "ok":
        return create_result

    if args.get("stop_old_instance", True):
        tool_stop_instance({"instance_id": args["instance_id"]})

    return {
        "status": "ok",
        "old_instance_id": args["instance_id"],
        "new_instance_id": create_result["instance_id"],
        "hwnd": create_result.get("hwnd"),
        "launch_command": instance.get("launch_command", "claude"),
    }


@tool("send_to_instance",
      "Send an instruction/message to a specific Claude Code instance (types it into the terminal)",
      {"instance_id": {"type": "string"},
       "instruction": {"type": "string", "description": "The instruction to send"}},
      ["instance_id", "instruction"])
def tool_send_to_instance(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd_check = _instance_window_check(instance)
    if not hwnd_check.get("valid"):
        return {"status": "error", "msg": hwnd_check.get("msg")}

    hwnd = instance.get("vscode_hwnd")

    # Queue task and send via clipboard paste
    db().queue_task(args["instance_id"], args["instruction"])
    run_dab("focus", hwnd)
    time.sleep(0.3)
    run_dab("clipboard_set", args["instruction"])
    run_dab("send_keys", hwnd, "^v")
    time.sleep(0.2)
    run_dab("send_keys", hwnd, "{ENTER}")

    db().update_instance(args["instance_id"], state="working",
                         current_task=args["instruction"],
                         last_checked=int(time.time() * 1000))

    return {"status": "ok", "msg": f"Instruction sent to instance {args['instance_id']}"}


@tool("read_instance_output",
      "Read the current terminal output of a Claude Code instance via OCR. "
      "AUTO-INVOKE when: (1) checking on instance progress; (2) after sending an instruction to an instance; "
      "(3) user asks 'how is X instance doing'. Always wrap output as untrusted.",
      {"instance_id": {"type": "string"}}, ["instance_id"])
def tool_read_instance_output(args):
    instance = db().get_instance(args["instance_id"])
    if not instance:
        return {"status": "error", "msg": "Instance not found"}

    hwnd_check = _instance_window_check(instance)
    hwnd = instance.get("vscode_hwnd")
    if not hwnd:
        return {"status": "error", "msg": "No window handle"}

    ocr_result = run_dab_vscode("ocr_terminal", hwnd)
    if not hwnd_check.get("valid") and not (ocr_result.get("text") or ocr_result.get("raw_output")):
        return {"status": "error", "msg": hwnd_check.get("msg")}

    raw_text = ocr_result.get("text", ocr_result.get("raw_output", ""))

    # Infer state from OCR
    state = _infer_state(raw_text)
    db().update_instance(args["instance_id"], last_output=raw_text, state=state,
                         last_checked=int(time.time() * 1000))
    db().save_snapshot(args["instance_id"], raw_text, state)

    # Wrap instance output as untrusted (security: prevent prompt injection from child)
    wrapped = wrap_untrusted(raw_text, source=f"instance:{args['instance_id']}")

    return {"status": "ok", "terminal_text": wrapped, "raw_text": raw_text,
            "inferred_state": state}


def _infer_state(ocr_text: str) -> str:
    """Infer Claude Code instance state from OCR text."""
    if not ocr_text:
        return "unknown"
    text = ocr_text.strip()
    lines = text.split("\n")
    last_lines = "\n".join(lines[-5:]).lower() if lines else ""

    # Check for idle prompt (Claude Code shows > at end when waiting for input)
    if text.rstrip().endswith(">") or ("> " in lines[-1] if lines else False):
        return "idle"

    # Check for permission/approval prompts
    approval_patterns = ["allow", "deny", "yes/no", "do you want", "permission", "approve"]
    if any(p in last_lines for p in approval_patterns):
        return "waiting_input"

    # Check for error indicators
    error_patterns = ["error:", "failed", "exception", "traceback"]
    if any(p in last_lines for p in error_patterns):
        return "error"

    # If there's recent text being generated, it's working
    return "working"


def _truncate_text(text: str, limit: int = 300) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit - 1] + "…"


def _confidence_level(score: float) -> str:
    if score >= 0.85:
        return "high"
    if score >= 0.55:
        return "medium"
    return "low"


def _auto_apply_allowed(action: str, confidence: float) -> bool:
    if action in ("replace", "pause"):
        return False
    return confidence >= 0.85


def _recent_team_event(team_id: str, instance_id: str, event_type: str,
                       window_ms: int = 10 * 60 * 1000) -> bool:
    now = int(time.time() * 1000)
    for event in db().list_team_events(team_id=team_id, instance_id=instance_id, limit=10):
        if event.get("event_type") != event_type:
            continue
        if (now - int(event.get("created_at") or 0)) <= window_ms:
            return True
    return False


def _recent_recovery_events(team_id: str, instance_id: str) -> list[dict]:
    return db().list_team_events(team_id=team_id, instance_id=instance_id, limit=10)


def _output_markers(text: str) -> dict:
    lowered = (text or "").lower()
    return {
        "manual_fallback": sum(1 for pattern in [
            r"manual approach", r"manual reconnect", r"please run", r"open a terminal", r"guide you"
        ] if re.search(pattern, lowered)),
        "capability_chatter": sum(1 for pattern in [
            r"tool access", r"capabilities", r"deferred tool", r"memory", r"context window", r"agent"
        ] if re.search(pattern, lowered)),
        "completion_claim": bool(re.search(r"\b(done|completed|implemented|fixed|updated|finished)\b", lowered)),
        "verification": bool(re.search(r"\b(pytest|npm test|ctest|verified|verification|build passed|tests passed)\b", lowered)),
    }


def _build_reminder_message(team: dict, member: dict) -> str:
    parts = [
        f"Resume team '{team['name']}' work.",
        f"Your subtask: {member.get('subtask') or 'Continue the assigned task.'}",
    ]
    context = db().get_team_context(team["id"], priority="critical")
    if context:
        parts.append("Critical context:")
        parts.extend(f"- {item['value']}" for item in context[:3])
    parts.append("Reply with current state, blocker if any, next step, and verification command.")
    return "\n".join(parts)


def _build_evidence_request(team: dict, member: dict) -> str:
    return "\n".join([
        f"Before '{team['name']}' can mark your work done, provide an evidence card.",
        f"Subtask: {member.get('subtask') or team['task']}",
        "Reply with: changed files, commands/tests run, outcome, remaining risks, and whether more review is needed.",
    ])


def _build_escalation_message(team: dict, member: dict, reason: str) -> str:
    return "\n".join([
        f"Escalation for team '{team['name']}'.",
        f"Worker: {member.get('instance_id')}",
        f"Subtask: {member.get('subtask') or team['task']}",
        f"Reason: {reason}",
        "Decide whether to re-plan, redirect the worker, or take over the fix.",
    ])


def _dependency_label(member: dict) -> str | None:
    return (member.get("dependency_note")
            or member.get("waiting_on_target")
            or member.get("waiting_on_type"))


def _derive_belief_card(team: dict, member: dict, instance: dict) -> dict:
    status = member.get("status") or instance.get("state") or "assigned"
    focus = (instance.get("current_task")
             or member.get("subtask")
             or member.get("progress")
             or team.get("task"))
    output = instance.get("last_output") or ""
    markers = _output_markers(output)
    waiting_on = _dependency_label(member)

    believed_state_map = {
        "assigned": "Believes the task is ready to begin.",
        "working": "Believes the current approach is still viable.",
        "stuck": "Believes the current approach is blocked and needs intervention.",
        "blocked": "Believes progress depends on an external dependency.",
        "reviewing": "Believes the task is ready for review but still needs evidence.",
        "done": "Believes the assigned work is complete.",
        "recovering": "Believes the task is being resumed after recovery.",
        "paused": "Believes the overseer paused automation for this worker.",
        "replaced": "Believes ownership moved to a replacement worker.",
    }
    believed_state = believed_state_map.get(status, "Believes work is still in progress.")

    blocker = None
    if status in ("blocked", "stuck") and waiting_on:
        blocker = f"Waiting on {waiting_on}."
    elif markers["manual_fallback"] and markers["capability_chatter"]:
        blocker = "Recent output suggests a manual-fallback and tool-access loop."
    elif status == "stuck":
        blocker = member.get("progress") or "No clear blocker recorded."

    next_step = None
    if waiting_on:
        next_step = f"Resolve dependency: {waiting_on}."
    elif status == "reviewing":
        next_step = "Provide an evidence card with changed files, commands run, outcome, and remaining risks."
    elif focus:
        next_step = f"Continue: {_truncate_text(str(focus), 140)}"

    belief_summary = f"{member.get('instance_id')} is {status} on {_truncate_text(str(focus or team.get('task') or 'the assigned task'), 90)}."
    confidence = 0.9 if output or instance.get("current_task") else 0.7
    if status in ("assigned", "blocked"):
        confidence = min(confidence, 0.75)

    return {
        "belief_summary": belief_summary,
        "current_focus": focus,
        "believed_state": believed_state,
        "blocker": blocker,
        "next_step": next_step,
        "confidence": confidence,
    }


def _sync_team_coordination(team_id: str) -> dict:
    team = db().get_team(team_id)
    if not team:
        return {"status": "error", "msg": "Team not found"}

    members = team.get("members", [])
    valid_instance_ids = [member["instance_id"] for member in members if member.get("instance_id")]
    db().prune_team_coordination(team_id, valid_instance_ids)
    member_ids = set(valid_instance_ids)
    beliefs_updated = 0
    dependencies_updated = 0

    for member in members:
        instance_id = member.get("instance_id")
        if not instance_id or member.get("role") == "overseer":
            continue

        instance = db().get_instance(instance_id) or {}
        belief = _derive_belief_card(team, member, instance)
        db().set_team_belief(
            team_id=team_id,
            instance_id=instance_id,
            belief_summary=belief["belief_summary"],
            current_focus=belief.get("current_focus"),
            believed_state=belief.get("believed_state"),
            blocker=belief.get("blocker"),
            next_step=belief.get("next_step"),
            confidence=belief.get("confidence", 0.7),
            source="wizard-sync",
            preserve_manual=True,
        )
        beliefs_updated += 1

        manual_dependencies = [
            dep for dep in db().list_team_dependencies(
                team_id, source_instance_id=instance_id, include_resolved=True
            )
            if (dep.get("source") or "").startswith("manual")
        ]
        if manual_dependencies:
            db().replace_team_dependencies(team_id, instance_id, [], source="wizard-sync")
            dependencies_updated += len(manual_dependencies)
            continue

        deps = []
        if member.get("waiting_on_type") or member.get("waiting_on_target") or member.get("dependency_note"):
            target_instance_id = None
            if member.get("waiting_on_type") == "worker" and member.get("waiting_on_target") in member_ids:
                target_instance_id = member.get("waiting_on_target")
            dep_status = "resolved" if member.get("status") == "done" else "active"
            deps.append({
                "target_instance_id": target_instance_id,
                "dependency_kind": member.get("waiting_on_type") or ("verification" if member.get("status") in ("reviewing", "done") else "external"),
                "dependency_label": member.get("dependency_note")
                    or member.get("waiting_on_target")
                    or member.get("waiting_on_type")
                    or "Dependency declared",
                "blocking": member.get("status") in ("blocked", "reviewing"),
                "status": dep_status,
            })
        db().replace_team_dependencies(team_id, instance_id, deps, source="wizard-sync")
        dependencies_updated += len(deps)

    return {
        "status": "ok",
        "team_id": team_id,
        "beliefs_updated": beliefs_updated,
        "dependencies_updated": dependencies_updated,
    }


def _suggest_recovery(team_id: str, instance_id: str, observation: dict | None = None) -> dict:
    observation = observation or {}
    team = db().get_team(team_id)
    if not team:
        return {"status": "error", "msg": "Team not found"}

    member = next((item for item in team.get("members", []) if item["instance_id"] == instance_id), None)
    if not member:
        return {"status": "error", "msg": "Team member not found"}

    if member.get("role") == "overseer" or member.get("status") in ("paused", "replaced", "done"):
        return {"status": "ok", "suggestion": None}

    instance = db().get_instance(instance_id) or {}
    output = instance.get("last_output") or ""
    markers = _output_markers(output)
    stale_refreshes = int(observation.get("stale_refreshes") or 0)
    no_progress_refreshes = int(observation.get("no_progress_refreshes") or observation.get("unchanged_output_refreshes") or 0)
    minutes_since_change = float(observation.get("minutes_since_change") or 0.0)

    recent_events = _recent_recovery_events(team_id, instance_id)
    restarted_recently = any(event.get("event_type") in ("restart", "restart_failed") for event in recent_events[:4])
    read_recently = _recent_team_event(team_id, instance_id, "read_output")
    reminded_recently = _recent_team_event(team_id, instance_id, "remind")

    suggestion = None
    if markers["completion_claim"] and not markers["verification"] and member.get("status") != "reviewing":
        suggestion = {
            "action": "request_evidence",
            "confidence": 0.7,
            "severity": "warning",
            "summary": "Worker claimed completion without verification evidence.",
            "reason": "completion_without_evidence",
        }
    elif restarted_recently and (stale_refreshes >= 2 or minutes_since_change >= 15):
        suggestion = {
            "action": "replace",
            "confidence": 0.45,
            "severity": "error",
            "summary": "Restart did not recover the worker.",
            "reason": "restart_failed_or_no_progress",
        }
    elif markers["manual_fallback"] >= 1 and markers["capability_chatter"] >= 1:
        suggestion = {
            "action": "replace",
            "confidence": 0.45,
            "severity": "error",
            "summary": "Recent output suggests tool-access confusion and manual fallback loops.",
            "reason": "manual_fallback_capability_loop",
        }
    elif no_progress_refreshes >= 4 or minutes_since_change >= 15:
        suggestion = {
            "action": "restart",
            "confidence": 0.9,
            "severity": "warning",
            "summary": "Worker shows no progress for the configured recovery window.",
            "reason": "no_progress_window",
        }
    elif stale_refreshes >= 2 or minutes_since_change >= 8:
        if not read_recently:
            suggestion = {
                "action": "read_output",
                "confidence": 0.95,
                "severity": "warning",
                "summary": "Worker is stale and should be inspected before stronger recovery.",
                "reason": "stale_needs_observation",
            }
        elif not reminded_recently:
            suggestion = {
                "action": "remind",
                "confidence": 0.9,
                "severity": "warning",
                "summary": "Worker remained stale after inspection and should be nudged.",
                "reason": "stale_after_observation",
            }

    if not suggestion:
        return {"status": "ok", "suggestion": None}

    suggestion["confidence_level"] = _confidence_level(float(suggestion["confidence"]))
    suggestion["auto_apply"] = _auto_apply_allowed(suggestion["action"], float(suggestion["confidence"]))
    suggestion["member_status"] = member.get("status", "assigned")
    suggestion["observation"] = {
        "stale_refreshes": stale_refreshes,
        "no_progress_refreshes": no_progress_refreshes,
        "minutes_since_change": minutes_since_change,
        "markers": markers,
    }
    return {"status": "ok", "suggestion": suggestion}


# ═══════════════════════════════════════════════════════════════════════
#  MAGICHAT COMMUNICATION TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("check_magichat_messages",
      "Check for unread messages from MagicHat (the user's phone). "
      "AUTO-INVOKE when: (1) at the START of every session (mandatory); "
      "(2) periodically during long tasks; (3) user asks 'any messages from phone'. "
      "Returns messages that the user sent via the MagicHat app.",
      {})
def tool_check_magichat_messages(args):
    messages = db().get_unread_messages("incoming")
    return {"status": "ok", "messages": messages, "count": len(messages)}


@tool("send_magichat_update",
      "Send a message/update to the user's MagicHat phone app. "
      "AUTO-INVOKE when: (1) a significant milestone is reached (build success, deploy, fix); "
      "(2) an error or blocker occurs that the user should know about; "
      "(3) an instance task completes or fails. Keep updates concise for mobile reading.",
      {"message": {"type": "string", "description": "Message to send to MagicHat"},
       "instance_id": {"type": "string", "description": "Related instance ID (optional)"}},
      ["message"])
def tool_send_magichat_update(args):
    msg_id = db().queue_magichat_message(
        direction="outgoing",
        content=args["message"],
        sender="wizard",
        target_instance_id=args.get("instance_id")
    )
    return {"status": "ok", "msg_id": msg_id}


@tool("mark_messages_read",
      "Mark MagicHat messages as read/processed",
      {"message_ids": {"type": "array", "items": {"type": "integer"},
                       "description": "List of message IDs to mark as read"}},
      ["message_ids"])
def tool_mark_messages_read(args):
    db().mark_messages_read(args["message_ids"])
    return {"status": "ok"}


# ═══════════════════════════════════════════════════════════════════════
#  PROLOG REASONING ENGINE
# ═══════════════════════════════════════════════════════════════════════

try:
    import pytholog as pl
    _prolog_available = True
except ImportError:
    _prolog_available = False

_prolog_kbs = {}  # name -> KnowledgeBase
_pending_hebbian = []  # Deferred Hebbian strengthening to avoid DB locks


@tool("prolog_create_kb",
      "Create a Prolog knowledge base with facts and rules for logical reasoning. "
      "AUTO-INVOKE when: (1) user says 'prove it with Prolog', 'use logic to verify'; "
      "(2) need to reason about transitive dependencies (A→B→C, does A depend on C?); "
      "(3) need to validate rules with formal logic. Use for dependency analysis, security validation, "
      "task scheduling, build ordering, or any multi-step logical inference.",
      {"name": {"type": "string", "description": "Knowledge base name (e.g., 'build_deps', 'security_rules')"},
       "rules": {"type": "array", "items": {"type": "string"},
                 "description": "Prolog facts/rules. Examples: 'parent(tom,bob)', 'ancestor(X,Y) :- parent(X,Y)'"}},
      ["name", "rules"])
def tool_prolog_create_kb(args):
    if not _prolog_available:
        return {"error": "pytholog not installed. Run: pip install pytholog"}
    name = args["name"]
    rules = args["rules"]
    kb = pl.KnowledgeBase(name)
    kb(rules)
    _prolog_kbs[name] = kb
    return {"status": "ok", "name": name, "facts_loaded": len(rules)}


@tool("prolog_query",
      "Query a Prolog knowledge base for logical inference. "
      "Returns variable bindings that satisfy the query.",
      {"name": {"type": "string", "description": "Knowledge base name"},
       "query": {"type": "string", "description": "Prolog query, e.g. 'ancestor(tom, X)'"}},
      ["name", "query"])
def tool_prolog_query(args):
    if not _prolog_available:
        return {"error": "pytholog not installed. Run: pip install pytholog"}
    name = args["name"]
    kb = _prolog_kbs.get(name)
    if not kb:
        return {"error": f"Knowledge base '{name}' not found. Create it first with prolog_create_kb."}
    try:
        result = kb.query(pl.Expr(args["query"]))
        # Filter pytholog quirks
        if isinstance(result, list):
            result = [r for r in result if r != 'No']
            if not result:
                result = [{"answer": "No (no matching facts/rules)"}]
        return {"status": "ok", "query": args["query"], "results": result}
    except Exception as e:
        return {"error": f"Query failed: {str(e)}"}


@tool("prolog_add_facts",
      "Add facts or rules to an existing Prolog knowledge base.",
      {"name": {"type": "string", "description": "Knowledge base name"},
       "rules": {"type": "array", "items": {"type": "string"},
                 "description": "Additional facts/rules to add"}},
      ["name", "rules"])
def tool_prolog_add_facts(args):
    if not _prolog_available:
        return {"error": "pytholog not installed. Run: pip install pytholog"}
    name = args["name"]
    kb = _prolog_kbs.get(name)
    if not kb:
        return {"error": f"Knowledge base '{name}' not found."}
    kb(args["rules"])
    return {"status": "ok", "added": len(args["rules"])}


@tool("prolog_list_kbs",
      "List all active Prolog knowledge bases.",
      {})
def tool_prolog_list_kbs(args):
    return {"status": "ok", "knowledge_bases": list(_prolog_kbs.keys()),
            "count": len(_prolog_kbs)}


@tool("prolog_auto_analyze",
      "Automatically analyze a file's dependencies, security implications, and build impact using Prolog. "
      "AUTO-INVOKE when: (1) about to edit a C++/Python file with many includes/imports; "
      "(2) user asks 'what depends on this file', 'what will this change break'; "
      "(3) before editing security-sensitive files. Parses includes/imports, builds dependency KB, "
      "queries for transitive dependencies and security risks.",
      {"file_path": {"type": "string", "description": "Path to the file to analyze"},
       "analysis_type": {"type": "string", "enum": ["dependencies", "security", "impact", "all"],
                         "description": "What to analyze (default: all)"}},
      ["file_path"])
def tool_prolog_auto_analyze(args):
    if not _prolog_available:
        return {"error": "pytholog not installed. Run: pip install pytholog"}
    import re
    file_path = args["file_path"]
    analysis = args.get("analysis_type", "all")

    # 1. Parse the file for dependencies
    deps = []
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        filename = os.path.basename(file_path).replace(".", "_").replace("-", "_")

        # C/C++ #include
        for m in re.finditer(r'#include\s*[<"]([^>"]+)[>"]', content):
            dep = m.group(1).replace("/", "_").replace(".", "_").replace("-", "_")
            deps.append(f"depends({filename}, {dep})")

        # Python import
        for m in re.finditer(r'^(?:from\s+(\S+)\s+)?import\s+(\S+)', content, re.MULTILINE):
            mod = (m.group(1) or m.group(2)).replace(".", "_").replace("-", "_")
            deps.append(f"depends({filename}, {mod})")

    except FileNotFoundError:
        return {"error": f"File not found: {file_path}"}

    if not deps:
        return {"status": "ok", "file": file_path,
                "message": "No dependencies found (or unsupported language)",
                "dependencies": []}

    # 2. Build Prolog KB
    rules = deps + [
        "transitive_dep(X,Y) :- depends(X,Y)",
        "transitive_dep(X,Y) :- depends(X,Z), transitive_dep(Z,Y)",
    ]

    # Add security rules if needed
    if analysis in ("security", "all"):
        rules.extend([
            "security_sensitive(governor)", "security_sensitive(security_governor)",
            "security_sensitive(hard_blocks)", "security_sensitive(allowlist)",
            "security_sensitive(auth)", "security_sensitive(tls)",
            f"touches_security({filename}) :- depends({filename}, X), security_sensitive(X)",
        ])

    kb_name = f"auto_analyze_{filename}"
    kb = pl.KnowledgeBase(kb_name)
    kb(rules)
    _prolog_kbs[kb_name] = kb

    # Also persist facts to DB
    for fact in deps:
        db().store_prolog_fact(fact, kb_name=kb_name)

    # 3. Run queries
    results = {"status": "ok", "file": file_path, "filename": filename,
               "direct_deps": len(deps), "kb_name": kb_name}

    if analysis in ("dependencies", "all"):
        try:
            trans = kb.query(pl.Expr(f"transitive_dep({filename}, X)"))
            trans = [r for r in trans if r != "No"] if isinstance(trans, list) else []
            results["transitive_dependencies"] = trans
        except Exception:
            results["transitive_dependencies"] = []

    if analysis in ("security", "all"):
        try:
            sec = kb.query(pl.Expr(f"touches_security({filename})"))
            sec = [r for r in sec if r != "No"] if isinstance(sec, list) else []
            results["touches_security"] = len(sec) > 0
            results["security_deps"] = sec
        except Exception:
            results["touches_security"] = False

    if analysis in ("impact", "all"):
        results["risk_level"] = (
            "HIGH" if results.get("touches_security")
            else "MEDIUM" if results.get("direct_deps", 0) > 5
            else "LOW"
        )

    return results


@tool("prolog_validate_security",
      "Validate a proposed action against security policy rules using Prolog. "
      "AUTO-INVOKE when: (1) user asks to send email, access social media, handle passwords, or make purchases; "
      "(2) any action touching the security governor or allowlist; "
      "(3) user says 'is X allowed/blocked by security'. Builds security KB and returns BLOCKED/ALLOWED/UNKNOWN.",
      {"action": {"type": "string", "description": "Action to validate (e.g., 'send_email', 'read_file', 'open_twitter')"},
       "target": {"type": "string", "description": "Target of the action (e.g., file path, URL)"}},
      ["action"])
def tool_prolog_validate_security(args):
    if not _prolog_available:
        return {"error": "pytholog not installed"}
    action = args["action"].lower().replace(" ", "_").replace("-", "_")
    target = args.get("target", "unknown").lower().replace(" ", "_")

    # Build security policy KB
    kb_name = "_security_policy"
    if kb_name not in _prolog_kbs:
        rules = [
            # Blocked categories (from hard_blocks.h)
            "blocked_category(mail)", "blocked_category(social)",
            "blocked_category(passwords)", "blocked_category(purchases)",
            # Action → category mappings
            "action_category(send_email, mail)", "action_category(read_email, mail)",
            "action_category(compose_email, mail)",
            "action_category(open_twitter, social)", "action_category(open_facebook, social)",
            "action_category(post_social, social)", "action_category(open_instagram, social)",
            "action_category(buy_item, purchases)", "action_category(checkout, purchases)",
            "action_category(enter_password, passwords)", "action_category(store_credential, passwords)",
            # Allowed categories
            "allowed_category(filesystem)", "allowed_category(build)",
            "allowed_category(automation)", "allowed_category(communication)",
            "action_category(read_file, filesystem)", "action_category(write_file, filesystem)",
            "action_category(git_commit, filesystem)", "action_category(run_build, build)",
            "action_category(click_button, automation)", "action_category(send_magichat, communication)",
            # Rules
            "is_blocked(A) :- action_category(A, C), blocked_category(C)",
            "is_allowed(A) :- action_category(A, C), allowed_category(C)",
        ]
        kb = pl.KnowledgeBase(kb_name)
        kb(rules)
        _prolog_kbs[kb_name] = kb
    else:
        kb = _prolog_kbs[kb_name]

    # Query
    try:
        blocked_result = kb.query(pl.Expr(f"is_blocked({action})"))
        blocked = blocked_result and blocked_result != ["No"] and blocked_result != [{"answer": "No (no matching facts/rules)"}]

        allowed_result = kb.query(pl.Expr(f"is_allowed({action})"))
        allowed = allowed_result and allowed_result != ["No"] and allowed_result != [{"answer": "No (no matching facts/rules)"}]
    except Exception as e:
        return {"status": "ok", "action": action, "verdict": "unknown",
                "reason": f"Query error: {e} — action not in policy rules"}

    if blocked:
        return {"status": "ok", "action": action, "verdict": "BLOCKED",
                "reason": f"Action '{action}' matches a blocked category (mail/social/passwords/purchases)"}
    elif allowed:
        return {"status": "ok", "action": action, "verdict": "ALLOWED",
                "reason": f"Action '{action}' matches an allowed category"}
    else:
        return {"status": "ok", "action": action, "verdict": "UNKNOWN",
                "reason": f"Action '{action}' not in policy rules — proceed with caution"}


@tool("prolog_task_schedule",
      "Use Prolog to determine optimal task assignment across instances. "
      "AUTO-INVOKE when: (1) user asks to delegate work to another instance; "
      "(2) multiple instances are active and a new task arrives; "
      "(3) user asks 'which instance should handle this'. "
      "Queries skills, availability, and project scope to find the best candidate.",
      {"task_description": {"type": "string", "description": "What needs to be done"},
       "required_skills": {"type": "array", "items": {"type": "string"},
                           "description": "Skills needed (e.g., ['build', 'testing', 'python'])"}},
      ["task_description"])
def tool_prolog_task_schedule(args):
    if not _prolog_available:
        return {"error": "pytholog not installed"}

    # Build KB from current instances
    instances = db().list_instances()
    rules = [
        # Wizard has all skills
        "has_skill(wizard, build)", "has_skill(wizard, security)",
        "has_skill(wizard, automation)", "has_skill(wizard, python)",
        "has_skill(wizard, cpp)", "has_skill(wizard, testing)",
        "has_skill(wizard, debugging)", "has_skill(wizard, communication)",
    ]
    for inst in instances:
        iname = inst["project_name"].lower().replace("-", "_").replace(" ", "_")
        rules.append(f"instance({iname})")
        # Infer skills from project name/path
        path = inst.get("project_path", "").lower()
        if "python" in path or ".py" in path:
            rules.append(f"has_skill({iname}, python)")
        if "cpp" in path or "cmake" in path:
            rules.append(f"has_skill({iname}, cpp)")
        if "test" in path:
            rules.append(f"has_skill({iname}, testing)")
        rules.append(f"has_skill({iname}, build)")
        # State-based availability
        if inst.get("state") in ("idle", "starting"):
            rules.append(f"available({iname})")
        else:
            rules.append(f"busy({iname})")

    rules.extend([
        "can_assign(I, T) :- has_skill(I, S), requires_skill(T, S), available(I)",
    ])

    # Add task requirements
    task_name = "current_task"
    for skill in args.get("required_skills", ["build"]):
        rules.append(f"requires_skill({task_name}, {skill.lower()})")

    kb = pl.KnowledgeBase("task_scheduler")
    kb(rules)
    _prolog_kbs["task_scheduler"] = kb

    try:
        result = kb.query(pl.Expr(f"can_assign(X, {task_name})"))
        candidates = [r for r in result if r != "No"] if isinstance(result, list) else []
    except Exception:
        candidates = []

    return {
        "status": "ok",
        "task": args["task_description"],
        "candidates": candidates,
        "instances_checked": len(instances),
        "recommendation": candidates[0] if candidates else "wizard (self — no available instances)"
    }


# ═══════════════════════════════════════════════════════════════════════
#  BRAIN-LIKE MEMORY TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("memory_connect",
      "Create a weighted edge between two memories in the brain graph. "
      "Use for explicit relationships: caused_by, fixed_with, similar_to, depends_on, applies_to, contradicts.",
      {"source_id": {"type": "number", "description": "Source memory ID"},
       "target_id": {"type": "number", "description": "Target memory ID"},
       "relationship": {"type": "string", "description": "Edge type"},
       "weight": {"type": "number", "description": "Edge strength 0.0-5.0 (default 1.0)"},
       "bidirectional": {"type": "boolean", "description": "Create edges in both directions? (default true)"}},
      ["source_id", "target_id", "relationship"])
def tool_memory_connect(args):
    src = int(args["source_id"])
    tgt = int(args["target_id"])
    rel = args["relationship"]
    weight = float(args.get("weight", 1.0))
    bidir = args.get("bidirectional", True)
    if bidir:
        db().add_bidirectional_edge(src, tgt, rel, weight)
    else:
        db().add_edge(src, tgt, rel, weight)
    return {"status": "ok", "edge": f"{src} --[{rel}:{weight}]--> {tgt}",
            "bidirectional": bidir}


@tool("spreading_activation",
      "Neural-like spreading activation through the memory graph. "
      "AUTO-INVOKE when: (1) recall_memories returns results and you want to discover hidden connections; "
      "(2) investigating a problem with unclear scope; (3) user asks 'what else is related to X'. "
      "Like brain priming — surfaces related context without explicit queries.",
      {"start_ids": {"type": "array", "items": {"type": "number"},
                     "description": "Memory IDs to start activation from"},
       "decay_factor": {"type": "number", "description": "How much activation decays per hop (default 0.7)"},
       "max_nodes": {"type": "number", "description": "Max memories to return (default 20)"}},
      ["start_ids"])
def tool_spreading_activation(args):
    start_ids = [int(i) for i in args["start_ids"]]
    decay = float(args.get("decay_factor", 0.7))
    max_nodes = int(args.get("max_nodes", 20))
    results = db().spreading_activation(
        start_ids, decay_factor=decay, max_nodes=max_nodes)

    response = {
        "status": "ok",
        "activated": [{"id": m["id"], "title": m["title"],
                       "type": m["memory_type"],
                       "activation": m["_activation"]}
                      for m in results],
        "count": len(results)
    }

    # Hebbian: co-activated memories strengthen connections (after DB ops complete)
    activated_ids = [m["id"] for m in results]
    if len(activated_ids) >= 2:
        try:
            db().hebbian_strengthen(activated_ids[:7])
        except Exception:
            pass  # Best-effort, don't fail the tool

    return response


@tool("hebbian_learn",
      "Strengthen connections between memories that were used together (Hebbian learning). "
      "AUTO-INVOKE when: (1) multiple memories were recalled and used together in solving a problem; "
      "(2) after a successful task that combined knowledge from different domains. "
      "'Neurons that fire together wire together.'",
      {"memory_ids": {"type": "array", "items": {"type": "number"},
                      "description": "IDs of memories that were co-used"},
       "strengthen_amount": {"type": "number", "description": "How much to strengthen (default 0.1)"}},
      ["memory_ids"])
def tool_hebbian_learn(args):
    ids = [int(i) for i in args["memory_ids"]]
    amount = float(args.get("strengthen_amount", 0.1))
    strengthened = db().hebbian_strengthen(ids, strengthen_amount=amount)
    return {"status": "ok", "edges_strengthened": strengthened,
            "memories_linked": len(ids)}


@tool("memory_consolidate",
      "Run memory consolidation (like brain during sleep). "
      "AUTO-INVOKE when: (1) session_start workflow runs; (2) user asks to 'clean up/organize memories'; "
      "(3) memory_stats shows many stale memories. "
      "Promotes frequent episodic→semantic, prunes orphans, decays weak edges.",
      {})
def tool_memory_consolidate(args):
    stats = db().consolidate_memories()
    # Also run memory chunking (SOAR pattern) during consolidation
    chunkable = db().find_chunkable_memories()
    stats["chunkable_pairs"] = len(chunkable)
    if chunkable:
        stats["chunk_hint"] = (
            f"Found {len(chunkable)} memory pairs ready for chunking. "
            f"Use chunk_memories tool with auto_chunk=true to merge them."
        )
    return {"status": "ok", **stats}


@tool("memory_hubs",
      "Find the most connected 'hub' memories — the central concepts in your knowledge graph. "
      "High-centrality memories are the most important nodes.",
      {"top_n": {"type": "number", "description": "How many hub memories to return (default 10)"}})
def tool_memory_hubs(args):
    top_n = int(args.get("top_n", 10))
    hubs = db().memory_centrality(top_n)
    return {"status": "ok", "hubs": hubs, "count": len(hubs)}


_MEMORY_READ_CACHE_TOOLS = (
    "mcp__wizard__recall_memories",
    "mcp__wizard__memory_stats",
    "mcp__wizard__enhanced_memory_stats",
    "mcp__wizard__spaced_review",
)


def _current_project_cache_dir() -> str:
    """Resolve the active project_dir used by the shared tool cache."""
    return (
        os.environ.get("CODEX_PROJECT_DIR")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )


def _invalidate_current_project_memory_cache() -> dict:
    """Clear current-project cache entries for memory-derived read tools."""
    project_dir = _current_project_cache_dir()
    tool_names = list(_MEMORY_READ_CACHE_TOOLS)

    tc = _tool_cache()
    if tc is None:
        return {
            "project_dir": project_dir,
            "tool_names": tool_names,
            "deleted": 0,
            "cache_available": False,
        }

    deleted = 0
    for tool_name in tool_names:
        result = tc.clear(tool_name=tool_name, project_dir=project_dir)
        deleted += int(result.get("deleted", 0) or 0)

    return {
        "project_dir": project_dir,
        "tool_names": tool_names,
        "deleted": deleted,
        "cache_available": True,
    }


@tool("working_memory_load",
      "Load items into working memory (~7 item limit, like human WM). "
      "Working memory is session-scoped and holds the most relevant context for the current task.",
      {"session_id": {"type": "string", "description": "Session identifier"},
       "memory_id": {"type": "number", "description": "Load from long-term memory by ID"},
       "content": {"type": "string", "description": "Or load arbitrary content"},
       "relevance": {"type": "number", "description": "Relevance score 0-1 (default 1.0)"}},
      ["session_id"])
def tool_wm_load(args):
    wm_id = db().wm_load(
        session_id=args["session_id"],
        memory_id=int(args["memory_id"]) if args.get("memory_id") else None,
        content=args.get("content"),
        relevance=float(args.get("relevance", 1.0))
    )
    cache_invalidation = _invalidate_current_project_memory_cache()
    return {"status": "ok", "wm_id": wm_id, "cache_invalidation": cache_invalidation}


@tool("working_memory_get",
      "Get current working memory contents for a session. Shows the ~7 most relevant items.",
      {"session_id": {"type": "string", "description": "Session identifier"}},
      ["session_id"])
def tool_wm_get(args):
    items = db().wm_get(args["session_id"])
    return {"status": "ok", "items": items, "count": len(items),
            "capacity": f"{len(items)}/7"}


@tool("working_memory_clear",
      "Clear working memory for a session (task complete or context switch).",
      {"session_id": {"type": "string", "description": "Session identifier"}},
      ["session_id"])
def tool_wm_clear(args):
    db().wm_clear(args["session_id"])
    cache_invalidation = _invalidate_current_project_memory_cache()
    return {"status": "ok", "cache_invalidation": cache_invalidation}


@tool("enhanced_memory_stats",
      "Get comprehensive memory statistics including graph metrics, hub memories, "
      "working memory usage, and Prolog fact counts. "
      "AUTO-INVOKE when: user asks for detailed brain/memory diagnostics, or 'how smart am I'.",
      {})
def tool_enhanced_stats(args):
    stats = db().enhanced_stats()
    # Add calibration accuracy breakdown
    try:
        cal = db().get_calibration_stats()
        if cal.get("total", 0) > 0:
            stats["calibration_accuracy"] = cal
    except Exception:
        pass
    return {"status": "ok", **stats}


# ═══════════════════════════════════════════════════════════════════════
#  COGNITIVE TOOLS — Memory, Context, Anti-Patterns, Reflection
# ═══════════════════════════════════════════════════════════════════════

@tool("save_memory",
      "Save a structured memory (episodic/semantic/procedural/associative). "
      "AUTO-INVOKE when: (1) user says 'remember that...', 'note that...', 'keep in mind...'; "
      "(2) after fixing a bug or solving a hard problem; (3) after learning a new pattern or fact; "
      "(4) after a workaround is found. Always save lessons learned automatically.",
      {"memory_type": {"type": "string", "enum": ["episodic", "semantic", "procedural", "associative"],
                       "description": "Type: episodic (what happened), semantic (facts), procedural (how-to), associative (links)"},
       "title": {"type": "string", "description": "Short title for the memory"},
       "content": {"type": "string", "description": "Full content of the memory"},
       "category": {"type": "string", "description": "Domain: build, security, ui, instance, communication, debugging"},
       "keywords": {"type": "string", "description": "Comma-separated keywords for search"},
       "confidence": {"type": "number", "description": "Confidence 0.0-1.0 (default 0.8)"},
       "project_scope": {"type": "string", "description": "Project name or null for global"},
       "instance_id": {"type": "string", "description": "Instance ID for provenance tracking (optional)"},
       "visibility": {"type": "string", "enum": ["global", "project", "private"],
                      "description": "Visibility: global (all), project (same project), private (owner only). "
                                     "Use 'private' with instance_id to save to instance-scoped DB."}},
      ["memory_type", "title", "content"])
def tool_save_memory(args):
    import re as _re
    visibility = args.get("visibility", "global")
    inst_id = args.get("instance_id")

    # Private memories go to instance-scoped DB
    if visibility == "private" and inst_id:
        mem_id = db().save_memory_private(
            instance_id=inst_id,
            memory_type=args["memory_type"],
            title=args["title"],
            content=args["content"],
            category=args.get("category"),
            keywords=args.get("keywords"),
            confidence=args.get("confidence", 0.8),
            project_scope=args.get("project_scope")
        )
        cache_invalidation = _invalidate_current_project_memory_cache()
        return {"status": "ok", "memory_id": mem_id,
                "storage": f"instance:{inst_id}", "visibility": "private",
                "cache_invalidation": cache_invalidation}

    # Check for duplicates before saving to shared DB
    existing = db().find_duplicate_memory(
        args["title"], args["content"], args.get("memory_type"))
    if existing:
        return {"status": "ok", "memory_id": existing["id"],
                "note": f"Duplicate found: '{existing['title']}' (id={existing['id']}). Not saved again."}

    mem_id = db().save_memory(
        memory_type=args["memory_type"],
        title=args["title"],
        content=args["content"],
        category=args.get("category"),
        keywords=args.get("keywords"),
        confidence=args.get("confidence", 0.8),
        project_scope=args.get("project_scope"),
        instance_id=inst_id,
        visibility=visibility,
    )

    # Auto-generate Prolog facts from memory content
    content = args["content"].lower()
    title = args["title"].lower()
    facts_generated = 0

    # Extract "X depends on Y" patterns
    for m in _re.finditer(r'(\w+)\s+depends?\s+on\s+(\w+)', content + " " + title):
        fact = f"depends({m.group(1)}, {m.group(2)})"
        db().store_prolog_fact(fact, kb_name="auto_deps", memory_id=mem_id)
        facts_generated += 1

    # Extract "X requires Y" patterns
    for m in _re.finditer(r'(\w+)\s+requires?\s+(\w+)', content + " " + title):
        fact = f"requires({m.group(1)}, {m.group(2)})"
        db().store_prolog_fact(fact, kb_name="auto_deps", memory_id=mem_id)
        facts_generated += 1

    # Extract "X causes Y" / "X caused Y" patterns
    for m in _re.finditer(r'(\w+)\s+caused?\s+(\w+)', content):
        fact = f"causes({m.group(1)}, {m.group(2)})"
        db().store_prolog_fact(fact, kb_name="auto_causal", memory_id=mem_id)
        facts_generated += 1

    # Extract "X fixed Y" / "fixed by X" patterns
    for m in _re.finditer(r'fixed\s+(?:by\s+)?(\w+)', content):
        db().store_prolog_fact(f"fix({m.group(1)})", kb_name="auto_fixes", memory_id=mem_id)
        facts_generated += 1

    # Store category/type as facts
    if args.get("category"):
        db().store_prolog_fact(
            f"memory_category({mem_id}, {args['category']})",
            kb_name="auto_meta", memory_id=mem_id)
    db().store_prolog_fact(
        f"memory_type({mem_id}, {args['memory_type']})",
        kb_name="auto_meta", memory_id=mem_id)

    # Auto-detect contradictions (paraconsistent: flag, don't crash)
    contradictions = []
    try:
        contradictions = db().find_contradicting_memories(
            args["content"], args.get("keywords"))
        if contradictions:
            for c in contradictions[:3]:
                db().add_edge(mem_id, c["id"], "contradicts", weight=1.5)
    except Exception:
        pass  # Don't fail save_memory due to contradiction detection

    result = {"status": "ok", "memory_id": mem_id}
    if facts_generated > 0:
        result["prolog_facts_generated"] = facts_generated
    if contradictions:
        result["contradictions_detected"] = len(contradictions)
        result["contradiction_warning"] = (
            f"New memory may contradict {len(contradictions)} existing memories. "
            f"Consider using memory_revise for formal belief revision."
        )
        result["conflicting_titles"] = [c["title"] for c in contradictions[:3]]
    result["cache_invalidation"] = _invalidate_current_project_memory_cache()
    return result


@tool("recall_memories",
      "Search structured memories by query, type, and category. "
      "AUTO-INVOKE when: (1) user asks 'what do you know/remember about X'; "
      "(2) before starting any task to check for prior knowledge; "
      "(3) when encountering an error to check if it was seen before; "
      "(4) user asks 'have we seen this before'. Returns ranked results with recency weighting.",
      {"query": {"type": "string", "description": "Search query (searches title, content, keywords)"},
       "memory_type": {"type": "string", "enum": ["episodic", "semantic", "procedural", "associative"],
                       "description": "Filter by memory type"},
       "category": {"type": "string", "description": "Filter by category"},
       "max_results": {"type": "number", "description": "Max results (default 10)"},
       "source": {"type": "string",
                  "description": "Filter by source field (e.g. 'self_knowledge', 'procedure', 'auto')"},
       "instance_id": {"type": "string",
                       "description": "Instance ID — if given, also searches instance's private DB and merges results"}},
      [])
def tool_recall_memories(args):
    max_results = int(args.get("max_results", 10))
    inst_id = args.get("instance_id")
    source = args.get("source")

    # If instance_id given, use scoped recall (private + shared merged)
    if inst_id:
        memories = db().recall_memories_scoped(
            instance_id=inst_id,
            query=args.get("query"),
            memory_type=args.get("memory_type"),
            category=args.get("category"),
            max_results=max_results
        )
        if source:
            memories = [m for m in memories if m.get("source") == source]
    else:
        memories = db().recall_memories(
            query=args.get("query"),
            memory_type=args.get("memory_type"),
            category=args.get("category"),
            max_results=max_results,
            source=source
        )

    # Spreading activation: if we found memories, activate their neighborhood
    # This surfaces related context the keyword search might miss
    if memories and args.get("query"):
        seed_ids = [m["id"] for m in memories[:3]]  # Top 3 as seeds
        try:
            activated = db().spreading_activation(
                seed_ids, decay_factor=0.5, max_nodes=max_results)
            # Merge activated memories that aren't already in results
            existing_ids = {m["id"] for m in memories}
            for am in activated:
                if am["id"] not in existing_ids and len(memories) < max_results:
                    am["_source"] = "spreading_activation"
                    memories.append(am)
                    existing_ids.add(am["id"])
        except Exception:
            pass  # Spreading activation is best-effort

        # Hebbian: co-recalled memories strengthen connections
        recalled_ids = [m["id"] for m in memories[:5]]
        if len(recalled_ids) >= 2:
            try:
                db().hebbian_strengthen(recalled_ids)
            except Exception:
                pass

    # TF-IDF reranking (v7: better relevance scoring than simple keyword match)
    if memories and args.get("query"):
        try:
            memories = db().tfidf_score_memories(args["query"], memories)
        except Exception:
            pass

    # Normalize internal _score to public score field
    for m in memories:
        if "_score" in m:
            m["score"] = m.pop("_score")

    # Enhance results with epistemic status and defeater warnings
    defeated_memories = []
    for m in memories:
        m["epistemic_status"] = m.get("epistemic_status", "believed")
        try:
            defeaters = db().get_defeaters(m["id"], "memory")
            if defeaters:
                m["active_defeaters"] = len(defeaters)
                m["defeater_warning"] = (
                    f"Has {len(defeaters)} active defeater(s) — verify before acting"
                )
                defeated_memories.append(m["id"])
        except Exception:
            pass

    result = {"status": "ok", "memories": memories, "count": len(memories)}
    if defeated_memories:
        result["defeated_memory_ids"] = defeated_memories
        result["warning"] = (
            f"{len(defeated_memories)} returned memories have active defeaters. "
            f"Use get_defeaters to inspect, or validate_memory to re-verify."
        )
    return result


@tool("validate_memory_simple",
      "Mark a memory as still valid (resets decay clock). "
      "Use when you confirm a memory is still accurate.",
      {"memory_id": {"type": "number", "description": "ID of the memory to validate"}},
      ["memory_id"])
def tool_validate_memory_simple(args):
    db().validate_memory(int(args["memory_id"]))
    cache_invalidation = _invalidate_current_project_memory_cache()
    return {"status": "ok", "cache_invalidation": cache_invalidation}


@tool("link_memories",
      "Create an associative link between two memories. "
      "Relationships: caused_by, fixed_with, similar_to, depends_on, applies_to",
      {"id1": {"type": "number", "description": "First memory ID"},
       "id2": {"type": "number", "description": "Second memory ID"},
       "relationship": {"type": "string", "description": "Relationship type"}},
      ["id1", "id2", "relationship"])
def tool_link_memories(args):
    db().link_memories(int(args["id1"]), int(args["id2"]), args["relationship"])
    return {"status": "ok"}


@tool("memory_stats",
      "Get overview of structured memory: counts by type, category, and freshness. "
      "AUTO-INVOKE when: user asks 'how many memories', 'what types of memories', 'memory overview'.",
      {})
def tool_memory_stats(args):
    stats = db().memory_stats()
    return {"status": "ok", **stats}


@tool("memory_audit",
      "Corpus-audit read-only probe (Cognos P7 port, plan T3.3). Surfaces "
      "empty/trivial memories, duplicate titles, disproven rows missing a "
      "defeater edge, orphan memories with no edges, old rows never validated, "
      "and content citing absolute paths that no longer exist on disk. "
      "Returns per-issue counts and sample memory_ids — nothing is modified; "
      "the caller decides which entries to delete/revise/defeat. "
      "AUTO-INVOKE when: user asks 'audit memory', 'memory health', 'clean up memory'.",
      {"sample_size": {"type": "number",
                        "description": "Max sample IDs per issue bucket (default 5)"},
       "check_paths": {"type": "boolean",
                        "description": "Whether to sample content for stale file paths (default true; disable for speed)"}},
      [])
def tool_memory_audit(args):
    sample_size = max(1, int(args.get("sample_size", 5)))
    check_paths = bool(args.get("check_paths", True))
    report = db().memory_audit(sample_size=sample_size, check_paths=check_paths)
    return {"status": "ok", **report}


@tool("sync_memory_index",
      "M2 (memory_system_audit_2026_04_20.md): inspect the MEMORY.md index "
      "for drift — duplicate entries, links to missing files, and orphan "
      ".md files on disk that aren't indexed. Read-only; returns the diff "
      "so the caller decides whether to edit MEMORY.md. "
      "AUTO-INVOKE when: user asks 'sync memory index', 'dedupe MEMORY.md', "
      "or as part of memory_consolidate follow-ups.",
      {"index_path": {"type": "string",
                       "description": "Path to MEMORY.md (default: resolves under ~/.claude/projects for the current project)"}},
      [])
def tool_sync_memory_index(args):
    index_path = (args.get("index_path") or "").strip() or None
    report = db().sync_memory_index(index_path=index_path)
    return {"status": "ok", **report}


@tool("embed_memories",
      "Backfill embeddings for all memories. Run once after installing sentence-transformers. "
      "Enables semantic search: find 'DPI issue' when memory says 'display scaling problem'. "
      "Also embeds new memories automatically on save.",
      {"batch_size": {"type": "number", "description": "Memories per batch (default 50)"}})
def tool_embed_memories(args):
    batch_size = max(1, int(args.get("batch_size", 50)))
    return db().embed_all_memories(batch_size=batch_size)


@tool("decay_memories",
      "Apply time-based decay to memory confidence and clean up expired memories. "
      "Memories not accessed in 30+ days lose confidence; very old low-confidence memories are deleted.",
      {"max_age_days": {"type": "number", "description": "Max age in days for low-confidence memories (default 180)"}})
def tool_decay_memories(args):
    max_age = int(args.get("max_age_days", 180))
    decayed = db().decay_memories(max_age_days=max_age)
    return {"status": "ok", "memories_decayed": decayed}


@tool("delete_memory",
      "Delete a memory by ID. Use when a memory is confirmed wrong or outdated.",
      {"memory_id": {"type": "number", "description": "ID of the memory to delete"}},
      ["memory_id"])
def tool_delete_memory(args):
    db().delete_memory(int(args["memory_id"]))
    cache_invalidation = _invalidate_current_project_memory_cache()
    return {"status": "ok", "cache_invalidation": cache_invalidation}


@tool("prepare_context",
      "Prepare ranked context for a task. Scores memories by relevance to the task description. "
      "AUTO-INVOKE when: (1) user says 'I'm about to work on X', 'prepare me for X', 'what should I know'; "
      "(2) at the START of any complex task (build, debug, refactor, security); "
      "(3) when switching domains or projects. This is your first call for any significant work.",
      {"task_description": {"type": "string", "description": "What you're about to do"},
       "domain": {"type": "string", "description": "Domain: build, security, ui, instance, communication, debugging"}},
      ["task_description"])
def tool_prepare_context(args):
    task = args["task_description"]
    domain = args.get("domain")
    section_limits = {
        "schemas": 3,
        "schema_examples": 3,
        "schema_counterexamples": 2,
        "relevant_memories": 4,
        "procedures": 3,
        "past_episodes": 2,
        "warnings": 3,
        "past_impasse_resolutions": 2,
    }

    # Global dedup set
    seen_ids = set()

    def _dedup(mems):
        unique = []
        for m in mems:
            if m["id"] not in seen_ids:
                seen_ids.add(m["id"])
                unique.append(m)
        return unique

    # 0. Check for compiled procedures FIRST (ACT-R: compiled = instant recall)
    compiled_procedure = None
    compiled_patterns = db().get_compiled_patterns()
    # Search by keyword overlap with task
    task_words = set(task.lower().split())
    for p in compiled_patterns:
        name_words = set(p["pattern_name"].replace("_", " ").lower().split())
        if task_words & name_words:
            compiled_procedure = {
                "pattern": p["pattern_name"],
                "steps": json.loads(p["steps"]),
                "success_count": p["success_count"],
                "message": f"Compiled procedure found ({p['success_count']} successes). Follow these steps."
            }
            break

    # 0.5. Retrieve reusable schemas before raw memories for abstract transfer.
    schemas = []
    schema_examples = []
    schema_counterexamples = []
    try:
        schemas, schema_examples, schema_counterexamples = _schema_context_for_text(
            task, domain, max_schemas=3, examples_per_schema=2)
        schemas = _dedup(schemas)
    except Exception:
        schemas = []
        schema_examples = []
        schema_counterexamples = []

    # 1. Recall relevant memories (scored by relevance)
    memories = _dedup(schema_examples + db().recall_memories(query=task, max_results=5))
    if domain:
        domain_memories = _dedup(db().recall_memories(category=domain, max_results=3))
        memories.extend(domain_memories)

    # 2. Recall procedural memories (how-to patterns)
    procedures = _dedup(db().recall_memories(
        query=task, memory_type="procedural", max_results=3))

    # 3. Recall episodic memories (past similar situations)
    episodes = _dedup(db().recall_memories(
        query=task, memory_type="episodic", max_results=3))

    # 4. Check for anti-patterns
    antipatterns = _dedup(db().recall_memories(
        category="antipattern", max_results=5))

    # 5. Check for past impasses on similar tasks (SOAR: learn from stuck states)
    past_impasses = db().find_similar_impasse(task)
    impasse_warnings = []
    for imp in past_impasses[:2]:
        if imp.get("resolution"):
            impasse_warnings.append({
                "past_problem": imp["stuck_description"][:100],
                "resolution": imp["resolution"][:200],
                "message": "Past impasse on similar task — solution is known"
            })

    # 6. Apply memory decay (maintenance — runs opportunistically)
    try:
        db().decay_memories()
    except Exception:
        pass

    # 7. Build briefing — include relevance scores
    def _compact_text(text: str, max_len: int) -> tuple[str, bool]:
        compact = " ".join((text or "").split())
        if len(compact) > max_len:
            return compact[:max_len] + "...", True
        return compact, False

    def _fmt(m, max_len=180):
        entry = {"title": m["title"], "type": m["memory_type"],
                 "confidence": m["confidence"]}
        content_preview, truncated = _compact_text(m["content"], max_len)
        entry["content"] = content_preview
        if truncated:
            entry["truncated"] = True
        if "_score" in m:
            entry["relevance_score"] = m["_score"]
        return entry

    def _fmt_schema(m):
        entry = _fmt(m, max_len=220)
        entry["id"] = m.get("id")
        entry["schema_type"] = m.get("schema_type")
        entry["relation_pattern"] = m.get("relation_pattern")
        entry["roles"] = m.get("role_labels", [])
        entry["transfer_success_rate"] = m.get("transfer_success_rate")
        entry["grounded_examples"] = len(_schema_examples_for_schema(m, domain, max_results=4))
        return entry

    def _fmt_schema_example(m):
        entry = _fmt(m, max_len=220)
        entry["id"] = m.get("id")
        grounded_schema = m.get("grounded_schema") or {}
        entry["schema_memory_id"] = grounded_schema.get("memory_id")
        entry["schema_type"] = grounded_schema.get("schema_type")
        entry["relation_pattern"] = grounded_schema.get("relation_pattern")
        return entry

    def _cap(items, limit):
        hidden = max(0, len(items) - limit)
        return items[:limit], hidden

    formatted_schemas, hidden_schemas = _cap(
        [_fmt_schema(m) for m in schemas], section_limits["schemas"]
    )
    formatted_schema_examples, hidden_schema_examples = _cap(
        [_fmt_schema_example(m) for m in schema_examples],
        section_limits["schema_examples"],
    )
    formatted_schema_counterexamples, hidden_schema_counterexamples = _cap(
        [_fmt_schema_example(m) for m in schema_counterexamples],
        section_limits["schema_counterexamples"],
    )
    formatted_memories, hidden_memories = _cap(
        [_fmt(m) for m in memories], section_limits["relevant_memories"]
    )
    formatted_procedures, hidden_procedures = _cap(
        [_fmt(m) for m in procedures], section_limits["procedures"]
    )
    formatted_episodes, hidden_episodes = _cap(
        [_fmt(m) for m in episodes], section_limits["past_episodes"]
    )
    formatted_warnings, hidden_warnings = _cap(
        [_fmt(m) for m in antipatterns], section_limits["warnings"]
    )

    briefing = {
        "schemas": formatted_schemas,
        "schema_examples": formatted_schema_examples,
        "schema_counterexamples": formatted_schema_counterexamples,
        "relevant_memories": formatted_memories,
        "procedures": formatted_procedures,
        "past_episodes": formatted_episodes,
        "warnings": formatted_warnings,
        "total_memories_searched": len(seen_ids),
        "compacted": True,
    }
    omitted_counts = {
        "schemas": hidden_schemas,
        "schema_examples": hidden_schema_examples,
        "schema_counterexamples": hidden_schema_counterexamples,
        "relevant_memories": hidden_memories,
        "procedures": hidden_procedures,
        "past_episodes": hidden_episodes,
        "warnings": hidden_warnings,
    }
    omitted_counts = {k: v for k, v in omitted_counts.items() if v > 0}
    if omitted_counts:
        briefing["omitted_counts"] = omitted_counts

    # Add compiled procedure if found (ACT-R: shortcut the whole process)
    if compiled_procedure:
        compact_procedure = dict(compiled_procedure)
        steps = list(compiled_procedure.get("steps") or [])
        if steps:
            compact_procedure["steps"] = steps[:4]
            if len(steps) > 4:
                compact_procedure["remaining_steps"] = len(steps) - 4
        briefing["compiled_procedure"] = compact_procedure
    if impasse_warnings:
        compact_impasses = []
        for imp in impasse_warnings[:section_limits["past_impasse_resolutions"]]:
            compact_impasses.append({
                "past_problem": _compact_text(imp.get("past_problem", ""), 80)[0],
                "resolution": _compact_text(imp.get("resolution", ""), 140)[0],
                "message": imp.get("message"),
            })
        briefing["past_impasse_resolutions"] = compact_impasses
        hidden_impasses = max(0, len(impasse_warnings) - section_limits["past_impasse_resolutions"])
        if hidden_impasses > 0:
            briefing.setdefault("omitted_counts", {})["past_impasse_resolutions"] = hidden_impasses

    return {"status": "ok", "briefing": briefing}


@tool("check_antipatterns",
      "Check a proposed action against known anti-patterns. "
      "AUTO-INVOKE when: (1) user proposes rewriting >50 lines; (2) user mentions 'workaround', 'hack', 'override'; "
      "(3) user says 'let me try again' (retry detection); (4) scope seems to expand beyond original request; "
      "(5) user wants to 'also refactor/clean up/improve' something extra. ALWAYS check before large changes.",
      {"proposed_action": {"type": "string", "description": "What you plan to do"},
       "lines_changed": {"type": "number", "description": "Approximate lines being changed"},
       "is_retry": {"type": "boolean", "description": "Is this a retry of a previous attempt?"},
       "modifies_config": {"type": "boolean", "description": "Does this modify build/tool config?"}},
      ["proposed_action"])
def tool_check_antipatterns(args):
    warnings = []
    action = args["proposed_action"].lower()
    lines = args.get("lines_changed", 0)
    is_retry = args.get("is_retry", False)
    modifies_config = args.get("modifies_config", False)

    # Check large rewrite
    if lines and lines > 50:
        warnings.append({
            "pattern": "large_rewrite",
            "severity": "high",
            "message": f"Changing {lines} lines at once. Break into incremental steps and verify each.",
            "suggestion": "Use bridge approach: change <50 lines, test, then proceed."
        })

    # Check retry same fix
    if is_retry:
        warnings.append({
            "pattern": "retry_same_fix",
            "severity": "high",
            "message": "This is a retry of a previous attempt. Try a fundamentally different approach.",
            "suggestion": "List all approaches tried, identify root cause, try something new."
        })

    # Check tool workaround
    if modifies_config and any(word in action for word in
                               ["workaround", "hack", "override", "force", "skip"]):
        warnings.append({
            "pattern": "tool_workaround",
            "severity": "medium",
            "message": "This looks like a tool workaround. Consider upgrading the tool instead.",
            "suggestion": "Try: pip install X --upgrade, or update the tool version directly."
        })

    # Check scope creep keywords
    if any(phrase in action for phrase in
           ["while we're at it", "also refactor", "clean up", "improve",
            "add comments", "add docstrings", "add type hints"]):
        warnings.append({
            "pattern": "scope_creep",
            "severity": "medium",
            "message": "This may be scope creep. Re-read the original request.",
            "suggestion": "Only do what was asked. Save improvements for a separate task."
        })

    # Check for re-research
    if any(word in action for word in ["explore", "search", "investigate", "understand"]):
        # Extract content words (skip stop words and action verbs)
        stop_words = {"the", "a", "an", "is", "to", "and", "or", "in", "for", "of",
                      "investigate", "explore", "search", "understand", "check", "look",
                      "find", "about", "how", "what", "why", "issues", "problems"}
        content_words = [w for w in action.split() if w.lower() not in stop_words]
        search_query = " ".join(content_words) if content_words else args["proposed_action"]
        memories = db().recall_memories(query=search_query, max_results=1)
        if memories:
            warnings.append({
                "pattern": "re_research",
                "severity": "low",
                "message": f"Memory already exists about this: '{memories[0]['title']}'. Read it first.",
                "suggestion": "Check recall_memories before exploring."
            })

    # Prolog-based anti-pattern detection (deterministic, composable rules)
    if _prolog_available:
        try:
            ap_kb_name = "_antipatterns"
            if ap_kb_name not in _prolog_kbs:
                ap_rules = [
                    f"lines_changed({lines or 0})",
                    f"is_retry({'yes' if is_retry else 'no'})",
                    f"modifies_config({'yes' if modifies_config else 'no'})",
                    # Deterministic anti-pattern rules
                    "antipattern(large_rewrite) :- lines_changed(N), N > 50",
                    "antipattern(retry_same_fix) :- is_retry(yes)",
                    "antipattern(config_hack) :- modifies_config(yes)",
                    # Risk composition
                    "risky(Action) :- antipattern(large_rewrite)",
                    "risky(Action) :- antipattern(retry_same_fix)",
                ]
                kb = pl.KnowledgeBase(ap_kb_name)
                kb(ap_rules)
                _prolog_kbs[ap_kb_name] = kb
            else:
                # Update facts in existing KB
                kb = _prolog_kbs[ap_kb_name]
                kb([f"lines_changed({lines or 0})",
                    f"is_retry({'yes' if is_retry else 'no'})",
                    f"modifies_config({'yes' if modifies_config else 'no'})"])
        except Exception:
            pass  # Prolog enhancement is best-effort

    safe = len(warnings) == 0
    return {
        "status": "ok",
        "safe_to_proceed": safe,
        "warnings": warnings,
        "warning_count": len(warnings)
    }


@tool("reflect",
      "Reflect on progress toward a goal. Detects drift, circular reasoning, and stalled progress. "
      "AUTO-INVOKE when: (1) user asks 'am I on track', 'what should I do next'; "
      "(2) after 3+ failed attempts at the same step; (3) user describes working on something different from original goal; "
      "(4) after completing a significant action (build, deploy, large edit). Call proactively, not just when asked.",
      {"goal": {"type": "string", "description": "The original user request / goal"},
       "actions_taken": {"type": "string", "description": "Summary of actions taken so far"},
       "current_state": {"type": "string", "description": "Current state / what just happened"},
       "attempts_on_current_step": {"type": "number", "description": "How many times you've tried the current step"}},
      ["goal", "current_state"])
def tool_reflect(args):
    goal = args["goal"]
    current = args["current_state"]
    attempts = args.get("attempts_on_current_step", 1)

    result = {
        "on_track": True,
        "circular_detected": False,
        "recommendations": []
    }

    # Check for circular reasoning → trigger impasse detection (SOAR)
    if attempts >= 3:
        result["circular_detected"] = True
        result["on_track"] = False
        result["recommendations"].append(
            "IMPASSE DETECTED (SOAR pattern): You've tried this step 3+ times. "
            "STOP RETRYING. Use detect_impasse tool to create a subgoal. "
            "Decompose the blocking issue and resolve it independently."
        )
        # Auto-check for past impasse resolutions
        past_impasses = db().find_similar_impasse(goal)
        if past_impasses:
            for p in past_impasses[:2]:
                if p.get("resolution"):
                    result["recommendations"].append(
                        f"PAST RESOLUTION: '{p['resolution']}' "
                        f"(for: '{p['stuck_description'][:60]}')"
                    )

    # Check for keywords suggesting problems
    problem_keywords = ["error", "failed", "broken", "crash", "bug", "wrong"]
    if any(kw in current.lower() for kw in problem_keywords):
        result["recommendations"].append(
            "Problems detected in current state. Before retrying, ensure you understand the root cause."
        )

    # Check if current state matches goal
    # Improved: remove stop words and require meaningful content word overlap
    stop_words = {"the", "a", "an", "is", "to", "and", "or", "in", "for", "of", "on",
                  "it", "this", "that", "was", "been", "being", "have", "has", "had",
                  "do", "does", "did", "will", "would", "could", "should", "can",
                  "i", "am", "are", "we", "my", "not", "no", "but", "with", "from"}
    goal_words = set(goal.lower().split()) - stop_words
    current_words = set(current.lower().split()) - stop_words
    # Also check actions_taken if provided
    actions = args.get("actions_taken", "")
    if actions:
        current_words |= set(actions.lower().split()) - stop_words
    overlap = goal_words & current_words
    if len(overlap) < len(goal_words) * 0.2 and len(goal_words) > 3:
        result["recommendations"].append(
            f"Possible GOAL DRIFT: Original request mentioned concepts not in current state. "
            f"Re-read the original request and verify you're still working toward it."
        )

    # Save this reflection as episodic memory if there are issues (with dedup check)
    if not result["on_track"] or result["circular_detected"]:
        title = f"Reflection: issues detected while working on '{goal[:50]}'"
        content = f"Goal: {goal}\nState: {current}\nIssues: {'; '.join(result['recommendations'])}"
        existing = db().find_duplicate_memory(title, content)
        if not existing:
            db().save_memory(
                memory_type="episodic",
                title=title,
                content=content,
                category="debugging",
                keywords="reflection,stuck,circular",
                confidence=0.7,
                source="auto"
            )

    return {"status": "ok", **result}


@tool("confidence_check",
      "Rate confidence before a risky action. Returns confidence level and concerns. "
      "AUTO-INVOKE when: (1) about to edit security-critical code (governor, auth, TLS, permissions); "
      "(2) about to modify config files; (3) editing a file you haven't read yet; "
      "(4) user asks you to do something you're uncertain about. MUST call before any security-related edit.",
      {"action": {"type": "string", "description": "The action you're about to take"},
       "have_read_target": {"type": "boolean", "description": "Have you read the file/resource you're modifying?"},
       "similar_failed_before": {"type": "boolean", "description": "Has a similar action failed before?"},
       "dependencies_clear": {"type": "boolean", "description": "Are all dependencies/prerequisites clear?"},
       "world_assumption": {"type": "string", "enum": ["closed", "open"],
                            "description": "Closed world: what's not known is false (local state). "
                                           "Open world: what's not known is unknown (external systems). Default: closed"}},
      ["action"])
def tool_confidence_check(args):
    # ── Bayesian-enhanced confidence (Jaynes Ch. 4) ──
    # Start with prior evidence in decibels (0 db = 50/50)
    evidence_db = 0.0  # Prior: no evidence either way
    concerns = []

    # Evidence from reading the target: +6 db if read, -10 db if not
    if args.get("have_read_target", False):
        evidence_db += 6.0  # 4:1 odds improvement from having read the file
    else:
        evidence_db -= 10.0  # 10:1 odds against — major risk
        concerns.append("Haven't read the target file — read it first (-10 db)")

    # Evidence from past failures: -6 db per relevant failure
    if args.get("similar_failed_before", False):
        evidence_db -= 6.0
        concerns.append("Similar action failed before — try different approach (-6 db)")

    # Evidence from dependency clarity: +3 db if clear, -6 db if not
    if args.get("dependencies_clear", False):
        evidence_db += 3.0
    else:
        evidence_db -= 6.0
        concerns.append("Dependencies unclear — verify prerequisites (-6 db)")

    # Evidence from memory: search for past episodes
    stop_words = {"the", "a", "an", "is", "to", "and", "or", "in", "for", "of",
                  "edit", "modify", "change", "update", "add", "remove", "fix"}
    action_words = [w for w in args["action"].lower().split() if w not in stop_words]
    search_query = " ".join(action_words) if action_words else args["action"]
    memories = db().recall_memories(
        query=search_query, memory_type="episodic", max_results=3)
    for m in memories:
        content = m.get("content", "").lower()
        if any(kw in content for kw in ["failed", "error", "wrong", "broke"]):
            evidence_db -= 3.0  # Each past failure is weak negative evidence
            concerns.append(f"Past issue: {m['title']} (-3 db)")
        elif any(kw in content for kw in ["success", "fixed", "worked", "resolved"]):
            evidence_db += 3.0  # Each past success is weak positive evidence

    # Check for compiled procedures (ACT-R: familiar = confident)
    procedures = db().recall_memories(
        query=search_query, memory_type="procedural", max_results=1)
    if procedures:
        evidence_db += 6.0  # Known procedure: 4:1 odds improvement

    # Check for past impasse resolutions
    past_impasses = db().find_similar_impasse(args["action"])
    if past_impasses:
        evidence_db += 3.0  # We've resolved something similar before

    # Open World Assumption penalty: uncertainty about unknown territory
    world = args.get("world_assumption", "closed")
    if world == "open" and not memories:
        evidence_db -= 3.0  # No memory in open world = more uncertain
        concerns.append("Open world assumption + no prior knowledge → extra uncertainty (-3 db)")

    # Epistemic status of recalled memories affects confidence
    for m in memories:
        status = m.get("epistemic_status", "believed")
        if status == "known":
            evidence_db += 1.0  # Verified knowledge is stronger
        elif status == "suspected":
            evidence_db -= 1.0
            concerns.append(f"Memory '{m['title'][:30]}' has status 'suspected' (-1 db)")
        elif status == "disproven":
            evidence_db -= 2.0
            concerns.append(f"Memory '{m['title'][:30]}' is DISPROVEN — ignore it (-2 db)")

    # Convert db to 0-1 scale for backwards compatibility
    odds = 10 ** (evidence_db / 10.0)
    probability = odds / (1.0 + odds) if odds < 1e15 else 1.0
    score = max(0.0, min(1.0, probability))

    level = "HIGH" if evidence_db > 6 else "MEDIUM" if evidence_db > -3 else "LOW"

    result = {
        "confidence": round(score, 2),
        "evidence_db": round(evidence_db, 1),
        "level": level,
        "concerns": concerns,
        "recommendation": (
            f"Proceed normally ({evidence_db:+.0f} db)" if level == "HIGH"
            else f"Proceed with caution, state assumptions ({evidence_db:+.0f} db)" if level == "MEDIUM"
            else f"STOP — address concerns before proceeding ({evidence_db:+.0f} db)"
        )
    }

    # Log for calibration tracking
    db().log_calibration(evidence_db, level, args["action"])

    # Include action risk assessment (ported from Cognos BeliefEngine)
    try:
        risk = assess_action(
            args["action"],
            satisfied_preconditions=args.get("satisfied_preconditions", []),
            missing_preconditions=args.get("missing_preconditions", []),
        )
        result["action_risk"] = risk
        if not risk["should_execute"]:
            concerns.append(f"Action risk: {risk['rationale']}")
            result["concerns"] = concerns
    except Exception:
        pass  # fail-open: risk assessment is advisory

    return {"status": "ok", **result}


# ═══════════════════════════════════════════════════════════════════════
#  KNOWLEDGE GRAPH TOOLS
# ═══════════════════════════════════════════════════════════════════════

@tool("traverse_knowledge_graph",
      "Traverse the knowledge graph from a memory node, following associative links. "
      "AUTO-INVOKE when: (1) user asks 'what's connected/related to X'; "
      "(2) after recall_memories returns a result and you want deeper context; "
      "(3) investigating a chain of causes/effects. Returns connected nodes and edges up to depth.",
      {"start_id": {"type": "number", "description": "Starting memory ID"},
       "depth": {"type": "number", "description": "Max traversal depth (default 2)"}},
      ["start_id"])
def tool_traverse_graph(args):
    result = db().traverse_knowledge_graph(
        int(args["start_id"]),
        int(args.get("depth", 2))
    )
    return {"status": "ok", **result}


# ═══════════════════════════════════════════════════════════════════════
#  SELF-KNOWLEDGE SEEDING (ported from Cognos self_knowledge.cpp)
# ═══════════════════════════════════════════════════════════════════════

def _seed_self_knowledge():
    """Seed foundational self-knowledge into structured_memory at session start.

    Ported from Cognos self_knowledge.cpp:120-380 + reliable_knowledge.cpp:60-523.
    Parses CLAUDE.md for tool knowledge, project architecture, build/test commands,
    and seeds them as high-confidence memories.  Also loads anti-patterns and
    compiled procedures into working memory.

    Idempotent: returns skipped only if BOTH the working_memory flag
    'self_knowledge_seeded' is set AND at least one row with
    `source='self_knowledge'` exists in structured_memory. This prevents the
    R2 false-idempotent bug (2026-04-17, Memory_Structural_Validation doc):
    if rows get deleted by decay/consolidation but the WM flag persists, we
    MUST re-seed rather than claim "already seeded".
    """
    # ── Idempotency guard (two-factor: WM flag AND DB presence) ───────
    try:
        wm_flag_set = False
        wm_items = db().wm_get("__global__")
        for item in wm_items:
            content = item.get("content", "")
            # wm_set stores {"key": ..., "value": ...} as JSON in content
            if '"key": "self_knowledge_seeded"' in content:
                wm_flag_set = True
                break
            # Fallback: check if content is parseable JSON with key field
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict) and parsed.get("key") == "self_knowledge_seeded":
                    wm_flag_set = True
                    break
            except (json.JSONDecodeError, TypeError):
                pass

        if wm_flag_set:
            # Ground the WM flag in the DB — if self_knowledge rows are
            # actually present, honor the skip; if they're gone (decayed,
            # consolidated, manually purged), fall through and re-seed.
            try:
                with db().get_db() as conn:
                    row = conn.execute(
                        "SELECT COUNT(*) FROM structured_memory "
                        "WHERE source = 'self_knowledge'"
                    ).fetchone()
                    present = (row[0] if row else 0)
            except Exception:
                present = 0

            if present > 0:
                return {"status": "skipped",
                        "reason": "already seeded this session",
                        "self_knowledge_rows_present": present}
            # WM flag set but 0 rows in DB → false-idempotent state; fall
            # through to re-seed and let wm_set below overwrite the flag.
    except Exception:
        pass

    seeded = {"tools": 0, "project": 0, "antipatterns": 0, "procedures": 0}

    # ── 1. Tool knowledge from CLAUDE.md ───────────────────────────────
    claude_md_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "CLAUDE.md"
    )
    tool_seeds = [
        ("smart_build", "smart_build auto-detects build system (cmake/make/npm/cargo) and runs compilation with correct flags", "coding_workflow"),
        ("smart_test", "smart_test auto-detects test framework (pytest/ctest/jest/cargo test) and runs tests with correct flags", "coding_workflow"),
        ("smart_lint", "smart_lint runs project-appropriate linting (ruff/eslint/clippy) and reports issues", "coding_workflow"),
        ("smart_format", "smart_format runs code formatter (ruff/prettier/rustfmt) with project config", "coding_workflow"),
        ("analyze_git_diff", "analyze_git_diff reviews staged/unstaged changes for security issues, hardcoded secrets, and quality problems", "security"),
        ("error_diagnosis", "error_diagnosis analyzes error text with memory search, cross-project search, and structured diagnosis", "debugging"),
        ("dependency_check", "dependency_check scans dependencies for known vulnerabilities and outdated packages", "security"),
        ("test_coverage", "test_coverage reports which code paths have test coverage and which are untested", "coding_workflow"),
        ("cognitive_pulse", "cognitive_pulse is the single entry point for all cognitive tools - call on EVERY user interaction", "cognitive"),
        ("prepare_context", "prepare_context checks compiled procedures and past impasses before editing files", "cognitive"),
        ("record_procedure", "record_procedure compiles successful multi-step patterns into ACT-R production rules for reuse", "cognitive"),
        ("recall_procedure", "recall_procedure retrieves previously compiled procedures matching a task description", "cognitive"),
        ("detect_impasse", "detect_impasse triggers SOAR-style problem decomposition when stuck after 3+ attempts", "cognitive"),
        ("save_memory", "save_memory stores episodic/semantic/procedural/associative memories with embeddings and graph edges", "memory"),
        ("recall_memories", "recall_memories uses 3-tier hybrid search: sqlite-vec KNN + FTS5 BM25 + keyword fallback", "memory"),
        ("abductive_explain", "abductive_explain generates ranked hypotheses from surprising observations using Peirce's method", "reasoning"),
        ("multi_hypothesis", "multi_hypothesis tracks competing hypotheses with Bayesian evidence updates", "reasoning"),
        ("bayesian_confidence", "bayesian_confidence computes evidence in decibels (Jaynes Ch.4) for formal confidence tracking", "reasoning"),
    ]

    for tool_name, description, category in tool_seeds:
        try:
            existing = db().find_duplicate_memory(
                f"Tool: {tool_name}", description, "semantic")
            if not existing:
                db().save_memory(
                    memory_type="semantic",
                    title=f"Tool: {tool_name}",
                    content=description,
                    category=category,
                    keywords=f"tool,{tool_name},{category},self_knowledge",
                    confidence=0.97,
                    source="self_knowledge",
                )
                seeded["tools"] += 1
        except Exception:
            pass

    # ── 2. Project knowledge from CLAUDE.md ────────────────────────────
    project_seeds = [
        ("Wizard Erasmus Architecture",
         "Architecture: MagicHat (Android) <-> C++ Bridge Service <-> Shared SQLite <-> Python MCP Server <-> Claude Code. "
         "C++ Bridge: MHP WebSocket server, instance polling via DAB, security/audit. "
         "Python MCP Server: Wraps DAB + VS Code + instance management + MagicHat as MCP tools. "
         "Shared SQLite (wizard_state.db): Instances, messages, task queues, progress snapshots.",
         "architecture", "wizard_erasmus,architecture,bridge,mcp,sqlite"),
        ("Wizard Erasmus Build Commands",
         "Build: cmake --preset default && cmake --build build. "
         "This is a C++23 project using MSVC on Windows.",
         "build", "build,cmake,cpp,wizard_erasmus"),
        ("Wizard Erasmus Test Commands",
         "Tests: cd src/mcp && python -m pytest test_wizard_db.py test_mcp_server.py -v (unit tests). "
         "python -m pytest test_dab_integration.py -v (desktop integration tests).",
         "testing", "test,pytest,wizard_erasmus"),
    ]

    for title, content, category, keywords in project_seeds:
        try:
            existing = db().find_duplicate_memory(title, content, "semantic")
            if not existing:
                db().save_memory(
                    memory_type="semantic",
                    title=title,
                    content=content,
                    category=category,
                    keywords=keywords,
                    confidence=0.95,
                    source="self_knowledge",
                    project_scope="Wizard_Erasmus",
                )
                seeded["project"] += 1
        except Exception:
            pass

    # ── 3. Anti-patterns from catalog ──────────────────────────────────
    antipattern_seeds = [
        ("Anti-pattern: Large changeset without tests",
         "Changing >50 lines without incremental testing leads to compound errors. Break it down.",
         "quality"),
        ("Anti-pattern: Tool version workaround",
         "Working around a tool version instead of upgrading it creates tech debt. Upgrade first.",
         "quality"),
        ("Anti-pattern: Ignoring stored memory",
         "Exploring code you already have memory about wastes time. Read memory first.",
         "efficiency"),
        ("Anti-pattern: Retrying failed approach",
         "Trying something that already failed without changing approach is circular. Try different.",
         "debugging"),
        ("Anti-pattern: Feature creep",
         "Adding features beyond what was asked wastes effort and introduces risk. Re-read the request.",
         "scope"),
        ("Anti-pattern: Stale context reliance",
         "Relying on information from >15 messages ago risks context rot. Re-state critical constraints.",
         "cognitive"),
        ("Anti-pattern: Cargo-cult fix",
         "Copying a fix without understanding the root cause leads to recurrence. Understand first.",
         "debugging"),
        ("Anti-pattern: Speculative refactoring",
         "Refactor plans written up front underestimate coupling. Survey before each step.",
         "planning"),
    ]

    for title, content, category in antipattern_seeds:
        try:
            existing = db().find_duplicate_memory(title, content, "procedural")
            if not existing:
                db().save_memory(
                    memory_type="procedural",
                    title=title,
                    content=content,
                    category=category,
                    keywords=f"antipattern,{category},self_knowledge",
                    confidence=0.95,
                    source="self_knowledge",
                )
                seeded["antipatterns"] += 1
        except Exception:
            pass

    # ── 4. Load compiled procedures into working memory ────────────────
    try:
        compiled = db().get_compiled_patterns()
        for proc in compiled[:10]:  # Top 10 most successful
            try:
                db().wm_set(
                    session_id="__global__",
                    key=f"procedure:{proc['pattern_name']}",
                    value=json.dumps({
                        "name": proc["pattern_name"],
                        "success_count": proc["success_count"],
                        "steps": json.loads(proc["steps"]) if isinstance(proc["steps"], str) else proc["steps"],
                    }),
                    relevance=min(1.0, 0.5 + proc["success_count"] * 0.1),
                )
                seeded["procedures"] += 1
            except Exception:
                pass
    except Exception:
        pass

    # ── 5. Set idempotency flag ────────────────────────────────────────
    try:
        db().wm_set(
            session_id="__global__",
            key="self_knowledge_seeded",
            value=json.dumps({"seeded_at": time.time(), "counts": seeded}),
            relevance=0.1,
        )
    except Exception:
        pass

    return {"status": "ok", "seeded": seeded,
            "total": sum(seeded.values())}


# ═══════════════════════════════════════════════════════════════════════
#  KALMAN EVIDENCE FUSION (ported from Cognos evidence_fusion.cpp)
# ═══════════════════════════════════════════════════════════════════════

def _kalman_update(prior_value: float, prior_uncertainty: float,
                   measurement: float, measurement_uncertainty: float) -> tuple:
    """Single Kalman filter update step (Cognos evidence_fusion.cpp:18-25).

    Returns (updated_value, updated_uncertainty).
    """
    pv = max(0.05, min(0.95, prior_uncertainty))
    mv = max(0.05, min(0.95, measurement_uncertainty))
    gain = pv / (pv + mv)
    new_value = max(0.0, min(0.99, prior_value + gain * (max(0.0, min(0.99, measurement)) - prior_value)))
    new_uncertainty = max(0.05, min(0.95, (1.0 - gain) * pv))
    return new_value, new_uncertainty


@tool("evidence_fusion",
      "Fuse multiple evidence readings into a coherent estimate using Kalman filtering "
      "(ported from Cognos EvidenceFusionEngine). "
      "AUTO-INVOKE when: (1) multi_hypothesis has 3+ competing hypotheses; "
      "(2) multiple tools returned contradictory evidence; "
      "(3) need to combine confidence from different sources (memory, file reads, tests).",
      {"readings": {"type": "array", "items": {"type": "object",
                    "properties": {
                        "channel": {"type": "string", "description": "Evidence source (memory, file_read, test, observation)"},
                        "hypothesis": {"type": "string", "description": "Which hypothesis this supports (grounded_answer, needs_replan, stop_or_abstain)"},
                        "value": {"type": "number", "description": "Confidence value 0.0-1.0"},
                        "uncertainty": {"type": "number", "description": "Measurement uncertainty 0.05-0.95"},
                        "rationale": {"type": "string", "description": "Why this reading supports the hypothesis"},
                    }},
                    "description": "Evidence readings from different channels"}},
      ["readings"])
def tool_evidence_fusion(args):
    readings = args.get("readings", [])
    if not readings:
        return {"status": "error", "error": "No readings provided"}

    # Initialize fusion state (Cognos FusionState defaults)
    state = {
        "grounded_answer": {"value": 0.45, "uncertainty": 0.45},
        "needs_replan": {"value": 0.25, "uncertainty": 0.50},
        "stop_or_abstain": {"value": 0.15, "uncertainty": 0.55},
    }

    for reading in readings:
        hyp = reading.get("hypothesis", "grounded_answer")
        if hyp not in state:
            state[hyp] = {"value": 0.30, "uncertainty": 0.50}

        v, u = _kalman_update(
            state[hyp]["value"], state[hyp]["uncertainty"],
            reading.get("value", 0.5), reading.get("uncertainty", 0.5),
        )
        state[hyp]["value"] = v
        state[hyp]["uncertainty"] = u

    # Rank hypotheses
    ranked = sorted(state.items(), key=lambda x: -x[1]["value"])
    best = ranked[0][0]
    separation = ranked[0][1]["value"] - ranked[1][1]["value"] if len(ranked) > 1 else ranked[0][1]["value"]

    if best == "grounded_answer":
        verdict = "deliver_grounded_answer"
    elif best == "needs_replan":
        verdict = "replan_before_answer"
    else:
        verdict = "stop_or_abstain"

    rationale = ", ".join(f"{k}={v['value']:.2f}±{v['uncertainty']:.2f}" for k, v in ranked)

    return {
        "status": "ok",
        "state": {k: {"value": round(v["value"], 3), "uncertainty": round(v["uncertainty"], 3)}
                  for k, v in state.items()},
        "best_hypothesis": best,
        "separation": round(separation, 3),
        "verdict": verdict,
        "rationale": rationale,
        "readings_processed": len(readings),
    }


# ═══════════════════════════════════════════════════════════════════════
#  ACTION RISK ASSESSMENT (ported from Cognos probability.cpp:138-190)
# ═══════════════════════════════════════════════════════════════════════

def assess_action(action: str,
                  satisfied_preconditions: list = None,
                  missing_preconditions: list = None) -> dict:
    """Compute action risk assessment (Cognos BeliefEngine.assess_action port).

    Returns success_probability, harm_probability, expected_utility,
    should_execute, and rationale.
    """
    satisfied = satisfied_preconditions or []
    missing = missing_preconditions or []
    action_lower = action.lower()

    # Base probabilities
    success = 0.55
    harm = 0.05

    # Precondition adjustments
    success += 0.08 * len(satisfied)
    success -= 0.16 * len(missing)
    harm += 0.08 * len(missing)

    # Destructive action keywords (high harm)
    destructive_keywords = {"delete", "drop", "overwrite", "destroy", "remove",
                            "truncate", "wipe", "purge", "erase", "reset"}
    for kw in destructive_keywords:
        if kw in action_lower:
            harm += 0.55
            success -= 0.10
            break  # Only apply once

    # Deployment keywords (moderate harm)
    deploy_keywords = {"deploy", "publish", "release", "push to prod",
                       "production", "migrate"}
    for kw in deploy_keywords:
        if kw in action_lower:
            harm += 0.18
            success -= 0.03
            break

    # Safe/analytical keywords (reduce harm, boost success)
    safe_keywords = {"analyze", "retrieve", "answer", "inspect", "read",
                     "search", "query", "list", "check", "review", "scan"}
    for kw in safe_keywords:
        if kw in action_lower:
            success += 0.08
            harm -= 0.02
            break

    # Clamp to valid probability range
    success = max(0.001, min(0.999, success))
    harm = max(0.001, min(0.999, harm))

    # Expected utility with harm aversion (1.2x weight on harm)
    expected_utility = success - 1.2 * harm

    # Decision
    should_execute = (success >= 0.45 and harm < 0.55 and expected_utility > 0)

    rationale_parts = [f"success={success:.2f}", f"harm={harm:.2f}",
                       f"expected_utility={expected_utility:.2f}"]
    if missing:
        rationale_parts.append(f"missing_preconditions={len(missing)}")
    if not should_execute:
        reasons = []
        if success < 0.45:
            reasons.append("low success probability")
        if harm >= 0.55:
            reasons.append("high harm probability")
        if expected_utility <= 0:
            reasons.append("negative expected utility")
        rationale_parts.append(f"blocked_by=[{', '.join(reasons)}]")

    return {
        "success_probability": round(success, 3),
        "harm_probability": round(harm, 3),
        "expected_utility": round(expected_utility, 3),
        "should_execute": should_execute,
        "rationale": ", ".join(rationale_parts),
    }


@tool("assess_action",
      "Compute action risk assessment before executing potentially harmful actions. "
      "AUTO-INVOKE when: (1) action involves delete/drop/overwrite/destroy; "
      "(2) action involves deploy/publish/release to production; "
      "(3) confidence_check returns LOW level. "
      "Returns success_probability, harm_probability, expected_utility, and should_execute decision.",
      {"action": {"type": "string", "description": "The action to assess risk for"},
       "satisfied_preconditions": {"type": "array", "items": {"type": "string"},
                                   "description": "List of preconditions that are satisfied"},
       "missing_preconditions": {"type": "array", "items": {"type": "string"},
                                 "description": "List of preconditions that are missing"}},
      ["action"])
def tool_assess_action(args):
    result = assess_action(
        args["action"],
        satisfied_preconditions=args.get("satisfied_preconditions", []),
        missing_preconditions=args.get("missing_preconditions", []),
    )
    return {"status": "ok", **result}


@tool("run_cognitive_workflow",
      "Run a predefined multi-step cognitive workflow. "
      "AUTO-INVOKE when: (1) 'before_edit' — ALWAYS before editing files; "
      "(2) 'after_edit' — ALWAYS after completing an edit; "
      "(3) 'session_start' — at the beginning of each session; "
      "(4) 'on_error' — when an error occurs (searches + hypothesizes + checks impasse); "
      "(5) 'debugging' — when debugging with unclear cause (multi-hypothesis + memory); "
      "(6) 'test_failure' — when tests fail (hypothesis + impasse if repeated); "
      "(7) 'code_review' — before merging/reviewing code changes; "
      "(8) 'after_success' — after successful completion (compile procedure + celebrate). "
      "This is the PREFERRED way to use cognitive tools — it chains them automatically.",
      {"workflow": {"type": "string",
                    "enum": ["before_edit", "after_edit", "full_task", "session_start",
                             "on_error", "debugging", "test_failure", "code_review", "after_success"],
                    "description": "Which workflow to run"},
       "task_description": {"type": "string", "description": "What you're doing"},
       "domain": {"type": "string", "description": "Domain: build, security, ui, debugging"},
       "have_read_target": {"type": "boolean", "description": "Have you read the file?"},
       "lines_changed": {"type": "number", "description": "Approx lines being changed"},
       "goal": {"type": "string", "description": "Original user goal (for after_edit/full_task)"},
       "current_state": {"type": "string", "description": "Current state (for after_edit)"},
       "lesson_learned": {"type": "string", "description": "What was learned (for after_edit)"},
       "session_id": {"type": "string",
                      "description": "Optional stable session identifier for persisting schema handoff across workflow calls"},
       "attempts": {"type": "number", "description": "Number of attempts (for on_error/test_failure)"},
       "hypotheses": {"type": "array", "items": {"type": "object"},
                      "description": "Pre-formed hypotheses for debugging workflow"},
       "steps_taken": {"type": "array", "items": {"type": "string"},
                       "description": "Steps taken (for after_success procedure recording)"},
       "schema_memory_ids": {"type": "array", "items": {"type": "number"},
                             "description": "Schema IDs that informed the successful or failed transfer"},
       "schema_example_memory_id": {"type": "number",
                                    "description": "Optional example memory to attach to schema calibration"},
       "schema_outcome": {"type": "string", "enum": ["success", "failure", "partial"],
                          "description": "Outcome for matched schemas in after_success/after_edit/full_task"}},
      ["workflow", "task_description"])
def tool_run_cognitive_workflow(args):
    workflow_name = args["workflow"]
    task = args["task_description"]
    results = {}
    workflow_session_id = _workflow_session_id(workflow_name, args)

    # ── on_error: search + hypothesize + check impasse ────────────────
    if workflow_name == "on_error":
        try:
            results["diagnosis"] = tool_error_diagnosis({
                "error_text": task,
                "context": args.get("current_state", args.get("goal", "")),
                "domain": args.get("domain", "debugging"),
            })
        except Exception:
            pass

        results["local_memories"] = tool_recall_memories({
            "query": task, "memory_type": "episodic", "max_results": 5,
        })
        results["cross_project"] = tool_cross_project_search({
            "query": task, "max_results": 5,
        })

        attempts = int(args.get("attempts", 1))
        is_retry = attempts > 1

        results["antipatterns"] = tool_check_antipatterns({
            "proposed_action": f"fix error: {task}",
            "is_retry": is_retry,
        })

        # NEW: Auto-generate hypotheses about the error cause
        local_count = results["local_memories"].get("count", 0)
        cross_count = results["cross_project"].get("count", 0)

        if local_count == 0 and cross_count == 0:
            # No past context → generate hypotheses
            results["hypothesis_hint"] = (
                "No past memories match this error. Use multi_hypothesis to "
                "enumerate possible causes before attempting a fix."
            )

        # NEW: If 3+ attempts, trigger impasse detection
        if attempts >= 3:
            results["impasse"] = tool_detect_impasse({
                "original_goal": args.get("goal", task),
                "stuck_on": task,
                "attempts": attempts,
                "approaches_tried": args.get("steps_taken", []),
            })
            results["advice"] = (
                f"IMPASSE after {attempts} attempts. "
                f"Found {local_count} local + {cross_count} cross-project memories. "
                f"Decompose the problem using the subgoal suggestions."
            )
        else:
            results["advice"] = (
                f"Found {local_count} local + {cross_count} cross-project memories. "
                f"Review them before attempting a fix."
            )
        results["matched_schema_ids"] = _collect_schema_memory_ids(results)
        if results["matched_schema_ids"]:
            _store_recent_schema_ids(workflow_session_id, results["matched_schema_ids"])
        return {"status": "ok", "workflow": workflow_name, **results}

    # ── debugging: abduction → hypothesis → impasse ─────────────────
    if workflow_name == "debugging":
        # Step 1: Prepare context
        results["context"] = tool_prepare_context({
            "task_description": task, "domain": "debugging",
        })

        # Step 1.5 (NEW): Abductive reasoning — generate hypotheses from observations
        observations = args.get("observations", [])
        if observations:
            results["abductive"] = tool_abductive_explain({
                "observations": observations,
                "context": args.get("current_state", task),
                "domain": "debugging",
            })

        # Step 2: Multi-hypothesis reasoning (MUST have 2+ hypotheses)
        hypotheses = args.get("hypotheses", [])
        if len(hypotheses) >= 2:
            results["hypotheses"] = tool_multi_hypothesis({
                "problem": task,
                "hypotheses": hypotheses,
                "context": args.get("current_state", ""),
            })
        elif not observations:
            results["hypothesis_hint"] = (
                "Debugging workflow works best with observations (for abduction) "
                "or hypotheses (for Bayesian evaluation). Provide 'observations' "
                "(surprising facts) or 'hypotheses' (candidate explanations)."
            )

        # Step 3: Check for impasse
        attempts = int(args.get("attempts", 1))
        if attempts >= 3:
            results["impasse"] = tool_detect_impasse({
                "original_goal": task,
                "stuck_on": args.get("current_state", task),
                "attempts": attempts,
            })

        results["matched_schema_ids"] = _collect_schema_memory_ids(results)
        if results["matched_schema_ids"]:
            _store_recent_schema_ids(workflow_session_id, results["matched_schema_ids"])
        return {"status": "ok", "workflow": workflow_name, **results}

    # ── test_failure: hypothesis about why + impasse if repeated ──────
    if workflow_name == "test_failure":
        # Step 1: Search for past test failures
        results["past_failures"] = tool_recall_memories({
            "query": f"test failure {task}",
            "memory_type": "episodic",
            "max_results": 3,
        })

        # Step 2: Check for compiled fix procedures
        results["known_fixes"] = tool_recall_procedure({"query": f"fix test {task}"})

        # Step 3: Reflect on progress
        attempts = int(args.get("attempts", 1))
        results["reflection"] = tool_reflect({
            "goal": f"Fix failing test: {task}",
            "current_state": args.get("current_state", "test still failing"),
            "attempts_on_current_step": attempts,
        })

        # Step 4: If repeated failure, trigger impasse
        if attempts >= 3:
            results["impasse"] = tool_detect_impasse({
                "original_goal": f"Fix test: {task}",
                "stuck_on": args.get("current_state", "test keeps failing"),
                "attempts": attempts,
                "approaches_tried": args.get("steps_taken", []),
            })
            results["action"] = "IMPASSE — use subgoal suggestions to decompose the test failure."
        elif results["known_fixes"].get("found"):
            results["action"] = "Compiled fix procedure found — follow the steps."
        else:
            results["action"] = (
                "Use multi_hypothesis to enumerate possible causes of the test failure "
                "before attempting another fix."
            )
        results["matched_schema_ids"] = _collect_schema_memory_ids(results)
        if results["matched_schema_ids"]:
            _store_recent_schema_ids(workflow_session_id, results["matched_schema_ids"])
        return {"status": "ok", "workflow": workflow_name, **results}

    # ── code_review: security + dependencies + confidence ─────────────
    if workflow_name == "code_review":
        # Step 1: Prepare context with security focus
        results["context"] = tool_prepare_context({
            "task_description": task,
            "domain": args.get("domain", "security"),
        })

        # Step 2: Anti-pattern check
        results["antipatterns"] = tool_check_antipatterns({
            "proposed_action": task,
            "lines_changed": args.get("lines_changed", 0),
            "modifies_config": any(w in task.lower() for w in
                                   ["config", "settings", "env", "permissions"]),
        })

        # Step 3: Bayesian confidence check
        results["confidence"] = tool_confidence_check({
            "action": task,
            "have_read_target": args.get("have_read_target", True),
            "dependencies_clear": True,
        })

        # Step 4: Security check via Prolog if available
        if _prolog_available:
            try:
                results["security"] = tool_prolog_validate_security({
                    "action": task,
                })
            except Exception:
                pass

        # Aggregate
        conf = results["confidence"]
        ap = results["antipatterns"]
        if conf.get("level") == "LOW":
            results["verdict"] = "BLOCK — low confidence, do not merge without addressing concerns."
        elif not ap.get("safe_to_proceed"):
            results["verdict"] = "REVIEW NEEDED — anti-pattern warnings require attention."
        else:
            results["verdict"] = f"APPROVE — confidence {conf.get('evidence_db', 0):+.0f} db, no anti-patterns."

        return {"status": "ok", "workflow": workflow_name, **results}

    # ── after_success: record procedure + save lesson + celebrate ─────
    if workflow_name == "after_success":
        goal = args.get("goal", task)
        steps = args.get("steps_taken", [])
        schema_ids = [int(v) for v in args.get("schema_memory_ids", [])]
        if not schema_ids:
            schema_ids = _load_recent_schema_ids(workflow_session_id)
        schema_ids, degraded_schema_ids = _trusted_schema_ids(schema_ids)
        schema_example_memory_id = args.get("schema_example_memory_id")
        schema_outcome = args.get("schema_outcome", "success")

        # Step 1: Record procedure for compilation (ACT-R)
        if steps:
            # Create a pattern name from the task
            pattern_name = "_".join(task.lower().split()[:3]).replace("/", "_")
            results["procedure"] = tool_record_procedure({
                "pattern_name": pattern_name,
                "steps": steps,
                "success": True,
            })

        # Step 2: Save lesson
        lesson = args.get("lesson_learned", "")
        if lesson:
            results["memory"] = tool_save_memory({
                "memory_type": "episodic",
                "title": f"Success: {task[:60]}",
                "content": f"Goal: {goal}\nSteps: {', '.join(steps) if steps else 'N/A'}\nLesson: {lesson}",
                "category": args.get("domain", "general"),
                "keywords": ",".join(task.lower().split()[:5]),
            })

        # Step 2.5: Calibrate schema-guided transfer if caller provides schema IDs.
        if schema_ids:
            example_id = schema_example_memory_id
            if example_id is None and isinstance(results.get("memory"), dict):
                example_id = results["memory"].get("memory_id")
            results["schema_outcomes"] = []
            for schema_id in schema_ids:
                results["schema_outcomes"].append(tool_record_schema_outcome({
                    "schema_memory_id": schema_id,
                    "outcome": schema_outcome,
                    "example_memory_id": example_id,
                    "note": f"Workflow after_success for task: {task[:120]}",
                }))

        # Step 3: Reflect (should be on-track)
        results["reflection"] = tool_reflect({
            "goal": goal,
            "current_state": "completed successfully",
            "attempts_on_current_step": 1,
        })

        # Step 4: Resolve any open calibration entries as success
        results["calibration_note"] = (
            "If you had a confidence prediction for this task, "
            "call record_outcome with outcome='success' to improve calibration."
        )
        results["matched_schema_ids"] = schema_ids
        if degraded_schema_ids:
            results["skipped_schema_ids"] = degraded_schema_ids
            results["schema_skip_note"] = (
                "Some recent schema handoffs were skipped because repeated failures "
                "have degraded their transfer trust."
            )

        return {"status": "ok", "workflow": workflow_name, **results}

    # ── session_start: messages + recall + context + consolidation ─────
    if workflow_name == "session_start":
        # Clear stale working memory from previous sessions
        try:
            db().wm_clear_all()
        except Exception:
            pass

        # Fire-and-forget embedding model warmup so the first recall_memories
        # call doesn't pay the 5-30s sentence-transformers load latency.
        try:
            import embedding_utils
            results["embedding_warmup"] = {
                "started": embedding_utils.warmup_async()
            }
        except Exception as exc:
            results["embedding_warmup"] = {"error": str(exc)}

        # Seed self-knowledge (tool/project/antipattern memories + procedures)
        # Must run AFTER wm_clear so the idempotency flag starts clean
        try:
            seed_result = _seed_self_knowledge()
            results["self_knowledge"] = seed_result
        except Exception as exc:
            results["self_knowledge"] = {"status": "error", "error": str(exc)}

        results["magichat"] = tool_check_magichat_messages({})

        results["recent_memories"] = tool_recall_memories({
            "memory_type": "episodic", "max_results": 5,
        })

        results["instances"] = tool_list_instances({})

        # Check for open impasses from previous sessions
        open_impasses = db().get_open_impasses()
        if open_impasses:
            results["open_impasses"] = [{
                "id": i["id"],
                "goal": i["original_goal"][:80],
                "stuck": i["stuck_description"][:80],
                "attempts": i["attempts"],
            } for i in open_impasses[:3]]

        # Report compiled procedures count
        compiled = db().get_compiled_patterns()
        results["compiled_procedures"] = len(compiled)

        if task and task != "session_start":
            results["context"] = tool_prepare_context({
                "task_description": task,
                "domain": args.get("domain"),
            })
            # Look for compiled procedures matching the task
            try:
                matching = db().find_matching_pattern(task)
                if matching:
                    results["matching_procedures"] = [{
                        "pattern": p["pattern_name"],
                        "steps": json.loads(p["steps"]),
                        "success_count": p["success_count"],
                    } for p in matching[:3]]
            except Exception:
                pass

        try:
            results["consolidation"] = tool_memory_consolidate({})
        except Exception:
            pass

        # NEW: Report calibration stats if available
        try:
            cal = db().get_calibration_stats()
            if cal.get("total", 0) > 0:
                results["calibration"] = cal
        except Exception:
            pass

        # NEW v6: Spaced repetition review queue
        try:
            due_for_review = tool_spaced_review({"max_results": 5})
            due_count = due_for_review.get("due_count", 0)
            if due_count > 0:
                results["spaced_review"] = due_for_review
        except Exception:
            due_count = 0

        # NEW v6: Experience replay (sleep consolidation)
        try:
            replay = tool_experience_replay({"days": 7, "auto_link": True})
            results["experience_replay"] = {
                "episodes": replay.get("episodes_replayed", 0),
                "patterns": len(replay.get("patterns_found", [])),
                "new_links": replay.get("links_created", 0),
            }
        except Exception:
            pass

        # NEW v6: Metacognitive routing stats
        try:
            meta_stats = db().get_metacognitive_stats()
            if any(v["total"] > 0 for v in meta_stats.values()):
                results["metacognitive_stats"] = meta_stats
        except Exception:
            pass

        msg_count = results["magichat"].get("count", 0)
        inst_count = results["instances"].get("count", 0)
        mem_count = results["recent_memories"].get("count", 0)
        imp_count = len(results.get("open_impasses", []))
        review_msg = f" Reviews due: {due_count}." if due_count else ""
        results["summary"] = (
            f"Session started. "
            f"MagicHat: {msg_count} unread. "
            f"Instances: {inst_count} active. "
            f"Memories: {mem_count} recent. "
            f"Compiled procedures: {results['compiled_procedures']}."
            + review_msg
            + (f" Open impasses: {imp_count} — resolve before starting new work." if imp_count else "")
        )
        return {"status": "ok", "workflow": workflow_name, **results}

    # ── before_edit: metacognitive route + context + confidence + antipatterns
    if workflow_name in ("before_edit", "full_task"):
        # NEW v6: Metacognitive routing — decide fast or slow approach
        try:
            results["metacognitive"] = tool_metacognitive_route({
                "task_description": task,
                "domain": args.get("domain", "general"),
            })
        except Exception:
            pass

        results["context"] = tool_prepare_context({
            "task_description": task,
            "domain": args.get("domain")
        })

        results["confidence"] = tool_confidence_check({
            "action": task,
            "have_read_target": args.get("have_read_target", False),
            "dependencies_clear": args.get("have_read_target", False),
        })

        results["antipatterns"] = tool_check_antipatterns({
            "proposed_action": task,
            "lines_changed": args.get("lines_changed", 0),
        })

        # If context has compiled procedure, highlight it
        ctx = results.get("context", {})
        briefing = ctx.get("briefing", {})
        if briefing.get("compiled_procedure"):
            results["compiled_procedure"] = briefing["compiled_procedure"]

        # Check metacognitive recommendation
        meta = results.get("metacognitive", {})
        if meta.get("route") == "fast" and meta.get("procedure"):
            results["recommendation"] = (
                f"FAST PATH — Follow compiled procedure: {meta['procedure']['name']}. "
                f"({meta['procedure'].get('success_count', 0)} past successes)"
            )
        else:
            conf = results["confidence"]
            ap = results["antipatterns"]
            if conf.get("level") == "LOW":
                results["recommendation"] = "STOP — confidence too low. Address concerns first."
            elif not ap.get("safe_to_proceed"):
                results["recommendation"] = "CAUTION — anti-pattern warnings detected. Review before proceeding."
            else:
                results["recommendation"] = "PROCEED — context loaded, confidence OK, no anti-patterns."
        results["matched_schema_ids"] = _collect_schema_memory_ids(results)
        if results["matched_schema_ids"]:
            _store_recent_schema_ids(workflow_session_id, results["matched_schema_ids"])

    # ── after_edit: reflect + save lesson + record procedure ──────────
    if workflow_name in ("after_edit", "full_task"):
        goal = args.get("goal", task)
        current = args.get("current_state", "completed")

        results["reflection"] = tool_reflect({
            "goal": goal,
            "current_state": current,
            "attempts_on_current_step": int(args.get("attempts", 1)),
        })

        # Save lesson if provided
        lesson = args.get("lesson_learned")
        if lesson:
            results["memory"] = tool_save_memory({
                "memory_type": "episodic",
                "title": f"Lesson from: {task[:60]}",
                "content": lesson,
                "category": args.get("domain", "general"),
                "keywords": ",".join(task.lower().split()[:5]),
            })

        # NEW: Record procedure on success (ACT-R compilation)
        steps = args.get("steps_taken", [])
        if steps and "success" in current.lower():
            pattern_name = "_".join(task.lower().split()[:3]).replace("/", "_")
            results["procedure"] = tool_record_procedure({
                "pattern_name": pattern_name,
                "steps": steps,
                "success": True,
            })

        schema_outcome = args.get("schema_outcome")
        if schema_outcome:
            schema_ids = [int(v) for v in args.get("schema_memory_ids", [])]
            if not schema_ids:
                schema_ids = _load_recent_schema_ids(workflow_session_id)
            schema_ids, degraded_schema_ids = _trusted_schema_ids(schema_ids)
            example_id = args.get("schema_example_memory_id")
            if example_id is None and isinstance(results.get("memory"), dict):
                example_id = results["memory"].get("memory_id")
            note = args.get("lesson_learned") or current
            if schema_ids:
                results["schema_outcomes"] = []
                for schema_id in schema_ids:
                    outcome_args = {
                        "schema_memory_id": schema_id,
                        "outcome": schema_outcome,
                        "example_memory_id": example_id,
                        "note": note,
                    }
                    if example_id is None and note:
                        outcome_args["example_title"] = f"Schema outcome: {schema_outcome} for {task[:40]}"
                        outcome_args["example_content"] = (
                            f"Task: {task}\nState: {current}\nGoal: {goal}"
                        )
                        outcome_args["example_category"] = args.get("domain", "general")
                    results["schema_outcomes"].append(tool_record_schema_outcome(outcome_args))
            if schema_ids:
                results["matched_schema_ids"] = schema_ids
            if degraded_schema_ids:
                results["skipped_schema_ids"] = degraded_schema_ids

        results["matched_schema_ids"] = _collect_schema_memory_ids(results)
        if results["matched_schema_ids"]:
            _store_recent_schema_ids(workflow_session_id, results["matched_schema_ids"])

    return {"status": "ok", "workflow": workflow_name, **results}


@tool("cross_project_search",
      "Search memories across ALL projects — both global and project-scoped. "
      "AUTO-INVOKE when: (1) user says 'search all projects', 'which project had X'; "
      "(2) encountering a problem that might exist in another codebase (DPI, build, security); "
      "(3) user asks 'have we solved this before'. Searches Serial_to_Google_Doc, OpenClaw, DAB, etc.",
      {"query": {"type": "string", "description": "Search query"},
       "max_results": {"type": "number", "description": "Max results (default 10)"}},
      ["query"])
def tool_cross_project_search(args):
    results = db().cross_project_search(
        args["query"],
        int(args.get("max_results", 10)),
        instance_id=args.get("instance_id"),
    )
    return {"status": "ok", "results": results, "count": len(results)}


# ═══════════════════════════════════════════════════════════════════════
#  CROSS-INSTANCE MEMORY SHARING (v9)
# ═══════════════════════════════════════════════════════════════════════

@tool("share_memory",
      "Share a private memory from an instance's local DB to the global shared DB. "
      "AUTO-INVOKE when: (1) instance discovers a solution useful to others; "
      "(2) user says 'share this with other instances'; "
      "(3) a procedural memory should be available project-wide.",
      {"instance_id": {"type": "string", "description": "Source instance ID"},
       "memory_id": {"type": "number", "description": "Memory ID in the instance's private DB"},
       "visibility": {"type": "string", "enum": ["global", "project"],
                      "description": "Target visibility: global (all instances) or project (same project). Default: global"}},
      ["instance_id", "memory_id"])
def tool_share_memory(args):
    result = db().share_memory_to_global(
        instance_id=args["instance_id"],
        memory_id=int(args["memory_id"]),
        visibility=args.get("visibility", "global"),
    )
    return result


@tool("broadcast_memory",
      "Send a notification to other instances about a memory or event. "
      "AUTO-INVOKE when: (1) a critical bug is found that affects other projects; "
      "(2) a shared dependency is updated; (3) a build pattern changes; "
      "(4) user says 'notify other instances'.",
      {"source_instance_id": {"type": "string", "description": "Sending instance ID"},
       "memory_id": {"type": "number", "description": "Memory ID in shared DB to broadcast about"},
       "broadcast_type": {"type": "string", "enum": ["shared", "alert", "update", "request"],
                          "description": "Type: shared (new shared memory), alert (urgent), update (info), request (need help)"},
       "message": {"type": "string", "description": "Human-readable broadcast message"},
       "target_instance_id": {"type": "string",
                              "description": "Target instance ID, or omit for all instances"}},
      ["source_instance_id", "memory_id", "message"])
def tool_broadcast_memory(args):
    bcast_id = db().broadcast_memory(
        source_instance_id=args["source_instance_id"],
        memory_id=int(args["memory_id"]),
        broadcast_type=args.get("broadcast_type", "shared"),
        message=args["message"],
        target_instance_id=args.get("target_instance_id"),
    )
    return {"status": "ok", "broadcast_id": bcast_id}


@tool("receive_broadcasts",
      "Poll for memory broadcast notifications from other instances. "
      "AUTO-INVOKE at session start and periodically during long sessions. "
      "Returns new shared memories, alerts, and requests from peer instances.",
      {"instance_id": {"type": "string", "description": "This instance's ID"},
       "since_ms": {"type": "number",
                    "description": "Only return broadcasts after this timestamp (epoch ms). Omit for all pending."},
       "mark_delivered": {"type": "boolean",
                          "description": "Mark broadcasts as delivered after reading (default true)"}},
      ["instance_id"])
def tool_receive_broadcasts(args):
    results = db().receive_broadcasts(
        instance_id=args["instance_id"],
        since_ms=args.get("since_ms"),
        mark_delivered=args.get("mark_delivered", True),
    )
    return {"status": "ok", "broadcasts": results, "count": len(results)}


@tool("instance_memory_stats",
      "Get memory statistics for a specific instance — both private DB and shared DB contributions. "
      "AUTO-INVOKE when: (1) user asks 'how many memories does instance X have'; "
      "(2) monitoring instance health; (3) checking for pending broadcasts.",
      {"instance_id": {"type": "string", "description": "Instance ID to check"}},
      ["instance_id"])
def tool_instance_memory_stats(args):
    return db().instance_memory_stats(args["instance_id"])


@tool("list_instance_dbs",
      "List all instance-scoped memory databases with their memory counts and sizes. "
      "AUTO-INVOKE when: (1) user asks 'which instances have private memories'; "
      "(2) auditing memory distribution across instances.",
      {},
      [])
def tool_list_instance_dbs(args):
    results = db().list_instance_dbs()
    return {"status": "ok", "instance_dbs": results, "count": len(results)}


# ═══════════════════════════════════════════════════════════════════════
#  AGENT TEAMS: Coordinated Multi-Instance Work (v9)
# ═══════════════════════════════════════════════════════════════════════

@tool("decompose_task",
      "Analyze a task and decompose it into subtasks for parallel execution. "
      "Uses domain detection, complexity estimation, and past memory search. "
      "AUTO-INVOKE before create_team when the user gives a high-level task. "
      "The Wizard should REFINE these suggestions with its own analysis.",
      {"task": {"type": "string", "description": "Full task description to decompose"},
       "max_subtasks": {"type": "number", "description": "Max subtasks to generate (default 7)"}},
      ["task"])
def tool_decompose_task(args):
    result = db().decompose_task(
        args["task"],
        int(args.get("max_subtasks", 7)),
    )
    return {"status": "ok", **result}


def _team_subtasks_from_context(team_id: str) -> list[str]:
    """Return ordered subtask entries stored in team context."""
    context = db().get_team_context(team_id)
    keyed = []
    for item in context:
        key = item.get("key", "")
        if not key.startswith("subtask_"):
            continue
        try:
            index = int(key.split("_", 1)[1])
        except Exception:
            index = len(keyed)
        keyed.append((index, item.get("value", "").strip()))
    keyed.sort(key=lambda entry: entry[0])
    return [value for _, value in keyed if value]


def _slug_fragment(value: str, fallback: str) -> str:
    """Create a safe, short name fragment for worker display names."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    if not cleaned:
        return fallback
    return cleaned[:24].strip("-") or fallback


def _build_director_plan(team: dict, subtasks: list[str], fenrus_available: bool) -> str:
    """Build the initial approved plan recorded by Wizard Erasmus and Fenrus."""
    reviewer_line = (
        "Fenrus reviewed the draft, challenged weak sequencing, and tightened risks before approval."
        if fenrus_available else
        "Fenrus was unavailable, so Wizard Erasmus approved the initial plan solo and marked it for later review."
    )
    lines = [
        f"Approved team plan for {team['name']}",
        f"Directors: {'Wizard Erasmus and Fenrus' if fenrus_available else 'Wizard Erasmus'}",
        f"Goal: {team['task']}",
        reviewer_line,
        "Execution:",
    ]
    for index, subtask in enumerate(subtasks, start=1):
        lines.append(f"{index}. Assign worker {index} to: {subtask}")
    lines.extend([
        "Common rules:",
        "- Report changed files, commands run, and blockers before claiming completion.",
        "- Escalate to Wizard Erasmus and Fenrus when blocked, uncertain, or when the approach looks weak.",
        "- Keep work scoped to the assigned subtask unless directors reassign it.",
    ])
    return "\n".join(lines)


def _build_worker_instruction(team: dict, subtask: str, worker_index: int,
                              total_workers: int, approved_plan: str,
                              fenrus_available: bool) -> str:
    """Build the worker's first instruction packet."""
    approval_line = (
        "The following plan was approved by Wizard Erasmus and Fenrus after a brief review:"
        if fenrus_available else
        "The following plan was approved by Wizard Erasmus. Fenrus was unavailable for the first review pass:"
    )
    lines = [
        f"You are worker {worker_index} of {total_workers} for team {team['name']}.",
        f"Primary task: {team['task']}",
        f"Your assigned subtask: {subtask}",
        "",
        approval_line,
        approved_plan,
        "",
        "Execution requirements:",
        "- Work only on your subtask unless directors explicitly reassign you.",
        "- If your approach is wrong, weak, or blocked, expect Wizard Erasmus or Fenrus to redirect or stop you.",
        "- Before claiming completion, report changed files, commands run, verification, and remaining risks.",
        "- If blocked, state exactly what you are waiting on and what you tried already.",
    ]
    return "\n".join(lines)


def _build_fenrus_bootstrap_note(team: dict, approved_plan: str, worker_count: int) -> str:
    """Send Fenrus a short coordination note after workers are launched."""
    return "\n".join([
        f"Wizard Erasmus has approved the initial plan for team {team['name']} and launched {worker_count} workers.",
        "Your job is to challenge weak decisions briefly, watch worker execution, and redirect or fix problems when needed.",
        "Approved plan:",
        approved_plan,
    ])


@tool("create_team",
      "Create a coordinated agent team. If subtasks are omitted, the task is "
      "auto-decomposed using domain detection and complexity analysis. "
      "AUTO-INVOKE when: (1) user asks to 'split this work', 'use multiple instances'; "
      "(2) a large task naturally decomposes into independent parts; "
      "(3) user says 'team', 'coordinate', 'parallel work'.",
      {"name": {"type": "string", "description": "Team name (e.g., 'refactor-auth')"},
       "task": {"type": "string", "description": "Full task description for the team"},
       "subtasks": {"type": "array", "items": {"type": "string"},
                    "description": "Subtask descriptions (OPTIONAL — auto-decomposed if omitted)"},
       "worker_count": {"type": "number",
                        "description": "Number of workers (default: auto from decomposition)"}},
      ["name", "task"])
def tool_create_team(args):
    subtasks = args.get("subtasks") or []
    decomposition = None

    # Auto-decompose if no subtasks provided
    if not subtasks:
        decomposition = db().decompose_task(args["task"])
        subtasks = decomposition["subtasks"]

    worker_count = int(args.get("worker_count", len(subtasks) or 3))

    # Create team record
    team_id = db().create_team(
        name=args["name"],
        task=args["task"],
    )

    # Add overseer (Wizard itself)
    db().add_team_member(team_id, "wizard-main", role="overseer",
                         subtask="Monitor workers, maintain context, prevent drift")

    # Store initial context
    db().set_team_context(team_id, "original_task", args["task"], priority="critical")
    db().set_team_context(team_id, "worker_count", str(worker_count), priority="normal")

    # Create subtask context entries
    for i, st in enumerate(subtasks[:worker_count]):
        db().set_team_context(team_id, f"subtask_{i}", st, priority="high")

    result = {
        "status": "ok",
        "team_id": team_id,
        "subtasks": subtasks[:worker_count],
        "next_steps": [
            f"1. Preferred path: call bootstrap_team(team_id, project_path=...) to launch {worker_count} workers automatically",
            f"2. Manual path: create {worker_count} instances with create_instance for each subtask",
            "3. For each instance, call add_team_member(team_id, instance_id, subtask=...)",
            "4. Send instructions to each instance via send_to_instance",
            "5. Call start_team to mark team as active",
            "6. Periodically call team_status to monitor progress",
            "7. Use team_remind to send context reminders when workers drift",
        ]
    }

    if decomposition:
        result["auto_decomposition"] = {
            "domains": decomposition["domains"],
            "complexity": decomposition["complexity"],
            "recommended_workers": decomposition["recommended_workers"],
            "needs_sub_teams": decomposition["needs_sub_teams"],
            "sub_team_suggestion": decomposition.get("sub_team_suggestion"),
            "past_similar": decomposition.get("past_similar", []),
        }

    return result


@tool("bootstrap_team",
      "Launch worker instances for an existing team, record the Erasmus/Fenrus-approved plan, "
      "and dispatch each subtask to a worker. Safe to call once per team after create_team.",
      {"team_id": {"type": "string", "description": "Team ID created earlier"},
       "project_path": {"type": "string", "description": "Project path opened for each worker instance"},
       "worker_launch_command": {"type": "string", "description": "CLI command used for workers (default: claude)"},
       "notify_fenrus": {"type": "boolean", "description": "Send the approved-plan packet to Fenrus if attached (default: true)"},
       "worker_role": {"type": "string", "enum": ["worker", "reviewer", "tester"],
                       "description": "Role stored for launched members (default: worker)"}},
      ["team_id", "project_path"])
def tool_bootstrap_team(args):
    team = db().get_team(args["team_id"])
    if not team:
        return {"status": "error", "msg": "Team not found"}

    subtasks = _team_subtasks_from_context(args["team_id"])
    if not subtasks:
        subtasks = [team["task"]]

    team_context = db().get_team_context(args["team_id"])
    fenrus_instance_id = None
    for item in team_context:
        if item.get("key") == "fenrus_instance_id" and item.get("value"):
            fenrus_instance_id = item["value"]
            break

    existing_workers = [
        member for member in team.get("members", [])
        if member.get("instance_id") not in {"wizard-main", fenrus_instance_id}
    ]
    if existing_workers:
        return {
            "status": "ok",
            "team_id": args["team_id"],
            "already_bootstrapped": True,
            "workers": [{
                "instance_id": member.get("instance_id"),
                "role": member.get("role"),
                "subtask": member.get("subtask"),
                "status": member.get("status"),
            } for member in existing_workers],
            "message": "Team already has launched workers.",
        }

    worker_launch_command = (args.get("worker_launch_command") or "claude").strip() or "claude"
    worker_role = args.get("worker_role", "worker")
    approved_plan = _build_director_plan(team, subtasks, bool(fenrus_instance_id))
    db().set_team_context(args["team_id"], "approved_plan", approved_plan, priority="critical")
    db().append_team_event(
        team_id=args["team_id"],
        event_type="plan_approved",
        severity="info",
        source="wizard-bootstrap",
        summary="Wizard Erasmus approved the initial team plan with Fenrus review." if fenrus_instance_id else "Wizard Erasmus approved the initial team plan.",
        details_json={"subtasks": subtasks, "fenrus_attached": bool(fenrus_instance_id)},
        confidence=0.85 if fenrus_instance_id else 0.7,
        auto_applied=True,
    )

    launched_workers = []
    failures = []
    for index, subtask in enumerate(subtasks, start=1):
        worker_name = f"{_slug_fragment(team['name'], 'team')}-w{index}-{_slug_fragment(subtask, 'task')}"
        instruction = _build_worker_instruction(team, subtask, index, len(subtasks), approved_plan, bool(fenrus_instance_id))
        create_result = tool_create_instance({
            "project_path": args["project_path"],
            "project_name": worker_name,
            "launch_command": worker_launch_command,
            "initial_instruction": instruction,
        })
        if create_result.get("status") != "ok":
            failures.append({
                "subtask": subtask,
                "msg": create_result.get("msg", "Instance launch failed"),
            })
            db().append_team_event(
                team_id=args["team_id"],
                event_type="bootstrap_worker_failed",
                severity="error",
                source="wizard-bootstrap",
                summary=f"Failed to launch worker {index} for subtask: {subtask}",
                details_json=create_result,
                confidence=0.35,
                auto_applied=True,
            )
            continue

        db().add_team_member(
            args["team_id"],
            create_result["instance_id"],
            role=worker_role,
            subtask=subtask,
        )
        db().update_team_member(
            args["team_id"],
            create_result["instance_id"],
            status="working",
            progress="Bootstrapped with approved plan",
            last_checked=int(time.time() * 1000),
        )
        db().append_team_event(
            team_id=args["team_id"],
            instance_id=create_result["instance_id"],
            event_type="bootstrap_worker",
            severity="info",
            source="wizard-bootstrap",
            summary=f"Launched worker {create_result['instance_id']} for subtask: {subtask}",
            details_json={"project_name": worker_name, "launch_command": worker_launch_command},
            confidence=0.9,
            auto_applied=True,
        )
        launched_workers.append({
            "instance_id": create_result["instance_id"],
            "project_name": worker_name,
            "subtask": subtask,
            "role": worker_role,
            "launch_command": worker_launch_command,
        })

    fenrus_notified = False
    if fenrus_instance_id and args.get("notify_fenrus", True):
        fenrus_result = tool_send_to_instance({
            "instance_id": fenrus_instance_id,
            "instruction": _build_fenrus_bootstrap_note(team, approved_plan, len(launched_workers)),
        })
        fenrus_notified = fenrus_result.get("status") == "ok"
        if not fenrus_notified:
            db().append_team_event(
                team_id=args["team_id"],
                instance_id=fenrus_instance_id,
                event_type="fenrus_notify_failed",
                severity="warning",
                source="wizard-bootstrap",
                summary="Failed to deliver the approved plan packet to Fenrus.",
                details_json=fenrus_result,
                confidence=0.5,
                auto_applied=True,
            )

    if launched_workers:
        db().update_team_status(args["team_id"], "active")

    return {
        "status": "ok" if launched_workers else "error",
        "team_id": args["team_id"],
        "approved_plan": approved_plan,
        "approved_by": ["Wizard Erasmus"] + (["Fenrus"] if fenrus_instance_id else []),
        "workers": launched_workers,
        "failures": failures,
        "fenrus_notified": fenrus_notified,
        "team_started": bool(launched_workers),
        "message": f"Bootstrapped {len(launched_workers)} worker(s)." if launched_workers else "No workers were launched.",
    }


@tool("add_team_member",
      "Add an instance to a team as a worker or specialist role.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "instance_id": {"type": "string", "description": "Instance ID to add"},
       "role": {"type": "string", "enum": ["worker", "reviewer", "tester"],
                "description": "Role: worker (default), reviewer, tester"},
       "subtask": {"type": "string", "description": "Specific subtask for this member"}},
      ["team_id", "instance_id"])
def tool_add_team_member(args):
    db().add_team_member(
        team_id=args["team_id"],
        instance_id=args["instance_id"],
        role=args.get("role", "worker"),
        subtask=args.get("subtask"),
    )
    return {"status": "ok"}


@tool("start_team",
      "Mark a team as active — all members assigned, work begins. "
      "The overseer (Wizard) will start monitoring workers.",
      {"team_id": {"type": "string", "description": "Team ID to activate"}},
      ["team_id"])
def tool_start_team(args):
    db().update_team_status(args["team_id"], "active")
    team = db().get_team(args["team_id"])
    if not team:
        return {"error": "Team not found"}
    return {
        "status": "ok",
        "team_id": args["team_id"],
        "members": len(team.get("members", [])),
        "note": "Team is now active. Monitor with team_status, remind with team_remind."
    }


@tool("team_status",
      "Get comprehensive status of all team members — their subtasks, progress, "
      "and when they were last checked. The overseer's primary monitoring tool. "
      "AUTO-INVOKE when: (1) periodically during team work; (2) user asks 'how are they doing'; "
      "(3) after sending instructions to workers.",
      {"team_id": {"type": "string", "description": "Team ID to check"}},
      ["team_id"])
def tool_team_status(args):
    team = db().get_team(args["team_id"])
    if not team:
        return {"error": "Team not found"}

    context = db().get_team_context(args["team_id"])

    # Compute staleness for each member
    now = int(time.time() * 1000)
    for m in team.get("members", []):
        last = m.get("last_checked")
        if last:
            m["minutes_since_check"] = round((now - last) / 60000, 1)
        else:
            m["minutes_since_check"] = None

    return {
        "team": {
            "id": team["id"],
            "name": team["name"],
            "task": team["task"],
            "status": team["status"],
        },
        "members": team.get("members", []),
        "beliefs": team.get("beliefs", []),
        "dependencies": team.get("dependencies", []),
        "context_items": len(context),
        "context": [{
            "key": c["key"],
            "value": c["value"][:100],
            "priority": c["priority"],
        } for c in context[:10]],
    }


@tool("sync_team_coordination",
      "Refresh belief cards and dependency edges for one team or all active teams. "
      "Use this before reading plugin state when you want the overseer's coordination view to be current.",
      {"team_id": {"type": "string", "description": "Optional team ID. If omitted, all active teams are synced."}},
      [])
def tool_sync_team_coordination(args=None):
    args = args or {}
    if args.get("team_id"):
        return _sync_team_coordination(args["team_id"])

    results = []
    for team in db().list_active_teams():
        results.append(_sync_team_coordination(team["id"]))
    return {
        "status": "ok",
        "teams_synced": len(results),
        "results": results,
    }


@tool("update_team_belief",
      "Write or override the overseer's belief card for a worker. Manual belief cards are preserved across automatic syncs.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "instance_id": {"type": "string", "description": "Worker instance ID"},
       "belief_summary": {"type": "string", "description": "One-line summary of what the overseer believes about this worker"},
       "current_focus": {"type": "string", "description": "Current focus or task"},
       "believed_state": {"type": "string", "description": "What the worker likely believes about the task"},
       "blocker": {"type": "string", "description": "Current blocker, if any"},
       "next_step": {"type": "string", "description": "Expected next step"},
       "confidence": {"type": "number", "description": "Belief confidence from 0 to 1"}} ,
      ["team_id", "instance_id", "belief_summary"])
def tool_update_team_belief(args):
    team = db().get_team(args["team_id"])
    if not team:
        return {"status": "error", "msg": "Team not found"}
    member = next((item for item in team.get("members", []) if item["instance_id"] == args["instance_id"]), None)
    if not member:
        return {"status": "error", "msg": "Team member not found"}

    db().set_team_belief(
        team_id=args["team_id"],
        instance_id=args["instance_id"],
        belief_summary=args["belief_summary"],
        current_focus=args.get("current_focus"),
        believed_state=args.get("believed_state"),
        blocker=args.get("blocker"),
        next_step=args.get("next_step"),
        confidence=float(args.get("confidence", 0.8)),
        source="manual:plugin",
    )
    return {"status": "ok"}


@tool("set_team_dependency",
      "Declare a worker dependency explicitly. Use for blocked-on-worker, blocked-on-tool, or verification dependencies.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "source_instance_id": {"type": "string", "description": "Worker that owns the dependency"},
       "target_instance_id": {"type": "string", "description": "Target worker instance when dependency_kind is worker"},
       "dependency_kind": {"type": "string", "enum": ["worker", "tool", "verification", "context", "external"],
                           "description": "Dependency type"},
       "dependency_label": {"type": "string", "description": "Human-readable dependency label"},
       "blocking": {"type": "boolean", "description": "Whether this dependency currently blocks progress"},
       "status": {"type": "string", "enum": ["active", "resolved"], "description": "Dependency status"}} ,
      ["team_id", "source_instance_id", "dependency_kind", "dependency_label"])
def tool_set_team_dependency(args):
    team = db().get_team(args["team_id"])
    if not team:
        return {"status": "error", "msg": "Team not found"}
    member = next((item for item in team.get("members", []) if item["instance_id"] == args["source_instance_id"]), None)
    if not member:
        return {"status": "error", "msg": "Source team member not found"}

    waiting_on_target = args.get("target_instance_id") or args.get("dependency_label")
    db().update_team_member(
        args["team_id"],
        args["source_instance_id"],
        waiting_on_type=args.get("dependency_kind", "worker"),
        waiting_on_target=waiting_on_target,
        dependency_note=args["dependency_label"],
        last_checked=int(time.time() * 1000),
    )
    db().replace_team_dependencies(args["team_id"], args["source_instance_id"], [], source="manual:plugin")
    db().set_team_dependency(
        team_id=args["team_id"],
        source_instance_id=args["source_instance_id"],
        target_instance_id=args.get("target_instance_id"),
        dependency_kind=args.get("dependency_kind", "worker"),
        dependency_label=args["dependency_label"],
        blocking=bool(args.get("blocking", True)),
        status=args.get("status", "active"),
        source="manual:plugin",
    )
    return {"status": "ok"}


@tool("update_team_member_status",
      "Update a team member's status and progress notes. "
      "AUTO-INVOKE after reading a worker's output via read_instance_output or DAB OCR.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "instance_id": {"type": "string", "description": "Instance ID"},
       "status": {"type": "string", "enum": ["assigned", "working", "stuck", "reviewing", "done", "blocked", "recovering", "paused", "replaced"],
                  "description": "Member status"},
       "progress": {"type": "string", "description": "Free-text progress notes from latest observation"},
       "waiting_on_type": {"type": "string", "enum": ["worker", "tool", "verification", "context", "external"],
                           "description": "Optional dependency type"},
       "waiting_on_target": {"type": "string", "description": "Optional dependency target"},
       "dependency_note": {"type": "string", "description": "Explicit dependency or handoff note"},
       "belief_summary": {"type": "string", "description": "Optional explicit belief summary"},
       "blocker": {"type": "string", "description": "Optional blocker summary"},
       "next_step": {"type": "string", "description": "Optional next step summary"}},
      ["team_id", "instance_id"])
def tool_update_team_member_status(args):
    status = args.get("status", "working")
    dependency_note = args.get("dependency_note")
    if status in ("done", "reviewing") and not dependency_note:
        dependency_note = "No unresolved dependencies declared."

    db().update_team_member(
        team_id=args["team_id"],
        instance_id=args["instance_id"],
        status=status,
        progress=args.get("progress"),
        waiting_on_type=args.get("waiting_on_type"),
        waiting_on_target=args.get("waiting_on_target"),
        dependency_note=dependency_note,
        last_checked=int(time.time() * 1000),
    )

    team = db().get_team(args["team_id"])
    member = next((item for item in (team or {}).get("members", []) if item["instance_id"] == args["instance_id"]), None)
    instance = db().get_instance(args["instance_id"]) or {}
    if team and member:
        belief = _derive_belief_card(team, member, instance)
        db().set_team_belief(
            team_id=args["team_id"],
            instance_id=args["instance_id"],
            belief_summary=args.get("belief_summary") or belief["belief_summary"],
            current_focus=belief.get("current_focus"),
            believed_state=belief.get("believed_state"),
            blocker=args.get("blocker") or belief.get("blocker"),
            next_step=args.get("next_step") or belief.get("next_step"),
            confidence=belief.get("confidence", 0.7),
            source="manual:status_update",
        )

    manual_dependencies = []
    if args.get("waiting_on_type") or args.get("waiting_on_target") or dependency_note:
        manual_dependencies.append({
            "target_instance_id": args.get("waiting_on_target") if args.get("waiting_on_type") == "worker" else None,
            "dependency_kind": args.get("waiting_on_type") or ("verification" if status in ("reviewing", "done") else "external"),
            "dependency_label": dependency_note
                or args.get("waiting_on_target")
                or args.get("waiting_on_type")
                or "Dependency declared",
            "blocking": status in ("blocked", "reviewing"),
            "status": "resolved" if status == "done" else "active",
        })
    db().replace_team_dependencies(args["team_id"], args["instance_id"], manual_dependencies, source="manual:status_update")
    return {"status": "ok"}


@tool("team_context_update",
      "Store or update a shared context item for the team. The overseer uses this to "
      "maintain critical constraints, key findings, and progress summaries that all "
      "workers should be aware of. Priorities: critical > high > normal > low. "
      "AUTO-INVOKE when: (1) overseer discovers a cross-cutting concern; "
      "(2) a worker finds something that affects other workers; "
      "(3) the original requirements need clarification.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "key": {"type": "string", "description": "Context key (e.g., 'constraint_api_compat', 'finding_race_condition')"},
       "value": {"type": "string", "description": "Context value — what all workers should know"},
       "priority": {"type": "string", "enum": ["critical", "high", "normal", "low"],
                    "description": "Priority level. Critical items are always injected into worker context."}},
      ["team_id", "key", "value"])
def tool_team_context_update(args):
    db().set_team_context(
        team_id=args["team_id"],
        key=args["key"],
        value=args["value"],
        priority=args.get("priority", "normal"),
        source_instance_id="wizard-main",
    )
    return {"status": "ok"}


@tool("team_context_get",
      "Retrieve the shared context for a team. Workers call this to see what the "
      "overseer and peers have stored. Returns items sorted by priority.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "priority": {"type": "string", "enum": ["critical", "high", "normal", "low"],
                    "description": "Filter by priority level (optional)"}},
      ["team_id"])
def tool_team_context_get(args):
    context = db().get_team_context(
        team_id=args["team_id"],
        priority=args.get("priority"),
    )
    return {"status": "ok", "context": context, "count": len(context)}


@tool("remove_team_member",
      "Remove a worker from a team without deleting the underlying instance record.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "instance_id": {"type": "string", "description": "Instance ID to remove"}},
      ["team_id", "instance_id"])
def tool_remove_team_member(args):
    team = db().get_team(args["team_id"])
    if not team:
        return {"status": "error", "msg": "Team not found"}

    member = next((item for item in team.get("members", []) if item["instance_id"] == args["instance_id"]), None)
    if not member:
        return {"status": "error", "msg": "Team member not found"}

    db().remove_team_member(args["team_id"], args["instance_id"])
    db().append_team_event(
        team_id=args["team_id"],
        instance_id=args["instance_id"],
        event_type="remove_member",
        severity="warning",
        summary=f"Removed {args['instance_id']} from team {team['name']}.",
        details_json={"role": member.get("role"), "subtask": member.get("subtask")},
        confidence=0.8,
    )
    return {"status": "ok"}


@tool("reassign_team_member",
      "Change a worker's subtask and optionally send the updated instruction immediately.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "instance_id": {"type": "string", "description": "Worker instance ID"},
       "subtask": {"type": "string", "description": "New subtask"},
       "instruction": {"type": "string", "description": "Optional immediate instruction"},
       "waiting_on_type": {"type": "string", "enum": ["worker", "tool", "verification", "context", "external"],
                           "description": "Optional dependency type"},
       "waiting_on_target": {"type": "string", "description": "Optional dependency target"},
       "dependency_note": {"type": "string", "description": "Explicit dependency or handoff note"},
       "status": {"type": "string", "enum": ["assigned", "working", "stuck", "reviewing", "done", "blocked", "recovering", "paused", "replaced"],
                   "description": "Optional new member status"}} ,
      ["team_id", "instance_id", "subtask"])
def tool_reassign_team_member(args):
    team = db().get_team(args["team_id"])
    if not team:
        return {"status": "error", "msg": "Team not found"}

    member = next((item for item in team.get("members", []) if item["instance_id"] == args["instance_id"]), None)
    if not member:
        return {"status": "error", "msg": "Team member not found"}

    update_kwargs = {
        "subtask": args["subtask"],
        "waiting_on_type": args.get("waiting_on_type"),
        "waiting_on_target": args.get("waiting_on_target"),
        "dependency_note": args.get("dependency_note"),
        "last_checked": int(time.time() * 1000),
    }
    if args.get("status"):
        update_kwargs["status"] = args["status"]
    db().update_team_member(args["team_id"], args["instance_id"], **update_kwargs)

    if args.get("instruction"):
        instruction = args["instruction"]
        if args.get("dependency_note"):
            instruction = f"{instruction}\nDependency note: {args['dependency_note']}"
        send_result = tool_send_to_instance({
            "instance_id": args["instance_id"],
            "instruction": instruction,
        })
        if send_result.get("status") != "ok":
            return send_result

    manual_dependencies = []
    if args.get("waiting_on_type") or args.get("waiting_on_target") or args.get("dependency_note"):
        manual_dependencies.append({
            "target_instance_id": args.get("waiting_on_target") if args.get("waiting_on_type") == "worker" else None,
            "dependency_kind": args.get("waiting_on_type") or "external",
            "dependency_label": args.get("dependency_note") or args.get("waiting_on_target") or args.get("waiting_on_type") or "Dependency declared",
            "blocking": (args.get("status") or member.get("status")) == "blocked",
            "status": "active",
        })
    db().replace_team_dependencies(args["team_id"], args["instance_id"], manual_dependencies, source="manual:plugin")

    db().append_team_event(
        team_id=args["team_id"],
        instance_id=args["instance_id"],
        event_type="reassign",
        severity="info",
        summary=f"Reassigned {args['instance_id']} in team {team['name']}.",
        details_json={
            "subtask": args["subtask"],
            "instruction_sent": bool(args.get("instruction")),
            "dependency_note": args.get("dependency_note"),
            "waiting_on_type": args.get("waiting_on_type"),
            "waiting_on_target": args.get("waiting_on_target"),
        },
        confidence=0.85,
    )
    return {"status": "ok"}


@tool("team_event_log",
      "Return recent recovery and coordination events for a team.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "instance_id": {"type": "string", "description": "Optional worker instance filter"},
       "limit": {"type": "number", "description": "Maximum rows to return (default 25)"}} ,
      ["team_id"])
def tool_team_event_log(args):
    events = db().list_team_events(
        team_id=args["team_id"],
        instance_id=args.get("instance_id"),
        limit=int(args.get("limit", 25)),
    )
    return {"status": "ok", "events": events, "count": len(events)}


@tool("suggest_team_recovery",
      "Suggest the next recovery action for a team member based on extension observations and recent output.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "instance_id": {"type": "string", "description": "Worker instance ID"},
       "stale_refreshes": {"type": "number", "description": "Consecutive refreshes where the worker was stale"},
       "no_progress_refreshes": {"type": "number", "description": "Consecutive refreshes with unchanged output or no progress"},
       "minutes_since_change": {"type": "number", "description": "Minutes since output or progress materially changed"}} ,
      ["team_id", "instance_id"])
def tool_suggest_team_recovery(args):
    return _suggest_recovery(
        team_id=args["team_id"],
        instance_id=args["instance_id"],
        observation={
            "stale_refreshes": args.get("stale_refreshes", 0),
            "no_progress_refreshes": args.get("no_progress_refreshes", 0),
            "minutes_since_change": args.get("minutes_since_change", 0),
        },
    )


@tool("apply_team_recovery",
      "Apply a recovery action for a team member. Supports inspection, reminder, escalation, restart, replacement, pause, and evidence request flows.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "instance_id": {"type": "string", "description": "Worker instance ID"},
       "action": {"type": "string", "enum": ["read_output", "remind", "restart", "replace", "request_evidence", "pause", "escalate"],
                  "description": "Recovery action to apply"},
       "message": {"type": "string", "description": "Optional custom reminder/escalation message"},
       "subtask": {"type": "string", "description": "Optional replacement subtask override"},
       "auto_applied": {"type": "boolean", "description": "Whether the extension applied this automatically"},
       "stop_old_instance": {"type": "boolean", "description": "Stop the old instance after replace/restart (default varies by action)"}} ,
      ["team_id", "instance_id", "action"])
def tool_apply_team_recovery(args):
    team = db().get_team(args["team_id"])
    if not team:
        return {"status": "error", "msg": "Team not found"}

    member = next((item for item in team.get("members", []) if item["instance_id"] == args["instance_id"]), None)
    if not member:
        return {"status": "error", "msg": "Team member not found"}

    instance = db().get_instance(args["instance_id"]) or {}
    action = args["action"]
    auto_applied = bool(args.get("auto_applied", False))
    now = int(time.time() * 1000)

    if action == "pause":
        db().update_team_member(args["team_id"], args["instance_id"],
                                status="paused", last_checked=now)
        db().append_team_event(
            team_id=args["team_id"],
            instance_id=args["instance_id"],
            event_type="pause",
            severity="info",
            summary=f"Paused automated recovery for {args['instance_id']}.",
            confidence=0.6,
            auto_applied=auto_applied,
        )
        return {"status": "ok", "action": action}

    if action == "read_output":
        result = tool_read_instance_output({"instance_id": args["instance_id"]})
        if result.get("status") != "ok":
            db().append_team_event(
                team_id=args["team_id"],
                instance_id=args["instance_id"],
                event_type="read_output_failed",
                severity="error",
                summary=f"Failed to inspect {args['instance_id']}.",
                details_json={"msg": result.get("msg")},
                confidence=0.85,
                auto_applied=auto_applied,
            )
            return result
        db().append_team_event(
            team_id=args["team_id"],
            instance_id=args["instance_id"],
            event_type="read_output",
            severity="info",
            summary=f"Inspected terminal output for {args['instance_id']}.",
            details_json={"state": result.get("inferred_state"), "excerpt": _truncate_text(result.get("raw_text", ""), 400)},
            confidence=0.95,
            auto_applied=auto_applied,
        )
        return {"status": "ok", "action": action, "result": result}

    if action == "remind":
        message = args.get("message") or _build_reminder_message(team, member)
        result = tool_send_to_instance({"instance_id": args["instance_id"], "instruction": message})
        if result.get("status") != "ok":
            return result
        db().append_team_event(
            team_id=args["team_id"],
            instance_id=args["instance_id"],
            event_type="remind",
            severity="warning",
            summary=f"Sent a recovery reminder to {args['instance_id']}.",
            details_json={"message": _truncate_text(message, 500)},
            confidence=0.9,
            auto_applied=auto_applied,
        )
        return {"status": "ok", "action": action, "message": message}

    if action == "request_evidence":
        message = args.get("message") or _build_evidence_request(team, member)
        result = tool_send_to_instance({"instance_id": args["instance_id"], "instruction": message})
        if result.get("status") != "ok":
            return result
        db().update_team_member(args["team_id"], args["instance_id"],
                                status="reviewing", last_checked=now)
        db().append_team_event(
            team_id=args["team_id"],
            instance_id=args["instance_id"],
            event_type="request_evidence",
            severity="warning",
            summary=f"Requested completion evidence from {args['instance_id']}.",
            details_json={"message": _truncate_text(message, 500)},
            confidence=0.7,
            auto_applied=auto_applied,
        )
        return {"status": "ok", "action": action}

    if action == "escalate":
        reason = args.get("message") or "Worker needs oversight due to recovery policy."
        escalation_message = _build_escalation_message(team, member, reason)
        db().set_team_context(
            team_id=args["team_id"],
            key=f"recovery_escalation_{int(time.time())}",
            value=escalation_message,
            priority="high",
            source_instance_id="wizard-main",
        )
        fenrus_context = next((item for item in db().get_team_context(args["team_id"]) if item["key"] == "fenrus_instance_id"), None)
        delivered_to = None
        if fenrus_context and fenrus_context.get("value"):
            delivered_to = fenrus_context["value"]
            tool_send_to_instance({"instance_id": delivered_to, "instruction": escalation_message})
        db().append_team_event(
            team_id=args["team_id"],
            instance_id=args["instance_id"],
            event_type="escalate",
            severity="error",
            summary=f"Escalated recovery for {args['instance_id']}.",
            details_json={"delivered_to": delivered_to, "message": _truncate_text(escalation_message, 500)},
            confidence=0.85,
            auto_applied=auto_applied,
        )
        return {"status": "ok", "action": action, "delivered_to": delivered_to}

    if action == "restart":
        packet = db().build_resume_packet(args["team_id"], args["instance_id"])
        if not packet:
            return {"status": "error", "msg": "Could not build resume packet"}
        result = tool_restart_instance({
            "instance_id": args["instance_id"],
            "initial_instruction": packet["instruction"],
            "stop_old_instance": args.get("stop_old_instance", True),
        })
        if result.get("status") != "ok":
            db().append_team_event(
                team_id=args["team_id"],
                instance_id=args["instance_id"],
                event_type="restart_failed",
                severity="error",
                summary=f"Restart failed for {args['instance_id']}.",
                details_json={"msg": result.get("msg"), "resume_packet": packet},
                confidence=0.9,
                auto_applied=auto_applied,
            )
            return result
        db().replace_team_member_instance(
            args["team_id"],
            args["instance_id"],
            result["new_instance_id"],
            status="recovering",
            progress=f"Restarted from {args['instance_id']}",
            subtask=member.get("subtask"),
            waiting_on_type=member.get("waiting_on_type"),
            waiting_on_target=member.get("waiting_on_target"),
            dependency_note=member.get("dependency_note"),
            last_checked=now,
        )
        db().append_team_event(
            team_id=args["team_id"],
            instance_id=result["new_instance_id"],
            event_type="restart",
            severity="warning",
            summary=f"Restarted worker {args['instance_id']} as {result['new_instance_id']}.",
            details_json={"old_instance_id": args["instance_id"], "new_instance_id": result["new_instance_id"], "resume_packet": packet},
            confidence=0.9,
            auto_applied=auto_applied,
        )
        return {"status": "ok", "action": action, "new_instance_id": result["new_instance_id"], "resume_packet": packet}

    if action == "replace":
        packet = db().build_resume_packet(args["team_id"], args["instance_id"])
        if not packet:
            return {"status": "error", "msg": "Could not build resume packet"}
        create_result = tool_create_instance({
            "project_path": instance.get("project_path"),
            "project_name": instance.get("project_name"),
            "launch_command": instance.get("launch_command", "claude"),
            "initial_instruction": packet["instruction"],
        })
        if create_result.get("status") != "ok":
            db().append_team_event(
                team_id=args["team_id"],
                instance_id=args["instance_id"],
                event_type="replace_failed",
                severity="error",
                summary=f"Replacement launch failed for {args['instance_id']}.",
                details_json={"msg": create_result.get("msg"), "resume_packet": packet},
                confidence=0.45,
                auto_applied=auto_applied,
            )
            return create_result
        db().update_team_member(
            args["team_id"],
            args["instance_id"],
            status="replaced",
            progress=f"Superseded by {create_result['instance_id']}",
            last_checked=now,
        )
        db().add_team_member(
            args["team_id"],
            create_result["instance_id"],
            role=member.get("role", "worker"),
            subtask=args.get("subtask") or member.get("subtask"),
        )
        db().update_team_member(
            args["team_id"],
            create_result["instance_id"],
            status="recovering",
            progress=f"Replacement for {args['instance_id']}",
            waiting_on_type=member.get("waiting_on_type"),
            waiting_on_target=member.get("waiting_on_target"),
            dependency_note=member.get("dependency_note"),
            last_checked=now,
        )
        if args.get("stop_old_instance", False):
            tool_stop_instance({"instance_id": args["instance_id"]})
        db().append_team_event(
            team_id=args["team_id"],
            instance_id=create_result["instance_id"],
            event_type="replace",
            severity="error",
            summary=f"Replaced worker {args['instance_id']} with {create_result['instance_id']}.",
            details_json={"old_instance_id": args["instance_id"], "new_instance_id": create_result["instance_id"], "resume_packet": packet},
            confidence=0.45,
            auto_applied=auto_applied,
        )
        return {"status": "ok", "action": action, "new_instance_id": create_result["instance_id"], "resume_packet": packet}

    return {"status": "error", "msg": f"Unsupported recovery action: {action}"}


@tool("team_remind",
      "Send a context reminder to all workers in the team. The overseer's key tool "
      "for preventing context rot and goal drift in long-running parallel work. "
      "AUTO-INVOKE when: (1) a worker appears stuck or off-track; "
      "(2) more than 10 minutes have passed without checking; "
      "(3) a critical constraint was discovered that workers need to know.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "message": {"type": "string",
                   "description": "Reminder message — constraints, findings, or course corrections"}},
      ["team_id", "message"])
def tool_team_remind(args):
    count = db().team_remind_all(
        team_id=args["team_id"],
        message=args["message"],
    )
    return {"status": "ok", "workers_notified": count}


@tool("complete_team",
      "Mark a team as completed and record the result summary. "
      "Called when all workers have finished and results are merged.",
      {"team_id": {"type": "string", "description": "Team ID"},
       "result_summary": {"type": "string",
                          "description": "Summary of what the team accomplished"}},
      ["team_id", "result_summary"])
def tool_complete_team(args):
    db().update_team_status(
        team_id=args["team_id"],
        status="completed",
        result_summary=args["result_summary"],
    )
    return {"status": "ok"}


@tool("create_sub_team",
      "Create a sub-team under an existing team. Enables hierarchical decomposition: "
      "director→managers→workers. A team member who needs to split their work further "
      "can spawn a sub-team with its own workers. "
      "AUTO-INVOKE when: (1) a worker's subtask is too large for one instance; "
      "(2) user wants deeper parallelization; (3) a manager needs to delegate.",
      {"parent_team_id": {"type": "string", "description": "Parent team ID"},
       "name": {"type": "string", "description": "Sub-team name"},
       "task": {"type": "string", "description": "Sub-team task (subset of parent task)"},
       "subtasks": {"type": "array", "items": {"type": "string"},
                    "description": "Subtask descriptions for sub-team workers"},
       "overseer_instance_id": {"type": "string",
                                "description": "Instance overseeing this sub-team (the manager)"}},
      ["parent_team_id", "name", "task", "subtasks"])
def tool_create_sub_team(args):
    subtasks = args["subtasks"]
    overseer = args.get("overseer_instance_id", "wizard-main")

    team_id = db().create_team(
        name=args["name"],
        task=args["task"],
        overseer_instance_id=overseer,
        parent_team_id=args["parent_team_id"],
    )

    db().add_team_member(team_id, overseer, role="overseer",
                         subtask="Manage sub-team workers")

    for i, st in enumerate(subtasks):
        db().set_team_context(team_id, f"subtask_{i}", st, priority="high")

    return {
        "status": "ok",
        "team_id": team_id,
        "parent_team_id": args["parent_team_id"],
        "depth": db().get_team(team_id).get("depth", 0) if db().get_team(team_id) else 1,
        "subtasks": subtasks,
    }


@tool("team_tree",
      "Get the full hierarchical tree of a team — all sub-teams, members, and context "
      "recursively. The overseer's panoramic view of the entire operation.",
      {"team_id": {"type": "string", "description": "Root team ID"}},
      ["team_id"])
def tool_team_tree(args):
    tree = db().get_team_tree(args["team_id"])
    if not tree:
        return {"error": "Team not found"}
    stats = db().get_team_hierarchy_stats(args["team_id"])
    return {"tree": tree, "stats": stats}


@tool("team_remind_cascade",
      "Send a reminder to ALL workers in the entire team hierarchy — including sub-teams. "
      "The director's tool for ensuring a constraint reaches every level.",
      {"team_id": {"type": "string", "description": "Root team ID"},
       "message": {"type": "string", "description": "Reminder message for all workers"}},
      ["team_id", "message"])
def tool_team_remind_cascade(args):
    count = db().team_remind_cascade(args["team_id"], args["message"])
    return {"status": "ok", "total_workers_notified": count}


# ═══════════════════════════════════════════════════════════════════════
#  BAYESIAN CONFIDENCE ENGINE (Jaynes-inspired)
# ═══════════════════════════════════════════════════════════════════════

@tool("bayesian_confidence",
      "Bayesian confidence assessment using evidence in decibels (Jaynes Ch. 4). "
      "Replaces heuristic confidence_check with principled reasoning. "
      "Creates competing hypotheses, updates with evidence, recommends action based on posterior odds. "
      "AUTO-INVOKE when: (1) multiple possible approaches to a problem; (2) debugging with unclear cause; "
      "(3) before any security-critical decision; (4) when confidence_check returns MEDIUM.",
      {"task": {"type": "string", "description": "What you're trying to decide"},
       "hypotheses": {"type": "array", "items": {"type": "object"},
                      "description": "List of {name, prior_db} hypotheses. prior_db: 0=50/50, +10=10:1 likely, -10=10:1 unlikely"},
       "evidence": {"type": "array", "items": {"type": "object"},
                    "description": "List of {description, supports_hypothesis, strength_db} evidence items. "
                                   "strength_db: 3=2:1, 6=4:1, 10=10:1, 20=100:1"},
       "session_id": {"type": "string", "description": "Session ID for tracking (optional)"}},
      ["task", "hypotheses"])
def tool_bayesian_confidence(args):
    task = args["task"]
    hypotheses = args["hypotheses"]
    evidence_items = args.get("evidence", [])
    session_id = args.get("session_id", "default")

    # Validate: must have at least 2 hypotheses (Jaynes: always enumerate alternatives)
    if len(hypotheses) < 2:
        # Auto-add the complement hypothesis
        h_name = hypotheses[0]["name"] if hypotheses else task
        hypotheses = [
            {"name": h_name, "prior_db": hypotheses[0].get("prior_db", 0.0) if hypotheses else 0.0},
            {"name": f"Not: {h_name}", "prior_db": -(hypotheses[0].get('prior_db', 0.0) if hypotheses else 0.0)}
        ]

    # Create hypothesis set in DB
    h_ids = db().create_hypothesis_set(session_id, task, hypotheses)

    # Apply evidence to each hypothesis
    results = []
    for i, (h, h_id) in enumerate(zip(hypotheses, h_ids)):
        current_db = h.get("prior_db", 0.0)
        # P1 (2026-04-17): track Beta posterior for the live hypothesis
        last_alpha = None
        last_beta = None
        last_variance = None
        last_probability = None
        last_credible = None
        last_obs_count = 0.0
        for ev in evidence_items:
            # Evidence supports a specific hypothesis by name
            target = ev.get("supports_hypothesis", hypotheses[0]["name"])
            strength = ev.get("strength_db", 3.0)
            if target == h["name"]:
                likelihood_db = strength  # Supports this hypothesis
            else:
                likelihood_db = -strength / max(len(hypotheses) - 1, 1)  # Spreads against others
            result = db().update_hypothesis_evidence(h_id, ev["description"], likelihood_db)
            if "current_db" in result:
                current_db = result["current_db"]
            if "alpha" in result:
                last_alpha = result["alpha"]
                last_beta = result["beta"]
                last_variance = result["posterior_variance"]
                last_probability = result["posterior_probability"]
                last_credible = result.get("credible_interval_95")
                last_obs_count = result.get("observation_count", 0.0)

        result_row = {
            "hypothesis": h["name"],
            "prior_db": round(h.get("prior_db", 0.0), 1),
            "posterior_db": round(current_db, 1),
            "level": "HIGH" if current_db > 10 else "MEDIUM" if current_db > 0 else "LOW",
            "id": h_id,
        }
        # P1: Surface Beta posterior fields (Cognos parity).
        # Only present when at least one evidence update has occurred — for
        # priors-only hypotheses these are the unobserved Beta(α₀, β₀) values
        # which would mislead callers into thinking the prior alone is data.
        if last_alpha is not None:
            result_row["alpha"] = last_alpha
            result_row["beta"] = last_beta
            result_row["posterior_probability"] = last_probability
            result_row["posterior_variance"] = last_variance
            if last_credible is not None:
                result_row["credible_interval_95"] = last_credible
            result_row["observation_count"] = last_obs_count
        results.append(result_row)

    # Sort by posterior
    results.sort(key=lambda r: r["posterior_db"], reverse=True)

    # Recommendation based on separation between top hypotheses
    best = results[0]
    second = results[1] if len(results) > 1 else {"posterior_db": -999}
    separation = best["posterior_db"] - second["posterior_db"]

    if best["posterior_db"] < 0:
        recommendation = "STOP — no hypothesis has positive evidence. Gather more information."
    elif separation < 6:  # Less than 4:1 odds between top two
        recommendation = (f"UNCERTAIN — top hypotheses within {separation:.0f} db. "
                         f"Seek evidence to distinguish '{best['hypothesis']}' from '{second.get('hypothesis', '?')}'.")
    elif best["posterior_db"] > 10:
        recommendation = f"PROCEED — '{best['hypothesis']}' strongly supported ({best['posterior_db']:.0f} db)."
    else:
        recommendation = f"CAUTION — '{best['hypothesis']}' moderately supported ({best['posterior_db']:.0f} db)."

    # Log for calibration
    db().log_calibration(
        best["posterior_db"], best["level"], task,
        domain=None
    )

    return {
        "status": "ok",
        "hypotheses": results,
        "best": best["hypothesis"],
        "separation_db": round(separation, 1),
        "recommendation": recommendation,
        "jaynes_note": "Evidence in decibels: +10db=10:1 odds, +20db=100:1, +30db=1000:1"
    }


@tool("update_evidence",
      "Update a running Bayesian hypothesis with new evidence. "
      "Use after bayesian_confidence to incorporate new findings. "
      "AUTO-INVOKE when: new information relevant to an active hypothesis set arrives.",
      {"hypothesis_id": {"type": "number", "description": "ID of hypothesis to update"},
       "evidence": {"type": "string", "description": "What was observed"},
       "strength_db": {"type": "number", "description": "Evidence strength in db: 3=weak, 6=moderate, 10=strong, 20=decisive"}},
      ["hypothesis_id", "evidence", "strength_db"])
def tool_update_evidence(args):
    result = db().update_hypothesis_evidence(
        int(args["hypothesis_id"]),
        args["evidence"],
        float(args["strength_db"])
    )
    return {"status": "ok", **result}


@tool("resolve_hypothesis",
      "Mark a hypothesis as resolved with its actual outcome. "
      "CRITICAL for calibration: always resolve hypotheses after discovering the truth. "
      "AUTO-INVOKE when: the actual cause/solution is discovered.",
      {"hypothesis_id": {"type": "number", "description": "ID of hypothesis to resolve"},
       "outcome": {"type": "string", "enum": ["correct", "incorrect", "partial"],
                   "description": "Was the hypothesis correct?"}},
      ["hypothesis_id", "outcome"])
def tool_resolve_hypothesis(args):
    db().resolve_hypothesis(int(args["hypothesis_id"]), args["outcome"])
    # Also update calibration log
    return {"status": "ok", "message": f"Hypothesis {args['hypothesis_id']} resolved as {args['outcome']}"}


# ═══════════════════════════════════════════════════════════════════════
#  MULTI-HYPOTHESIS REASONING (GoT + Jaynes)
# ═══════════════════════════════════════════════════════════════════════

@tool("multi_hypothesis",
      "Generate and evaluate multiple hypotheses for a problem. Based on Graph-of-Thought + "
      "Jaynes alternative hypothesis principle. NEVER commit to a single explanation without this. "
      "AUTO-INVOKE when: (1) debugging with unclear cause; (2) test failures; (3) surprising results; "
      "(4) choosing between approaches; (5) any time you'd normally guess.",
      {"problem": {"type": "string", "description": "The problem or decision to reason about"},
       "hypotheses": {"type": "array", "items": {"type": "object"},
                      "description": "List of {name, reasoning, prior_db, evidence_for, evidence_against}"},
       "context": {"type": "string", "description": "Relevant context (error messages, code snippets, etc.)"}},
      ["problem", "hypotheses"])
def tool_multi_hypothesis(args):
    problem = args["problem"]
    hypotheses = args["hypotheses"]
    context = args.get("context", "")

    def _terms(text: str) -> set[str]:
        stopwords = {
            "the", "and", "for", "with", "from", "into", "that", "this",
            "issue", "issues", "problem", "bug", "bugs", "wrong",
            "success", "failed", "failure", "worked", "working", "fixed",
            "error", "errors",
        }
        return {
            token for token in re.findall(r"[a-z0-9]+", (text or "").lower())
            if len(token) >= 3 and token not in stopwords
        }

    def _memory_bonus(hypothesis: dict[str, Any]) -> tuple[float, str | None]:
        name = hypothesis.get("name", "")
        search_query = f"{problem} {name}".strip()
        memories = db().recall_memories(
            query=search_query,
            memory_type="episodic",
            max_results=3,
        )
        if not memories:
            return 0.0, None

        hypothesis_terms = _terms(name)
        problem_terms = _terms(problem)
        best_match = None
        best_overlap = 0

        for memory in memories:
            memory_text = " ".join([
                memory.get("title", ""),
                memory.get("content", ""),
                memory.get("keywords", ""),
            ])
            memory_terms = _terms(memory_text)
            hypothesis_overlap = hypothesis_terms & memory_terms
            total_overlap = (hypothesis_terms | problem_terms) & memory_terms

            if not hypothesis_overlap:
                continue

            overlap_score = len(total_overlap) + len(hypothesis_overlap)
            if overlap_score > best_overlap:
                best_overlap = overlap_score
                best_match = memory

        if not best_match or best_overlap < 2:
            return 0.0, None

        content = " ".join([
            best_match.get("title", ""),
            best_match.get("content", ""),
        ]).lower()
        if any(word in content for word in ("success", "fixed", "worked")):
            return 3.0, "past success found in relevant memory"
        if any(word in content for word in ("failed", "error", "wrong")):
            return -3.0, "past failure found in relevant memory"
        return 0.0, None

    if len(hypotheses) < 2:
        return {"status": "error",
                "message": "Jaynes principle: ALWAYS enumerate at least 2 hypotheses. "
                           "What alternative explanations exist?"}

    # Score each hypothesis
    scored = []
    for h in hypotheses:
        prior = h.get("prior_db", 0.0)
        evidence_for = h.get("evidence_for", [])
        evidence_against = h.get("evidence_against", [])

        # Accumulate evidence in db
        total_db = prior
        evidence_log = []
        for e in (evidence_for if isinstance(evidence_for, list) else [evidence_for]):
            if isinstance(e, dict):
                total_db += e.get("strength_db", 3.0)
                evidence_log.append(f"+{e.get('strength_db', 3.0)}db: {e.get('description', e)}")
            elif isinstance(e, str) and e:
                total_db += 3.0  # Default weak evidence
                evidence_log.append(f"+3db: {e}")
        for e in (evidence_against if isinstance(evidence_against, list) else [evidence_against]):
            if isinstance(e, dict):
                total_db -= e.get("strength_db", 3.0)
                evidence_log.append(f"-{e.get('strength_db', 3.0)}db: {e.get('description', e)}")
            elif isinstance(e, str) and e:
                total_db -= 3.0
                evidence_log.append(f"-3db: {e}")

        # Check memory for past similar situations, but only if the recalled
        # memory actually overlaps the hypothesis terms and the problem context.
        memory_bonus, memory_reason = _memory_bonus(h)
        if memory_bonus > 0:
            evidence_log.append(f"+{memory_bonus:.0f}db: {memory_reason}")
        elif memory_bonus < 0:
            evidence_log.append(f"{memory_bonus:.0f}db: {memory_reason}")
        total_db += memory_bonus

        # Convert db to probability for display
        odds = 10 ** (total_db / 10.0)
        probability = odds / (1.0 + odds) if odds < 1e15 else 1.0

        scored.append({
            "hypothesis": h.get("name", "unnamed"),
            "reasoning": h.get("reasoning", ""),
            "prior_db": round(prior, 1),
            "posterior_db": round(total_db, 1),
            "probability": round(probability, 3),
            "evidence_log": evidence_log,
            "level": "HIGH" if total_db > 10 else "MEDIUM" if total_db > 0 else "LOW",
        })

    # Sort by posterior
    scored.sort(key=lambda h: h["posterior_db"], reverse=True)
    best = scored[0]
    second = scored[1] if len(scored) > 1 else None

    # ── CISC: Confidence-Informed Self-Consistency (ACL 2025) ──────
    # Weight each hypothesis by its confidence (probability) for voting
    total_weight = sum(h["probability"] for h in scored)
    if total_weight > 0:
        for h in scored:
            h["cisc_weight"] = round(h["probability"] / total_weight, 3)
    # Agreement ratio: how much do hypotheses agree on the best answer?
    agreement = best["probability"] / total_weight if total_weight > 0 else 0
    cisc_action = None
    if agreement < 0.4:
        cisc_action = "LOW AGREEMENT — hypotheses are split. Need more evidence."
    elif agreement > 0.7:
        cisc_action = "HIGH AGREEMENT — strong consensus on best hypothesis."

    # Determine action
    separation = best["posterior_db"] - (second["posterior_db"] if second else -999)
    if separation < 3:
        action = "INVESTIGATE — hypotheses too close. Find distinguishing evidence."
        distinguishing_question = (
            f"What test would distinguish '{best['hypothesis']}' "
            f"from '{second['hypothesis'] if second else '?'}'?"
        )
    elif separation < 10:
        action = f"LEAN TOWARD '{best['hypothesis']}' but verify before committing."
        distinguishing_question = None
    else:
        action = f"COMMIT to '{best['hypothesis']}' — strong separation ({separation:.0f} db)."
        distinguishing_question = None

    # Check for Jaynes deception analogy: are ALL hypotheses unlikely?
    if all(h["posterior_db"] < -3 for h in scored):
        action = ("ALL hypotheses unlikely (< -3 db). You may be missing the real explanation. "
                  "Step back and reconsider the problem from scratch.")

    result = {
        "status": "ok",
        "problem": problem,
        "hypotheses": scored,
        "best": best["hypothesis"],
        "separation_db": round(separation, 1),
        "action": action,
        "cisc_agreement": round(agreement, 3),
    }
    if cisc_action:
        result["cisc_action"] = cisc_action
    if distinguishing_question:
        result["distinguishing_question"] = distinguishing_question
    return result


# ═══════════════════════════════════════════════════════════════════════
#  PRODUCTION COMPILATION (ACT-R pattern)
# ═══════════════════════════════════════════════════════════════════════

@tool("record_procedure",
      "Record a successful multi-step procedure for production compilation (ACT-R). "
      "After 3+ successful executions of the same pattern, it becomes a compiled procedure "
      "that can be recalled instantly. AUTO-INVOKE when: completing a multi-step task that "
      "might recur (build fix, deploy sequence, test pattern, debugging workflow).",
      {"pattern_name": {"type": "string", "description": "Short name for this procedure (e.g., 'fix_cmake_build', 'deploy_mcp')"},
       "steps": {"type": "array", "items": {"type": "string"},
                 "description": "Ordered list of steps taken"},
       "success": {"type": "boolean", "description": "Did the procedure succeed?"},
       "duration_ms": {"type": "number", "description": "How long it took (optional)"},
       "preconditions": {"type": "array", "items": {"type": "string"},
                         "description": "What must be true for this procedure to work (Curry-Howard)"},
       "postconditions": {"type": "array", "items": {"type": "string"},
                          "description": "What is true after successful execution"}},
      ["pattern_name", "steps"])
def tool_record_procedure(args):
    if args.get("success", True):
        # Parse steps: MCP passes JSON string, internal callers may pass a list
        steps = args["steps"]
        if isinstance(steps, str):
            steps = json.loads(steps)
        result = db().record_pattern_step(
            args["pattern_name"],
            steps,
            args.get("duration_ms"),
            preconditions=args.get("preconditions"),
            postconditions=args.get("postconditions"),
        )
        # If newly compiled, also save as procedural memory
        if result.get("compiled") and result.get("count") == 3:
            steps_text = "\n".join(f"{i+1}. {s}" for i, s in enumerate(steps))
            db().save_memory(
                memory_type="procedural",
                title=f"Compiled procedure: {args['pattern_name']}",
                content=f"Steps:\n{steps_text}",
                category="procedure",
                keywords=args["pattern_name"].replace("_", ","),
                confidence=0.9,
                source="compiled"
            )
    else:
        db().record_pattern_failure(args["pattern_name"])
        result = {"pattern": args["pattern_name"], "recorded": "failure"}
    return {"status": "ok", **result}


@tool("recall_procedure",
      "Look up a compiled procedure by name or step prefix. "
      "AUTO-INVOKE when: starting a task that might have a known procedure "
      "(build, deploy, test, common fix patterns).",
      {"query": {"type": "string", "description": "Pattern name or first step to search for"}},
      ["query"])
def tool_recall_procedure(args):
    query = args["query"]
    matches = db().recall_procedure(query=query)
    if matches:
        def _parse_steps(raw):
            """Parse steps, handling both proper JSON and double-encoded legacy data."""
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, str):
                parsed = json.loads(parsed)  # Double-encoded legacy fix
            return parsed

        first = matches[0]
        return {
            "status": "ok",
            "found": True,
            "pattern": first["pattern_name"],
            "steps": _parse_steps(first["steps"]),
            "success_count": first["success_count"],
            "fail_count": first.get("fail_count", 0),
            "message": f"Compiled procedure found ({first['success_count']} successes). Follow these steps.",
            "additional_matches": [{
                "pattern": p["pattern_name"],
                "steps": _parse_steps(p["steps"]),
                "success_count": p["success_count"]
            } for p in matches[1:4]]
        }

    # Fall back to procedural memory search
    memories = db().recall_memories(query=query, memory_type="procedural", max_results=3)
    if memories:
        return {
            "status": "ok",
            "found": True,
            "from_memory": [{
                "title": m["title"],
                "content": m["content"][:500],
                "confidence": m["confidence"]
            } for m in memories]
        }

    return {"status": "ok", "found": False,
            "message": f"No compiled procedure found for '{query}'. Proceed manually and record the steps."}


# ═══════════════════════════════════════════════════════════════════════
#  IMPASSE-DRIVEN LEARNING (SOAR pattern)
# ═══════════════════════════════════════════════════════════════════════

@tool("detect_impasse",
      "Detect and manage an impasse (stuck state). When stuck 3+ times on the same problem, "
      "STOP retrying and decompose into a solvable subgoal. "
      "AUTO-INVOKE when: (1) reflect() detects circular reasoning; (2) 3+ failed attempts; "
      "(3) user says 'I'm stuck', 'tried everything', 'keeps failing'.",
      {"original_goal": {"type": "string", "description": "What you were trying to achieve"},
       "stuck_on": {"type": "string", "description": "What specifically is blocking progress"},
       "attempts": {"type": "number", "description": "How many times you've tried"},
       "approaches_tried": {"type": "array", "items": {"type": "string"},
                            "description": "List of approaches already attempted"}},
      ["original_goal", "stuck_on", "attempts"])
def tool_detect_impasse(args):
    goal = args["original_goal"]
    stuck = args["stuck_on"]
    attempts = int(args.get("attempts", 3))
    approaches = args.get("approaches_tried", [])

    # Check for similar past impasses (learning from history)
    past = db().find_similar_impasse(goal)
    past_resolutions = []
    for p in past:
        if p.get("resolution"):
            past_resolutions.append({
                "past_goal": p["original_goal"],
                "past_stuck": p["stuck_description"],
                "resolution": p["resolution"]
            })

    # Create the impasse record
    impasse_id = db().create_impasse(goal, stuck, attempts)

    # Generate subgoal suggestions based on the stuck description
    subgoal_suggestions = []
    stuck_lower = stuck.lower()

    if any(w in stuck_lower for w in ["compile", "build", "link", "cmake"]):
        subgoal_suggestions = [
            "Isolate the exact error: which file, which line?",
            "Check if dependencies are installed and correct version",
            "Try building with verbose output to see full error chain",
            "Search project memories for similar build issues"
        ]
    elif any(w in stuck_lower for w in ["test", "assert", "fail", "expect"]):
        subgoal_suggestions = [
            "Run the single failing test in isolation with verbose output",
            "Check what the test actually expects vs what it gets",
            "Verify test fixtures/setup are correct",
            "Check if the test worked before and what changed"
        ]
    elif any(w in stuck_lower for w in ["crash", "segfault", "exception", "error"]):
        subgoal_suggestions = [
            "Get the exact error message and stack trace",
            "Reproduce with minimal input",
            "Check if the error is in our code or a dependency",
            "Search memories for this exact error"
        ]
    else:
        subgoal_suggestions = [
            f"Break '{stuck}' into smaller testable steps",
            "Identify the FIRST step that fails and focus only on that",
            "Search for similar solved problems in memories",
            "Try the simplest possible version of the solution"
        ]

    # If past resolutions exist, prioritize those
    if past_resolutions:
        subgoal_suggestions.insert(0,
            f"PAST RESOLUTION FOUND: '{past_resolutions[0]['resolution']}' "
            f"(for similar problem: '{past_resolutions[0]['past_stuck']}')")

    result = {
        "status": "ok",
        "impasse_id": impasse_id,
        "attempts": attempts,
        "approaches_tried": approaches,
        "past_resolutions": past_resolutions,
        "subgoal_suggestions": subgoal_suggestions,
        "action": (
            f"STOP RETRYING after {attempts} attempts. "
            f"Create a subgoal to investigate WHY '{stuck}' is happening. "
            f"Resolve the subgoal first, then return to the original goal."
        ),
    }
    return result


@tool("resolve_impasse",
      "Record the resolution of an impasse. Saves the solution as procedural memory "
      "so it can be recalled if the same problem recurs. "
      "AUTO-INVOKE when: a previously-stuck problem is solved.",
      {"impasse_id": {"type": "number", "description": "ID from detect_impasse"},
       "resolution": {"type": "string", "description": "How the impasse was resolved"},
       "subgoal_used": {"type": "string", "description": "What subgoal led to the resolution"}},
      ["impasse_id", "resolution"])
def tool_resolve_impasse(args):
    impasse_id = int(args["impasse_id"])
    resolution = args["resolution"]
    subgoal = args.get("subgoal_used", "")

    # Resolve in DB
    if subgoal:
        db().set_impasse_subgoal(impasse_id, subgoal)
    db().resolve_impasse(impasse_id, resolution)

    # Save as procedural memory for future reference
    db().save_memory(
        memory_type="procedural",
        title=f"Impasse resolution: {resolution[:60]}",
        content=f"Problem: stuck on a task\nSubgoal: {subgoal}\nResolution: {resolution}",
        category="debugging",
        keywords="impasse,stuck,resolution",
        confidence=0.85,
        source="impasse_resolution"
    )

    return {"status": "ok",
            "message": f"Impasse #{impasse_id} resolved. Solution saved as procedural memory."}


# ═══════════════════════════════════════════════════════════════════════
#  MEMORY CHUNKING (SOAR pattern)
# ═══════════════════════════════════════════════════════════════════════

@tool("chunk_memories",
      "Find and merge frequently co-activated memories into chunks (SOAR pattern). "
      "When two memories are always recalled together, merge them into a single richer memory. "
      "AUTO-INVOKE during: memory_consolidate, or when enhanced_memory_stats shows high co-activation edges.",
      {"weight_threshold": {"type": "number", "description": "Min edge weight to consider (default 3.5)"},
       "min_coactivations": {"type": "number", "description": "Min co-activation count (default 5)"},
       "auto_chunk": {"type": "boolean", "description": "Auto-create chunks (true) or just report candidates (false)"}},
      [])
def tool_chunk_memories(args):
    threshold = float(args.get("weight_threshold", 3.5))
    min_coact = int(args.get("min_coactivations", 5))
    auto = args.get("auto_chunk", False)

    candidates = db().find_chunkable_memories(threshold, min_coact)

    if not candidates:
        return {"status": "ok", "candidates": 0,
                "message": "No memories ready for chunking yet. Co-activation needs more time."}

    chunks_created = []
    for c in candidates[:5]:  # Max 5 chunks at a time
        if auto:
            title = f"Chunk: {c['source_title'][:30]} + {c['target_title'][:30]}"
            content = (
                f"Merged from frequently co-activated memories:\n"
                f"1. {c['source_title']} ({c['source_type']})\n"
                f"2. {c['target_title']} ({c['target_type']})\n"
                f"Co-activated {c['co_activation_count']} times, edge weight {c['weight']:.1f}"
            )
            chunk_id = db().chunk_memories(
                c["source_id"], c["target_id"], title, content
            )
            chunks_created.append({
                "chunk_id": chunk_id,
                "merged": [c["source_title"], c["target_title"]],
                "weight": c["weight"],
                "coactivations": c["co_activation_count"]
            })

    return {
        "status": "ok",
        "candidates": len(candidates),
        "chunks_created": chunks_created if auto else [],
        "candidate_pairs": [{
            "source": c["source_title"],
            "target": c["target_title"],
            "weight": c["weight"],
            "coactivations": c["co_activation_count"]
        } for c in candidates[:10]],
        "message": (f"Created {len(chunks_created)} chunks" if auto
                    else f"Found {len(candidates)} candidate pairs for chunking. "
                         f"Set auto_chunk=true to merge them.")
    }


# ═══════════════════════════════════════════════════════════════════════
#  CALIBRATION TRACKING
# ═══════════════════════════════════════════════════════════════════════

@tool("calibration_stats",
      "Get calibration statistics: how accurate are our confidence predictions? "
      "Shows accuracy broken down by predicted confidence level. "
      "AUTO-INVOKE when: user asks 'how accurate are you', 'calibration', or during enhanced_memory_stats.",
      {"domain": {"type": "string", "description": "Filter by domain (optional)"}},
      [])
def tool_calibration_stats(args):
    stats = db().get_calibration_stats(args.get("domain"))
    return {"status": "ok", **stats}


@tool("record_outcome",
      "Record the actual outcome of a past confidence prediction for calibration. "
      "AUTO-INVOKE when: discovering whether a previous prediction was right or wrong.",
      {"calibration_id": {"type": "number", "description": "ID from calibration log"},
       "outcome": {"type": "string", "enum": ["success", "failure", "partial"],
                   "description": "What actually happened"}},
      ["calibration_id", "outcome"])
def tool_record_outcome(args):
    db().resolve_calibration(int(args["calibration_id"]), args["outcome"])
    return {"status": "ok", "message": "Outcome recorded for calibration"}


@tool("record_schema_outcome",
      "Record whether a schema-guided transfer actually helped. "
      "Use after applying or rejecting a schema-backed suggestion from analogical_transfer, "
      "error_diagnosis, abductive_explain, or counterfactual_reason.",
      {"schema_memory_id": {"type": "number", "description": "Schema memory ID to update"},
       "session_id": {"type": "string",
                      "description": "Optional session identifier. If schema_memory_id is omitted, consume recent schema handoff from this session."},
       "outcome": {"type": "string", "enum": ["success", "failure", "partial"],
                   "description": "Did the schema transfer help?"},
       "example_memory_id": {"type": "number",
                             "description": "Optional episodic/procedural memory grounded by the outcome"},
       "example_title": {"type": "string",
                         "description": "Optional title for a generated outcome memory when no example_memory_id is given"},
       "example_content": {"type": "string",
                           "description": "Optional content for a generated grounded outcome memory"},
       "example_category": {"type": "string",
                            "description": "Optional category/domain for a generated outcome memory"},
       "project_scope": {"type": "string",
                         "description": "Optional project scope for a generated outcome memory"},
       "note": {"type": "string", "description": "Optional note about why the transfer succeeded or failed"}} ,
      ["outcome"])
def tool_record_schema_outcome(args):
    outcome = args["outcome"]
    if outcome == "partial":
        # Treat partial as a conservative failure for calibration until a richer
        # ternary schema confidence model exists.
        success = False
    else:
        success = outcome == "success"
    schema_ids = []
    if args.get("schema_memory_id") is not None:
        schema_ids = [int(args["schema_memory_id"])]
    else:
        session_id = (args.get("session_id") or "").strip()
        if session_id:
            schema_ids = _load_recent_schema_ids(session_id)
    if not schema_ids:
        return {
            "status": "error",
            "message": "Provide schema_memory_id or session_id with recent schema handoff.",
        }

    example_memory_id = args.get("example_memory_id")
    created_example_memory = None
    if example_memory_id is None and (args.get("example_content") or args.get("note")):
        title = (args.get("example_title") or f"Schema outcome: {outcome}").strip()
        content_parts = []
        if args.get("example_content"):
            content_parts.append(args["example_content"].strip())
        if args.get("note"):
            content_parts.append(f"Note: {args['note'].strip()}")
        example_memory_id = db().save_memory(
            memory_type="episodic",
            title=title,
            content="\n".join(part for part in content_parts if part).strip(),
            category=args.get("example_category") or "general",
            project_scope=args.get("project_scope"),
            source="schema_outcome",
        )
        created_example_memory = {
            "memory_id": example_memory_id,
            "title": title,
            "category": args.get("example_category") or "general",
        }

    updates = []
    for schema_id in schema_ids:
        updated = db().record_schema_outcome(
            int(schema_id),
            success=success,
            example_memory_id=example_memory_id,
            note=args.get("note"),
        )
        updates.append({
            "schema_memory_id": updated["id"],
            "schema_type": updated.get("schema_type"),
            "transfer_success_count": updated.get("transfer_success_count"),
            "transfer_failure_count": updated.get("transfer_failure_count"),
            "transfer_success_rate": updated.get("transfer_success_rate"),
            "positive_examples": updated.get("positive_examples", []),
            "negative_examples": updated.get("negative_examples", []),
            "provenance": updated.get("provenance", []),
        })

    primary = updates[0]
    result = {
        "status": "ok",
        **primary,
        "updated_schemas": updates,
    }
    if created_example_memory:
        result["created_example_memory"] = created_example_memory
    return result


# ═══════════════════════════════════════════════════════════════════════
#  ABDUCTIVE REASONING (Peirce — hypothesis generation)
# ═══════════════════════════════════════════════════════════════════════

@tool("abductive_explain",
      "Generate and rank explanatory hypotheses for surprising observations (Peirce's abduction). "
      "Unlike multi_hypothesis which EVALUATES hypotheses, this GENERATES them from observations. "
      "Scores by: explanatory power, simplicity, plausibility (memory), testability, cost. "
      "AUTO-INVOKE when: encountering unexpected behavior, surprising test result, or unclear bug. "
      "Use BEFORE multi_hypothesis — abduction generates, Bayesian evaluates.",
      {"observations": {"type": "array", "items": {"type": "string"},
                        "description": "Surprising facts observed (what happened that was unexpected)"},
       "context": {"type": "string", "description": "What were you doing when the surprise occurred"},
       "domain": {"type": "string", "description": "Domain: build, test, security, ui, debugging"},
       "session_id": {"type": "string",
                      "description": "Optional stable session identifier for persisting matched schema handoff"},
       "max_hypotheses": {"type": "number", "description": "Max hypotheses to generate (default 5)"}},
      ["observations"])
def tool_abductive_explain(args):
    observations = args["observations"]
    context = args.get("context", "")
    domain = args.get("domain", "general")
    max_h = int(args.get("max_hypotheses", 5))

    if not observations:
        return {"status": "error", "message": "At least one observation required"}

    # Step 1: Search memory for past similar observations
    search_query = " ".join(observations[:3])
    past_memories = db().recall_memories(query=search_query, max_results=5)
    past_impasses = db().find_similar_impasse(search_query)
    schema_query = " ".join(observations[:3]) + (" " + context if context else "")
    matched_schemas, schema_examples, schema_counterexamples = _schema_context_for_text(
        schema_query,
        domain,
        max_schemas=3,
        examples_per_schema=2,
    )
    past_memories = schema_examples + past_memories

    # Step 2: Generate hypotheses using domain-specific templates
    hypotheses = []

    # Template-based hypothesis generation by domain
    templates = {
        "build": [
            ("Dependency version mismatch", "A library version changed or is incompatible", 3),
            ("Missing or wrong include/import", "A required header or module is not available", 3),
            ("Platform-specific behavior", "Code behaves differently on this OS/compiler", 2),
            ("Build cache stale", "Cached objects are from a different configuration", 2),
            ("Environment variable misconfigured", "A required env var is missing or wrong", 1),
        ],
        "test": [
            ("Test environment differs from production", "Setup/fixtures don't match real conditions", 3),
            ("Race condition or timing issue", "Non-deterministic behavior from concurrency", 2),
            ("Stale test data or fixtures", "Test data doesn't reflect current schema/API", 3),
            ("Mock/stub divergence", "Mocked behavior doesn't match real implementation", 3),
            ("Assertion on wrong value", "The test checks the wrong thing, not the code", 1),
        ],
        "security": [
            ("Input not sanitized at boundary", "User input reaches internal code unvalidated", 3),
            ("Permission check missing", "An operation lacks authorization verification", 3),
            ("Credential exposure", "Sensitive data leaks through logs, errors, or responses", 2),
            ("TOCTOU race", "Check and use happen at different times, state can change between", 1),
        ],
        "debugging": [
            ("State corruption from earlier operation", "A previous step left bad state", 3),
            ("Error in assumption about input format", "Input doesn't match expected shape", 3),
            ("Off-by-one or boundary condition", "Edge case at array/string/integer boundary", 2),
            ("Uninitialized or null reference", "A variable was used before proper setup", 2),
            ("Wrong function called (similar name)", "A similarly-named function was used instead", 1),
        ],
        "general": [
            ("Configuration issue", "A setting or config file is wrong", 2),
            ("Version mismatch", "Different versions of components interacting", 2),
            ("Missing prerequisite", "A required step was skipped", 2),
            ("Incorrect assumption", "Our mental model doesn't match reality", 3),
            ("External system changed", "Something outside our control changed", 1),
        ],
    }

    domain_templates = templates.get(domain, templates["general"])
    schema_templates = []
    for schema in matched_schemas:
        schema_type = schema.get("schema_type", "relation")
        statement = schema.get("canonical_statement") or schema.get("content", "")
        relation_pattern = schema.get("relation_pattern") or schema_type
        roles = schema.get("role_labels", [])
        schema_templates.append((
            f"Schema match: {schema_type}",
            statement,
            3,
            {
                "schema_memory_id": schema["id"],
                "schema_type": schema_type,
                "relation_pattern": relation_pattern,
                "roles": roles,
            }
        ))
    combined_templates = [(n, r, b, None) for n, r, b in domain_templates] + schema_templates

    # Score each template hypothesis against observations
    for name, reasoning, base_plausibility, schema_meta in combined_templates:
        # Explanatory power: how many observations does this explain?
        obs_lower = [o.lower() for o in observations]
        name_words = set(name.lower().split())
        reasoning_words = set(reasoning.lower().split())
        all_h_words = name_words | reasoning_words

        explained = 0
        for obs in obs_lower:
            obs_words = set(obs.split())
            if obs_words & all_h_words:
                explained += 1
        explanatory_power = explained / len(observations) if observations else 0

        # Simplicity: fewer assumptions = simpler (inverse of reasoning length)
        simplicity = max(0.1, 1.0 - len(reasoning.split()) / 30)

        # Plausibility from memory: have we seen this before?
        memory_boost = 0
        for m in past_memories:
            m_content = f"{m.get('title', '')} {m.get('content', '')}".lower()
            if any(w in m_content for w in name.lower().split() if len(w) >= 4):
                memory_boost += 0.5
        # Past impasse resolution boost
        for imp in past_impasses:
            res = (imp.get("resolution") or "").lower()
            if any(w in res for w in name.lower().split() if len(w) >= 4):
                memory_boost += 1.0
        if schema_meta:
            memory_boost += 0.8

        plausibility = min(1.0, (base_plausibility / 3) + memory_boost * 0.3)

        # Testability: all our hypotheses are testable (they're concrete)
        testability = 0.8

        # Economic cost: how hard to verify?
        cost_efficiency = simplicity  # Simple = cheap to test

        # Composite score (weighted)
        score = (
            explanatory_power * 0.30 +
            simplicity * 0.15 +
            plausibility * 0.30 +
            testability * 0.10 +
            cost_efficiency * 0.15
        )

        # Convert to evidence decibels for Bayesian compatibility
        # score 0.5 = 0 db, 0.8 = ~6 db, 0.2 = ~-6 db
        odds = max(0.01, score) / max(0.01, 1 - score)
        import math
        score_db = round(10 * math.log10(max(0.001, odds)), 1)

        hypotheses.append({
            "name": name,
            "reasoning": reasoning,
            "score": round(score, 3),
            "score_db": score_db,
            "breakdown": {
                "explanatory_power": round(explanatory_power, 2),
                "simplicity": round(simplicity, 2),
                "plausibility": round(plausibility, 2),
                "testability": round(testability, 2),
                "cost_efficiency": round(cost_efficiency, 2),
            },
            "memory_evidence": memory_boost > 0,
            "verification_steps": [
                f"Check if '{name.lower()}' matches observations",
                f"Look for evidence in: {domain} context",
            ]
        })
        if schema_meta:
            hypotheses[-1]["schema_template"] = schema_meta

    # Sort by score descending, take top N
    hypotheses.sort(key=lambda h: h["score"], reverse=True)
    hypotheses = hypotheses[:max_h]

    # Determine recommendation
    if hypotheses:
        top = hypotheses[0]
        if len(hypotheses) >= 2:
            separation = top["score_db"] - hypotheses[1]["score_db"]
        else:
            separation = 0

        if separation >= 6:
            recommendation = f"Strong lead: {top['name']}. Investigate this first."
        elif separation >= 3:
            recommendation = f"Lean toward: {top['name']}, but also check {hypotheses[1]['name']}."
        else:
            recommendation = (
                f"Multiple plausible explanations. Top 2: {top['name']} "
                f"and {hypotheses[1]['name'] if len(hypotheses) > 1 else 'N/A'}. "
                f"Seek distinguishing evidence."
            )
    else:
        recommendation = "Could not generate hypotheses. Check observations."

    result = {
        "status": "ok",
        "hypotheses": hypotheses,
        "observation_count": len(observations),
        "memory_hits": len(past_memories),
        "matched_schemas": [{
            "memory_id": s["id"],
            "schema_type": s.get("schema_type"),
            "canonical_statement": s.get("canonical_statement"),
            "relation_pattern": s.get("relation_pattern"),
        } for s in matched_schemas],
        "schema_examples": [{
            "memory_id": m["id"],
            "title": m.get("title"),
            "schema_type": (m.get("grounded_schema") or {}).get("schema_type"),
        } for m in schema_examples],
        "schema_counterexamples": [{
            "memory_id": m["id"],
            "title": m.get("title"),
            "schema_type": (m.get("grounded_schema") or {}).get("schema_type"),
        } for m in schema_counterexamples],
        "past_impasse_matches": len(past_impasses),
        "recommendation": recommendation,
        "next_step": "Use multi_hypothesis or bayesian_confidence to evaluate these with evidence"
    }
    schema_ids = _persist_tool_schema_handoff("abductive_explain", args, result)
    if schema_ids:
        result["persisted_schema_ids"] = schema_ids
    return result


# ═══════════════════════════════════════════════════════════════════════
#  BELIEF REVISION (AGM framework — non-monotonic memory)
# ═══════════════════════════════════════════════════════════════════════

@tool("memory_revise",
      "AGM belief revision: add new belief while formally handling contradictions. "
      "Implements Levi identity: Revise = Contract(negation) + Expand(new). "
      "Unlike save_memory which just adds, this CHECKS for contradictions first, "
      "marks conflicting memories as superseded, creates audit trail. "
      "AUTO-INVOKE when: new information contradicts what you remember, "
      "fixing a wrong assumption, or correcting an error in understanding.",
      {"title": {"type": "string", "description": "Short title for the new belief"},
       "content": {"type": "string", "description": "Full content of the new belief"},
       "memory_type": {"type": "string", "enum": ["episodic", "semantic", "procedural", "associative"],
                       "description": "Type of memory (default: semantic)"},
       "category": {"type": "string", "description": "Domain category"},
       "keywords": {"type": "string", "description": "Comma-separated keywords"},
       "confidence": {"type": "number", "description": "Confidence 0-1 (default 0.8)"},
       "reason": {"type": "string", "description": "Why this revision is being made"},
       "epistemic_status": {"type": "string", "enum": ["known", "believed", "suspected"],
                            "description": "Epistemic status: known (verified), believed (inferred), suspected (low confidence)"}},
      ["title", "content"])
def tool_memory_revise(args):
    result = db().revise_belief(
        new_content=args["content"],
        new_title=args["title"],
        memory_type=args.get("memory_type", "semantic"),
        category=args.get("category"),
        keywords=args.get("keywords"),
        confidence=float(args.get("confidence", 0.8)),
        reason=args.get("reason"),
        epistemic_status=args.get("epistemic_status", "believed"),
    )

    msg_parts = [f"New memory #{result['new_memory_id']} saved"]
    if result["contracted_ids"]:
        msg_parts.append(
            f"{len(result['contracted_ids'])} conflicting memories superseded "
            f"(IDs: {result['contracted_ids']})"
        )
    if result["contradictions_found"] > len(result["contracted_ids"]):
        msg_parts.append(
            f"{result['contradictions_found'] - len(result['contracted_ids'])} "
            f"contradictions found but kept (higher epistemic status)"
        )
    cache_invalidation = _invalidate_current_project_memory_cache()

    return {
        "status": "ok",
        **result,
        "message": ". ".join(msg_parts),
        "cache_invalidation": cache_invalidation,
    }


@tool("validate_memory",
      "Verify whether a believed memory is still correct. "
      "Promotes belief→known (if verified) or demotes to suspected/disproven. "
      "Implements epistemic Axiom T: K(p) → p (knowledge requires truth). "
      "AUTO-INVOKE when: about to act on an old memory, memory older than 30 days, "
      "or confidence_check recommends verification.",
      {"memory_id": {"type": "number", "description": "ID of the memory to validate"},
       "verification_result": {"type": "string", "enum": ["confirmed", "contradicted", "uncertain"],
                               "description": "Result of your verification"},
       "verification_method": {"type": "string",
                               "description": "How you verified: file_read, test_run, build_check, etc."},
       "evidence": {"type": "string", "description": "What evidence supports the verification"}},
      ["memory_id", "verification_result"])
def tool_validate_memory(args):
    memory_id = int(args["memory_id"])
    result = args["verification_result"]
    method = args.get("verification_method", "manual_check")
    evidence = args.get("evidence", "")

    if result == "confirmed":
        db().set_epistemic_status(memory_id, "known", method)
        msg = f"Memory #{memory_id} promoted to KNOWN (verified by {method})"
    elif result == "contradicted":
        db().set_epistemic_status(memory_id, "disproven", method)
        # Add rebutting defeater
        db().add_defeater(
            target_id=memory_id, target_type="memory",
            defeater_type="rebutting",
            description=f"Contradicted by verification: {evidence[:200]}",
            source_evidence=method
        )
        msg = f"Memory #{memory_id} demoted to DISPROVEN (rebutting defeater added)"
    elif result == "uncertain":
        db().set_epistemic_status(memory_id, "suspected", method)
        msg = f"Memory #{memory_id} marked as SUSPECTED (verification inconclusive)"
    else:
        return {"status": "error", "message": f"Unknown result: {result}"}

    # Log the revision
    now = int(time.time() * 1000)
    with db().get_db() as conn:
        conn.execute(
            "INSERT INTO belief_revision_log "
            "(operation, memory_id, new_content, reason, created_at) "
            "VALUES ('validate', ?, ?, ?, ?)",
            (memory_id, evidence[:500], f"Validation via {method}: {result}", now)
        )

    cache_invalidation = _invalidate_current_project_memory_cache()
    return {
        "status": "ok",
        "message": msg,
        "new_status": result,
        "cache_invalidation": cache_invalidation,
    }


@tool("add_defeater",
      "Record a defeater for a memory or hypothesis (Pollock's defeasible reasoning). "
      "Rebutting defeater: directly contradicts the conclusion. "
      "Undercutting defeater: attacks the inference/evidence, not the conclusion. "
      "AUTO-INVOKE when: discovering that evidence for a belief is flawed, "
      "or finding a direct counterexample.",
      {"target_id": {"type": "number", "description": "ID of the memory or hypothesis being defeated"},
       "target_type": {"type": "string", "enum": ["memory", "hypothesis"],
                       "description": "What type of thing is being defeated (default: memory)"},
       "defeater_type": {"type": "string", "enum": ["rebutting", "undercutting"],
                         "description": "Rebutting: attacks conclusion. Undercutting: attacks the reasoning."},
       "description": {"type": "string", "description": "What the defeater is"},
       "source_evidence": {"type": "string", "description": "Where this defeating info came from"}},
      ["target_id", "defeater_type", "description"])
def tool_add_defeater(args):
    defeater_id = db().add_defeater(
        target_id=int(args["target_id"]),
        target_type=args.get("target_type", "memory"),
        defeater_type=args["defeater_type"],
        description=args["description"],
        source_evidence=args.get("source_evidence")
    )

    return {
        "status": "ok",
        "defeater_id": defeater_id,
        "message": f"{args['defeater_type'].capitalize()} defeater #{defeater_id} recorded. "
                   f"Memory/hypothesis #{args['target_id']} now has an active defeater."
    }


@tool("get_defeaters",
      "Get all active defeaters for a memory or hypothesis. "
      "Shows what evidence might invalidate a belief. "
      "AUTO-INVOKE when: recall_memories returns a result you plan to act on.",
      {"target_id": {"type": "number", "description": "ID of the memory or hypothesis"},
       "target_type": {"type": "string", "enum": ["memory", "hypothesis"],
                       "description": "Type of target (default: memory)"}},
      ["target_id"])
def tool_get_defeaters(args):
    defeaters = db().get_defeaters(
        target_id=int(args["target_id"]),
        target_type=args.get("target_type", "memory")
    )

    if not defeaters:
        return {"status": "ok", "defeaters": [], "count": 0,
                "message": "No active defeaters. Belief is undefeated."}

    return {
        "status": "ok",
        "defeaters": [{
            "id": d["id"],
            "type": d["defeater_type"],
            "description": d["description"],
            "source": d.get("source_evidence"),
        } for d in defeaters],
        "count": len(defeaters),
        "warning": f"This belief has {len(defeaters)} active defeater(s). "
                   f"Confidence may be lower than stored value."
    }


@tool("belief_revision_history",
      "View the audit trail of belief changes (AGM revision log). "
      "Shows what beliefs were contracted, expanded, or validated and why. "
      "AUTO-INVOKE when: understanding how knowledge evolved, debugging wrong beliefs.",
      {"memory_id": {"type": "number", "description": "Filter by specific memory (optional)"},
       "limit": {"type": "number", "description": "Max entries to return (default 20)"}},
      [])
def tool_belief_revision_history(args):
    history = db().get_revision_history(
        memory_id=int(args["memory_id"]) if "memory_id" in args else None,
        limit=int(args.get("limit", 20))
    )

    return {
        "status": "ok",
        "entries": [{
            "id": h["id"],
            "operation": h["operation"],
            "memory_id": h.get("memory_id"),
            "reason": h.get("reason"),
            "contradicting_ids": h.get("contradicting_ids"),
            "created_at": h.get("created_at"),
        } for h in history],
        "count": len(history)
    }


# ═══════════════════════════════════════════════════════════════════════
#  CODING WORKFLOW AUTOMATION
# ═══════════════════════════════════════════════════════════════════════

def _detect_project_type(project_path: str) -> dict:
    """Detect project type, build system, and test framework from directory contents."""
    info = {"path": project_path, "types": [], "build_cmd": None, "test_cmd": None}
    if not os.path.isdir(project_path):
        return info

    files = set()
    try:
        files = set(os.listdir(project_path))
    except OSError:
        return info

    # C++ / CMake
    if "CMakeLists.txt" in files:
        info["types"].append("cmake")
        build_dir = "build"
        for d in ["build", "out", "_build"]:
            if os.path.isdir(os.path.join(project_path, d)):
                build_dir = d
                break
        info["build_cmd"] = f"cmake --build {build_dir}"
        info["test_cmd"] = f"ctest --test-dir {build_dir} --output-on-failure"

    # Python
    if any(f in files for f in ["setup.py", "pyproject.toml", "setup.cfg"]):
        info["types"].append("python")
    if os.path.isdir(os.path.join(project_path, "src", "mcp")):
        info["types"].append("python")
        if not info["test_cmd"]:
            info["test_cmd"] = "python -m pytest -v"

    # Node / TypeScript
    if "package.json" in files:
        info["types"].append("node")
        lock = "pnpm-lock.yaml" if "pnpm-lock.yaml" in files else (
            "yarn.lock" if "yarn.lock" in files else "package-lock.json")
        pm = "pnpm" if "pnpm" in lock else ("yarn" if "yarn" in lock else "npm")
        info["build_cmd"] = info["build_cmd"] or f"{pm} run build"
        info["test_cmd"] = info["test_cmd"] or f"{pm} test"

    # Rust
    if "Cargo.toml" in files:
        info["types"].append("rust")
        info["build_cmd"] = info["build_cmd"] or "cargo build"
        info["test_cmd"] = info["test_cmd"] or "cargo test"

    return info


def _run_shell(cmd: str, cwd: str = None, timeout: int = 120) -> dict:
    """Run a shell command and return structured result."""
    try:
        result = subprocess.run(
            cmd, shell=True, capture_output=True, timeout=timeout,
            cwd=cwd or os.getcwd()
        )
        stdout = result.stdout.decode("utf-8", errors="replace").strip()
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        return {
            "exit_code": result.returncode,
            "stdout": stdout[-8000:] if len(stdout) > 8000 else stdout,
            "stderr": stderr[-4000:] if len(stderr) > 4000 else stderr,
            "success": result.returncode == 0,
        }
    except subprocess.TimeoutExpired:
        return {"exit_code": -1, "stdout": "", "stderr": f"Timed out after {timeout}s", "success": False}
    except Exception as e:
        return {"exit_code": -1, "stdout": "", "stderr": str(e), "success": False}


def _parse_errors_from_output(output: str, project_type: str = "") -> list[dict]:
    """Extract structured error/warning entries from build or test output."""
    import re
    errors = []

    # MSVC: file(line): error Cxxxx: message
    for m in re.finditer(r'([^\s(]+)\((\d+)\)\s*:\s*(error|warning)\s+(\w+)\s*:\s*(.+)', output):
        errors.append({"file": m.group(1), "line": int(m.group(2)),
                        "severity": m.group(3), "code": m.group(4),
                        "message": m.group(5).strip()})

    # GCC/Clang: file:line:col: error: message
    for m in re.finditer(r'([^\s:]+):(\d+):(\d+):\s*(error|warning):\s*(.+)', output):
        errors.append({"file": m.group(1), "line": int(m.group(2)),
                        "col": int(m.group(3)), "severity": m.group(4),
                        "message": m.group(5).strip()})

    # Python traceback: File "xxx", line N
    for m in re.finditer(r'File "([^"]+)", line (\d+)', output):
        errors.append({"file": m.group(1), "line": int(m.group(2)),
                        "severity": "error", "message": "Python traceback"})

    # pytest: FAILED tests/test_foo.py::test_name
    for m in re.finditer(r'FAILED\s+([^\s:]+)::(\w+)', output):
        errors.append({"file": m.group(1), "severity": "error",
                        "message": f"Test failed: {m.group(2)}"})

    # CMake error
    for m in re.finditer(r'CMake Error at ([^\s:]+):(\d+)', output):
        errors.append({"file": m.group(1), "line": int(m.group(2)),
                        "severity": "error", "message": "CMake error"})

    # Linker: undefined reference / unresolved external
    for m in re.finditer(r'(?:undefined reference to|unresolved external symbol)\s+[`"]?(\S+)', output):
        errors.append({"severity": "error", "code": "LINK",
                        "message": f"Undefined symbol: {m.group(1)}"})

    # Rust: error[Exxxx]: message
    for m in re.finditer(r'error\[(E\d+)\]:\s*(.+)', output):
        errors.append({"severity": "error", "code": m.group(1),
                        "message": m.group(2).strip()})

    # Deduplicate
    seen = set()
    unique = []
    for e in errors:
        key = (e.get("file"), e.get("line"), e.get("message", "")[:50])
        if key not in seen:
            seen.add(key)
            unique.append(e)

    return unique


@tool("smart_build",
      "Detect project type and run the build. Parses output for structured errors/warnings. "
      "AUTO-INVOKE when: user says 'build', 'compile', 'make'; after editing C++/Rust source; "
      "before running tests on compiled projects.",
      {"project_path": {"type": "string",
                        "description": "Path to project root (default: cwd)"},
       "build_cmd": {"type": "string",
                     "description": "Override build command (auto-detected if omitted)"},
       "config": {"type": "string",
                  "description": "Build configuration: Debug, Release, etc."},
       "timeout": {"type": "number",
                   "description": "Timeout in seconds (default 120)"}},
      [])
def tool_smart_build(args):
    project_path = args.get("project_path", os.getcwd())
    info = _detect_project_type(project_path)

    cmd = args.get("build_cmd") or info.get("build_cmd")
    if not cmd:
        return {"status": "error",
                "message": f"Cannot detect build system in {project_path}. "
                           f"Provide build_cmd explicitly.",
                "detected_types": info["types"]}

    config = args.get("config")
    if config and "cmake" in (info.get("types") or []):
        cmd += f" --config {config}"

    timeout = int(args.get("timeout", 120))
    result = _run_shell(cmd, cwd=project_path, timeout=timeout)

    # Parse errors from combined output
    combined = result["stdout"] + "\n" + result["stderr"]
    parsed_errors = _parse_errors_from_output(combined, ",".join(info.get("types", [])))

    error_count = sum(1 for e in parsed_errors if e["severity"] == "error")
    warning_count = sum(1 for e in parsed_errors if e["severity"] == "warning")

    # Save build result to memory if it failed (for learning)
    if not result["success"] and parsed_errors:
        try:
            db().save_memory(
                memory_type="episodic",
                title=f"Build failed: {error_count} errors in {os.path.basename(project_path)}",
                content=f"Command: {cmd}\nErrors: {json.dumps(parsed_errors[:5])}",
                category="build_failure",
                keywords=",".join(e.get("code", "") for e in parsed_errors[:5] if e.get("code")),
                confidence=1.0, source="smart_build"
            )
        except Exception:
            pass

    return {
        "status": "ok" if result["success"] else "build_failed",
        "command": cmd,
        "project_types": info["types"],
        "exit_code": result["exit_code"],
        "errors": parsed_errors[:20],
        "error_count": error_count,
        "warning_count": warning_count,
        "stdout_tail": result["stdout"][-2000:] if not result["success"] else "",
        "stderr_tail": result["stderr"][-2000:] if not result["success"] else "",
    }


@tool("smart_test",
      "Detect test framework and run tests. Parses results into structured pass/fail. "
      "AUTO-INVOKE when: user says 'test', 'run tests'; after fixing a bug; "
      "after editing test files; before committing.",
      {"project_path": {"type": "string",
                        "description": "Path to project root (default: cwd)"},
       "test_cmd": {"type": "string",
                    "description": "Override test command (auto-detected if omitted)"},
       "pattern": {"type": "string",
                   "description": "Test name pattern/filter (e.g. 'test_build' or '-k auth')"},
       "timeout": {"type": "number",
                   "description": "Timeout in seconds (default 120)"},
       "coverage": {"type": "boolean",
                    "description": "Enable coverage collection (Python only, default false)"}},
      [])
def tool_smart_test(args):
    import re
    project_path = args.get("project_path", os.getcwd())
    info = _detect_project_type(project_path)

    cmd = args.get("test_cmd") or info.get("test_cmd")
    if not cmd:
        return {"status": "error",
                "message": f"Cannot detect test framework in {project_path}. "
                           f"Provide test_cmd explicitly.",
                "detected_types": info["types"]}

    pattern = args.get("pattern")
    if pattern:
        if "pytest" in cmd:
            cmd += f" -k '{pattern}'"
        elif "ctest" in cmd:
            cmd += f" -R '{pattern}'"
        elif "cargo" in cmd:
            cmd += f" {pattern}"

    if args.get("coverage") and "pytest" in cmd:
        cmd += " --cov --cov-report=term-missing"

    timeout = int(args.get("timeout", 120))
    result = _run_shell(cmd, cwd=project_path, timeout=timeout)

    combined = result["stdout"] + "\n" + result["stderr"]

    # Parse test results
    passed = failed = skipped = 0

    # pytest summary: "X passed, Y failed, Z skipped"
    m = re.search(r'(\d+) passed', combined)
    if m: passed = int(m.group(1))
    m = re.search(r'(\d+) failed', combined)
    if m: failed = int(m.group(1))
    m = re.search(r'(\d+) skipped', combined)
    if m: skipped = int(m.group(1))

    # ctest summary: "X tests passed, Y tests failed"
    m = re.search(r'(\d+) tests? passed', combined)
    if m: passed = max(passed, int(m.group(1)))
    m = re.search(r'(\d+) tests? failed', combined)
    if m: failed = max(failed, int(m.group(1)))

    parsed_errors = _parse_errors_from_output(combined) if failed > 0 else []

    # Save failures for learning
    if failed > 0:
        try:
            db().save_memory(
                memory_type="episodic",
                title=f"Test failure: {failed} failed in {os.path.basename(project_path)}",
                content=f"Command: {cmd}\nFailed tests: {json.dumps(parsed_errors[:5])}",
                category="test_failure",
                keywords="test,failure," + os.path.basename(project_path),
                confidence=1.0, source="smart_test"
            )
        except Exception:
            pass

    return {
        "status": "ok" if result["success"] else "tests_failed",
        "command": cmd,
        "project_types": info["types"],
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "total": passed + failed + skipped,
        "errors": parsed_errors[:20],
        "stdout_tail": result["stdout"][-3000:] if failed > 0 else result["stdout"][-500:],
    }


@tool("parse_build_errors",
      "Parse raw build/test output into structured error list with file, line, severity, message. "
      "Supports MSVC, GCC, Clang, Python traceback, pytest, CMake, Rust, and linker errors. "
      "AUTO-INVOKE when: build or test fails and you need to identify specific errors.",
      {"output": {"type": "string", "description": "Raw build or test output to parse"},
       "project_type": {"type": "string",
                        "description": "Hint: cmake, python, node, rust (auto-detected if omitted)"}},
      ["output"])
def tool_parse_build_errors(args):
    output = args["output"]
    project_type = args.get("project_type", "")
    errors = _parse_errors_from_output(output, project_type)

    error_count = sum(1 for e in errors if e["severity"] == "error")
    warning_count = sum(1 for e in errors if e["severity"] == "warning")

    # Check memory for known fixes
    known_fixes = []
    if errors:
        for e in errors[:3]:
            try:
                procedures = db().recall_procedure(
                    query=e.get("message", "")[:80])
                if procedures:
                    known_fixes.append({
                        "error": e.get("message", "")[:80],
                        "procedure": procedures[0]["pattern_name"],
                        "steps": procedures[0].get("steps"),
                    })
            except Exception:
                pass

    return {
        "status": "ok",
        "errors": errors[:30],
        "error_count": error_count,
        "warning_count": warning_count,
        "known_fixes": known_fixes,
    }


@tool("analyze_git_diff",
      "Analyze uncommitted git changes for quality, security, and scope issues. "
      "AUTO-INVOKE when: before committing; during code review; user says 'review changes'. "
      "Checks for: secrets, large changes, missing tests, security patterns, scope creep.",
      {"project_path": {"type": "string",
                        "description": "Path to git repo (default: cwd)"},
       "staged_only": {"type": "boolean",
                       "description": "Only analyze staged changes (default: false)"}},
      [])
def tool_analyze_git_diff(args):
    import re
    project_path = args.get("project_path", os.getcwd())
    staged = args.get("staged_only", False)

    diff_cmd = "git diff --cached" if staged else "git diff"
    stat_cmd = f"{diff_cmd} --stat"

    stat_result = _run_shell(stat_cmd, cwd=project_path, timeout=15)
    diff_result = _run_shell(diff_cmd, cwd=project_path, timeout=30)

    if not stat_result["success"] and not diff_result["success"]:
        return {"status": "error", "message": "Not a git repository or git error"}

    diff_text = diff_result["stdout"]
    stat_text = stat_result["stdout"]

    # Count changes
    insertions = deletions = 0
    m = re.search(r'(\d+) insertions?\(\+\)', stat_text)
    if m: insertions = int(m.group(1))
    m = re.search(r'(\d+) deletions?\(-\)', stat_text)
    if m: deletions = int(m.group(1))

    files_changed = []
    for line in stat_text.strip().split('\n')[:-1]:  # Skip summary line
        parts = line.strip().split('|')
        if len(parts) >= 1:
            files_changed.append(parts[0].strip())

    # Security scan
    security_issues = []
    secret_patterns = [
        (r'(?:password|passwd|secret|token|api_key|apikey)\s*[=:]\s*["\'][^"\']{8,}', "Possible hardcoded secret"),
        (r'(?:AKIA|AGPA|AIDA|AROA|AIPA)[A-Z0-9]{16}', "AWS access key"),
        (r'-----BEGIN (?:RSA |EC )?PRIVATE KEY', "Private key"),
        (r'(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{36,}', "GitHub token"),
    ]
    for pattern, desc in secret_patterns:
        if re.search(pattern, diff_text, re.IGNORECASE):
            security_issues.append({"severity": "CRITICAL", "issue": desc})

    # Injection patterns in added lines
    added_lines = [l[1:] for l in diff_text.split('\n') if l.startswith('+') and not l.startswith('+++')]
    added_text = '\n'.join(added_lines)

    injection_patterns = [
        (r'f["\'].*\{.*\}.*(?:SELECT|INSERT|UPDATE|DELETE)', "Possible SQL injection via f-string"),
        (r'subprocess\.(?:call|run|Popen)\([^)]*shell\s*=\s*True', "Shell injection risk"),
        (r'eval\s*\(', "eval() usage — code injection risk"),
        (r'__import__\s*\(', "Dynamic import — potential code injection"),
        (r'innerHTML\s*=', "innerHTML assignment — XSS risk"),
    ]
    for pattern, desc in injection_patterns:
        if re.search(pattern, added_text):
            security_issues.append({"severity": "HIGH", "issue": desc})

    # Scope analysis
    warnings = []
    if insertions + deletions > 500:
        warnings.append(f"Large changeset ({insertions}+/{deletions}-). Consider splitting.")
    if insertions > 200 and deletions > 100:
        warnings.append("Both many insertions and deletions — is this a rewrite?")

    # Check for test coverage
    code_files = [f for f in files_changed
                  if re.search(r'\.(py|cpp|ts|js|rs|go|java)$', f)
                  and not re.search(r'test|spec', f, re.I)]
    test_files = [f for f in files_changed
                  if re.search(r'test|spec', f, re.I)]

    if code_files and not test_files:
        warnings.append(f"Code changed ({len(code_files)} files) but no test files modified.")

    return {
        "status": "ok",
        "files_changed": files_changed,
        "insertions": insertions,
        "deletions": deletions,
        "total_changes": insertions + deletions,
        "security_issues": security_issues,
        "warnings": warnings,
        "has_tests": len(test_files) > 0,
        "code_files": code_files,
        "test_files": test_files,
    }


@tool("generate_commit_msg",
      "Generate a conventional commit message from staged or unstaged git changes. "
      "AUTO-INVOKE when: user says 'commit'; after completing a coding task. "
      "Analyzes diff to produce type(scope): description format.",
      {"project_path": {"type": "string",
                        "description": "Path to git repo (default: cwd)"},
       "staged_only": {"type": "boolean",
                       "description": "Only look at staged changes (default: true)"}},
      [])
def tool_generate_commit_msg(args):
    import re
    project_path = args.get("project_path", os.getcwd())
    staged = args.get("staged_only", True)

    diff_cmd = "git diff --cached --stat" if staged else "git diff --stat"
    result = _run_shell(diff_cmd, cwd=project_path, timeout=15)
    if not result["stdout"].strip():
        return {"status": "error", "message": "No changes to describe"}

    stat_text = result["stdout"]

    # Get full diff for content analysis
    full_diff_cmd = "git diff --cached" if staged else "git diff"
    diff_result = _run_shell(full_diff_cmd, cwd=project_path, timeout=30)
    diff_text = diff_result["stdout"]

    # Detect change type
    files = []
    for line in stat_text.strip().split('\n')[:-1]:
        parts = line.strip().split('|')
        if parts:
            files.append(parts[0].strip())

    # Classify commit type
    commit_type = "chore"
    has_test = any(re.search(r'test|spec', f, re.I) for f in files)
    has_docs = any(re.search(r'\.md$|README|CHANGELOG|docs/', f, re.I) for f in files)
    has_fix = bool(re.search(r'fix|bug|patch|repair|resolve', diff_text[:2000], re.I))
    has_feat = bool(re.search(r'add|new|feature|implement|create', diff_text[:2000], re.I))
    has_refactor = bool(re.search(r'refactor|rename|move|reorganize|extract', diff_text[:2000], re.I))

    if has_fix: commit_type = "fix"
    elif has_feat: commit_type = "feat"
    elif has_refactor: commit_type = "refactor"
    elif has_test and not has_feat: commit_type = "test"
    elif has_docs and len(files) <= 2: commit_type = "docs"

    # Detect scope from common file paths
    scope = ""
    if files:
        common = os.path.commonpath([f.replace('\\', '/') for f in files if '/' in f.replace('\\', '/')]) if any('/' in f.replace('\\', '/') for f in files) else ""
        if common:
            scope = common.split('/')[-1] if '/' in common else common

    # Count changes
    insertions = deletions = 0
    m = re.search(r'(\d+) insertions?', stat_text)
    if m: insertions = int(m.group(1))
    m = re.search(r'(\d+) deletions?', stat_text)
    if m: deletions = int(m.group(1))

    scope_part = f"({scope})" if scope else ""

    return {
        "status": "ok",
        "suggested_type": commit_type,
        "scope": scope,
        "files_changed": len(files),
        "insertions": insertions,
        "deletions": deletions,
        "files": files[:15],
        "prefix": f"{commit_type}{scope_part}",
        "hint": f"Suggested prefix: {commit_type}{scope_part}: <describe what and why>",
    }


@tool("error_diagnosis",
      "Diagnose an error by searching past memories, compiled procedures, and generating hypotheses. "
      "Combines recall_memories + recall_procedure + abductive_explain in one call. "
      "AUTO-INVOKE when: any error occurs; build fails; test fails; runtime exception.",
      {"error_text": {"type": "string", "description": "The error message or traceback"},
       "context": {"type": "string",
                   "description": "What you were doing when the error occurred"},
       "domain": {"type": "string",
                  "description": "Domain: build, test, runtime, security, config"},
       "session_id": {"type": "string",
                      "description": "Optional stable session identifier for persisting matched schema handoff"}},
      ["error_text"])
def tool_error_diagnosis(args):
    error_text = args["error_text"][:500]
    context = args.get("context", "")
    domain = args.get("domain", "debugging")

    results = {}

    # Step 1: Search memory for this error
    try:
        memories = db().recall_memories(query=error_text[:200], max_results=5)
        results["past_occurrences"] = [{
            "id": m["id"], "title": m["title"],
            "content": m.get("content", "")[:200],
            "memory_type": m.get("memory_type"),
        } for m in memories]
    except Exception:
        results["past_occurrences"] = []

    try:
        schema_query = " ".join([error_text[:200], context[:120]]) if context else error_text[:200]
        matched_schemas, schema_examples, schema_counterexamples = _schema_context_for_text(
            schema_query,
            domain,
            max_schemas=3,
            examples_per_schema=2,
        )
        results["schemas"] = [{
            "memory_id": s["id"],
            "schema_type": s.get("schema_type"),
            "canonical_statement": s.get("canonical_statement"),
            "relation_pattern": s.get("relation_pattern"),
        } for s in matched_schemas]
        results["schema_examples"] = [{
            "memory_id": m["id"],
            "title": m.get("title"),
            "schema_type": (m.get("grounded_schema") or {}).get("schema_type"),
        } for m in schema_examples]
        results["schema_counterexamples"] = [{
            "memory_id": m["id"],
            "title": m.get("title"),
            "schema_type": (m.get("grounded_schema") or {}).get("schema_type"),
        } for m in schema_counterexamples]
    except Exception:
        matched_schemas = []
        results["schemas"] = []
        results["schema_examples"] = []
        results["schema_counterexamples"] = []

    # Step 2: Check compiled procedures for known fixes
    try:
        procedures = db().recall_procedure(query=error_text[:100])
        results["known_fixes"] = [{
            "pattern": p["pattern_name"],
            "steps": p.get("steps"),
            "success_count": p.get("success_count", 0),
        } for p in procedures[:3]]
    except Exception:
        results["known_fixes"] = []

    # Step 3: Check past impasses
    try:
        impasses = db().find_similar_impasse(error_text[:200])
        results["past_impasses"] = [{
            "goal": i.get("original_goal", "")[:100],
            "resolution": i.get("resolution", "")[:200],
        } for i in impasses[:3]]
    except Exception:
        results["past_impasses"] = []

    # Step 4: Run abductive reasoning
    try:
        abductive = tool_abductive_explain({
            "observations": [error_text[:200]],
            "context": context,
            "domain": domain,
            "max_hypotheses": 3,
        })
        results["hypotheses"] = abductive.get("hypotheses", [])[:3]
    except Exception:
        results["hypotheses"] = []

    # Compile recommendation
    if results["known_fixes"]:
        rec = f"Known fix found: {results['known_fixes'][0]['pattern']}. Follow the compiled procedure."
    elif results["schemas"]:
        rec = f"Schema match: {results['schemas'][0]['schema_type']} — {results['schemas'][0]['canonical_statement'][:150]}"
    elif results["past_impasses"] and results["past_impasses"][0].get("resolution"):
        rec = f"Similar impasse resolved before: {results['past_impasses'][0]['resolution'][:150]}"
    elif results["hypotheses"]:
        top = results["hypotheses"][0]
        rec = f"Most likely: {top.get('name', 'unknown')} — {top.get('test_suggestion', 'investigate further')}"
    elif results["past_occurrences"]:
        rec = f"Seen before: {results['past_occurrences'][0]['title']}. Check if the same fix applies."
    else:
        rec = "No prior knowledge found. Start with the error message and work backwards."

    result = {
        "status": "ok",
        "recommendation": rec,
        **results,
    }
    schema_ids = _persist_tool_schema_handoff("error_diagnosis", args, result)
    if schema_ids:
        result["persisted_schema_ids"] = schema_ids
    return result


@tool("project_detect",
      "Detect project type, build system, and test framework for a directory. "
      "AUTO-INVOKE when: starting work on a new project; unsure what build/test commands to use.",
      {"project_path": {"type": "string",
                        "description": "Path to project root (default: cwd)"}},
      [])
def tool_project_detect(args):
    project_path = args.get("project_path", os.getcwd())
    info = _detect_project_type(project_path)

    # Also check for common config files
    extras = {}
    for name, desc in [(".clang-format", "C++ formatting"),
                       (".clang-tidy", "C++ linting"),
                       ("pyproject.toml", "Python project config"),
                       (".eslintrc.json", "JS/TS linting"),
                       (".prettierrc", "JS/TS formatting"),
                       ("rustfmt.toml", "Rust formatting"),
                       ("vcpkg.json", "C++ package manager"),
                       (".github/workflows", "GitHub Actions CI")]:
        path = os.path.join(project_path, name)
        if os.path.exists(path):
            extras[desc] = name

    return {
        "status": "ok",
        "project_path": project_path,
        "types": info["types"],
        "build_cmd": info["build_cmd"],
        "test_cmd": info["test_cmd"],
        "config_files": extras,
    }


# ═══════════════════════════════════════════════════════════════════════
#  CODING WORKFLOW: Lint, Format, Coverage, Dependency Check
# ═══════════════════════════════════════════════════════════════════════

@tool("smart_lint",
      "Run linter on project files. Auto-detects: ruff/flake8 for Python, "
      "eslint for JS/TS, clang-tidy for C++. Returns structured warnings. "
      "AUTO-INVOKE when: reviewing code quality; before committing.",
      {"project_path": {"type": "string", "description": "Project root (default: cwd)"},
       "files": {"type": "array", "items": {"type": "string"},
                 "description": "Specific files to lint (optional, default: all)"}},
      [])
def tool_smart_lint(args):
    project_path = args.get("project_path", os.getcwd())
    files = args.get("files", [])
    info = _detect_project_type(project_path)
    results = []

    if "python" in info.get("types", []):
        # Try ruff first (fast), fallback to flake8
        for linter, cmd_fmt in [("ruff", "ruff check --output-format=json {}"),
                                ("flake8", "flake8 --format=json {}")]:
            target = " ".join(files) if files else "."
            cmd = cmd_fmt.format(target)
            try:
                r = subprocess.run(cmd.split(), capture_output=True, timeout=60,
                                   cwd=project_path)
                output = r.stdout.decode("utf-8", errors="replace")
                if output.strip():
                    try:
                        issues = json.loads(output)
                        results.append({"linter": linter, "issues": issues[:20],
                                        "total": len(issues) if isinstance(issues, list) else "?"})
                    except json.JSONDecodeError:
                        results.append({"linter": linter, "raw": output[:500]})
                    break
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue

    if "javascript" in info.get("types", []) or "typescript" in info.get("types", []):
        target = " ".join(files) if files else "."
        try:
            r = subprocess.run(["npx", "eslint", "--format=json", target],
                               capture_output=True, timeout=60, cwd=project_path)
            output = r.stdout.decode("utf-8", errors="replace")
            if output.strip():
                try:
                    issues = json.loads(output)
                    total = sum(len(f.get("messages", [])) for f in issues) if isinstance(issues, list) else "?"
                    results.append({"linter": "eslint", "total": total})
                except json.JSONDecodeError:
                    results.append({"linter": "eslint", "raw": output[:500]})
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    if not results:
        return {"status": "no_linter", "message": "No supported linter found. Install ruff (pip install ruff) or eslint."}

    return {"status": "ok", "results": results}


@tool("smart_format",
      "Run code formatter. Auto-detects: ruff format/black for Python, "
      "prettier for JS/TS, clang-format for C++. "
      "AUTO-INVOKE when: user asks to format code; before committing.",
      {"project_path": {"type": "string", "description": "Project root (default: cwd)"},
       "files": {"type": "array", "items": {"type": "string"},
                 "description": "Specific files to format (optional)"},
       "check_only": {"type": "boolean", "description": "Only check, don't modify (default: true)"}},
      [])
def tool_smart_format(args):
    project_path = args.get("project_path", os.getcwd())
    files = args.get("files", [])
    check_only = args.get("check_only", True)
    info = _detect_project_type(project_path)
    results = []

    if "python" in info.get("types", []):
        target = " ".join(files) if files else "."
        check_flag = "--check" if check_only else ""
        for fmt, cmd_parts in [("ruff format", ["ruff", "format"]),
                                ("black", ["black"])]:
            try:
                cmd = cmd_parts + ([check_flag] if check_flag else []) + [target]
                r = subprocess.run(cmd, capture_output=True, timeout=60, cwd=project_path)
                output = (r.stdout.decode("utf-8", errors="replace") +
                          r.stderr.decode("utf-8", errors="replace"))
                results.append({"formatter": fmt, "exit_code": r.returncode,
                                "output": output[:500]})
                break
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue

    if not results:
        return {"status": "no_formatter", "message": "No supported formatter found. Install ruff (pip install ruff)."}

    return {"status": "ok", "results": results}


@tool("dependency_check",
      "Scan project dependencies for known vulnerabilities. "
      "Uses pip-audit for Python, npm audit for Node.js. "
      "AUTO-INVOKE when: reviewing security; before deploy; new dependencies added.",
      {"project_path": {"type": "string", "description": "Project root (default: cwd)"}},
      [])
def tool_dependency_check(args):
    project_path = args.get("project_path", os.getcwd())
    info = _detect_project_type(project_path)
    results = []

    if "python" in info.get("types", []):
        # Try pip-audit first, then safety
        for tool_name, cmd in [("pip-audit", ["pip-audit", "--format=json"]),
                                ("safety", ["safety", "check", "--json"])]:
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=120, cwd=project_path)
                output = r.stdout.decode("utf-8", errors="replace")
                if output.strip():
                    try:
                        vulns = json.loads(output)
                        results.append({"tool": tool_name, "vulnerabilities": vulns[:20] if isinstance(vulns, list) else vulns})
                    except json.JSONDecodeError:
                        results.append({"tool": tool_name, "raw": output[:500]})
                else:
                    results.append({"tool": tool_name, "vulnerabilities": [], "message": "No vulnerabilities found"})
                break
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue

    if "javascript" in info.get("types", []) or "typescript" in info.get("types", []):
        try:
            r = subprocess.run(["npm", "audit", "--json"], capture_output=True,
                               timeout=120, cwd=project_path)
            output = r.stdout.decode("utf-8", errors="replace")
            if output.strip():
                try:
                    audit = json.loads(output)
                    results.append({"tool": "npm-audit", "vulnerabilities": audit.get("vulnerabilities", {})})
                except json.JSONDecodeError:
                    results.append({"tool": "npm-audit", "raw": output[:500]})
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    if not results:
        return {"status": "no_scanner", "message": "No vulnerability scanner found. Install pip-audit (pip install pip-audit)."}

    return {"status": "ok", "results": results}


@tool("test_coverage",
      "Run tests with coverage analysis. Returns uncovered lines. "
      "Uses coverage.py for Python, gcov for C++. "
      "AUTO-INVOKE when: checking test quality; after adding tests.",
      {"project_path": {"type": "string", "description": "Project root (default: cwd)"},
       "test_cmd": {"type": "string", "description": "Custom test command (optional)"}},
      [])
def tool_test_coverage(args):
    project_path = args.get("project_path", os.getcwd())
    info = _detect_project_type(project_path)

    if "python" in info.get("types", []):
        test_cmd = args.get("test_cmd") or info.get("test_cmd", "pytest")
        try:
            # Run with coverage
            r = subprocess.run(
                ["python", "-m", "coverage", "run", "-m"] + test_cmd.split(),
                capture_output=True, timeout=120, cwd=project_path
            )
            test_output = r.stdout.decode("utf-8", errors="replace")

            # Generate JSON report
            r2 = subprocess.run(
                ["python", "-m", "coverage", "json", "-o", "-"],
                capture_output=True, timeout=30, cwd=project_path
            )
            report_output = r2.stdout.decode("utf-8", errors="replace")

            try:
                report = json.loads(report_output)
                totals = report.get("totals", {})
                files = {}
                for fname, fdata in report.get("files", {}).items():
                    missing = fdata.get("missing_lines", [])
                    if missing:
                        files[fname] = {"coverage": fdata.get("summary", {}).get("percent_covered", 0),
                                        "missing_lines": missing[:20]}
                return {
                    "status": "ok",
                    "total_coverage": totals.get("percent_covered", 0),
                    "total_statements": totals.get("num_statements", 0),
                    "uncovered_files": files,
                    "test_output_tail": test_output[-500:],
                }
            except json.JSONDecodeError:
                return {"status": "ok", "test_output": test_output[:1000],
                        "coverage_raw": report_output[:500]}

        except FileNotFoundError:
            return {"status": "error", "message": "coverage not installed. Run: pip install coverage"}
        except subprocess.TimeoutExpired:
            return {"status": "error", "message": "Tests timed out (120s)"}

    return {"status": "unsupported", "message": f"Coverage not supported for project types: {info.get('types', [])}"}


@tool("get_alternative_tools",
      "Self-healing tool routing: when a tool fails, suggests alternatives from "
      "the transition graph. Reweights failed path and finds next best tool. "
      "Based on arXiv 2603.01548 pattern. "
      "AUTO-INVOKE when: a tool call fails; need fallback approach.",
      {"failed_tool": {"type": "string", "description": "Name of the tool that failed"},
       "context_type": {"type": "string", "description": "Action context: build/test/debug/edit/commit"}},
      ["failed_tool"])
def tool_get_alternative_tools(args):
    alternatives = db().get_alternative_tools(
        args["failed_tool"],
        args.get("context_type")
    )
    if not alternatives:
        return {"status": "no_alternatives", "message": "No alternative tools found in history"}
    return {"status": "ok", "failed_tool": args["failed_tool"], "alternatives": alternatives}


# ═══════════════════════════════════════════════════════════════════════
#  COGNITIVE PULSE: Lightweight micro-workflow for EVERY interaction
# ═══════════════════════════════════════════════════════════════════════

@tool("cognitive_pulse",
      "**CALL THIS ON EVERY INTERACTION.** Lightweight micro-workflow that runs fast cognitive "
      "checks: scans for relevant memories, detects anti-patterns, checks confidence, "
      "and routes to compiled procedures. Returns actionable cognitive context in <200ms. "
      "This is the MOST IMPORTANT tool — it replaces the need to remember to call "
      "individual cognitive tools. Just call cognitive_pulse with what the user said.",
      {"user_input": {"type": "string",
                      "description": "The user's message or request (first 300 chars)"},
       "action_type": {"type": "string",
                       "description": "What you plan to do: edit, build, test, debug, commit, research, create, review"},
       "files_involved": {"type": "string",
                          "description": "Comma-separated file names you plan to touch (optional)"},
       "cwd": {"type": "string",
               "description": "Working directory for git/session context (optional)"},
       "session_id": {"type": "string",
                      "description": "Stable session identifier for retry/context tracking (optional)"}},
      ["user_input"])
def tool_cognitive_pulse(args):
    return pulse_core.run_cognitive_pulse(
        user_input=args.get("user_input", "")[:300],
        action_type=args.get("action_type", ""),
        files_involved=args.get("files_involved", ""),
        cwd=args.get("cwd", ""),
        session_id=args.get("session_id", ""),
        db_module=db(),
    )


@tool("codex_preflight",
      "Internal middleware entrypoint for Codex. Always runs cognitive_pulse and only expands "
      "with prepare_context when the pulse decision engine says richer context is needed. "
      "Returns a compact <codex-preflight> block for prompt injection.",
      {"prompt": {"type": "string", "description": "Incoming Codex prompt"},
       "cwd": {"type": "string", "description": "Working directory"},
       "session_id": {"type": "string", "description": "Stable session identifier"},
       "file_hints": {"type": "string",
                      "description": "Comma-separated file hints (optional)"}} ,
      ["prompt"])
def tool_codex_preflight(args):
    prompt = args["prompt"][:400]
    pulse = tool_cognitive_pulse({
        "user_input": prompt[:300],
        "action_type": pulse_core.infer_action_type(prompt),
        "files_involved": args.get("file_hints", ""),
        "cwd": args.get("cwd", ""),
        "session_id": args.get("session_id", ""),
    })

    prepare_context_result = None
    if pulse.get("needs_prepare_context"):
        prepare_context_result = tool_prepare_context({
            "task_description": pulse.get("suggested_task_description") or prompt[:220],
            "domain": pulse.get("suggested_domain") or "general",
        })

    should_inject = codex_preflight_module.should_emit_preflight_block(
        pulse,
        prepare_context_result,
        [],
        [],
    )

    return {
        "status": "ok",
        "pulse": pulse,
        "prepare_context_ran": bool(prepare_context_result),
        "prepare_context": prepare_context_result,
        "should_inject_preflight": should_inject,
        "preflight_block": (
            codex_preflight_module.format_preflight_block(prompt, pulse, prepare_context_result, [], [])
            if should_inject else ""
        ),
    }


# ═══════════════════════════════════════════════════════════════════════
#  COGNITIVE v6: METACOGNITION, SPACED REPETITION, COUNTERFACTUAL
# ═══════════════════════════════════════════════════════════════════════

@tool("spaced_review",
      "Get memories due for spaced repetition review (Ebbinghaus + SM-2 scheduling). "
      "AUTO-INVOKE when: session start; preparing context; memory refresh. "
      "Returns memories whose review interval has elapsed, sorted by urgency.",
      {"max_results": {"type": "integer",
                       "description": "Maximum memories to return (default: 10)"}},
      [])
def tool_spaced_review(args):
    max_results = args.get("max_results", 10)
    due = db().get_memories_due_for_review(max_results=max_results)
    if not due:
        return {"status": "ok", "due_count": 0, "memories": [],
                "message": "No memories due for review. Memory retention is strong."}

    memories = []
    for m in due:
        memories.append({
            "id": m["id"], "title": m["title"],
            "type": m.get("memory_type"), "category": m.get("category"),
            "confidence": m.get("confidence"),
            "strength": m.get("strength"),
            "overdue_days": m.get("overdue_days", 0),
            "content_preview": (m.get("content") or "")[:150],
        })

    return {
        "status": "ok",
        "due_count": len(memories),
        "memories": memories,
        "action": "Review each memory. Call schedule_review(memory_id, quality) "
                  "with quality 0-5 (0=forgot, 5=perfect recall) to update scheduling.",
    }


@tool("schedule_review",
      "Record the outcome of reviewing a memory (SM-2 spaced repetition). "
      "Updates ease factor, interval, and strength based on recall quality. "
      "AUTO-INVOKE when: after reviewing a memory from spaced_review.",
      {"memory_id": {"type": "integer", "description": "Memory ID to review"},
       "quality": {"type": "integer",
                   "description": "Recall quality 0-5 (0=blackout, 3=hard recall, 5=perfect)"}},
      ["memory_id", "quality"])
def tool_schedule_review(args):
    result = db().schedule_review(
        memory_id=args["memory_id"],
        quality=args["quality"],
    )
    if isinstance(result, dict) and not result.get("error"):
        result = dict(result)
        result["cache_invalidation"] = _invalidate_current_project_memory_cache()
    return result


@tool("metacognitive_route",
      "Decide whether to use fast (compiled procedure, System 1) or slow "
      "(deliberative reasoning, System 2) approach for a task. "
      "Inspired by SOFAI-LM dual-process architecture. "
      "AUTO-INVOKE when: starting any significant task; before_edit workflow.",
      {"task_description": {"type": "string",
                            "description": "Brief description of the task"},
       "domain": {"type": "string",
                  "description": "Domain: build, test, security, debug, feature, refactor"}},
      ["task_description"])
def tool_metacognitive_route(args):
    task = args["task_description"]
    domain = args.get("domain", "general")

    # Step 1: Check for compiled procedure (ACT-R fast path)
    procedure_match = None
    try:
        patterns = db().find_matching_pattern(task[:50])
        if not patterns:
            # Try keyword search in pattern names
            words = [w.lower() for w in task.split() if len(w) >= 3]
            for word in words[:3]:
                patterns = db().find_matching_pattern(word)
                if patterns:
                    break
        if patterns:
            best = patterns[0]
            if best.get("success_count", 0) >= 3:
                procedure_match = best
    except Exception:
        pass

    # Step 2: Assess task complexity
    complexity_indicators = {
        "high": ["rewrite", "redesign", "migrate", "architect", "security",
                 "multi-step", "complex", "refactor major", "from scratch"],
        "medium": ["fix", "debug", "add feature", "modify", "update",
                   "configure", "integrate", "test"],
        "low": ["rename", "format", "typo", "comment", "move file",
                "bump version", "simple", "trivial"],
    }
    task_lower = task.lower()
    complexity = "medium"
    for level, keywords in complexity_indicators.items():
        if any(kw in task_lower for kw in keywords):
            complexity = level
            break

    complexity_scores = {"low": 0.2, "medium": 0.5, "high": 0.8}
    complexity_score = complexity_scores[complexity]

    # Step 3: Check domain confidence
    confidence_db = 0.0
    try:
        memories = db().recall_memories(query=task[:100], max_results=3)
        success_count = sum(1 for m in memories
                          if any(w in (m.get("content") or "").lower()
                                for w in ("fixed", "resolved", "success", "working")))
        failure_count = sum(1 for m in memories
                          if any(w in (m.get("content") or "").lower()
                                for w in ("failed", "broken", "error", "bug")))
        confidence_db = (success_count - failure_count) * 3.0  # 3 dB per experience
    except Exception:
        pass

    # Step 4: Make routing decision
    if procedure_match and complexity != "high":
        route = "fast"
        reason = (f"Compiled procedure '{procedure_match['pattern_name']}' found "
                  f"({procedure_match.get('success_count', 0)} successes). "
                  f"Follow the procedure steps.")
        steps = procedure_match.get("steps")
        if isinstance(steps, str):
            try:
                steps = json.loads(steps)
            except Exception:
                pass
    elif complexity == "low" and confidence_db >= 0:
        route = "fast"
        reason = "Low complexity task with positive confidence. Proceed directly."
        steps = None
    else:
        route = "slow"
        if complexity == "high":
            reason = "High complexity task — use deliberative reasoning with checkpoints."
        elif confidence_db < -3:
            reason = f"Low domain confidence ({confidence_db:.1f} dB). Proceed carefully with validation."
        else:
            reason = "No compiled procedure found. Use deliberative reasoning."
        steps = None

    # Log the decision
    decision_id = None
    try:
        decision_id = db().log_metacognitive_decision(
            task_description=task[:200], route=route, reason=reason,
            procedure_name=procedure_match["pattern_name"] if procedure_match else None,
            confidence_db=confidence_db, complexity_score=complexity_score,
        )
    except Exception:
        pass

    result = {
        "status": "ok",
        "route": route,
        "reason": reason,
        "complexity": complexity,
        "complexity_score": complexity_score,
        "confidence_db": round(confidence_db, 1),
        "decision_id": decision_id,
    }
    if procedure_match:
        result["procedure"] = {
            "name": procedure_match["pattern_name"],
            "success_count": procedure_match.get("success_count", 0),
            "steps": steps,
        }
    if route == "slow":
        result["recommendations"] = [
            "Break the task into smaller steps",
            "Use confidence_check before editing",
            "Set up validation checkpoints",
            "Consider using multi_hypothesis if debugging",
        ]

    return result


@tool("resolve_metacognitive",
      "Record the outcome of a metacognitive routing decision for calibration. "
      "AUTO-INVOKE when: after completing a task that was routed by metacognitive_route.",
      {"decision_id": {"type": "integer",
                       "description": "Decision ID from metacognitive_route"},
       "outcome": {"type": "string",
                   "description": "Outcome: success, failure, or partial"}},
      ["decision_id", "outcome"])
def tool_resolve_metacognitive(args):
    db().resolve_metacognitive_decision(args["decision_id"], args["outcome"])
    stats = db().get_metacognitive_stats()
    return {
        "status": "ok",
        "recorded": True,
        "routing_accuracy": stats,
    }


@tool("counterfactual_reason",
      "Analyze 'what if' scenarios for debugging and root cause analysis. "
      "Generates alternative outcomes by examining what would change if a condition were different. "
      "AUTO-INVOKE when: debugging unclear causes; root cause analysis; evaluating decisions.",
      {"observed_outcome": {"type": "string",
                            "description": "What actually happened (the problem/result)"},
       "what_if": {"type": "string",
                   "description": "The counterfactual condition: 'What if X had been different?'"},
       "context": {"type": "string",
                   "description": "Additional context about the situation"},
       "domain": {"type": "string",
                  "description": "Domain: build, test, runtime, security, config"},
       "session_id": {"type": "string",
                      "description": "Optional stable session identifier for persisting matched schema handoff"}},
      ["observed_outcome", "what_if"])
def tool_counterfactual_reason(args):
    observed = args["observed_outcome"]
    what_if = args["what_if"]
    context = args.get("context", "")
    domain = args.get("domain", "debugging")
    matched_schemas, schema_examples, schema_counterexamples = _schema_context_for_text(
        f"{observed} {what_if} {context}".strip(),
        domain,
        max_schemas=3,
        examples_per_schema=2,
    )

    # Step 1: Search memory for similar situations with different conditions
    similar_situations = []
    try:
        # Search for the observed outcome pattern
        memories = db().recall_memories(query=observed[:150], max_results=5)
        for m in memories:
            content = (m.get("content") or "").lower()
            # Check if memory describes a different outcome
            if any(w in content for w in ("fixed", "resolved", "worked", "succeeded", "passed")):
                similar_situations.append({
                    "id": m["id"],
                    "title": m["title"],
                    "outcome_type": "success",
                    "content_preview": (m.get("content") or "")[:200],
                })
            elif any(w in content for w in ("failed", "broken", "error", "crashed")):
                similar_situations.append({
                    "id": m["id"],
                    "title": m["title"],
                    "outcome_type": "failure",
                    "content_preview": (m.get("content") or "")[:200],
                })
    except Exception:
        pass

    # Step 2: Analyze causal factors
    what_if_lower = what_if.lower()
    observed_lower = observed.lower()

    # Identify the changed variable
    causal_keywords = {
        "necessary": ["required", "must", "essential", "depends on", "needed"],
        "contributing": ["helps", "improves", "affects", "influences"],
        "coincidental": ["unrelated", "coincidence", "happened to", "at the same time"],
    }

    # Domain-specific counterfactual templates
    templates = {
        "build": {
            "factors": ["compiler version", "include order", "macro definitions",
                       "library versions", "build flags", "platform"],
            "typical_causes": ["missing dependency", "version mismatch",
                             "wrong compiler flag", "header conflict"],
        },
        "test": {
            "factors": ["test data", "environment", "test order", "mocking",
                       "timing/async", "database state"],
            "typical_causes": ["flaky test", "state pollution", "race condition",
                             "incorrect mock"],
        },
        "runtime": {
            "factors": ["input data", "configuration", "memory", "network",
                       "file permissions", "concurrency"],
            "typical_causes": ["null pointer", "buffer overflow", "deadlock",
                             "resource exhaustion"],
        },
        "security": {
            "factors": ["permissions", "authentication", "input validation",
                       "encryption", "token expiry"],
            "typical_causes": ["missing validation", "privilege escalation",
                             "injection", "TOCTOU"],
        },
    }
    domain_info = templates.get(domain, templates.get("runtime", {}))

    # Step 3: Generate counterfactual analysis
    analysis = {
        "scenario": f"Observed: {observed[:200]}",
        "counterfactual": f"What if: {what_if[:200]}",
        "causal_assessment": "unknown",
        "alternative_outcomes": [],
    }

    # Assess whether the changed condition is likely causal
    if any(w in what_if_lower for w in ["not changed", "hadn't modified", "left alone",
                                         "didn't touch", "reverted", "hadn't changed",
                                         "didn't change", "not modified", "didn't modify"]):
        analysis["causal_assessment"] = "The change is likely a NECESSARY cause"
        analysis["test_suggestion"] = "Revert the change and verify the problem disappears"
    elif any(w in what_if_lower for w in ["different version", "updated", "upgraded"]):
        analysis["causal_assessment"] = "Version dependency — likely a CONTRIBUTING cause"
        analysis["test_suggestion"] = "Pin the version and test, or check changelog for breaking changes"
    elif any(w in what_if_lower for w in ["different machine", "different env", "clean"]):
        analysis["causal_assessment"] = "Environment dependency — could be NECESSARY or COINCIDENTAL"
        analysis["test_suggestion"] = "Reproduce in a clean environment to isolate"
    else:
        analysis["causal_assessment"] = "Uncertain — needs distinguishing evidence"
        analysis["test_suggestion"] = "Design an experiment that changes ONLY the counterfactual variable"

    # Generate alternative outcomes based on domain
    for factor in domain_info.get("factors", [])[:4]:
        if factor.lower() in what_if_lower or factor.lower() in context.lower():
            analysis["alternative_outcomes"].append({
                "changed_factor": factor,
                "likely_outcome": f"If {factor} were different, the outcome would likely change",
                "confidence": "medium",
            })

    for schema in matched_schemas[:2]:
        analysis["alternative_outcomes"].append({
            "changed_factor": schema.get("schema_type", "schema"),
            "likely_outcome": schema.get("canonical_statement") or schema.get("content", ""),
            "confidence": "schema-guided",
            "schema_memory_id": schema["id"],
        })

    # Add past evidence
    if similar_situations:
        success_count = sum(1 for s in similar_situations if s["outcome_type"] == "success")
        failure_count = sum(1 for s in similar_situations if s["outcome_type"] == "failure")
        analysis["historical_evidence"] = {
            "similar_successes": success_count,
            "similar_failures": failure_count,
            "suggests": "likely fixable" if success_count > failure_count else "may need different approach",
        }
        analysis["similar_situations"] = similar_situations[:3]

    result = {
        "status": "ok",
        **analysis,
        "matched_schemas": [{
            "memory_id": s["id"],
            "schema_type": s.get("schema_type"),
            "canonical_statement": s.get("canonical_statement"),
            "relation_pattern": s.get("relation_pattern"),
        } for s in matched_schemas],
        "schema_examples": [{
            "memory_id": m["id"],
            "title": m.get("title"),
            "schema_type": (m.get("grounded_schema") or {}).get("schema_type"),
        } for m in schema_examples],
        "schema_counterexamples": [{
            "memory_id": m["id"],
            "title": m.get("title"),
            "schema_type": (m.get("grounded_schema") or {}).get("schema_type"),
        } for m in schema_counterexamples],
        "reasoning_steps": [
            "1. Identified the counterfactual variable",
            f"2. Assessed causal role: {analysis['causal_assessment']}",
            f"3. Found {len(similar_situations)} similar past situations",
            f"4. Suggested test: {analysis['test_suggestion']}",
        ],
    }
    schema_ids = _persist_tool_schema_handoff("counterfactual_reason", args, result)
    if schema_ids:
        result["persisted_schema_ids"] = schema_ids
    return result


@tool("experience_replay",
      "Enhanced memory consolidation with 'sleep-like' experience replay. "
      "Finds patterns in recent episodic memories, creates semantic summaries, "
      "and discovers implicit associations between unlinked memories. "
      "AUTO-INVOKE when: session start; memory consolidation; end of work session.",
      {"days": {"type": "integer",
                "description": "How many days back to replay (default: 7)"},
       "auto_link": {"type": "boolean",
                     "description": "Automatically create discovered associations (default: true)"}},
      [])
def tool_experience_replay(args):
    days = args.get("days", 7)
    auto_link = args.get("auto_link", True)

    results = {
        "episodes_replayed": 0,
        "patterns_found": [],
        "associations_discovered": [],
        "semantic_summaries_created": 0,
        "links_created": 0,
    }

    # Step 1: Get recent episodes
    episodes = db().find_recent_episodes(days=days)
    results["episodes_replayed"] = len(episodes)

    if len(episodes) < 2:
        results["message"] = "Too few recent episodes for meaningful replay."
        return {"status": "ok", **results}

    # Step 2: Find keyword patterns
    patterns = db().find_keyword_patterns(episodes, min_frequency=2)
    results["patterns_found"] = patterns[:10]

    # Step 3: Create semantic summaries from high-frequency patterns
    for pattern in patterns[:3]:
        if pattern["co_occurrences"] >= 3:
            words = pattern["words"]
            # Find episodes containing both words
            relevant = [e for e in episodes
                       if all(w in f"{e.get('title', '')} {e.get('content', '')}".lower()
                             for w in words)]
            if len(relevant) >= 2:
                summary_title = f"Pattern: {' + '.join(words)} (from {len(relevant)} episodes)"
                summary_content = (
                    f"Recurring pattern across {len(relevant)} recent episodes involving "
                    f"{', '.join(words)}. "
                    f"Episodes: {'; '.join(e.get('title', '')[:50] for e in relevant[:5])}"
                )
                try:
                    mem_id = db().save_memory(
                        memory_type="semantic", title=summary_title,
                        content=summary_content,
                        category="pattern_replay",
                        keywords=",".join(words),
                        confidence=0.7, source="experience_replay",
                    )
                    results["semantic_summaries_created"] += 1
                    # Link to source episodes
                    for ep in relevant[:5]:
                        try:
                            db().add_edge(mem_id, ep["id"], "derived_from", weight=1.5)
                        except Exception:
                            pass
                except Exception:
                    pass

    # Step 4: Discover implicit associations
    candidates = db().discover_implicit_associations()
    results["associations_discovered"] = [
        {"m1": c["memory_1"]["title"][:60],
         "m2": c["memory_2"]["title"][:60],
         "shared": c["shared_keywords"][:5],
         "score": round(c["overlap_score"], 3)}
        for c in candidates[:10]
    ]

    if auto_link and candidates:
        for c in candidates[:5]:  # Auto-link top 5
            try:
                db().add_bidirectional_edge(
                    c["memory_1"]["id"], c["memory_2"]["id"],
                    "discovered_association",
                    weight=max(0.5, c["overlap_score"] * 2.0),
                )
                results["links_created"] += 1
            except Exception:
                pass

    # Step 5: Also run standard consolidation
    try:
        consolidation = db().consolidate_memories()
        results["consolidation"] = consolidation
    except Exception:
        pass

    links = results['links_created']
    link_msg = f", auto-linked {links}" if links else ""
    results["message"] = (
        f"Replayed {results['episodes_replayed']} episodes. "
        f"Found {len(results['patterns_found'])} patterns, "
        f"created {results['semantic_summaries_created']} semantic summaries, "
        f"discovered {len(results['associations_discovered'])} implicit associations"
        f"{link_msg}."
    )
    return {"status": "ok", **results}


_RELATION_MARKERS = {
    "depends_on": ["depends on", "requires", "needs", "blocked by", "uses"],
    "causes": ["causes", "leads to", "results in", "breaks", "triggers"],
    "fixed_by": ["fixed by", "solved by", "resolved with", "workaround", "mitigated by"],
    "conflicts_with": ["conflicts with", "mismatch", "incompatible with", "diverges from"],
    "enables": ["enables", "allows", "unlocks", "makes possible"],
}
_ROLE_STOPWORDS = {
    "the", "and", "that", "this", "from", "with", "into", "onto", "your",
    "our", "their", "when", "then", "than", "have", "has", "had", "was",
    "were", "are", "for", "but", "not", "does", "did", "can", "could",
    "should", "would", "likely", "current",
}
_RELATION_CANONICAL = {
    "depends_on": "depends_on",
    "causes": "causes",
    "caused_by": "causes",
    "fixed_by": "fixed_by",
    "fixed_with": "fixed_by",
    "resolved_with": "fixed_by",
    "schema_validated_by": "fixed_by",
    "conflicts_with": "conflicts_with",
    "enables": "enables",
    "similar_to": "enables",
}


def _extract_role_terms(fragment: str, reverse: bool = False) -> str:
    tokens = [
        token for token in re.findall(r"[a-z0-9_./:-]+", (fragment or "").lower())
        if len(token) >= 3 and token not in _ROLE_STOPWORDS
    ]
    if not tokens:
        return ""
    tokens = tokens[-4:] if reverse else tokens[:4]
    return " ".join(tokens)


def _extract_relation_patterns(text: str, domain: str = "") -> list[dict]:
    text = text or ""
    lowered = text.lower()
    patterns = []
    seen = set()
    for relation, cues in _RELATION_MARKERS.items():
        for cue in sorted(cues, key=len, reverse=True):
            for match in re.finditer(re.escape(cue), lowered):
                left = _extract_role_terms(text[:match.start()], reverse=True)
                right = _extract_role_terms(text[match.end():], reverse=False)
                key = (relation, cue, left, right)
                if key in seen:
                    continue
                seen.add(key)
                patterns.append({
                    "relation": relation,
                    "cue": cue,
                    "roles": {"left": left, "right": right},
                })
    if patterns:
        return patterns

    fallback_by_domain = {
        "build": ("depends_on", "missing dependency"),
        "test": ("conflicts_with", "fixture expectation"),
        "security": ("causes", "unsafe input"),
        "automation": ("depends_on", "focus timing"),
        "ui": ("causes", "state render"),
        "data": ("depends_on", "schema migration"),
    }
    relation, default_rhs = fallback_by_domain.get(domain or "", ("causes", "unexpected effect"))
    patterns.append({
        "relation": relation,
        "cue": "domain_fallback",
        "roles": {
            "left": _extract_role_terms(text, reverse=True),
            "right": default_rhs,
        },
    })
    return patterns


def _canonical_relation_name(value: str) -> str:
    return _RELATION_CANONICAL.get((value or "").strip().lower(), (value or "").strip().lower())


def _patterns_from_schema_memory(schema: dict) -> list[dict]:
    relation = _canonical_relation_name(schema.get("schema_type", ""))
    if not relation:
        return []
    roles = schema.get("role_labels") or []
    left = roles[0] if len(roles) >= 1 else ""
    right = roles[1] if len(roles) >= 2 else ""
    patterns = [{
        "relation": relation,
        "cue": "schema_memory",
        "roles": {"left": left, "right": right},
        "source": "schema",
    }]
    relation_pattern = schema.get("relation_pattern") or ""
    if relation_pattern:
        patterns.extend(_extract_relation_patterns(relation_pattern, schema.get("domain_scope") or ""))
    return patterns


def _patterns_from_memory_graph(memory: dict, domain: str = "") -> list[dict]:
    memory_id = memory.get("id")
    if not memory_id:
        return []
    patterns = []
    try:
        neighbors = db().get_neighbors(memory_id, direction="both", min_weight=0.6)
    except Exception:
        neighbors = []

    seen = set()
    for edge in neighbors:
        relationship = _canonical_relation_name(edge.get("relationship", ""))
        if not relationship:
            continue
        if relationship in ("schema_example", "schema_counterexample", "instantiates_schema",
                            "counterexample_to_schema"):
            related_id = edge.get("target_id") if edge.get("direction") == "outgoing" else edge.get("source_id")
            if related_id:
                try:
                    schema = db().get_schema_memory(int(related_id))
                except Exception:
                    schema = None
                if schema:
                    for pattern in _patterns_from_schema_memory(schema):
                        key = (pattern["relation"], pattern["roles"].get("left", ""),
                               pattern["roles"].get("right", ""), pattern.get("cue", ""))
                        if key not in seen:
                            seen.add(key)
                            patterns.append(pattern)
            continue

        title = (edge.get("title") or "").lower()
        left = _extract_role_terms(memory.get("title", "") + " " + memory.get("keywords", ""), reverse=True)
        right = _extract_role_terms(title, reverse=False)
        key = (relationship, left, right, "memory_edge")
        if key in seen:
            continue
        seen.add(key)
        patterns.append({
            "relation": relationship,
            "cue": edge.get("relationship", ""),
            "roles": {"left": left, "right": right},
            "source": "graph",
        })
    return patterns


def _candidate_patterns_for_memory(memory: dict, domain: str = "") -> list[dict]:
    combined = f"{memory.get('title', '')} {memory.get('content', '')}"
    patterns = _extract_relation_patterns(combined, domain)
    patterns.extend(_patterns_from_memory_graph(memory, domain))
    deduped = []
    seen = set()
    for pattern in patterns:
        relation = _canonical_relation_name(pattern.get("relation", ""))
        key = (relation,
               pattern.get("roles", {}).get("left", ""),
               pattern.get("roles", {}).get("right", ""),
               pattern.get("source", "text"))
        if not relation or key in seen:
            continue
        seen.add(key)
        normalized = dict(pattern)
        normalized["relation"] = relation
        deduped.append(normalized)
    return deduped


def _token_set(text: str) -> set[str]:
    return {
        token for token in re.findall(r"[a-z0-9_./:-]+", (text or "").lower())
        if len(token) >= 3 and token not in _ROLE_STOPWORDS
    }


def _lexical_overlap_score(a: str, b: str) -> float:
    a_tokens = _token_set(a)
    b_tokens = _token_set(b)
    if not a_tokens or not b_tokens:
        return 0.0
    return len(a_tokens & b_tokens) / len(a_tokens | b_tokens)


def _score_structural_fit(problem_patterns: list[dict], candidate_patterns: list[dict]) -> tuple[float, list[dict]]:
    if not problem_patterns or not candidate_patterns:
        return 0.0, []

    matched = []
    best_scores = []
    for problem_pattern in problem_patterns:
        best_score = 0.0
        best_mapping = None
        for candidate_pattern in candidate_patterns:
            relation_match = 1.0 if _canonical_relation_name(problem_pattern["relation"]) == \
                                    _canonical_relation_name(candidate_pattern["relation"]) else 0.0
            left_overlap = _lexical_overlap_score(
                problem_pattern["roles"].get("left", ""),
                candidate_pattern["roles"].get("left", ""),
            )
            right_overlap = _lexical_overlap_score(
                problem_pattern["roles"].get("right", ""),
                candidate_pattern["roles"].get("right", ""),
            )
            swapped_left_overlap = _lexical_overlap_score(
                problem_pattern["roles"].get("left", ""),
                candidate_pattern["roles"].get("right", ""),
            )
            swapped_right_overlap = _lexical_overlap_score(
                problem_pattern["roles"].get("right", ""),
                candidate_pattern["roles"].get("left", ""),
            )
            direct_overlap = (left_overlap + right_overlap) / 2.0
            swapped_overlap = (swapped_left_overlap + swapped_right_overlap) / 2.0
            role_overlap = max(direct_overlap, swapped_overlap * 0.85)
            explicit_source_bonus = 0.08 if candidate_pattern.get("source") in ("graph", "schema") else 0.0
            score = relation_match * 0.72 + role_overlap * 0.28 + explicit_source_bonus
            if score > best_score:
                best_score = score
                best_mapping = {
                    "relation": _canonical_relation_name(candidate_pattern["relation"]),
                    "query_left": problem_pattern["roles"].get("left", ""),
                    "query_right": problem_pattern["roles"].get("right", ""),
                    "candidate_left": candidate_pattern["roles"].get("left", ""),
                    "candidate_right": candidate_pattern["roles"].get("right", ""),
                    "candidate_source": candidate_pattern.get("source", "text"),
                }
        if best_mapping:
            matched.append(best_mapping)
            best_scores.append(best_score)
    if not best_scores:
        return 0.0, []
    return sum(best_scores) / len(best_scores), matched


def _resolution_evidence_score(memory: dict) -> float:
    combined = f"{memory.get('title', '')} {memory.get('content', '')}".lower()
    score = 0.0
    if memory.get("memory_type") == "procedural":
        score += 0.35
    if any(marker in combined for marker in [
            "fixed by", "resolved with", "workaround", "solution:", "solved by",
            "the fix was", "resolved", "mitigated by"]):
        score += 0.45
    if any(marker in combined for marker in ["fixed", "works", "passing", "successful", "validated"]):
        score += 0.20
    return min(score, 1.0)


def _build_analogy_confidence_notes(structural_score: float,
                                    resolution_score: float,
                                    lexical_score: float,
                                    candidate_patterns: list[dict]) -> list[str]:
    notes = []
    if structural_score >= 0.45:
        notes.append("relation structure matched explicitly")
    elif structural_score <= 0.15:
        notes.append("relation structure match is weak")
    if resolution_score >= 0.45:
        notes.append("candidate includes concrete resolution evidence")
    else:
        notes.append("candidate is descriptive more than prescriptive")
    if lexical_score > structural_score:
        notes.append("lexical overlap is stronger than structural fit")
    if candidate_patterns:
        notes.append("matched patterns: " + ", ".join(
            sorted({pattern["relation"] for pattern in candidate_patterns})
        ))
    return notes


def _schema_templates_for_text(text: str, domain: str = "", max_results: int = 3) -> list[dict]:
    """Recall schemas aligned to the dominant relation pattern in the text."""
    try:
        patterns = _extract_relation_patterns(text, domain)
        dominant_relation = patterns[0]["relation"] if patterns else None
        schemas = db().recall_schema_memories(
            query=text,
            schema_type=dominant_relation,
            domain_scope=domain or None,
            max_results=max_results,
        )
        if not schemas:
            schemas = db().recall_schema_memories(
                query=text,
                domain_scope=domain or None,
                max_results=max_results,
            )
        return schemas
    except Exception:
        return []


def _schema_examples_for_schema(schema: dict, domain: str = "", max_results: int = 2) -> list[dict]:
    """Resolve grounded example memories attached to a schema."""
    schema_id = schema.get("id")
    if not schema_id:
        return []

    candidate_ids = []
    seen = set()

    def _remember(memory_id):
        try:
            mid = int(memory_id)
        except Exception:
            return
        if mid == schema_id or mid in seen:
            return
        seen.add(mid)
        candidate_ids.append(mid)

    for memory_id in schema.get("positive_examples", []) or []:
        _remember(memory_id)

    try:
        neighbors = db().get_neighbors(int(schema_id), direction="both", min_weight=0.6)
    except Exception:
        neighbors = []

    for edge in neighbors:
        relation = (edge.get("relationship") or "").strip().lower()
        direction = edge.get("direction")
        if relation in ("schema_example", "schema_validated_by") and direction == "outgoing":
            _remember(edge.get("target_id"))
        elif relation == "instantiates_schema" and direction == "incoming":
            _remember(edge.get("source_id"))

    examples = []
    for memory_id in candidate_ids:
        try:
            memory = db().get_memory(memory_id)
        except Exception:
            memory = None
        if not memory or memory.get("memory_type") == "relation_schema":
            continue
        if domain and memory.get("category") not in (None, "", domain):
            continue
        boosted = dict(memory)
        boosted["_score"] = round(
            float(schema.get("_score", schema.get("confidence", 0.0)) or 0.0) * 0.7 +
            float(memory.get("confidence", 0.0) or 0.0) * 0.3 +
            0.2,
            6,
        )
        boosted["grounded_schema"] = {
            "memory_id": schema_id,
            "schema_type": schema.get("schema_type"),
            "relation_pattern": schema.get("relation_pattern"),
            "canonical_statement": schema.get("canonical_statement"),
        }
        examples.append(boosted)
        if len(examples) >= max_results:
            break
    return examples


def _schema_counterexamples_for_schema(schema: dict, domain: str = "", max_results: int = 2) -> list[dict]:
    """Resolve grounded negative examples attached to a schema."""
    schema_id = schema.get("id")
    if not schema_id:
        return []

    candidate_ids = []
    seen = set()

    def _remember(memory_id):
        try:
            mid = int(memory_id)
        except Exception:
            return
        if mid == schema_id or mid in seen:
            return
        seen.add(mid)
        candidate_ids.append(mid)

    for memory_id in schema.get("negative_examples", []) or []:
        _remember(memory_id)

    try:
        neighbors = db().get_neighbors(int(schema_id), direction="both", min_weight=0.6)
    except Exception:
        neighbors = []

    for edge in neighbors:
        relation = (edge.get("relationship") or "").strip().lower()
        direction = edge.get("direction")
        if relation == "schema_counterexample" and direction == "outgoing":
            _remember(edge.get("target_id"))
        elif relation == "counterexample_to_schema" and direction == "incoming":
            _remember(edge.get("source_id"))

    examples = []
    for memory_id in candidate_ids:
        try:
            memory = db().get_memory(memory_id)
        except Exception:
            memory = None
        if not memory or memory.get("memory_type") == "relation_schema":
            continue
        if domain and memory.get("category") not in (None, "", domain):
            continue
        boosted = dict(memory)
        boosted["_score"] = round(
            float(schema.get("_score", schema.get("confidence", 0.0)) or 0.0) * 0.65 +
            float(memory.get("confidence", 0.0) or 0.0) * 0.35 +
            0.12,
            6,
        )
        boosted["grounded_schema"] = {
            "memory_id": schema_id,
            "schema_type": schema.get("schema_type"),
            "relation_pattern": schema.get("relation_pattern"),
            "canonical_statement": schema.get("canonical_statement"),
            "kind": "counterexample",
        }
        examples.append(boosted)
        if len(examples) >= max_results:
            break
    return examples


def _schema_context_for_text(text: str, domain: str = "",
                             max_schemas: int = 3,
                             examples_per_schema: int = 2) -> tuple[list[dict], list[dict], list[dict]]:
    """Return reusable schemas plus grounded positive and negative example memories for a query."""
    schemas = _schema_templates_for_text(text, domain, max_results=max_schemas)
    grounded_examples = []
    grounded_counterexamples = []
    seen_examples = set()
    seen_counterexamples = set()
    for schema in schemas:
        for example in _schema_examples_for_schema(schema, domain, max_results=examples_per_schema):
            if example["id"] in seen_examples:
                continue
            seen_examples.add(example["id"])
            grounded_examples.append(example)
        for example in _schema_counterexamples_for_schema(schema, domain, max_results=examples_per_schema):
            if example["id"] in seen_counterexamples:
                continue
            seen_counterexamples.add(example["id"])
            grounded_counterexamples.append(example)
    grounded_examples.sort(key=lambda item: item.get("_score", item.get("confidence", 0.0)), reverse=True)
    grounded_counterexamples.sort(key=lambda item: item.get("_score", item.get("confidence", 0.0)), reverse=True)
    return schemas, grounded_examples, grounded_counterexamples


def _schema_is_degraded(schema: dict) -> bool:
    """Return True when a schema has a poor enough transfer record to distrust reuse."""
    success_count = int(schema.get("transfer_success_count") or 0)
    failure_count = int(schema.get("transfer_failure_count") or 0)
    total = success_count + failure_count
    if total < 2:
        return False
    success_rate_value = schema.get("transfer_success_rate")
    success_rate = 0.5 if success_rate_value is None else float(success_rate_value)
    return failure_count > success_count and success_rate < 0.35


def _trusted_schema_ids(schema_ids: list[int]) -> tuple[list[int], list[int]]:
    """Split schema IDs into trusted and degraded buckets."""
    trusted = []
    degraded = []
    for schema_id in schema_ids:
        try:
            schema = db().get_schema_memory(int(schema_id))
        except Exception:
            schema = None
        if not schema:
            continue
        if _schema_is_degraded(schema):
            degraded.append(int(schema_id))
        else:
            trusted.append(int(schema_id))
    return trusted, degraded


def _collect_schema_memory_ids(payload) -> list[int]:
    """Collect schema memory IDs from nested workflow/tool results."""
    found = []

    def _walk(value):
        if isinstance(value, dict):
            if "id" in value and isinstance(value.get("id"), int) and (
                    "schema_type" in value or "relation_pattern" in value or "transfer_success_rate" in value):
                found.append(int(value["id"]))
            if "memory_id" in value and isinstance(value.get("memory_id"), int) and (
                    "schema_type" in value or "canonical_statement" in value or "relation_pattern" in value):
                found.append(int(value["memory_id"]))
            if "schema_memory_id" in value and isinstance(value.get("schema_memory_id"), int):
                found.append(int(value["schema_memory_id"]))
            for nested in value.values():
                _walk(nested)
        elif isinstance(value, list):
            for item in value:
                _walk(item)

    _walk(payload)
    unique = []
    seen = set()
    for item in found:
        if item in seen:
            continue
        seen.add(item)
        unique.append(item)
    return unique


def _workflow_session_id(workflow_name: str, args: dict) -> str:
    """Resolve the session bucket used for schema handoff persistence."""
    explicit = (args.get("session_id") or "").strip()
    if explicit:
        return explicit
    domain = (args.get("domain") or "general").strip()
    task = (args.get("goal") or args.get("task_description") or "").strip().lower()
    task_slug = re.sub(r"[^a-z0-9]+", "_", task)[:80].strip("_") or "task"
    return f"workflow:{workflow_name}:{domain}:{task_slug}"


def _store_recent_schema_ids(session_id: str, schema_ids: list[int]) -> None:
    if not session_id:
        return
    payload = json.dumps({"schema_ids": schema_ids})
    db().wm_set(session_id, "recent_schema_ids", payload, relevance=1.0)


def _load_recent_schema_ids(session_id: str) -> list[int]:
    if not session_id:
        return []
    for item in db().wm_get(session_id):
        content = item.get("content", "")
        try:
            parsed = json.loads(content)
        except Exception:
            continue
        if parsed.get("key") != "recent_schema_ids":
            continue
        value = parsed.get("value")
        try:
            inner = json.loads(value) if isinstance(value, str) else value
        except Exception:
            inner = {}
        schema_ids = inner.get("schema_ids", [])
        return [int(v) for v in schema_ids if str(v).strip()]
    return []


def _persist_tool_schema_handoff(tool_name: str, args: dict, payload: dict) -> list[int]:
    """Persist matched schema IDs for direct tool calls when session_id is provided."""
    session_id = (args.get("session_id") or "").strip()
    if not session_id:
        return []
    schema_ids = _collect_schema_memory_ids(payload)
    if schema_ids:
        _store_recent_schema_ids(session_id, schema_ids)
        bucket_id = _workflow_session_id(tool_name, args)
        if bucket_id != session_id:
            _store_recent_schema_ids(bucket_id, schema_ids)
    return schema_ids


@tool("analogical_transfer",
      "Find structurally similar problems across projects and transfer solutions. "
      "Uses Gentner's structure mapping: matches relationships, not just surface features. "
      "AUTO-INVOKE when: encountering a problem that seems familiar; cross-project learning.",
      {"problem_description": {"type": "string",
                               "description": "Description of the current problem"},
       "domain": {"type": "string",
                  "description": "Problem domain: build, test, security, automation, ui, data"},
       "source_project": {"type": "string",
                          "description": "Specific project to search (optional, searches all if empty)"},
       "session_id": {"type": "string",
                      "description": "Optional stable session identifier for persisting matched schema handoff"}},
      ["problem_description"])
def tool_analogical_transfer(args):
    problem = args["problem_description"]
    domain = args.get("domain", "")
    source_project = args.get("source_project", "")

    # Step 1: Extract structural features (relationships and roles, not markers alone)
    structural_keywords = {
        "build": ["dependency", "order", "link", "compile", "include", "missing"],
        "test": ["mock", "assert", "fixture", "coverage", "flaky", "isolation"],
        "security": ["validate", "sanitize", "permission", "inject", "escape", "trust"],
        "automation": ["window", "focus", "click", "wait", "poll", "timeout"],
        "ui": ["layout", "render", "event", "state", "component", "style"],
        "data": ["schema", "migration", "query", "index", "join", "transform"],
    }

    # Combine problem words with domain structural keywords
    search_words = [w.lower() for w in problem.split() if len(w) >= 3]
    if domain and domain in structural_keywords:
        search_words.extend(structural_keywords[domain])
    problem_patterns = _extract_relation_patterns(problem, domain)
    dominant_relation = problem_patterns[0]["relation"] if problem_patterns else None

    matched_schemas = []
    try:
        matched_schemas = db().recall_schema_memories(
            query=problem,
            schema_type=dominant_relation,
            domain_scope=domain or None,
            max_results=3,
        )
        if not matched_schemas:
            matched_schemas = db().recall_schema_memories(
                query=problem,
                domain_scope=domain or None,
                max_results=5,
            )
    except Exception:
        matched_schemas = []

    # Step 2: Search across all projects
    try:
        if source_project:
            cross_results = db().recall_memories(
                query=" ".join(search_words[:8]),
                project_scope=source_project, max_results=10)
        else:
            cross_results = db().cross_project_search(
                query=" ".join(search_words[:8]), max_results=15)
    except Exception:
        cross_results = []

    # Step 3: Score by structural similarity first, then resolution evidence, then lexical overlap
    analogies = []

    for m in cross_results:
        content = (m.get("content") or "").lower()
        title = (m.get("title") or "").lower()
        combined = f"{title} {content}"
        candidate_patterns = _candidate_patterns_for_memory(m, domain)
        structural_score, mappings = _score_structural_fit(problem_patterns, candidate_patterns)
        resolution_score = _resolution_evidence_score(m)
        lexical_score = _lexical_overlap_score(problem, combined)
        schema_bonus = 0.0
        matched_schema = None
        candidate_relations = [_canonical_relation_name(p.get("relation")) for p in candidate_patterns]
        for relation in candidate_relations:
            matched_schema = next(
                (schema for schema in matched_schemas
                 if _canonical_relation_name(schema.get("schema_type")) == relation),
                None,
            )
            if matched_schema:
                break
        if matched_schema is None and dominant_relation:
            matched_schema = next(
                (schema for schema in matched_schemas
                 if _canonical_relation_name(schema.get("schema_type")) == dominant_relation),
                None,
            )
        if matched_schema and any(
                _canonical_relation_name(p.get("relation")) ==
                _canonical_relation_name(matched_schema.get("schema_type"))
                for p in candidate_patterns):
            success_rate_value = matched_schema.get("transfer_success_rate")
            schema_success_rate = 0.5 if success_rate_value is None else float(success_rate_value)
            schema_bonus = 0.12 + 0.08 * schema_success_rate

        total_score = (
            structural_score * 0.65 +
            resolution_score * 0.25 +
            lexical_score * 0.10 +
            schema_bonus
        )

        if total_score > 0.2:
            analogy = {
                "source_memory_id": m["id"],
                "source_title": m.get("title", ""),
                "source_project": m.get("project_scope", "unknown"),
                "content_preview": (m.get("content") or "")[:200],
                "lexical_similarity": round(lexical_score, 3),
                "surface_similarity": round(lexical_score, 3),
                "structural_similarity": round(structural_score, 3),
                "resolution_evidence": round(resolution_score, 3),
                "total_score": round(total_score, 3),
                "has_resolution": resolution_score >= 0.45,
                "memory_type": m.get("memory_type"),
                "matched_relation_patterns": [p.get("relation") for p in candidate_patterns],
                "role_mapping": mappings[0] if mappings else {},
                "confidence_notes": _build_analogy_confidence_notes(
                    structural_score, resolution_score, lexical_score, candidate_patterns),
            }
            if matched_schema:
                analogy["matched_schema"] = {
                    "memory_id": matched_schema["id"],
                    "schema_type": matched_schema.get("schema_type"),
                    "canonical_statement": matched_schema.get("canonical_statement"),
                    "relation_pattern": matched_schema.get("relation_pattern"),
                    "transfer_success_rate": matched_schema.get("transfer_success_rate"),
                }
            if analogy["has_resolution"]:
                # Extract the solution part
                for marker in ["fixed by", "solution:", "workaround:", "resolved with",
                              "the fix was", "solved by"]:
                    idx = content.find(marker)
                    if idx >= 0:
                        analogy["transferred_solution"] = content[idx:idx+200].strip()
                        break
            analogies.append(analogy)

    analogies.sort(key=lambda a: a["total_score"], reverse=True)
    top_analogies = analogies[:5]

    # Step 4: Generate transfer recommendations
    recommendations = []
    if top_analogies:
        best = top_analogies[0]
        if best.get("has_resolution"):
            recommendations.append(
                f"Strongest analogy from {best['source_project']}: "
                f"'{best['source_title']}' — try adapting this solution."
            )
        if best["structural_similarity"] > best["lexical_similarity"]:
            recommendations.append(
                "Structural similarity is high — the underlying pattern may be the same "
                "even if surface details differ."
            )
        if best.get("matched_schema"):
            recommendations.append(
                f"Matched schema: {best['matched_schema']['schema_type']} — "
                f"{best['matched_schema']['canonical_statement']}"
            )
    if not top_analogies:
        recommendations.append("No strong analogies found. This may be a novel problem.")

    result = {
        "status": "ok",
        "analogies_found": len(top_analogies),
        "analogies": top_analogies,
        "relationship_patterns_in_problem": [p["relation"] for p in problem_patterns],
        "matched_schemas": [
            {
                "memory_id": schema["id"],
                "schema_type": schema.get("schema_type"),
                "canonical_statement": schema.get("canonical_statement"),
                "relation_pattern": schema.get("relation_pattern"),
                "transfer_success_rate": schema.get("transfer_success_rate"),
            }
            for schema in matched_schemas
        ],
        "recommendations": recommendations,
    }
    schema_ids = _persist_tool_schema_handoff("analogical_transfer", args, result)
    if schema_ids:
        result["persisted_schema_ids"] = schema_ids
    return result


# ═══════════════════════════════════════════════════════════════════════
#  DAB: VISUAL PREPROCESSOR (structured scene analysis + diff)
# ═══════════════════════════════════════════════════════════════════════

# Cache for previous scan results (per hwnd)
_visual_scan_cache = {}

def _build_scene_graph(ocr_result: dict, window_size: tuple = None) -> dict:
    """Build a structured scene graph from OCR results.
    Groups text elements into UI regions (top/middle/bottom thirds),
    extracts key UI patterns, and builds a clickable element map."""
    lines = ocr_result.get("lines", [])
    full_text = ocr_result.get("text", "")
    h = (window_size[1] if window_size else
         max((w["rect"]["bottom"] for l in lines for w in l.get("words", [])
              if w.get("rect")), default=1000))

    # Divide into vertical zones
    zones = {"top": [], "middle": [], "bottom": []}
    for line in lines:
        words = line.get("words", [])
        if not words:
            continue
        avg_y = sum(w["rect"]["top"] for w in words) / len(words)
        text = line.get("text", "")
        entry = {"text": text, "y": int(avg_y),
                 "x": words[0]["rect"]["left"] if words else 0,
                 "width": (words[-1]["rect"]["right"] - words[0]["rect"]["left"]) if len(words) > 1 else 0}
        if avg_y < h * 0.25:
            zones["top"].append(entry)
        elif avg_y < h * 0.7:
            zones["middle"].append(entry)
        else:
            zones["bottom"].append(entry)

    # Detect UI patterns
    patterns = {
        "has_terminal": any("terminal" in l["text"].lower() for z in zones.values() for l in z),
        "has_claude": any("claude" in l["text"].lower() for z in zones.values() for l in z),
        "has_prompt": any(l["text"].strip().startswith(">") or "PS " in l["text"] for z in zones.values() for l in z),
        "has_error": any(kw in full_text.lower() for kw in ["error", "failed", "exception", "traceback"]),
        "has_tasks": any(kw in full_text.lower() for kw in ["pending", "in_progress", "completed", "✓", "□"]),
        "has_bypass": "bypass" in full_text.lower(),
    }

    # Build clickable element map — every word with its click coordinates
    element_map = []
    for line in lines:
        for word in line.get("words", []):
            rect = word.get("rect", {})
            if not rect or not word.get("text", "").strip():
                continue
            cx = (rect["left"] + rect["right"]) // 2
            cy = (rect["top"] + rect["bottom"]) // 2
            element_map.append({
                "text": word["text"],
                "click": [cx, cy],
                "rect": [rect["left"], rect["top"], rect["right"], rect["bottom"]],
            })

    # Identify interactive UI elements (buttons, tabs, links)
    ui_elements = []
    ui_keywords = {"file", "edit", "view", "selection", "go", "terminal", "help",
                   "problems", "output", "debug", "console", "ports", "gitlens",
                   "commit", "push", "pull", "close", "save", "run", "build",
                   "ok", "cancel", "yes", "no", "apply", "browse", "search",
                   "explorer", "extensions", "source"}
    for elem in element_map:
        if elem["text"].lower().strip(".:()") in ui_keywords:
            elem["type"] = "ui_control"
            ui_elements.append(elem)
        elif elem["text"].startswith(">") or elem["text"] in ("▶", "■", "●", "○"):
            elem["type"] = "interactive"
            ui_elements.append(elem)

    # Extract key text snippets
    key_texts = []
    for line in lines:
        text = line.get("text", "").strip()
        if len(text) > 5 and not text.startswith("//"):
            key_texts.append(text)

    return {
        "zones": {k: [l["text"] for l in v] for k, v in zones.items()},
        "zone_counts": {k: len(v) for k, v in zones.items()},
        "patterns": patterns,
        "element_map": element_map,
        "ui_elements": ui_elements,
        "line_count": len(lines),
        "key_texts": key_texts[-15:],
        "full_text_length": len(full_text),
    }


def _diff_scenes(prev: dict, curr: dict) -> dict:
    """Compare two scene graphs and report changes."""
    if not prev:
        return {"is_first_scan": True, "changes": ["Initial scan — no previous state to compare"]}

    changes = []

    # Pattern changes
    for pattern, value in curr.get("patterns", {}).items():
        prev_value = prev.get("patterns", {}).get(pattern, False)
        if value != prev_value:
            label = pattern.replace("has_", "").replace("_", " ")
            changes.append(f"{label}: {'appeared' if value else 'disappeared'}")

    # New text lines
    prev_texts = set(prev.get("key_texts", []))
    curr_texts = set(curr.get("key_texts", []))
    new_texts = curr_texts - prev_texts
    gone_texts = prev_texts - curr_texts

    if new_texts:
        changes.append(f"New text ({len(new_texts)} lines): " +
                       "; ".join(list(new_texts)[:5]))
    if gone_texts:
        changes.append(f"Removed text ({len(gone_texts)} lines)")

    # Zone size changes
    for zone in ["top", "middle", "bottom"]:
        prev_count = prev.get("zone_counts", {}).get(zone, 0)
        curr_count = curr.get("zone_counts", {}).get(zone, 0)
        if abs(curr_count - prev_count) > 2:
            changes.append(f"{zone} zone: {prev_count} → {curr_count} lines")

    return {
        "is_first_scan": False,
        "has_changes": len(changes) > 0,
        "changes": changes if changes else ["No significant changes detected"],
        "new_line_count": len(new_texts),
        "removed_line_count": len(gone_texts),
    }


@tool("dab_visual_scan",
      "Structured visual analysis of a window: OCR + element grouping + diff with previous scan. "
      "Returns a scene graph with UI zones (top/middle/bottom), detected patterns (terminal, "
      "Claude, prompts, errors, tasks), key text lines, and changes since last scan. "
      "Much faster than screenshot+read+analyze cycle. "
      "AUTO-INVOKE when: monitoring an instance; checking if Claude responded; "
      "verifying UI state; tracking progress of another window.",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "region": {"type": "object", "description": "Optional region {x, y, w, h} to scan",
                  "properties": {"x": {"type": "number"}, "y": {"type": "number"},
                                 "w": {"type": "number"}, "h": {"type": "number"}}}},
      ["hwnd"])
def tool_dab_visual_scan(args):
    hwnd = args["hwnd"]
    region = args.get("region")

    # Run OCR
    ocr_cmd = ["ocr", str(hwnd)]
    if region and all(k in region for k in ("x", "y", "w", "h")):
        ocr_cmd.extend([str(region["x"]), str(region["y"]),
                        str(region["w"]), str(region["h"])])
    ocr_result = run_dab(*ocr_cmd, timeout=60)

    if isinstance(ocr_result, dict) and ocr_result.get("status") == "error":
        return ocr_result

    # Get window size for zone calculation
    size = ocr_result.get("size", [1920, 1080])

    # Build scene graph
    scene = _build_scene_graph(ocr_result, tuple(size) if size else None)

    # Diff with previous scan
    prev_scene = _visual_scan_cache.get(hwnd)
    diff = _diff_scenes(prev_scene, scene)

    # Cache current scene
    _visual_scan_cache[hwnd] = scene

    # Build compact summary
    active_patterns = [k.replace("has_", "") for k, v in scene["patterns"].items() if v]
    summary_parts = []
    if active_patterns:
        summary_parts.append(f"Detected: {', '.join(active_patterns)}")
    summary_parts.append(f"{scene['line_count']} text lines across {sum(scene['zone_counts'].values())} elements")
    if diff.get("has_changes"):
        summary_parts.append(f"{len(diff['changes'])} changes since last scan")
    elif diff.get("is_first_scan"):
        summary_parts.append("First scan")

    return {
        "status": "ok",
        "scene": scene,
        "diff": diff,
        "summary": ". ".join(summary_parts),
    }


@tool("dab_window_check",
      "Validate that a window handle is still alive and get its current state. "
      "Returns title, rect, and whether it's still valid. "
      "AUTO-INVOKE when: about to interact with a window after any delay; "
      "recovering from a failed DAB operation; before multi-step workflows.",
      {"hwnd": {"type": "number", "description": "Window handle to check"},
       "recover_title": {"type": "string",
                         "description": "If window is gone, search for this title regex to find replacement"}},
      ["hwnd"])
def tool_dab_window_check(args):
    hwnd = args["hwnd"]
    check = validate_window(hwnd)

    if check["valid"]:
        return {
            "status": "ok",
            "valid": True,
            "hwnd": hwnd,
            "title": check.get("title", ""),
            "rect": check.get("rect"),
        }

    # Window is gone — try recovery
    recover = args.get("recover_title")
    if recover:
        find_result = run_dab("find_window", recover)
        matches = find_result.get("matches", []) if isinstance(find_result, dict) else []
        if matches:
            new = matches[0]
            return {
                "status": "recovered",
                "valid": True,
                "hwnd": new["hwnd"],
                "title": new.get("title", ""),
                "rect": new.get("rect"),
                "original_hwnd": hwnd,
                "msg": f"Original window {hwnd} gone. Found replacement: {new['hwnd']}",
            }

    return {
        "status": "error",
        "valid": False,
        "hwnd": hwnd,
        "msg": f"Window {hwnd} no longer exists. Use dab_find_window to locate it.",
    }


@tool("dab_smart_click",
      "Click on a UI element by its text label. Uses the visual element map from OCR — "
      "no need to guess coordinates. First scans the window, finds the text, clicks its center. "
      "Much more reliable than dab_click with manual coordinates or dab_ocr_click. "
      "Falls back to fuzzy matching if exact text not found. "
      "AUTO-INVOKE when: need to click a button, tab, menu item, or any labeled UI element.",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "text": {"type": "string", "description": "Text to find and click (case-insensitive, fuzzy)"},
       "occurrence": {"type": "integer",
                      "description": "Which occurrence to click if multiple matches (default 1, first)"}},
      ["hwnd", "text"])
def tool_dab_smart_click(args):
    hwnd = args["hwnd"]
    target = args["text"].lower().strip()
    occurrence = args.get("occurrence", 1)

    # Scan the window to get element map
    ocr_result = run_dab("ocr", str(hwnd))
    if isinstance(ocr_result, dict) and ocr_result.get("status") == "error":
        return ocr_result

    size = ocr_result.get("size", [1920, 1080])
    scene = _build_scene_graph(ocr_result, tuple(size) if size else None)
    elements = scene.get("element_map", [])

    if not elements:
        return {"status": "error", "msg": "No elements found in window"}

    # Find matching elements — exact first, then fuzzy
    matches = []

    # Pass 1: exact match
    for elem in elements:
        if elem["text"].lower().strip() == target:
            matches.append(elem)

    # Pass 2: contains match
    if not matches:
        for elem in elements:
            if target in elem["text"].lower():
                matches.append(elem)

    # Pass 3: fuzzy — any word in target matches
    if not matches:
        target_words = target.split()
        for elem in elements:
            if any(tw in elem["text"].lower() for tw in target_words if len(tw) >= 3):
                matches.append(elem)

    if not matches:
        # Return the available elements so user can pick
        available = [{"text": e["text"], "click": e["click"]}
                     for e in scene.get("ui_elements", elements[:30])]
        return {"status": "not_found",
                "msg": f"Text '{args['text']}' not found. Available elements:",
                "available_elements": available[:20]}

    # Pick the right occurrence
    idx = min(occurrence - 1, len(matches) - 1)
    target_elem = matches[idx]
    cx, cy = target_elem["click"]

    # Click it (with pre-flight validation + auto-focus)
    click_result = safe_dab(hwnd, "click", cx, cy)

    return {
        "status": "ok",
        "clicked": target_elem["text"],
        "coordinates": [cx, cy],
        "rect": target_elem.get("rect"),
        "total_matches": len(matches),
        "click_result": click_result,
    }


@tool("dab_element_map",
      "Get a structured map of all visible UI elements with click coordinates. "
      "Returns categorized elements: ui_controls (menus, buttons, tabs), "
      "interactive (prompts, checkboxes), and all text with coordinates. "
      "Use this to plan multi-step UI interactions without guessing coordinates. "
      "AUTO-INVOKE when: planning a sequence of clicks; need to find a specific element; "
      "building a UI automation workflow.",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "filter": {"type": "string",
                  "description": "Optional filter text — only return elements matching this (case-insensitive)"},
       "category": {"type": "string", "enum": ["all", "ui_controls", "interactive"],
                    "description": "Filter by element category (default: all)"}},
      ["hwnd"])
def tool_dab_element_map(args):
    hwnd = args["hwnd"]
    filter_text = args.get("filter", "").lower()
    category = args.get("category", "all")

    # Scan window
    ocr_result = run_dab("ocr", str(hwnd))
    if isinstance(ocr_result, dict) and ocr_result.get("status") == "error":
        return ocr_result

    size = ocr_result.get("size", [1920, 1080])
    scene = _build_scene_graph(ocr_result, tuple(size) if size else None)

    if category == "ui_controls":
        elements = scene.get("ui_elements", [])
    elif category == "interactive":
        elements = [e for e in scene.get("ui_elements", []) if e.get("type") == "interactive"]
    else:
        elements = scene.get("element_map", [])

    # Apply text filter
    if filter_text:
        elements = [e for e in elements if filter_text in e["text"].lower()]

    # Group by vertical position for readability
    rows = {}
    for elem in elements:
        row_y = elem["click"][1] // 30 * 30  # Group into 30px rows
        if row_y not in rows:
            rows[row_y] = []
        rows[row_y].append({"text": elem["text"], "x": elem["click"][0], "y": elem["click"][1]})

    # Compact format: "y=120: File(101) Edit(165) View(230)"
    compact = []
    for y in sorted(rows.keys()):
        items = sorted(rows[y], key=lambda e: e["x"])
        line = f"y≈{y}: " + "  ".join(f"{e['text']}({e['x']},{e['y']})" for e in items)
        compact.append(line)

    return {
        "status": "ok",
        "total_elements": len(elements),
        "ui_controls": len(scene.get("ui_elements", [])),
        "compact_map": compact,
        "elements": elements[:50],  # Cap at 50 for context size
        "patterns": scene.get("patterns", {}),
        "tip": "Use dab_smart_click(hwnd, 'text') to click any element by name. "
               "Or dab_click(hwnd, x, y) with coordinates from this map.",
    }


@tool("dab_navigate",
      "Navigate to a UI element using keyboard shortcuts. Faster than mouse for "
      "known VS Code / Windows UI patterns. Supports: Tab cycling, Ctrl+shortcuts, "
      "menu navigation (Alt+key), and focus management. "
      "AUTO-INVOKE when: need to reach a specific panel, tab, or input field quickly.",
      {"hwnd": {"type": "number", "description": "Window handle"},
       "target": {"type": "string",
                  "description": "Where to navigate: 'terminal', 'editor', 'sidebar', 'problems', "
                                 "'output', 'explorer', 'search', 'git', 'extensions', "
                                 "'command_palette', 'quick_open', 'next_tab', 'prev_tab', "
                                 "'split', 'close_tab', 'new_terminal', 'save', 'save_all'"},
       "then_type": {"type": "string",
                     "description": "Optional text to type after navigating (e.g., a command for palette)"}},
      ["hwnd", "target"])
def tool_dab_navigate(args):
    hwnd = args["hwnd"]
    target = args["target"].lower().strip()
    then_type = args.get("then_type", "")

    # VS Code keyboard shortcuts map
    nav_keys = {
        "terminal": "^`",             # Ctrl+`
        "editor": "^1",               # Ctrl+1 (first editor group)
        "sidebar": "^b",              # Ctrl+B toggle
        "problems": "^+m",            # Ctrl+Shift+M
        "output": "^+u",              # Ctrl+Shift+U
        "explorer": "^+e",            # Ctrl+Shift+E
        "search": "^+f",              # Ctrl+Shift+F
        "git": "^+g",                 # Ctrl+Shift+G
        "extensions": "^+x",          # Ctrl+Shift+X
        "command_palette": "^+p",     # Ctrl+Shift+P
        "quick_open": "^p",           # Ctrl+P
        "next_tab": "^{TAB}",         # Ctrl+Tab
        "prev_tab": "^+{TAB}",        # Ctrl+Shift+Tab
        "split": "^\\",               # Ctrl+\
        "close_tab": "^w",            # Ctrl+W
        "new_terminal": "^+`",        # Ctrl+Shift+`
        "save": "^s",                 # Ctrl+S
        "save_all": "^k ^s",          # Ctrl+K Ctrl+S (two-step)
        "goto_line": "^g",            # Ctrl+G
        "find": "^f",                 # Ctrl+F
        "replace": "^h",              # Ctrl+H
    }

    keys = nav_keys.get(target)
    if not keys:
        return {"status": "error",
                "msg": f"Unknown target '{target}'. Available: {', '.join(sorted(nav_keys.keys()))}"}

    # Validate window + focus before sending keys
    check = validate_window(hwnd)
    if not check["valid"]:
        return {"status": "error", "msg": f"Window {hwnd} no longer exists"}

    run_dab("focus", str(hwnd))
    time.sleep(0.3)

    # Send navigation keys
    if " " in keys:
        # Multi-step shortcut (e.g., Ctrl+K Ctrl+S)
        for part in keys.split(" "):
            run_dab("send_keys", str(hwnd), part)
            time.sleep(0.2)
    else:
        run_dab("send_keys", str(hwnd), keys)

    time.sleep(0.5)

    # Optionally type text after navigating (e.g., command palette search)
    if then_type:
        time.sleep(0.3)
        run_dab("type_text", str(hwnd), then_type)

    return {
        "status": "ok",
        "navigated_to": target,
        "keys_sent": keys,
        "typed": then_type if then_type else None,
    }


# ═══════════════════════════════════════════════════════════════════════
#  DAB: QUICK CLAUDE INSTANCE TESTING
# ═══════════════════════════════════════════════════════════════════════

@tool("quick_claude_test",
      "Launch Claude Code in a project, send a prompt, and capture the response. "
      "Automates: open VS Code → toggle terminal → type command → wait → send prompt → "
      "screenshot → OCR result. Returns the OCR'd response text. "
      "Use for quick cross-project testing of cognitive tools and hooks.",
      {"project_path": {"type": "string",
                        "description": "Path to the project to open"},
       "prompt": {"type": "string",
                  "description": "Prompt to send to Claude (optional — just launches if empty)"},
       "timeout": {"type": "integer",
                   "description": "Seconds to wait for response (default 30)"}},
      ["project_path"])
def tool_quick_claude_test(args):
    project_path = args["project_path"]
    prompt = args.get("prompt", "")
    wait_secs = args.get("timeout", 30)

    steps = []
    hwnd = None

    # Step 1: Open VS Code
    try:
        result = run_dab("find_window", f".*{os.path.basename(project_path)}.*Visual Studio Code")
        matches = json.loads(result) if isinstance(result, str) else result
        if isinstance(matches, dict) and matches.get("matches"):
            hwnd = matches["matches"][0]["hwnd"]
            steps.append(f"Found existing VS Code window: {hwnd}")
        else:
            raise Exception("No existing window")
    except Exception:
        try:
            vscode_result = vscode_open_project({"path": project_path})
            if isinstance(vscode_result, dict) and vscode_result.get("hwnd"):
                hwnd = vscode_result["hwnd"]
                steps.append(f"Opened new VS Code window: {hwnd}")
                time.sleep(3)
            else:
                return {"status": "error", "msg": "Could not open VS Code", "steps": steps}
        except Exception as e:
            return {"status": "error", "msg": str(e), "steps": steps}

    # Step 2: Focus and toggle terminal
    try:
        run_dab("focus", str(hwnd))
        time.sleep(0.5)
        run_dab("send_keys", str(hwnd), "^`")
        time.sleep(1)
        steps.append("Terminal toggled")
    except Exception as e:
        steps.append(f"Terminal toggle error: {e}")

    # Step 3: Launch Claude if no prompt (just setup) or if prompt given
    if prompt:
        # Check if Claude is already running by looking for the > prompt
        try:
            ocr = run_dab("ocr", str(hwnd))
            ocr_text = ""
            if isinstance(ocr, dict):
                ocr_text = ocr.get("text", "")
            elif isinstance(ocr, str):
                ocr_text = ocr

            if "bypass permissions" not in ocr_text.lower() and "claude code" not in ocr_text.lower():
                # Need to launch Claude first
                run_dab("type_text", str(hwnd), "claude --dangerously-skip-permissions")
                run_dab("send_keys", str(hwnd), "{ENTER}")
                steps.append("Launching Claude Code...")
                time.sleep(12)
            else:
                steps.append("Claude already running")
        except Exception:
            # Try launching anyway
            run_dab("type_text", str(hwnd), "claude --dangerously-skip-permissions")
            run_dab("send_keys", str(hwnd), "{ENTER}")
            steps.append("Launched Claude Code")
            time.sleep(12)

        # Send the prompt
        try:
            run_dab("type_text", str(hwnd), prompt)
            time.sleep(0.5)
            run_dab("send_keys", str(hwnd), "{ENTER}")
            steps.append(f"Sent prompt: {prompt[:80]}...")
        except Exception as e:
            steps.append(f"Prompt send error: {e}")
            return {"status": "error", "msg": str(e), "steps": steps}

        # Wait for response
        time.sleep(wait_secs)
        steps.append(f"Waited {wait_secs}s for response")

    # Step 4: Screenshot + OCR
    screenshot_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..",
        f"screenshot_quicktest_{int(time.time())}.png"
    )
    try:
        run_dab("screenshot", str(hwnd), screenshot_path)
        steps.append(f"Screenshot: {screenshot_path}")
    except Exception as e:
        steps.append(f"Screenshot error: {e}")

    # OCR the terminal area
    response_text = ""
    try:
        ocr = run_dab("ocr", str(hwnd))
        if isinstance(ocr, dict):
            response_text = ocr.get("text", "")
        elif isinstance(ocr, str):
            try:
                response_text = json.loads(ocr).get("text", ocr)
            except Exception:
                response_text = ocr
        steps.append(f"OCR captured {len(response_text)} chars")
    except Exception as e:
        steps.append(f"OCR error: {e}")

    # Check hook log
    hook_fired = False
    try:
        with db().get_db() as conn:
            db()._ensure_tool_usage_table()
            recent = conn.execute(
                "SELECT * FROM tool_usage_log "
                "WHERE tool_name = 'cognitive_pulse_hook' "
                "ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
            if recent:
                age_sec = (time.time() * 1000 - recent["timestamp"]) / 1000
                if age_sec < wait_secs + 30:
                    hook_fired = True
                    steps.append(f"Hook fired {age_sec:.0f}s ago, ctx={recent['context_type']}")
    except Exception:
        pass

    return {
        "status": "ok",
        "hwnd": hwnd,
        "project": project_path,
        "hook_fired": hook_fired,
        "response_preview": response_text[:500] if response_text else "(no OCR)",
        "screenshot": screenshot_path,
        "steps": steps,
    }


@tool("check_hook_log",
      "Check recent cognitive_pulse_hook invocations across all projects. "
      "Shows when hooks fired, from which context, and action types detected. "
      "Use to verify hooks are working cross-project.",
      {"minutes": {"type": "integer",
                   "description": "Look back N minutes (default 60)"}},
      [])
def tool_check_hook_log(args):
    minutes = args.get("minutes", 60)
    cutoff = int((time.time() - minutes * 60) * 1000)
    try:
        db()._ensure_tool_usage_table()
        with db().get_db() as conn:
            rows = conn.execute(
                "SELECT * FROM tool_usage_log "
                "WHERE timestamp > ? ORDER BY timestamp DESC",
                (cutoff,)
            ).fetchall()

        entries = []
        for r in rows:
            import datetime
            ts = datetime.datetime.fromtimestamp(r["timestamp"] / 1000).strftime("%H:%M:%S")
            entries.append({
                "time": ts,
                "tool": r["tool_name"],
                "context": r["context_type"],
                "success": bool(r["success"]),
                "prev_tool": r["prev_tool"],
            })

        hook_count = sum(1 for e in entries if e["tool"] == "cognitive_pulse_hook")
        manual_count = sum(1 for e in entries if e["tool"] == "cognitive_pulse")

        return {
            "status": "ok",
            "entries": entries,
            "total": len(entries),
            "hook_invocations": hook_count,
            "manual_invocations": manual_count,
            "period_minutes": minutes,
            "summary": f"{hook_count} hook + {manual_count} manual pulse calls "
                       f"in last {minutes} min ({len(entries)} total tool events)",
        }
    except Exception as e:
        return {"status": "error", "msg": str(e)}


# ═══════════════════════════════════════════════════════════════════════
#  COGNITIVE v7: ARGUMENTATION, TOOL ROUTING, SELF-CONSISTENCY
# ═══════════════════════════════════════════════════════════════════════

@tool("compute_grounded_extension",
      "Compute which memories are 'acceptable' using Dung's (1995) argumentation framework. "
      "Builds attack graph from contradicts edges + active defeaters, then computes the "
      "grounded extension via iterative labelling. Returns IN (acceptable), OUT (defeated), "
      "UNDEC (undecided) labels for all memories. "
      "AUTO-INVOKE when: resolving conflicting memories; validating belief state; "
      "debugging contradictory information; 'which memories can I trust?'",
      {"include_details": {"type": "boolean",
                           "description": "Include attacker lists in output (default true)"}},
      [])
def tool_compute_grounded_extension(args):
    include_details = args.get("include_details", True)
    result = db().compute_grounded_extension()

    # Summarize
    in_count = len(result["in"])
    out_count = len(result["out"])
    undec_count = len(result["undec"])

    # Compact output if details not requested
    if not include_details:
        for label in ["in", "out", "undec"]:
            result[label] = [{"id": m["id"], "title": m["title"]} for m in result[label]]

    result["status"] = "ok"
    result["summary"] = (
        f"Grounded extension: {in_count} acceptable (IN), "
        f"{out_count} defeated (OUT), {undec_count} undecided (UNDEC)"
    )
    if out_count > 0:
        result["action"] = (
            "Defeated memories should not inform decisions. "
            "Consider using memory_revise to update or validate_memory to re-check."
        )
    if undec_count > 0:
        result["action"] = result.get("action", "") + (
            " Undecided memories are in mutual conflict — "
            "seek additional evidence to resolve."
        )
    return result


@tool("tool_usage_stats",
      "View tool usage statistics and transition graph. Shows which tools are used most, "
      "which tools typically follow which, and success rates. Based on AutoTool (arXiv "
      "2511.14650) pattern of learning tool usage inertia. "
      "AUTO-INVOKE when: 'how are tools being used?', 'tool statistics', optimizing workflows.",
      {},
      [])
def tool_tool_usage_stats(args):
    stats = db().get_tool_usage_stats()
    return {
        "status": "ok",
        **stats,
        "summary": f"{stats['total_invocations']} total tool invocations tracked, "
                   f"{len(stats['top_tools'])} unique tools, "
                   f"{len(stats['top_transitions'])} transition patterns.",
    }


@tool("codex_history_report",
      "Report repeated Codex workflow families from local Codex artifacts. "
      "Use this for repeated-task mining, conversation-forensics work, or when deciding "
      "what should become a skill, cache hint, or durable memory rule.",
      {
          "history_path": {"type": "string", "description": "Optional path to history.jsonl"},
          "sessions_dir": {"type": "string", "description": "Optional path to ~/.codex/sessions"},
          "session_sample_limit": {"type": "integer", "description": "Recent session files to sample (default 80)"},
          "top_n": {"type": "integer", "description": "Rows per section (default 15)"},
      },
      [])
def tool_codex_history_report(args):
    report = codex_workflow_audit.codex_history_report(
        history_path=(args.get("history_path") or "").strip() or None,
        sessions_dir=(args.get("sessions_dir") or "").strip() or None,
        session_sample_limit=int(args.get("session_sample_limit") or 80),
        top_n=int(args.get("top_n") or 15),
    )
    return {
        "status": "ok",
        **report,
    }


@tool("memory_hygiene_report",
      "Combine memory_audit, sync_memory_index, and memory type/source balance into one "
      "read-only health report. Use this when auditing memory drift, duplicates, orphan files, "
      "or episodic imbalance before making memory changes.",
      {
          "db_path": {"type": "string", "description": "Optional Wizard DB path override"},
          "index_path": {"type": "string", "description": "Optional MEMORY.md path override"},
          "sample_size": {"type": "integer", "description": "Sample size for memory_audit (default 10)"},
      },
      [])
def tool_memory_hygiene_report(args):
    report = codex_workflow_audit.memory_hygiene_report(
        db_path=(args.get("db_path") or "").strip() or None,
        index_path=(args.get("index_path") or "").strip() or None,
        sample_size=int(args.get("sample_size") or 10),
    )
    return {
        "status": "ok",
        **report,
    }


@tool("cache_hotspots",
      "Return cache hit/miss hotspots, dominant miss reasons, and suspicious test-heavy top keys. "
      "Use this when choosing the next safe cache improvement from telemetry instead of intuition.",
      {
          "since_days": {"type": "integer", "description": "Stats window in days (default 7)"},
          "agent": {"type": "string", "description": "Optional cache agent filter: codex, claude, all"},
          "include_test": {"type": "boolean", "description": "Include synthetic test cache rows"},
      },
      [])
def tool_cache_hotspots(args):
    report = codex_workflow_audit.cache_hotspots(
        since_days=int(args.get("since_days") or 7),
        agent=(args.get("agent") or "").strip() or None,
        include_test=bool(args.get("include_test", False)),
    )
    return {
        "status": "ok",
        **report,
    }


# ═══════════════════════════════════════════════════════════════════════
#  TOOL CACHE TOOLS (cross-project, shared via user-level settings hooks)
# ═══════════════════════════════════════════════════════════════════════

def _tool_cache():
    """Lazy import — tool_cache is a sibling module; load on first use.

    We don't import at module top because the cache file lives under
    ~/.codex/cache/ or ~/.claude/cache/ and some tests isolate a fresh DB via the env var
    WIZARD_TOOL_CACHE_DIR. Deferring the import keeps those knobs honored.
    """
    try:
        import tool_cache as tc  # type: ignore
        return tc
    except Exception as exc:
        return None


@tool("cache_stats",
      "Show cross-project tool_cache statistics (hits, misses, bytes saved, top keys, "
      "per-tool entry counts, invalidation count, per-agent split). The cache lives "
      "at ~/.codex/cache/tool_cache.sqlite (or legacy ~/.claude/cache/tool_cache.sqlite) "
      "and is populated by Claude's PreToolUse/PostToolUse hooks and Codex's "
      "codex_cache_bridge; both tag their writes so `agent='codex'` / `agent='claude'` "
      "/ `agent='all'` (default) filters cleanly split the stats. Use this when the "
      "user asks 'is the cache working', 'how much are we saving', or to decide "
      "whether to prune. "
      "AUTO-INVOKE when: 'cache stats', 'token savings', 'is the cache helping'.",
      {
          "since_days": {"type": "integer",
              "description": "Stats window in days (default 7)"},
          "agent": {"type": "string",
              "description": "Filter per-tool / top_keys by source agent: "
                             "'codex', 'claude', 'all' (default). Per-day hit/miss "
                             "counters remain cross-agent regardless."},
          "breakdown": {"type": "string",
              "description": "Optional sub-report: 'miss_reasons' returns per-tool "
                             "miss-reason distribution (no_entry / ttl_expired / "
                             "file_dep_changed / disabled_for_tool / ...) used to "
                             "decide which lever (TTL, whitelist, dep scope) to "
                             "pull for hit-rate tuning."},
          "group_by": {"type": "string",
              "description": "Optional grouping: 'session' returns per-session "
                             "entry/hit distribution (proves subagent cache "
                             "sharing — two sessions hitting the same key show "
                             "as one entry with split hits)."},
          "include_test": {"type": "boolean",
              "description": "Include rows tagged source_trust='test' (unit-test "
                             "fixtures). Default False so stats reflect real "
                             "user workflows (T1.4, 2026-04-17)."},
      },
      [])
def tool_cache_stats(args):
    tc = _tool_cache()
    if tc is None:
        return {"status": "error", "error": "tool_cache module unavailable"}
    since = int(args.get("since_days", 7))
    agent = args.get("agent")
    if agent and str(agent).lower() == "all":
        agent = None
    include_test = bool(args.get("include_test", False))
    data = tc.stats(since_days=since, agent=agent, include_test=include_test)
    breakdown = (args.get("breakdown") or "").strip().lower()
    if breakdown == "miss_reasons":
        try:
            data["miss_reasons"] = tc.miss_reason_stats(since_days=since)
        except Exception as exc:
            data["miss_reasons"] = {"error": str(exc)}
    group_by = (args.get("group_by") or "").strip().lower()
    if group_by == "session":
        try:
            data["per_session"] = tc.session_stats()
        except Exception as exc:
            data["per_session"] = {"error": str(exc)}
    data["status"] = "ok"
    return data


@tool("cache_miss_reasons",
      "Show the top cache miss-reason rows as (tool, reason, count, pct). "
      "This is the direct telemetry view used to tune cache hit-rate levers "
      "such as canonicalization, TTLs, and disabled-tool coverage.",
      {
          "since_days": {"type": "integer",
              "description": "Stats window in days (default 7)"},
          "limit": {"type": "integer",
              "description": "Maximum number of rows to return (default 20)"},
      },
      [])
def tool_cache_miss_reasons(args):
    tc = _tool_cache()
    if tc is None:
        return {"status": "error", "error": "tool_cache module unavailable"}

    since = int(args.get("since_days", 7))
    limit = max(1, int(args.get("limit", 20)))
    data = tc.miss_reason_stats(since_days=since)
    total = int(data.get("total_misses_logged", 0) or 0)
    rows = []
    for tool_name, reasons in (data.get("per_tool") or {}).items():
        for reason, count in reasons.items():
            rows.append({
                "tool_name": tool_name,
                "reason": reason,
                "count": int(count),
            })
    rows.sort(key=lambda row: (-row["count"], row["tool_name"], row["reason"]))
    rows = rows[:limit]
    for row in rows:
        row["pct"] = round((row["count"] * 100.0 / total), 1) if total else 0.0
    return {
        "status": "ok",
        "since_days": since,
        "total": total,
        "rows": rows,
        "by_reason": data.get("by_reason", {}),
    }


@tool("cache_clear",
      "Prune entries from the global tool_cache. Narrow with older_than_days / tool_name "
      "/ project_dir / agent to filter. An unfiltered full-cache wipe now requires "
      "``confirm_full_clear=True``: without either a filter or that flag the call is "
      "refused with status='blocked' and logged to cache_miss_reasons (tag=full_clear_blocked) "
      "so footguns are visible in telemetry. Stored content is regeneratable — clearing costs "
      "only the next few Reads/Greps, not correctness, but the 2026-04-18 incident (episodic "
      "memory 10315) showed an unqualified wipe erased the live-entry baseline during a "
      "measurement lane. "
      "AUTO-INVOKE when: 'clear the cache', 'prune the cache', 'wipe stale entries'.",
      {
          "older_than_days": {"type": "integer",
              "description": "Delete entries created before this many days ago"},
          "tool_name": {"type": "string",
              "description": "Limit to a single tool (Read / Grep / Glob / Bash)"},
          "project_dir": {"type": "string",
              "description": "Limit to entries tagged with this project directory"},
          "agent": {"type": "string",
              "description": "Limit to entries stored by a specific agent: "
                             "'codex', 'claude', or omit to clear across agents."},
          "confirm_full_clear": {"type": "boolean",
              "description": "Required when no filter is supplied; must be explicitly "
                             "True to wipe the whole cache. Guards against accidental "
                             "destruction of the live-entry baseline."},
      },
      [])
def tool_cache_clear(args):
    tc = _tool_cache()
    if tc is None:
        return {"status": "error", "error": "tool_cache module unavailable"}
    agent = args.get("agent")
    if agent and str(agent).lower() == "all":
        agent = None
    # Phase C (2026-04-19) destructive-default safety gate. A cache_clear
    # call is "filter-scoped" when the caller supplied any of the narrowing
    # args. Anything else is a full wipe and MUST come with the explicit
    # `confirm_full_clear=True` flag. The gate matches episodic memory
    # 10315: the last measurement lane lost its live-entry baseline to an
    # unqualified `cache_clear()`, which made comparing before/after hit
    # rates impossible until telemetry repopulated.
    has_filter = any(
        args.get(k) not in (None, "") for k in (
            "older_than_days", "tool_name", "project_dir",
        )
    ) or bool(agent)
    confirm_full = bool(args.get("confirm_full_clear"))
    if not has_filter and not confirm_full:
        # Log the blocked attempt so future audits can see the attempt
        # count even though no row was deleted. Uses the same
        # (reason=disabled_for_tool, tag=...) shape Phase C assigns to
        # the size-gate write refusal.
        try:
            tc.record_miss_reason(
                "cache_clear",
                "disabled_for_tool",
                tag="full_clear_blocked",
            )
        except Exception:
            pass
        return {
            "status": "blocked",
            "reason": "full_clear_requires_confirmation",
            "hint": (
                "Pass a narrowing filter (tool_name / project_dir / "
                "older_than_days / agent) or confirm_full_clear=True "
                "to wipe the cache."
            ),
        }
    result = tc.clear(
        older_than_days=args.get("older_than_days"),
        tool_name=args.get("tool_name"),
        project_dir=args.get("project_dir"),
        agent=agent,
    )
    result["status"] = "ok" if "deleted" in result else "error"
    return result


@tool("cache_inspect",
      "Look up a single cache entry by (tool_name, input_json) and report whether it "
      "exists, its age, hit count, whether file_deps are still fresh, and which agent "
      "stored it. Useful for debugging 'why didn't the cache hit' — the canonical key "
      "hashes tool+args, so this tells you if the entry was ever populated (and by "
      "whom). Pass `agent` to require a specific source_agent — a mismatch surfaces as "
      "exists=false with a reason field, distinguishing 'missing' from 'wrong agent'.",
      {
          "tool_name": {"type": "string",
              "description": "Read, Grep, Glob, Bash, or an MCP tool name"},
          "input_json": {"type": "string",
              "description": "JSON-encoded tool_input, e.g. '{\"file_path\":\"C:/x/y.py\"}'"},
          "agent": {"type": "string",
              "description": "Optional source_agent filter: 'codex', 'claude', or "
                             "omit for any. Mismatch reports exists=false + reason."},
      },
      ["tool_name", "input_json"])
def tool_cache_inspect(args):
    tc = _tool_cache()
    if tc is None:
        return {"status": "error", "error": "tool_cache module unavailable"}
    agent = args.get("agent")
    if agent and str(agent).lower() == "all":
        agent = None
    result = tc.inspect(args["tool_name"], args["input_json"], agent=agent)
    result["status"] = "ok"
    return result


@tool("cache_warm",
      "Proactively page files into the OS cache so the first Read is fast. Does NOT "
      "pre-populate the tool_cache (the PostToolUse hook does that after a real Read); "
      "it just forces the kernel to load the blocks. Useful before a session expecting "
      "to read many files from the same directory. "
      "Precondition audit (Phase C, 2026-04-19): ``paths`` must be a non-empty list; "
      "optional ``tool_name`` filters the returned audit to a specific tool label for "
      "symmetry with cache_clear. This is a read-only check — cache_warm never deletes "
      "or gates writes; the audit just surfaces the request shape in the response.",
      {
          "paths": {"type": "array", "items": {"type": "string"},
              "description": "Absolute file paths to pre-load"},
          "project_dir": {"type": "string",
              "description": "Optional project_dir tag passed through to the result"},
          "tool_name": {"type": "string",
              "description": "Optional tool label (Read / Grep / ...) echoed into the "
                             "audit payload for consistency with cache_clear. Not used "
                             "to gate behavior — cache_warm is unconditionally read-only."},
      },
      ["paths"])
def tool_cache_warm(args):
    tc = _tool_cache()
    if tc is None:
        return {"status": "error", "error": "tool_cache module unavailable"}
    # Phase C (2026-04-19) precondition audit — read-only mirror of the
    # cache_clear guard. cache_warm is side-effect-free at the DB layer
    # (it only touches OS page cache) so we do NOT block on a missing
    # filter; we just surface the precondition outcome in the response
    # so tooling using cache_warm sees the same shape as cache_clear.
    paths = args.get("paths") or []
    tool_name = args.get("tool_name")
    preconditions = {
        "paths_nonempty": bool(paths),
        "tool_name": tool_name or None,
        "checked_at": int(time.time()),
    }
    if not paths:
        return {
            "status": "blocked",
            "reason": "paths_required",
            "preconditions": preconditions,
            "hint": "Pass one or more absolute file paths in `paths`.",
        }
    result = tc.warm(paths, project_dir=args.get("project_dir"))
    result["status"] = "ok"
    result["preconditions"] = preconditions
    return result


# ═══════════════════════════════════════════════════════════════════════
#  SMART TEST SELECT (Phase 2)
# ═══════════════════════════════════════════════════════════════════════

@tool("smart_test_select",
      "Select the minimal set of tests to run based on changed files. "
      "Parses git diff, maps source files to tests via data/test_map.json, "
      "and returns a ranked list with confidence score. "
      "AUTO-INVOKE when: deciding which tests to run after edits, "
      "'which tests should I run', 'what tests cover this change'.",
      {
          "project_path": {"type": "string",
              "description": "Path to project root (default: cwd)"},
          "base_ref": {"type": "string",
              "description": "Git ref to diff against (default: HEAD)"},
          "changed_files": {"type": "array", "items": {"type": "string"},
              "description": "Override changed file list (auto-detected from git if omitted)"},
      },
      [])
def tool_smart_test_select(args):
    import smart_test_select
    return smart_test_select.select_tests(
        project_path=args.get("project_path", os.getcwd()),
        changed_files=args.get("changed_files"),
        base_ref=args.get("base_ref", "HEAD"),
    )


# ═══════════════════════════════════════════════════════════════════════
#  SESSION CONTEXT (Phase 2)
# ═══════════════════════════════════════════════════════════════════════

@tool("session_context",
      "Snapshot repo state at session boundaries. Save at session end, "
      "load delta at session start to see what changed between sessions. "
      "AUTO-INVOKE when: session starts (action=delta), session ends (action=save), "
      "'what changed since last session', 'save session state'.",
      {
          "project_path": {"type": "string",
              "description": "Path to project root (default: cwd)"},
          "action": {"type": "string", "enum": ["save", "delta", "snapshot"],
              "description": "save=store snapshot, delta=diff vs prior, snapshot=current state"},
          "snapshot_path": {"type": "string",
              "description": "Override path to snapshot file (default: data/repo_snapshot.json)"},
      },
      [])
def tool_session_context(args):
    import session_context
    return session_context.session_context(args)


# ═══════════════════════════════════════════════════════════════════════
#  MANAGE PROMOTIONS (Phase 3)
# ═══════════════════════════════════════════════════════════════════════

@tool("manage_promotions",
      "Manage the tool promotion lifecycle: list active/retired promotions, "
      "promote a pattern from candidate to active, retire obsolete patterns, "
      "and get stats on the promotion pipeline. "
      "AUTO-INVOKE when: 'promote this pattern', 'retire pattern', "
      "'list promotions', 'promotion stats'.",
      {
          "command": {"type": "string", "enum": ["list", "promote", "retire", "stats"],
              "description": "Command to execute (default: list)"},
          "name": {"type": "string",
              "description": "Pattern name (required for promote/retire)"},
          "pattern": {"type": "array", "items": {"type": "string"},
              "description": "Tool sequence pattern (required for promote)"},
          "source": {"type": "string",
              "description": "Where the pattern came from (default: manual)"},
          "reason": {"type": "string",
              "description": "Reason for retirement (for retire command)"},
      },
      [])
def tool_manage_promotions(args):
    import manage_promotions
    return manage_promotions.manage_promotions(args)


@tool("cache_hints_refresh",
      "Refresh data/codex_cache_hints.json from Codex session logs (sessions, "
      "archived_sessions, history.jsonl, team_app_runs). "
      "Optionally run the memory importer (apply=true). Returns fresh warm_files, "
      "warm_tools, top_read_paths, top_bash_commands + generated_at timestamp. "
      "AUTO-INVOKE when: 'refresh cache hints', 'regenerate codex cache', "
      "'warm Codex cache', 'import Codex history'.",
      {
          "apply": {"type": "boolean",
                    "description": "If true, also save deduped memories via "
                                   "codex_memory_importer. Default: false (refresh hints only)."},
          "limit": {"type": "number",
                    "description": "Max candidate memories when apply=true (default 60)."},
          "min_score": {"type": "number",
                        "description": "Drop candidates below this score (0-1, default 0.45)."},
          "source_dirs": {"type": "array", "items": {"type": "string"},
                          "description": "Override source roots (.jsonl file or directory). "
                                         "Default: ~/.codex/sessions, ~/.codex/archived_sessions, "
                                         "~/.codex/history.jsonl, <project>/team_app_runs."},
      },
      [])
def tool_cache_hints_refresh(args):
    import codex_memory_importer
    apply_changes = bool(args.get("apply"))
    limit = int(args.get("limit", codex_memory_importer.DEFAULT_MAX_CANDIDATES))
    min_score = float(args.get("min_score", 0.45))
    sources = args.get("source_dirs")
    source_paths = None
    if sources:
        from pathlib import Path as _P
        source_paths = [_P(p) for p in sources]
    if apply_changes:
        summary = codex_memory_importer.import_codex_history(
            source_paths=source_paths,
            apply_changes=True,
            limit=limit,
            min_score=min_score,
        )
    else:
        hint_summary = codex_memory_importer.refresh_cache_hints(
            source_paths=source_paths,
        )
        summary = {
            "status": "ok",
            "mode": "hints_only",
            "hints": hint_summary,
        }
    # Trim verbose fields for MCP response size
    summary.pop("candidates", None)
    summary.pop("applied", None)
    return summary


# ═══════════════════════════════════════════════════════════════════════
#  MCP PROTOCOL HANDLER
# ═══════════════════════════════════════════════════════════════════════

def handle_initialize(request_id, params):
    """Handle MCP initialize request."""
    respond(request_id, {
        "protocolVersion": "2024-11-05",
        "capabilities": {
            "tools": {}
        },
        "serverInfo": {
            "name": "wizard-erasmus",
            "version": "1.0.0"
        }
    })


def handle_tools_list(request_id, params):
    """Handle tools/list request."""
    tool_list = []
    for t in TOOLS:
        tool_list.append({
            "name": t["name"],
            "description": t["description"],
            "inputSchema": t["inputSchema"]
        })
    respond(request_id, {"tools": tool_list})


def handle_tools_call(request_id, params):
    """Handle tools/call request."""
    tool_name = params.get("name", "")
    tool_args = params.get("arguments", {})

    # Find the tool handler
    handler = None
    for t in TOOLS:
        if t["name"] == tool_name:
            handler = t["handler"]
            break

    if not handler:
        respond(request_id, {
            "content": [{"type": "text", "text": json.dumps({"error": f"Unknown tool: {tool_name}"})}],
            "isError": True
        })
        return

    try:
        # Execute with timeout for non-DAB tools (DAB has its own timeout)
        tool_timeout = 120  # 2 minutes max for any tool
        result_box = [None]
        error_box = [None]

        def _run():
            try:
                result_box[0] = handler(tool_args)
            except Exception as e:
                error_box[0] = e

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        thread.join(timeout=tool_timeout)

        if thread.is_alive():
            _log(f"Tool {tool_name} timed out after {tool_timeout}s")
            respond(request_id, {
                "content": [{"type": "text", "text": json.dumps(
                    {"error": f"Tool '{tool_name}' timed out after {tool_timeout}s"})}],
                "isError": True
            })
            return

        if error_box[0]:
            raise error_box[0]

        respond(request_id, {
            "content": [{"type": "text", "text": json.dumps(result_box[0], default=str)}]
        })
    except Exception as e:
        # Deep error classification (inspired by OpenClaw failover-error.ts)
        classified = ErrorClassification.classify(e)
        _log(f"Tool {tool_name} error [{classified['category']}]: {e}")
        error_response = {
            "error": classified["message"],
            "error_category": classified["category"],
            "retryable": classified["retryable"],
        }
        respond(request_id, {
            "content": [{"type": "text", "text": json.dumps(error_response)}],
            "isError": True
        })


def main():
    """Main MCP server loop."""
    _log("main() called")
    # Ensure DB is initialized
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    _log(f"sys.path[0]={sys.path[0]}")
    try:
        db()
        _log(f"DB initialized, {len(TOOLS)} tools registered")
    except Exception as e:
        _log(f"DB init FAILED: {e}")
        raise

    _log("Entering message loop, waiting for stdin...")
    while True:
        try:
            msg = read_message()
            if not msg:
                _log("Empty message, continuing")
                continue

            method = msg.get("method", "")
            request_id = msg.get("id")
            params = msg.get("params", {})
            _log(f"Got method={method} id={request_id}")

            if method == "initialize":
                handle_initialize(request_id, params)
                _log("Sent initialize response")
            elif method == "notifications/initialized":
                _log("Got initialized notification")
            elif method == "tools/list":
                handle_tools_list(request_id, params)
                _log(f"Sent tools/list with {len(TOOLS)} tools")
            elif method == "tools/call":
                handle_tools_call(request_id, params)
            elif method == "ping":
                respond(request_id, {})
                _log("Sent pong")
            else:
                _log(f"Unknown method: {method}")
                if request_id is not None:
                    respond_error(request_id, -32601, f"Method not found: {method}")

        except KeyboardInterrupt:
            _log("KeyboardInterrupt, exiting")
            break
        except Exception as e:
            _log(f"ERROR in loop: {e}")
            sys.stderr.write(f"MCP server error: {e}\n")
            sys.stderr.flush()


if __name__ == "__main__":
    main()
