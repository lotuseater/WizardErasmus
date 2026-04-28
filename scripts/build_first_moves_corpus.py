#!/usr/bin/env python3
"""Mine ~/.claude/projects/*.jsonl for the first user message and the first N
tool calls of every session, producing a corpus the move predictor consumes.

Outputs:
  data/first_moves_corpus.jsonl   one line per accepted session
  data/first_moves_index.json     per-project rankings (top read paths,
                                  top search patterns, intent distribution)

Filters out:
  - team-app role-prompts ("You are Fenrus", "You are worker", "Wizard Team App
    protocol:", "You are Wizard Erasmus, leading", supervisor notes, validator
    prompts, etc.) — these are scripted, not human, and pollute the baseline.
  - sessions with no recorded user message
  - sessions with fewer than 1 tool call (nothing to learn from)

Re-runnable. A manifest at data/first_moves_corpus.manifest.json tracks file
mtimes so the next run only touches new/changed transcripts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

DEFAULT_PROJECTS_DIR = Path.home() / ".claude" / "projects"
DEFAULT_CODEX_DIR = Path.home() / ".codex"
DEFAULT_OUT_DIR = Path(__file__).resolve().parent.parent / "data"

# Codex always prepends machine-generated preambles to the first user-role
# message: AGENTS.md text, an `<environment_context>` block, an IDE setup
# dump, and Codex's own title-generation prompt. Skip them when looking for
# the human prompt.
CODEX_USER_PREAMBLE_PREFIXES = (
    "# AGENTS.md instructions",
    "<environment_context>",
    "# Context from my IDE setup",
    "Generate a concise UI title",
    "<user_instructions>",
    "<rendering_recommendations>",
)

# Cheap file-path extractor for Codex `shell_command` arguments. Codex shells
# out for reads (`Get-Content`, `cat`, `type`); the filename is the first
# non-flag word after the verb.
CODEX_READ_VERBS = re.compile(
    r"\b(?:Get-Content|cat|type|less|head|tail|Get-Item|Read-Item|sed|awk)\b"
    r"\s+(?:[\w\-./\\:]+(?:\s+))*?(?P<path>[A-Za-z]:[\\/][\w\\/.\-]+|/[\w/.\-]+|[\w\-./\\]+\.\w+)",
    re.IGNORECASE,
)

# Drop sessions whose first user prompt opens like a Wizard Team App role
# prompt; those are machine-generated and would dominate the baseline.
ROLE_PROMPT_REGEX = re.compile(
    r"^(?:\s*<<[^>]+>>\s*)?(?:"
    r"You are (?:Fenrus|Wizard Erasmus|worker|the Wizard|the team)"
    r"|Wizard Team App protocol"
    r"|Supervisor correction"
    r"|Peer supervision note"
    r"|You are a sharp co-director"
    r"|Validate the final result"
    r"|Reviewing worker"
    r"|You are Fenrus,"
    r")",
    re.IGNORECASE | re.DOTALL,
)

MAX_TOOL_CALLS = 10
MAX_FIRST_MSG_CHARS = 4000  # store at most this many chars for keyword routing


def _strip_role_block(text: str) -> str:
    """Strip leading <<role>> markers used by the team app."""
    return re.sub(r"^\s*<<[^>]+>>\s*", "", text or "")


def _normalize_user_text(content: Any) -> str | None:
    """Extract plain text from a user message's `content` field.
    Returns None if this looks like a tool_result echo (not a real prompt)."""
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, list):
        # If any block is tool_result, this is a tool echo (skip).
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                t = block.get("text") or ""
                if t:
                    parts.append(t)
        joined = "\n".join(parts).strip()
        return joined or None
    return None


def _summarize_tool_input(tool_name: str, tool_input: dict) -> dict:
    """Keep a small, deterministic projection of the tool input for stats.
    Avoids storing arbitrary user data; only fields we'll aggregate on."""
    out: dict[str, Any] = {}
    if tool_name == "Read":
        out["file_path"] = tool_input.get("file_path")
    elif tool_name in ("Grep", "Glob"):
        out["pattern"] = tool_input.get("pattern")
        if tool_input.get("path"):
            out["path"] = tool_input.get("path")
    elif tool_name == "Bash":
        cmd = (tool_input.get("command") or "").strip()
        # First token only (e.g. "git", "ctest", "ls") to avoid leaking args.
        first = cmd.split(None, 1)[0] if cmd else ""
        out["cmd_head"] = first[:32]
    elif tool_name == "Agent":
        out["subagent_type"] = tool_input.get("subagent_type")
        desc = tool_input.get("description") or ""
        out["description"] = desc[:80]
    elif tool_name.startswith("mcp__"):
        # Just keep the tool name itself as the signal; no payload.
        out["mcp"] = True
    elif tool_name == "Write" or tool_name == "Edit":
        out["file_path"] = tool_input.get("file_path")
    return out


