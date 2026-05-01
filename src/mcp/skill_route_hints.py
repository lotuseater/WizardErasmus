#!/usr/bin/env python3
"""Skill recommendation sidecars for Codex and Claude wrappers/hooks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any


SKILL_FAMILIES: tuple[dict[str, Any], ...] = (
    # Phase G additions (2026-04-25). Each carries an optional `flag` env-var
    # name; classify_skill_prompt skips that family unless the env var is "1".
    # This lets us land Skill files + recommendations without activating them.
    {
        "skill": "summarize-diff",
        "class": "standard",
        "aliases": ("summarize diff", "summarize the diff", "what changed", "what did i change", "describe my edits", "recap diff", "diff summary", "what's in the diff"),
        "flag": "WIZARD_TOKEN_G_SUMMARIZE_DIFF_SKILL",
    },
    {
        "skill": "test-failure-triage",
        "class": "standard",
        "aliases": ("triage", "test failure", "test failed", "why did this fail", "what broke", "failed test", "build failed"),
        "flag": "WIZARD_TOKEN_G_TEST_TRIAGE_SKILL",
    },
    {
        "skill": "verified-commit",
        "class": "standard",
        "aliases": ("verified commit", "ship it", "commit this", "verify and commit", "build test commit"),
        "flag": "WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL",
    },
    {
        "skill": "repo-triage",
        "class": "standard",
        "aliases": ("repo", "inspect", "find files", "likely files", "entrypoints", "ground"),
    },
    {
        "skill": "large-file-slicing",
        "class": "standard",
        "aliases": (
            "large file",
            "big file",
            "split file",
            "slice file",
            "slicing planner",
            "mechanical slicing",
            "extract methods",
            "refactor large",
            "cpp split",
            "python split",
        ),
    },
    {
        "skill": "debug-investigation",
        "class": "deep",
        "aliases": ("debug", "failure", "error", "root cause", "broken", "crash", "flaky"),
    },
    {
        "skill": "verified-delivery",
        "class": "standard",
        "aliases": ("verify", "test", "fix till works", "commit", "push", "end-to-end"),
    },
    {
        "skill": "recent-commit-audit",
        "class": "deep",
        "aliases": ("recent commits", "previous commits", "review commits", "commit audit", "recent changes"),
    },
    {
        "skill": "review-to-findings",
        "class": "deep",
        "aliases": ("review", "code review", "review changes", "review findings", "findings"),
    },
    {
        "skill": "cache-telemetry-audit",
        "class": "standard",
        "aliases": ("cache", "token saving", "tokens", "hit rate", "misses", "cache telemetry"),
    },
    {
        "skill": "conversation-forensics",
        "class": "standard",
        "aliases": ("old conversations", "older talks", "history", "repeated tasks", "conversation"),
    },
    {
        "skill": "rollout-operator",
        "class": "standard",
        "aliases": (
            "hook pack",
            "settings sync",
            "wrapper",
            "rollout",
            "launcher",
            "sync claude",
            "terminal control",
            "terminal session",
            "managed terminal",
            "wrapper hooks",
            "claude hooks",
            "codex wrapper",
            "claude wrapper",
            "dab terminal",
        ),
    },
    {
        "skill": "research-to-md",
        "class": "standard",
        "aliases": ("markdown", "research doc", "document findings", "write note", "save md"),
    },
)

LOW_SIGNAL = {"a", "an", "and", "do", "for", "in", "it", "me", "my", "now", "of", "on", "please", "the", "this", "to", "with", "you"}


def _home_for(provider: str) -> Path:
    normalized = provider.strip().lower()
    if normalized == "claude":
        return Path(os.environ.get("CLAUDE_HOME") or (Path.home() / ".claude")).expanduser()
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser()


def _encode_cwd(cwd: str) -> str:
    normalized = (cwd or "").replace("\\", "/").rstrip("/")
    if len(normalized) >= 2 and normalized[1] == ":":
        drive = normalized[0].lower()
        rest = normalized[2:].lstrip("/")
        return f"{drive}--{rest.replace('/', '-').replace('_', '-')}" if rest else f"{drive}--"
    return normalized.lstrip("/").replace("/", "-").replace("_", "-") or "unknown-project"


def _tokenize(text: str) -> set[str]:
    normalized = re.sub(r"[^\w\s'-]+", " ", (text or "").lower())
    tokens = {token for token in re.findall(r"[a-z0-9']+", normalized) if token not in LOW_SIGNAL}
    return tokens


def _prompt_hash(prompt: str) -> str:
    return hashlib.sha1((prompt or "").strip().encode("utf-8", errors="ignore")).hexdigest()


def _phrase_in_prompt(alias: str, prompt_lower: str) -> bool:
    alias_text = str(alias or "").strip().lower()
    if not alias_text:
        return False
    pattern = rf"(?<!\w){re.escape(alias_text)}(?!\w)"
    return re.search(pattern, prompt_lower) is not None


def classify_skill_prompt(prompt: str) -> dict[str, Any]:
    prompt_tokens = _tokenize(prompt)
    prompt_lower = (prompt or "").lower()
    best: dict[str, Any] = {
        "skill": "",
        "class": "standard",
        "confidence": 0.0,
        "match_kind": "fallback",
        "reasons": ["no-skill-match"],
    }
    for family in SKILL_FAMILIES:
        # Phase G: families with a `flag` are skipped unless the gate is on.
        flag_name = family.get("flag")
        if flag_name and (os.environ.get(flag_name) or "").strip() != "1":
            continue
        alias_tokens: set[str] = set()
        phrase_score = 0.0
        phrase = ""
        for alias in family["aliases"]:
            alias_text = str(alias).lower()
            alias_tokens.update(_tokenize(alias_text))
            if _phrase_in_prompt(alias_text, prompt_lower):
                phrase_score = max(phrase_score, 0.9 if " " in alias_text else 0.72)
                phrase = alias_text
        lexical = 0.0
        if alias_tokens and prompt_tokens:
            lexical = len(alias_tokens & prompt_tokens) / len(alias_tokens | prompt_tokens)
        # Prefer families that match both a direct phrase and surrounding terms.
        # This avoids generic verbs like "inspect" beating "cache misses".
        score = min(1.0, max(phrase_score, lexical) + min(lexical, 0.2))
        if score > float(best["confidence"]):
            reasons = []
            if phrase_score:
                reasons.append(f"phrase={phrase}")
            if lexical:
                reasons.append(f"lexical={lexical:.2f}")
            best = {
                "skill": str(family["skill"]),
                "class": str(family["class"]),
                "confidence": round(score, 4),
                "match_kind": "phrase" if phrase_score >= lexical else "lexical",
                "reasons": reasons or ["skill-match"],
            }
    if float(best["confidence"]) < 0.18:
        return {
            "skill": "",
            "class": "standard",
            "confidence": 0.0,
            "match_kind": "fallback",
            "reasons": ["no-skill-match"],
        }
    return best


def _hint_root(provider: str) -> Path:
    root = _home_for(provider) / "wizard_sidecars" / "skill_hints"
    root.mkdir(parents=True, exist_ok=True)
    return root


def skill_hint_paths(provider: str, *, cwd: str = "", session_id: str = "") -> dict[str, Path]:
    root = _hint_root(provider)
    paths = {"global": root / "latest.json"}
    if session_id:
        safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in session_id)[:120]
        paths["session"] = root / "sessions" / f"{safe}.json"
    if cwd:
        paths["project"] = root / "projects" / _encode_cwd(cwd) / "latest.json"
    return paths


def save_skill_hint(provider: str, payload: dict[str, Any], *, cwd: str = "", session_id: str = "") -> dict[str, str]:
    now = time.time()
    normalized = dict(payload)
    normalized["provider"] = provider
    normalized["created_at"] = float(normalized.get("created_at") or now)
    normalized["expires_at"] = float(normalized.get("expires_at") or (normalized["created_at"] + 300))
    if cwd:
        normalized["cwd"] = cwd
        normalized["project_key"] = _encode_cwd(cwd)
    if session_id:
        normalized["session_id"] = session_id
    written = {}
    try:
        paths = skill_hint_paths(provider, cwd=cwd, session_id=session_id)
    except OSError:
        return written
    for key, path in paths.items():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(normalized, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError:
            continue
        written[key] = str(path)
    return written


def build_skill_hint(provider: str, prompt: str, *, cwd: str = "", session_id: str = "", source: str = "wrapper") -> dict[str, Any] | None:
    match = classify_skill_prompt(prompt)
    if not match.get("skill") or float(match.get("confidence") or 0.0) < 0.55:
        return None
    return {
        "source": source,
        "provider": provider,
        "prompt_hash": _prompt_hash(prompt),
        "skill_candidate": str(match["skill"]),
        "suggested_class": str(match["class"]),
        "confidence": float(match["confidence"]),
        "match_kind": str(match["match_kind"]),
        "reason_codes": list(match.get("reasons") or []),
    }


def load_latest_skill_hint(provider: str, *, cwd: str = "", session_id: str = "") -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []
    for path in skill_hint_paths(provider, cwd=cwd, session_id=session_id).values():
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(payload, dict):
            payload["_path"] = str(path)
            candidates.append(payload)
    if not candidates:
        return None
    return max(candidates, key=lambda item: float(item.get("created_at") or 0.0))


def skill_hint_valid(payload: dict[str, Any] | None, *, cwd: str = "", prompt: str = "") -> tuple[bool, str]:
    if not isinstance(payload, dict):
        return False, "missing"
    if float(payload.get("expires_at") or 0.0) < time.time():
        return False, "expired"
    if cwd and payload.get("cwd"):
        if os.path.normcase(os.path.abspath(str(payload["cwd"]))) != os.path.normcase(os.path.abspath(cwd)):
            return False, "cwd-mismatch"
    if prompt and payload.get("prompt_hash") and payload["prompt_hash"] != _prompt_hash(prompt):
        return False, "prompt-mismatch"
    if float(payload.get("confidence") or 0.0) < 0.55:
        return False, "low-confidence"
    return True, "ok"
