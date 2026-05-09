#!/usr/bin/env python3
"""Claude CLI wrapper for profile-driven token savings and diagnostics."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import task_family_store
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ai_wrappers import managed_terminal
from ai_wrappers.idle_watch_loop import (
    run_wrapper_loop as _run_wrapper_loop,
    split_loop_modifier_args,
)
from ai_wrappers.self_loop_attach import (
    is_loop_self_hosted as _is_loop_self_hosted,
)
from claude_route_hints import hint_is_valid, load_latest_route_hint
from claude_chain_packets import load_latest_chain_packet
from skill_route_hints import build_skill_hint, load_latest_skill_hint, save_skill_hint, skill_hint_valid


SAFE_CHEAP_PATTERNS = (
    re.compile(r"\bcommit(?:\s+message)?\b", re.IGNORECASE),
    re.compile(r"\b(?:summari[sz]e|condense|classify|extract|rank|rewrite|draft)\b", re.IGNORECASE),
    re.compile(r"\b(?:diff|status|test output|build output|failure output)\b", re.IGNORECASE),
)
CHEAP_CANDIDATE_PATTERNS = (
    re.compile(r"^\s*(?:please\s+)?go\s+on\b", re.IGNORECASE),
    re.compile(r"^\s*(?:please\s+)?continue\b", re.IGNORECASE),
    re.compile(r"\bverify\b", re.IGNORECASE),
    re.compile(r"\bcheck\b", re.IGNORECASE),
)
DEEP_PATTERNS = (
    re.compile(r"\barchitecture\b", re.IGNORECASE),
    re.compile(r"\broot cause\b", re.IGNORECASE),
    re.compile(r"\bdebug\b", re.IGNORECASE),
    re.compile(r"\brefactor\b", re.IGNORECASE),
    re.compile(r"\bdesign\b", re.IGNORECASE),
)
# V2: Team-App orchestrator prompts account for ~21% of local Claude spend on
# Opus 4.7 per the 2026-04-24 audit. These are long templated worker
# instructions — structural rather than reasoning-heavy — and are safe to drop
# to Sonnet. Detected only when WIZARD_CLAUDE_ROUTE_V2=1; classification looks
# at the opening characters so keywords buried deep in templates don't match.
ORCHESTRATOR_PATTERNS = (
    re.compile(r"^\s*You\s+are\s+(?:Wizard\s+Erasmus|Fenrus|Erana|a\s+worker|worker-\d)", re.IGNORECASE),
    re.compile(r"^\s*(?:Peer\s+supervision\s+note|Fenrus\s+reviewed|Team\s+App\s+could\s+not)", re.IGNORECASE),
    re.compile(r"\bWORKER_COUNT:\s*<\d", re.IGNORECASE),
    re.compile(r"\bsub-?workers?\s+you\s+(?:spawn|launch|create)", re.IGNORECASE),
)
CLAUDE_COMMANDS = {"config", "doctor", "mcp", "install", "update", "auth", "help", "agents"}


def _ensure_claude_loop_defaults(loop_args: list[str]) -> list[str]:
    """Inject Claude-flavoured loop defaults unless the user overrides them."""
    out = list(loop_args)
    if "--provider" not in out:
        out.extend(["--provider", "claude"])
    if "--with-bootstrap" in out:
        out.remove("--with-bootstrap")
        return out
    if "--no-bootstrap" not in out:
        out.append("--no-bootstrap")
    return out


def _v2_enabled() -> bool:
    """V2 routing behaviors fire only when WIZARD_CLAUDE_ROUTE_V2=1.

    Kept deliberately narrow — a single env var so the master kill-switch
    is a one-flip revert. Default off; opt in via env.
    """
    return (os.environ.get("WIZARD_CLAUDE_ROUTE_V2") or "").strip() == "1"


def _register_managed_session(command_name: str, child_args: list[str], env: dict[str, str]) -> dict[str, Any]:
    existing_id = str(env.get("WIZARD_MANAGED_TERMINAL_SESSION_ID") or "").strip()
    provider = "claude"
    if existing_id:
        current = managed_terminal.load_session(existing_id)
        if current is not None:
            managed_terminal.update_session(
                existing_id,
                provider=provider,
                cwd=os.getcwd(),
                command_name=command_name,
                child_args=list(child_args),
                state="launch_requested",
            )
            env["WIZARD_MANAGED_TERMINAL_PROVIDER"] = provider
            return managed_terminal.load_session(existing_id) or current
    session = managed_terminal.create_session(
        provider=provider,
        command_name=command_name,
        child_args=list(child_args),
        cwd=os.getcwd(),
        window_title=os.environ.get("WT_SESSION", "") or os.environ.get("PROMPT", "") or "Claude Terminal",
        transport="cli-wrapper",
        capabilities=["read_text", "semantic_claude"],
        semantic_adapter="claude",
    )
    env["WIZARD_MANAGED_TERMINAL_SESSION_ID"] = str(session["session_id"])
    env["WIZARD_MANAGED_TERMINAL_PROVIDER"] = provider
    return session


def _self_paths() -> set[str]:
    paths: set[str] = set()
    for raw in (__file__, sys.argv[0] or ""):
        if not raw:
            continue
        try:
            resolved = os.path.normcase(os.path.realpath(os.path.expanduser(raw)))
        except OSError:
            continue
        paths.add(resolved)
    return paths


def resolve_real_claude_executable() -> Path:
    override = os.environ.get("WIZARD_CLAUDE_REAL_EXE")
    if override:
        return Path(override).expanduser()

    self_paths = _self_paths()
    for name in ("claude.exe", "claude"):
        candidate = shutil.which(name)
        if not candidate:
            continue
        normalized = os.path.normcase(os.path.realpath(candidate))
        if normalized in self_paths:
            continue
        return Path(candidate)

    default = Path.home() / ".local" / "bin" / "claude.exe"
    if default.exists():
        return default
    raise FileNotFoundError("Could not resolve the real claude executable.")


def _claude_home() -> Path:
    explicit = os.environ.get("CLAUDE_HOME")
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / ".claude"


def _parse_args(argv: list[str]) -> tuple[str | None, list[str]]:
    profile: str | None = None
    forwarded: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--profile" and i + 1 < len(argv):
            profile = argv[i + 1].strip()
            i += 2
            continue
        if arg.startswith("--profile="):
            profile = arg.split("=", 1)[1].strip()
            i += 1
            continue
        forwarded.append(arg)
        i += 1
    return profile, forwarded


def _ensure_flag(args: list[str], flag: str) -> None:
    if flag not in args:
        args.append(flag)


def _has_option(args: list[str], names: set[str]) -> bool:
    for arg in args:
        if arg in names:
            return True
        if any(arg.startswith(name + "=") for name in names if name.startswith("--")):
            return True
    return False


def _extract_prompt(args: list[str]) -> str:
    for index, arg in enumerate(args):
        if arg in {"--print", "-p"} and index + 1 < len(args):
            return args[index + 1].strip()
    if args and args[0] in CLAUDE_COMMANDS:
        return ""
    for arg in reversed(args):
        if arg.startswith("-"):
            continue
        return arg.strip()
    return ""


def _gemini_helper_enabled() -> bool:
    return (os.environ.get("WIZARD_ENABLE_GEMINI_HELPER") or "").strip().lower() in {"1", "true", "yes", "on"}


def _gemini_health() -> dict[str, Any]:
    exe = shutil.which("gemini")
    home = Path.home() / ".gemini"
    circuit_path = home / "wizard_circuit_breaker.json"
    payload: dict[str, Any] = {
        "executable": exe or "",
        "authenticated": (home / "google_accounts.json").is_file(),
        "enabled": _gemini_helper_enabled(),
        "circuit_open": False,
    }
    if circuit_path.is_file():
        try:
            circuit = json.loads(circuit_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError, ValueError) as exc:
            circuit = {}
            if os.environ.get("WIZARD_CLAUDE_DEBUG"):
                print(f"[claude_cli_wrapper] circuit parse failed: {exc!r}", file=sys.stderr)
        if isinstance(circuit, dict) and circuit.get("open"):
            payload["circuit_open"] = True
            payload["circuit_reason"] = str(circuit.get("reason") or "")
    return payload


def classify_route(prompt: str) -> dict[str, Any]:
    if task_family_store.has_deep_intent(prompt):
        return {"class": "deep", "reasons": ["deep-intent-guard"]}
    family_match = task_family_store.classify_prompt(prompt, provider="claude")
    if family_match.get("family_id"):
        return {
            "class": family_match.get("class") or "standard",
            "reasons": list(family_match.get("reasons") or []),
            "family_id": family_match.get("family_id") or "",
            "confidence": float(family_match.get("confidence") or 0.0),
            "match_kind": family_match.get("match_kind") or "family-db",
            "promotion_source": family_match.get("promotion_source") or "",
        }
    stripped = (prompt or "").strip()
    if not stripped:
        return {"class": "standard", "reasons": ["no explicit prompt"]}
    if any(pattern.search(stripped) for pattern in DEEP_PATTERNS):
        return {"class": "deep", "reasons": ["deep-keyword"]}
    # V2: orchestration detection runs before safe-cheap so long templated
    # prompts don't fall into safe-cheap via keywords buried in the body.
    if _v2_enabled() and any(p.search(stripped[:500]) for p in ORCHESTRATOR_PATTERNS):
        return {"class": "orchestration-cheap", "reasons": ["team-app-orchestration"]}
    if any(pattern.search(stripped) for pattern in SAFE_CHEAP_PATTERNS):
        return {"class": "safe-cheap", "reasons": ["safe-cheap-pattern"]}
    if any(pattern.search(stripped) for pattern in CHEAP_CANDIDATE_PATTERNS):
        return {"class": "cheap-candidate", "reasons": ["cheap-candidate-pattern"]}
    return {"class": "standard", "reasons": ["default-standard"]}


def _settings_from_route(route: dict[str, Any], *, source: str, hint: dict[str, Any] | None = None, hint_status: str = "") -> dict[str, Any]:
    route_class = str(route.get("class") or "standard")
    model = ""
    effort = ""
    bare = False
    if route_class == "safe-cheap":
        model = (os.environ.get("WIZARD_CLAUDE_SAFE_MODEL") or "haiku").strip()
        effort = "low"
    elif route_class == "cheap-candidate":
        effort = "low"
        # V2: continuation prompts ("go on", "continue") are 6.9% of local
        # spend and today stay on Opus because only --effort changed. With
        # the V2 gate on, also downshift the model — Haiku with the running
        # cache context is plenty for a "keep going" ack.
        if _v2_enabled():
            model = (os.environ.get("WIZARD_CLAUDE_CHEAP_CANDIDATE_MODEL") or "haiku").strip()
    elif route_class == "orchestration-cheap":
        # V2: Team-App orchestration — drop to Sonnet by default (safer than
        # Haiku for the longer structured prompts). Opt-out via env var.
        model = (os.environ.get("WIZARD_CLAUDE_ORCH_MODEL") or "sonnet").strip()
    return {
        "route": route,
        "model": model,
        "effort": effort,
        "bare": bare,
        "gemini": _gemini_health(),
        "decision_source": source,
        "hint": hint or {},
        "hint_status": hint_status,
    }


def choose_route_settings(prompt: str) -> dict[str, Any]:
    route = classify_route(prompt)
    return _settings_from_route(route, source="prompt-family")


def _route_from_hint(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "class": str(payload.get("suggested_class") or "standard"),
        "reasons": list(payload.get("reason_codes") or []),
        "family_id": str(payload.get("suggested_family") or ""),
        "confidence": float(payload.get("confidence") or 0.0),
        "match_kind": str(payload.get("match_kind") or "hook-hint"),
        "promotion_source": str(payload.get("promotion_source") or ""),
    }


def _routing_payload(prompt: str, settings: dict[str, Any]) -> dict[str, Any]:
    skill_hint = settings.get("skill_hint") or {}
    return {
        "prompt": prompt.strip(),
        "class": settings["route"].get("class"),
        "reasons": settings["route"].get("reasons", []),
        "family_id": settings["route"].get("family_id", ""),
        "confidence": settings["route"].get("confidence", 0.0),
        "match_kind": settings["route"].get("match_kind", ""),
        "promotion_source": settings["route"].get("promotion_source", ""),
        "model": settings.get("model") or "",
        "effort": settings.get("effort") or "",
        "bare": bool(settings.get("bare")),
        "profile": os.environ.get("WIZARD_CLAUDE_PROFILE", ""),
        "gemini": settings.get("gemini"),
        "decision_source": settings.get("decision_source") or "",
        "hint_status": settings.get("hint_status") or "",
        "hint_used": bool(settings.get("hint")) and settings.get("decision_source") == "hook-hint",
        "hint": settings.get("hint") or {},
        "skill_candidate": skill_hint.get("skill_candidate", ""),
        "skill_hint_status": settings.get("skill_hint_status") or "",
        "skill_hint": skill_hint,
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def apply_profile(profile: str | None, args: list[str]) -> tuple[list[str], dict[str, str]]:
    if not profile:
        return list(args), {}
    normalized = profile.strip().lower()
    updated = list(args)
    env_updates = {"WIZARD_CLAUDE_PROFILE": normalized}

    if normalized in {"compact", "long-session"}:
        _ensure_flag(updated, "--exclude-dynamic-system-prompt-sections")
    if normalized == "minimal":
        _ensure_flag(updated, "--exclude-dynamic-system-prompt-sections")
        _ensure_flag(updated, "--bare")
    return updated, env_updates


def apply_routing(args: list[str], *, active_profile: str | None = None) -> tuple[list[str], dict[str, Any] | None]:
    prompt = _extract_prompt(args)
    if not prompt:
        return list(args), None
    rewritten = list(args)
    explicit_model_or_effort = _has_option(rewritten, {"--model", "--effort"})
    current_cwd = os.getcwd()
    current_session_id = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("SESSION_ID") or ""
    hint = load_latest_route_hint(cwd=current_cwd, session_id=current_session_id)
    hint_valid, hint_status = hint_is_valid(hint, cwd=current_cwd, session_id=current_session_id, prompt=prompt)
    skill_hint = load_latest_skill_hint("claude", cwd=current_cwd, session_id=current_session_id)
    skill_valid, skill_status = skill_hint_valid(skill_hint, cwd=current_cwd, prompt=prompt)
    if not skill_valid:
        generated = build_skill_hint("claude", prompt, cwd=current_cwd, session_id=current_session_id, source="wrapper")
        if generated:
            save_skill_hint("claude", generated, cwd=current_cwd, session_id=current_session_id)
            skill_hint = generated
            skill_valid, skill_status = True, "generated"
    if hint_valid and not explicit_model_or_effort and not active_profile and not os.environ.get("WIZARD_CLAUDE_PROFILE"):
        settings = _settings_from_route(_route_from_hint(hint or {}), source="hook-hint", hint=hint, hint_status=hint_status)
    else:
        settings = choose_route_settings(prompt)
        settings["hint"] = hint or {}
        settings["hint_status"] = hint_status
        if active_profile:
            settings["decision_source"] = "explicit-profile"
        if explicit_model_or_effort:
            settings["decision_source"] = "explicit-cli"
    settings["skill_hint"] = skill_hint or {}
    settings["skill_hint_status"] = skill_status
    model = str(settings.get("model") or "")
    effort = str(settings.get("effort") or "")
    if model and not _has_option(rewritten, {"--model"}):
        rewritten.extend(["--model", model])
    if effort and not _has_option(rewritten, {"--effort"}):
        rewritten.extend(["--effort", effort])
    if settings.get("bare") and "--bare" not in rewritten:
        rewritten.append("--bare")
    return rewritten, _routing_payload(prompt, settings)


def _latest_sidecar() -> Path | None:
    root = _claude_home() / "wizard_sidecars" / "projects"
    if not root.is_dir():
        return None
    candidates = list(root.rglob("latest.json"))
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def diagnose_cache() -> dict[str, Any]:
    db_path = _claude_home() / "cache" / "tool_cache.sqlite"
    result: dict[str, Any] = {
        "db_path": str(db_path),
        "exists": db_path.exists(),
    }
    if not db_path.exists():
        return result

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        result["rows"] = conn.execute("select count(*) as c from tool_cache").fetchone()["c"]
        result["top_tools"] = [
            dict(row) for row in conn.execute(
                "select tool_name, sum(hit_count) as hits, count(*) as rows "
                "from tool_cache group by tool_name order by hits desc, rows desc limit 8"
            )
        ]
        result["top_miss_reasons"] = [
            dict(row) for row in conn.execute(
                "select reason, tag, count(*) as count from cache_miss_reasons "
                "group by reason, tag order by count desc limit 10"
            )
        ]
    finally:
        conn.close()

    try:
        import tool_cache  # type: ignore

        stats = tool_cache.stats(since_days=7, agent="claude")
        miss_reasons = tool_cache.miss_reason_stats(since_days=7)
        result["stats_7d"] = {
            "hits": stats.get("hits"),
            "misses": stats.get("misses"),
            "hit_rate": stats.get("hit_rate"),
            "invalidations": stats.get("invalidations"),
            "bytes_saved": stats.get("bytes_saved"),
        }
        result["miss_reasons_7d"] = miss_reasons.get("by_reason", {})
        result["miss_tags_7d"] = miss_reasons.get("by_tag", {})
    except (ImportError, AttributeError, sqlite3.Error, OSError) as exc:
        if os.environ.get("WIZARD_CLAUDE_DEBUG"):
            print(f"[claude_cli_wrapper] tool_cache stats unavailable: {exc!r}", file=sys.stderr)
    return result


def diagnose_tokens() -> dict[str, Any]:
    from claude_session_summary import summarize_transcript, transcript_for_session

    transcript = transcript_for_session()
    payload: dict[str, Any] = {"transcript": str(transcript) if transcript else None}
    if transcript is None:
        latest = _latest_sidecar()
        if latest and latest.exists():
            payload["sidecar"] = str(latest)
            payload["summary"] = json.loads(latest.read_text(encoding="utf-8"))
        return payload

    payload["summary"] = summarize_transcript(transcript)
    return payload


def diagnose_sessions() -> dict[str, Any]:
    root = _claude_home() / "wizard_sidecars" / "projects"
    summaries: list[dict[str, Any]] = []
    if root.is_dir():
        for path in sorted(root.rglob("latest.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:10]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError, UnicodeDecodeError, ValueError) as exc:
                if os.environ.get("WIZARD_CLAUDE_DEBUG"):
                    print(f"[claude_cli_wrapper] sidecar parse failed {path}: {exc!r}", file=sys.stderr)
                continue
            summaries.append({
                "path": str(path),
                "session_id": data.get("session_id"),
                "updated_at": data.get("updated_at"),
                "last_user_prompt": data.get("last_user_prompt"),
                "cache_read_ratio": data.get("cache_read_ratio"),
            })
    return {
        "summaries": summaries,
        "managed_terminals": managed_terminal.list_sessions("claude")[:10],
    }


def diagnose_routing(prompt: str) -> dict[str, Any]:
    current_cwd = os.getcwd()
    current_session_id = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("SESSION_ID") or ""
    hint = load_latest_route_hint(cwd=current_cwd, session_id=current_session_id)
    hint_valid, hint_status = hint_is_valid(hint, cwd=current_cwd, session_id=current_session_id, prompt=prompt)
    if hint_valid:
        settings = _settings_from_route(_route_from_hint(hint or {}), source="hook-hint", hint=hint, hint_status=hint_status)
    else:
        settings = choose_route_settings(prompt)
        settings["hint"] = hint or {}
        settings["hint_status"] = hint_status
    return _routing_payload(prompt, settings)


def diagnose_hints() -> dict[str, Any]:
    current_cwd = os.getcwd()
    current_session_id = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("SESSION_ID") or ""
    hint = load_latest_route_hint(cwd=current_cwd, session_id=current_session_id)
    valid, reason = hint_is_valid(hint, cwd=current_cwd, session_id=current_session_id)
    return {"hint": hint or {}, "valid": valid, "reason": reason}


def diagnose_skills(prompt: str = "") -> dict[str, Any]:
    current_cwd = os.getcwd()
    current_session_id = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("SESSION_ID") or ""
    hint = load_latest_skill_hint("claude", cwd=current_cwd, session_id=current_session_id)
    valid, reason = skill_hint_valid(hint, cwd=current_cwd, prompt=prompt)
    generated = build_skill_hint("claude", prompt, cwd=current_cwd, session_id=current_session_id, source="diagnostic") if prompt else None
    used_generated_hint = False
    if generated:
        save_skill_hint("claude", generated, cwd=current_cwd, session_id=current_session_id)
        hint = generated
        valid = True
        reason = "generated"
        used_generated_hint = True
    return {
        "hint": hint or {},
        "valid": valid,
        "reason": reason,
        "used_generated_hint": used_generated_hint,
        "generated_for_prompt": generated or {},
    }


def diagnose_chains() -> dict[str, Any]:
    current_cwd = os.getcwd()
    current_session_id = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("SESSION_ID") or ""
    return {"latest": load_latest_chain_packet(cwd=current_cwd, session_id=current_session_id) or {}}


def diagnose_task_families() -> dict[str, Any]:
    return {
        "families": task_family_store.list_families(provider="claude"),
        "eval_stats": task_family_store.family_eval_stats("claude"),
    }


def _handle_diag(args: list[str]) -> int:
    if len(args) < 2 or args[0] != "diag":
        return -1
    topic = args[1]
    if topic == "cache":
        print(json.dumps(diagnose_cache(), indent=2, ensure_ascii=False))
        return 0
    if topic == "tokens":
        print(json.dumps(diagnose_tokens(), indent=2, ensure_ascii=False))
        return 0
    if topic == "sessions":
        print(json.dumps(diagnose_sessions(), indent=2, ensure_ascii=False))
        return 0
    if topic == "routing":
        prompt = " ".join(args[2:]).strip()
        print(json.dumps(diagnose_routing(prompt), indent=2, ensure_ascii=False))
        return 0
    if topic == "hints":
        print(json.dumps(diagnose_hints(), indent=2, ensure_ascii=False))
        return 0
    if topic == "skills":
        prompt = " ".join(args[2:]).strip()
        print(json.dumps(diagnose_skills(prompt), indent=2, ensure_ascii=False))
        return 0
    if topic == "chains":
        print(json.dumps(diagnose_chains(), indent=2, ensure_ascii=False))
        return 0
    if topic == "task-families":
        print(json.dumps(diagnose_task_families(), indent=2, ensure_ascii=False))
        return 0
    raise SystemExit(f"unknown diagnostic topic: {topic}")


def _maybe_inject_preflight(args: list[str]) -> list[str]:
    """When the call uses --print/-p with a positional prompt, prepend an
    ``<orchestrator-preflight>`` block so the model receives discovery
    results (move_predictor + recall_memories) as part of the prompt
    itself — not as an advisory hook output, which UserPromptSubmit hooks
    can't supply in --print mode anyway. Idempotent: if the prompt
    already contains a preflight block, returns args unchanged.

    Bypass via env: WIZARD_PREFLIGHT_DISABLE=1 (or the existing
    WIZARD_CLAUDE_ROUTE_V2=0 kill-switch — same uninstall-style flag)."""
    if (os.environ.get("WIZARD_PREFLIGHT_DISABLE") or "").strip() in {"1", "true", "yes", "on"}:
        return args
    if (os.environ.get("WIZARD_CLAUDE_ROUTE_V2") or "").strip() == "0":
        return args
    if not args:
        return args
    # Find the --print/-p flag and the positional prompt that follows.
    prompt_idx = -1
    for i, arg in enumerate(args):
        if arg in {"--print", "-p"}:
            if i + 1 < len(args) and not args[i + 1].startswith("-"):
                prompt_idx = i + 1
                break
    if prompt_idx < 0:
        # No --print prompt detected — nothing to inject.
        return args
    prompt = args[prompt_idx]
    if not prompt.strip() or "<orchestrator-preflight>" in prompt:
        return args
    try:
        # Lazy-import the wrapper's discovery helper so this module stays
        # cheap on every claude.cmd invocation.
        sys.path.insert(0, str(_HERE.parent))
        from claude_print_with_preflight import build_preflight  # type: ignore
    except Exception:
        return args
    deadline = time.monotonic() + 2.0
    cwd = os.getcwd()
    try:
        block = build_preflight(cwd, prompt, deadline)
    except Exception:
        block = ""
    if not block:
        return args
    new_prompt = block + "\n\n" + prompt
    new_args = list(args)
    new_args[prompt_idx] = new_prompt
    sys.stderr.write(
        f"[claude_cli_wrapper] preflight injected: "
        f"+{len(block)} chars (prompt now {len(new_prompt)} chars total)\n"
    )
    return new_args


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    loop_present, loop_args, child_args = split_loop_modifier_args(raw_args)
    if loop_present:
        env_self_hosted = os.environ.get("WIZARD_LOOP_SELF_HOSTED", "").strip() in {"1", "true", "yes", "on"}
        current_session_id = (
            os.environ.get("CLAUDE_SESSION_ID")
            or os.environ.get("SESSION_ID")
            or os.environ.get("WIZARD_MANAGED_TERMINAL_SESSION_ID")
            or ""
        )
        marker_self_hosted = bool(current_session_id) and _is_loop_self_hosted(current_session_id)
        if env_self_hosted or marker_self_hosted:
            reason = (
                "WIZARD_LOOP_SELF_HOSTED=1" if env_self_hosted
                else f"marker file for session {current_session_id!r}"
            )
            print(
                f"[claude_cli_wrapper] refusing 'loop' modifier: {reason}. "
                "Recursive loop attachment would create infinite relaunch. "
                "Run 'python -m ai_wrappers.self_loop_attach --list' to inspect "
                "active self-hosted markers.",
                file=sys.stderr,
            )
            return 2
        loop_args = _ensure_claude_loop_defaults(loop_args)
        return _run_wrapper_loop(
            loop_args,
            child_args=child_args,
            command_name="claude",
        )
    profile, forwarded = _parse_args(raw_args)
    diag_status = _handle_diag(forwarded)
    if diag_status >= 0:
        return diag_status

    real_exe = resolve_real_claude_executable()
    final_args, env_updates = apply_profile(profile, forwarded)
    final_args, routing_payload = apply_routing(final_args, active_profile=profile)
    final_args = _maybe_inject_preflight(final_args)
    env = os.environ.copy()
    env.update(env_updates)
    if routing_payload is not None:
        env["WIZARD_CLAUDE_LAST_ROUTE"] = json.dumps(routing_payload, ensure_ascii=False)
    session = _register_managed_session(str(real_exe), final_args, env)
    managed_terminal.update_session(str(session["session_id"]), state="running")
    proc = subprocess.run([str(real_exe), *final_args], env=env)
    managed_terminal.update_session(
        str(session["session_id"]),
        state="exited",
        exit_code=int(proc.returncode),
    )
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