def _iter_session_events(jsonl_path: Path) -> Iterable[dict]:
    try:
        fh = jsonl_path.open("r", encoding="utf-8", errors="replace")
    except Exception:
        return
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except Exception:
                continue


def _extract_session(jsonl_path: Path) -> dict | None:
    """Reduce one transcript to {session_id, project_root, first_user_text,
    git_branch, started_at, tool_calls[]}. Returns None on quality reject."""
    first_user_text: str | None = None
    cwd: str | None = None
    git_branch: str | None = None
    started_at: str | None = None
    tool_calls: list[dict] = []

    for event in _iter_session_events(jsonl_path):
        etype = event.get("type")
        if etype == "user" and first_user_text is None:
            msg = event.get("message") or {}
            text = _normalize_user_text(msg.get("content"))
            if text:
                first_user_text = _strip_role_block(text)[:MAX_FIRST_MSG_CHARS]
                cwd = event.get("cwd") or cwd
                git_branch = event.get("gitBranch") or git_branch
                started_at = event.get("timestamp") or started_at
        elif etype == "assistant":
            msg = event.get("message") or {}
            content = msg.get("content") or []
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") != "tool_use":
                    continue
                tool_name = block.get("name") or ""
                tool_input = block.get("input") or {}
                if not isinstance(tool_input, dict):
                    tool_input = {}
                tool_calls.append({
                    "name": tool_name,
                    "input": _summarize_tool_input(tool_name, tool_input),
                })
                if len(tool_calls) >= MAX_TOOL_CALLS:
                    break
            if len(tool_calls) >= MAX_TOOL_CALLS:
                # Keep iterating only if first_user_text not yet found.
                if first_user_text is not None:
                    break

    if not first_user_text or not tool_calls:
        return None
    if ROLE_PROMPT_REGEX.search(first_user_text):
        return None

    session_id = jsonl_path.stem
    return {
        "session_id": session_id,
        "project_root": cwd,
        "git_branch": git_branch,
        "started_at": started_at,
        "first_user_text": first_user_text,
        "first_user_text_sha256": hashlib.sha256(first_user_text.encode("utf-8")).hexdigest(),
        "tool_calls": tool_calls,
        "source_file": str(jsonl_path),
    }


def _normalize_project_root(p: str | None) -> str | None:
    if not p:
        return None
    try:
        return os.path.normcase(os.path.normpath(p))
    except Exception:
        return p


def _is_codex_preamble(text: str) -> bool:
    """True iff the user-role text is a machine-generated Codex preamble."""
    if not text:
        return True
    head = text.lstrip()[:200]
    return any(head.startswith(p) for p in CODEX_USER_PREAMBLE_PREFIXES)


def _extract_codex_shell_path(args_str: str) -> str | None:
    """Pull the first plausible file path out of a Codex shell_command's
    `arguments` JSON string. Returns None when no read verb / path is found."""
    if not args_str:
        return None
    try:
        args = json.loads(args_str)
    except Exception:
        return None
    cmd = ""
    if isinstance(args, dict):
        cmd = str(args.get("command") or args.get("cmd") or "")
    elif isinstance(args, list) and args and isinstance(args[0], str):
        cmd = " ".join(str(x) for x in args)
    elif isinstance(args, str):
        cmd = args
    if not cmd:
        return None
    m = CODEX_READ_VERBS.search(cmd)
    if not m:
        return None
    return m.group("path")


def _summarize_codex_function_call(name: str, arguments: str) -> dict:
    """Project a Codex function_call to the same shape as the Claude side."""
    out: dict[str, Any] = {}
    if name == "shell_command" or name == "shell":
        path = _extract_codex_shell_path(arguments)
        if path:
            out["file_path"] = path
        else:
            out["cmd_head"] = (arguments or "")[:32]
    else:
        out["function"] = name
    return out


def _extract_codex_session(jsonl_path: Path) -> dict | None:
    """Codex variant of `_extract_session`. Walks rollout JSONL, skips
    Codex's machine-generated user preambles, and emits the same record
    shape as the Claude path with `source_agent: "codex"`."""
    cwd: str | None = None
    git_branch: str | None = None
    started_at: str | None = None
    first_user_text: str | None = None
    tool_calls: list[dict] = []

    for event in _iter_session_events(jsonl_path):
        etype = event.get("type")
        if etype == "session_meta":
            payload = event.get("payload") or {}
            cwd = cwd or payload.get("cwd")
            git_info = payload.get("git") or {}
            git_branch = git_branch or git_info.get("branch")
            started_at = started_at or payload.get("timestamp")
        elif etype == "response_item":
            payload = event.get("payload") or {}
            ptype = payload.get("type")
            if ptype == "message" and first_user_text is None:
                if payload.get("role") != "user":
                    continue
                content = payload.get("content") or []
                for blk in content:
                    if not isinstance(blk, dict):
                        continue
                    if blk.get("type") not in ("input_text", "output_text"):
                        continue
                    text = blk.get("text") or ""
                    if _is_codex_preamble(text):
                        continue
                    first_user_text = text[:MAX_FIRST_MSG_CHARS]
                    break
            elif ptype in ("function_call", "shell_call"):
                if len(tool_calls) >= MAX_TOOL_CALLS:
                    continue
                name = payload.get("name") or ptype
                arguments = payload.get("arguments")
                if not isinstance(arguments, str):
                    try:
                        arguments = json.dumps(arguments) if arguments else ""
                    except Exception:
                        arguments = ""
                tool_calls.append({
                    "name": "Read" if (
                        name in ("shell_command", "shell")
                        and _extract_codex_shell_path(arguments)
                    ) else name,
                    "input": _summarize_codex_function_call(name, arguments),
                })

    if not first_user_text or not tool_calls:
        return None
    if ROLE_PROMPT_REGEX.search(first_user_text):
        return None

    session_id = jsonl_path.stem
    return {
        "session_id": session_id,
        "project_root": cwd,
        "git_branch": git_branch,
        "started_at": started_at,
        "first_user_text": first_user_text,
        "first_user_text_sha256": hashlib.sha256(first_user_text.encode("utf-8")).hexdigest(),
        "tool_calls": tool_calls,
        "source_file": str(jsonl_path),
        "source_agent": "codex",
    }


def _build_cooccurrence(corpus: list[dict], top_k_per_path: int = 5) -> dict:
    """For each Read path, find paths that co-occur in the same session's
    first-10 tool calls. Returns {path: [{partner, count}, ...]}.

    Borrowed from Cognos's `neighbor_support` retrieval signal: when the
    predictor surfaces path A, A's top co-occurring partners get a confidence
    boost so the predictor can offer the second-most-relevant file without
    waiting for the corpus baseline to surface it independently.
    """
    pair_counts: dict[tuple[str, str], int] = defaultdict(int)
    for entry in corpus:
        proj = _normalize_project_root(entry.get("project_root"))
        if not proj:
            continue
        reads = []
        for c in (entry.get("tool_calls") or []):
            if c.get("name") != "Read":
                continue
            fp = (c.get("input") or {}).get("file_path")
            if fp:
                reads.append(_normalize_project_root(fp) or fp)
        # Unique within the session — co-reading the same file twice doesn't
        # mean it's a stronger neighbor of anything.
        unique = list(dict.fromkeys(reads))
        for i, a in enumerate(unique):
            for b in unique[i + 1:]:
                key = (a, b) if a < b else (b, a)
                pair_counts[key] += 1
    # Invert into per-path top partners.
    by_path: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for (a, b), n in pair_counts.items():
        by_path[a].append((b, n))
        by_path[b].append((a, n))
    return {
        path: [
            {"partner": p, "count": c}
            for p, c in sorted(partners, key=lambda x: -x[1])[:top_k_per_path]
        ]
        for path, partners in by_path.items()
    }


def _build_index(corpus: list[dict]) -> dict:
    """Aggregate per-project rankings + global keyword stats."""
    per_project_reads: dict[str, Counter] = defaultdict(Counter)
    per_project_session_count: Counter = Counter()
    per_project_tool_kinds: dict[str, Counter] = defaultdict(Counter)
    global_first_tool: Counter = Counter()
    global_tool_kinds: Counter = Counter()
    intent_keyword_to_tool: dict[str, Counter] = defaultdict(Counter)

    intent_keywords = {
        "study": "explore",
        "review": "review",
        "fix": "fix",
        "bug": "fix",
        "error": "fix",
        "commit": "commit",
        "implement": "implement",
        "add": "implement",
        "refactor": "refactor",
        "test": "test",
        "explain": "explain",
        "audit": "audit",
        "research": "research",
    }

    for entry in corpus:
        proj = _normalize_project_root(entry.get("project_root"))
        if not proj:
            continue
        per_project_session_count[proj] += 1
        first_text_lower = (entry.get("first_user_text") or "").lower()
        intents = sorted({
            tag for kw, tag in intent_keywords.items() if kw in first_text_lower
        })
        for i, call in enumerate(entry.get("tool_calls") or []):
            name = call.get("name") or ""
            inp = call.get("input") or {}
            global_tool_kinds[name] += 1
            per_project_tool_kinds[proj][name] += 1
            if i == 0:
                global_first_tool[name] += 1
            if name == "Read":
                fp = inp.get("file_path")
                if fp:
                    per_project_reads[proj][_normalize_project_root(fp) or fp] += 1
            for intent in intents:
                intent_keyword_to_tool[intent][name] += 1

    top_reads_per_project = {
        proj: [
            {"path": p, "count": c, "frequency": c / per_project_session_count[proj]}
            for p, c in cnt.most_common(20)
        ]
        for proj, cnt in per_project_reads.items()
    }

    return {
        "generated_at": int(time.time()),
        "session_count": len(corpus),
        "project_count": len(per_project_session_count),
        "per_project_session_count": dict(per_project_session_count),
        "top_reads_per_project": top_reads_per_project,
        "per_project_tool_kinds": {
            proj: dict(cnt.most_common(20))
            for proj, cnt in per_project_tool_kinds.items()
        },
        "global_first_tool": dict(global_first_tool.most_common(20)),
        "global_tool_kinds": dict(global_tool_kinds.most_common(30)),
        "intent_keyword_to_tool": {
            intent: dict(cnt.most_common(10))
            for intent, cnt in intent_keyword_to_tool.items()
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--projects-dir", type=Path, default=DEFAULT_PROJECTS_DIR,
                        help="Claude Code transcripts root (~/.claude/projects)")
    parser.add_argument("--codex-dir", type=Path, default=DEFAULT_CODEX_DIR,
                        help="Codex transcripts root (~/.codex)")
    parser.add_argument("--no-codex", action="store_true",
                        help="skip Codex transcripts even if --codex-dir exists")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--limit", type=int, default=0,
                        help="optional cap on number of transcripts processed (debugging)")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if not args.projects_dir.is_dir():
        print(f"projects dir not found: {args.projects_dir}", file=sys.stderr)
        return 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    corpus_path = args.out_dir / "first_moves_corpus.jsonl"
    index_path = args.out_dir / "first_moves_index.json"
    cooccur_path = args.out_dir / "first_moves_cooccurrence.json"
    manifest_path = args.out_dir / "first_moves_corpus.manifest.json"

    # Build (path, extractor, label) work items so the same loop handles both.
    work: list[tuple[Path, Any, str]] = []
    for f in sorted(args.projects_dir.rglob("*.jsonl")):
        work.append((f, _extract_session, "claude"))
    if not args.no_codex and args.codex_dir.is_dir():
        for sub in ("sessions", "archived_sessions"):
            sub_dir = args.codex_dir / sub
            if sub_dir.is_dir():
                for f in sorted(sub_dir.rglob("*.jsonl")):
                    work.append((f, _extract_codex_session, "codex"))

    if args.limit:
        work = work[: args.limit]

    accepted: list[dict] = []
    rejected = 0
    parse_errors = 0
    by_agent = {"claude": 0, "codex": 0}
    for i, (f, extractor, label) in enumerate(work):
        try:
            entry = extractor(f)
        except Exception:
            parse_errors += 1
            continue
        if entry is None:
            rejected += 1
            continue
        entry.setdefault("source_agent", label)
        accepted.append(entry)
        by_agent[label] = by_agent.get(label, 0) + 1
        if not args.quiet and (i + 1) % 500 == 0:
            print(f"... processed {i+1}/{len(work)} ({len(accepted)} accepted)", file=sys.stderr)
    files = work  # for downstream manifest fields below

    with corpus_path.open("w", encoding="utf-8") as out:
        for entry in accepted:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")

    index = _build_index(accepted)
    with index_path.open("w", encoding="utf-8") as out:
        json.dump(index, out, indent=2, ensure_ascii=False)

    cooccur = _build_cooccurrence(accepted)
    with cooccur_path.open("w", encoding="utf-8") as out:
        json.dump(cooccur, out, indent=2, ensure_ascii=False)

    manifest = {
        "generated_at": int(time.time()),
        "transcripts_seen": len(files),
        "accepted": len(accepted),
        "accepted_by_agent": by_agent,
        "rejected_role_prompts": rejected,
        "parse_errors": parse_errors,
        "projects_dir": str(args.projects_dir),
        "codex_dir": str(args.codex_dir) if (
            not args.no_codex and args.codex_dir.is_dir()
        ) else None,
    }
    with manifest_path.open("w", encoding="utf-8") as out:
        json.dump(manifest, out, indent=2)

    if not args.quiet:
        print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
