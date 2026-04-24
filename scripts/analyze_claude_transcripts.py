#!/usr/bin/env python3
"""Aggregate Claude Code transcript token usage by task family.

Walks every JSONL under ``~/.claude/projects/**`` and emits a ranked markdown
report of repetitive task families with their total input/output/cache token
costs. Classification uses the same regex families already shipped in
``src/mcp/claude_cli_wrapper.py`` so the stats align with the live router.

This script is intentionally offline and zero-dep: stdlib only, no embeddings,
no network. Designed to run in <60s over a ~30 MB archive.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


DEFAULT_ARCHIVE = Path(os.path.expanduser("~")) / ".claude" / "projects"


# --- Family classification ---------------------------------------------------
# Keep in sync with src/mcp/claude_cli_wrapper.py:29-46 and task_family_store.py.
# Order matters: earlier patterns win.

# Team-App orchestrator prompts are long, templated, machine-injected instructions
# addressed to worker instances. They dwarf real user prompts in volume and need
# their own bucket — otherwise keyword hits deep in the template (e.g. "do not commit")
# misclassify them.
ORCHESTRATOR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*You\s+are\s+(?:Wizard\s+Erasmus|Fenrus|Erana|a\s+worker|worker-\d)", re.IGNORECASE),
    re.compile(r"^\s*(?:Peer\s+supervision\s+note|Fenrus\s+reviewed|Team\s+App\s+could\s+not)", re.IGNORECASE),
    re.compile(r"\bWORKER_COUNT:\s*<\d", re.IGNORECASE),
    re.compile(r"\bsub-?workers?\s+you\s+(?:spawn|launch|create)", re.IGNORECASE),
)

FAMILY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("commit_message",        re.compile(r"\bcommit(?:\s+message|\s+this)?\b", re.IGNORECASE)),
    ("push_branch",           re.compile(r"\b(?:push|git\s+push)\b", re.IGNORECASE)),
    ("summarize_extract",     re.compile(r"\b(?:summari[sz]e|condense|tl;?dr|extract|rank|draft|rewrite)\b", re.IGNORECASE)),
    ("classify_tag",          re.compile(r"\b(?:classify|categori[sz]e|label|tag)\b", re.IGNORECASE)),
    ("diff_status",           re.compile(r"\b(?:diff|git\s+status|status\s+of|what\s+changed)\b", re.IGNORECASE)),
    ("test_output_triage",    re.compile(r"\b(?:test(?:\s+output|\s+failure)?|pytest|ctest|failing|red)\b", re.IGNORECASE)),
    ("build_output_triage",   re.compile(r"\b(?:build\s+output|compile|cmake|ninja|msbuild|link(?:er)?)\b", re.IGNORECASE)),
    ("error_diagnosis",       re.compile(r"\b(?:error|exception|traceback|stack\s*trace|crash|segfault)\b", re.IGNORECASE)),
    ("continuation",          re.compile(r"^\s*(?:please\s+)?(?:go\s+on|continue|proceed|keep\s+going|next)\b", re.IGNORECASE)),
    ("verification",          re.compile(r"\b(?:verify|check|confirm|validate)\b", re.IGNORECASE)),
    ("architecture_design",   re.compile(r"\b(?:architecture|design|refactor|restructure)\b", re.IGNORECASE)),
    ("debug_root_cause",      re.compile(r"\b(?:debug|root\s+cause|why\s+does|why\s+did|bug|stuck)\b", re.IGNORECASE)),
    ("explain_code",          re.compile(r"\b(?:explain|walk\s+(?:me\s+)?through|describe\s+(?:how|what|why))\b", re.IGNORECASE)),
    ("search_lookup",         re.compile(r"\b(?:find|search|grep|where\s+is|look\s+for|locate)\b", re.IGNORECASE)),
    ("read_inspect",          re.compile(r"\b(?:read|open|show|cat|print)\s+(?:the\s+)?(?:file|code|config)\b", re.IGNORECASE)),
    ("plan_propose",          re.compile(r"\b(?:plan|propose|outline|roadmap|strategy)\b", re.IGNORECASE)),
    ("implement_write",       re.compile(r"\b(?:implement|write|create|add|build|make|improve|enhance|polish|update|draw|render|generate)\b", re.IGNORECASE)),
    ("fix_repair",            re.compile(r"\b(?:fix|repair|resolve|patch|correct)\b", re.IGNORECASE)),
)


def classify_prompt(text: str) -> str:
    """Return family name, or 'unclassified' when no pattern hits.

    Classification looks at the first 400 characters of the prompt only — later
    keyword hits inside long templated bodies are unreliable signals of intent.
    """
    if not text:
        return "empty"
    stripped = text.strip()
    for pattern in ORCHESTRATOR_PATTERNS:
        if pattern.search(stripped[:500]):
            return "team_app_orchestration"
    head = stripped[:400]
    for family, pattern in FAMILY_PATTERNS:
        if pattern.search(head):
            return family
    return "unclassified"


# --- JSONL parsing ----------------------------------------------------------

@dataclass
class TurnRecord:
    family: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    session_id: str
    project_slug: str
    prompt_excerpt: str


@dataclass
class FamilyAgg:
    turns: int = 0
    sessions: set[str] = field(default_factory=set)
    total_input: int = 0
    total_output: int = 0
    total_cache_read: int = 0
    total_cache_creation: int = 0
    model_counter: Counter[str] = field(default_factory=Counter)
    example_prompts: list[str] = field(default_factory=list)

    @property
    def uncached_input(self) -> int:
        # Claude's input_tokens already excludes cache hits; cache_read is separate.
        return self.total_input

    @property
    def total_observed(self) -> int:
        return self.total_input + self.total_output


def _content_to_text(content: Any) -> str:
    """Flatten a message.content field (list of blocks or string) to plain text."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict):
            if block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif block.get("type") == "tool_result":
                # Skip tool_result content — too bulky and often just pasted file text.
                continue
        elif isinstance(block, str):
            parts.append(block)
    return " ".join(parts).strip()


def iter_transcript_turns(jsonl_path: Path) -> Iterable[TurnRecord]:
    """Yield one TurnRecord per assistant line that has usage data."""
    try:
        handle = jsonl_path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return
    with handle:
        lines = handle.readlines()

    # Index every turn by uuid: (type, parentUuid, user_text_if_user)
    by_uuid: dict[str, tuple[str, str, str]] = {}
    session_slug = ""
    project_dir = ""
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        if not session_slug:
            slug = payload.get("slug")
            if isinstance(slug, str):
                session_slug = slug
            cwd = payload.get("cwd")
            if isinstance(cwd, str):
                project_dir = cwd
        uuid = str(payload.get("uuid") or "")
        if not uuid:
            continue
        ptype = str(payload.get("type") or "")
        parent = str(payload.get("parentUuid") or "")
        user_text = ""
        if ptype == "user":
            message = payload.get("message") or {}
            if isinstance(message, dict):
                user_text = _content_to_text(message.get("content"))
        by_uuid[uuid] = (ptype, parent, user_text)

    def _resolve_user_prompt(start_parent: str) -> str:
        """Walk parent chain until we find a user turn with genuine text.

        Long tool-use chains can stack hundreds of assistant+tool_result turns
        between the initial user prompt and a deep assistant response. The cap
        is intentionally generous.
        """
        current = start_parent
        visited: set[str] = set()
        while current and current not in visited:
            visited.add(current)
            entry = by_uuid.get(current)
            if entry is None:
                break
            ptype, parent, user_text = entry
            if ptype == "user" and user_text:
                return user_text
            current = parent
        return ""

    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        if payload.get("type") != "assistant":
            continue
        message = payload.get("message")
        if not isinstance(message, dict):
            continue
        usage = message.get("usage")
        if not isinstance(usage, dict):
            continue
        model = str(message.get("model") or "unknown")
        # Skip synthetic / meta turns that don't represent a real model call.
        if model in {"<synthetic>", "synthetic", ""}:
            continue
        input_tokens = int(usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or 0)
        cache_read = int(usage.get("cache_read_input_tokens") or 0)
        cache_creation = int(usage.get("cache_creation_input_tokens") or 0)
        parent_uuid = str(payload.get("parentUuid") or "")
        user_text = _resolve_user_prompt(parent_uuid)
        family = classify_prompt(user_text)
        session_id = str(payload.get("sessionId") or "")
        yield TurnRecord(
            family=family,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read,
            cache_creation_tokens=cache_creation,
            session_id=session_id,
            project_slug=session_slug or Path(project_dir).name,
            prompt_excerpt=user_text[:200].replace("\n", " "),
        )


# --- Aggregation & rendering ------------------------------------------------

def aggregate(archive_root: Path, limit_files: int | None = None) -> tuple[dict[str, FamilyAgg], dict[str, int]]:
    families: dict[str, FamilyAgg] = defaultdict(FamilyAgg)
    totals = Counter()
    files_seen = 0
    turns_seen = 0
    for jsonl_path in archive_root.rglob("*.jsonl"):
        if limit_files is not None and files_seen >= limit_files:
            break
        files_seen += 1
        for turn in iter_transcript_turns(jsonl_path):
            turns_seen += 1
            agg = families[turn.family]
            agg.turns += 1
            if turn.session_id:
                agg.sessions.add(turn.session_id)
            agg.total_input += turn.input_tokens
            agg.total_output += turn.output_tokens
            agg.total_cache_read += turn.cache_read_tokens
            agg.total_cache_creation += turn.cache_creation_tokens
            agg.model_counter[turn.model] += 1
            if turn.prompt_excerpt and len(agg.example_prompts) < 3:
                if turn.prompt_excerpt not in agg.example_prompts:
                    agg.example_prompts.append(turn.prompt_excerpt)
            totals["input_tokens"] += turn.input_tokens
            totals["output_tokens"] += turn.output_tokens
            totals["cache_read_tokens"] += turn.cache_read_tokens
            totals["cache_creation_tokens"] += turn.cache_creation_tokens
    totals["files_seen"] = files_seen
    totals["turns_seen"] = turns_seen
    return families, totals


def _fmt(n: int) -> str:
    return f"{n:,}"


def render_markdown(families: dict[str, FamilyAgg], totals: dict[str, int]) -> str:
    grand_total_tokens = totals["input_tokens"] + totals["output_tokens"]
    rows_sorted = sorted(
        families.items(),
        key=lambda item: item[1].total_observed,
        reverse=True,
    )

    lines: list[str] = []
    lines.append("# Claude repetitive task families — token spend audit")
    lines.append("")
    lines.append("_Dated 2026-04-24. Generated by `scripts/analyze_claude_transcripts.py` from the local transcript archive under `~/.claude/projects/`. Offline, stdlib-only aggregation._")
    lines.append("")
    lines.append("## Headline numbers")
    lines.append("")
    lines.append(f"- Files scanned: **{_fmt(totals['files_seen'])}** JSONL")
    lines.append(f"- Assistant turns with usage: **{_fmt(totals['turns_seen'])}**")
    lines.append(f"- Total input tokens: **{_fmt(totals['input_tokens'])}**")
    lines.append(f"- Total output tokens: **{_fmt(totals['output_tokens'])}**")
    lines.append(f"- Total cache-read tokens (near-free): **{_fmt(totals['cache_read_tokens'])}**")
    lines.append(f"- Total cache-creation tokens: **{_fmt(totals['cache_creation_tokens'])}**")
    lines.append(f"- Grand total observed (in+out, excludes cache reads): **{_fmt(grand_total_tokens)}**")
    lines.append("")
    lines.append("## Ranked by total observed tokens (input + output, cache excluded)")
    lines.append("")
    lines.append("| Rank | Family | Turns | Sessions | Input | Output | Cache-read | Observed | % spend | Top model |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---|")

    cumulative_pct = 0.0
    covering_70 = []
    for rank, (family, agg) in enumerate(rows_sorted, start=1):
        pct = (agg.total_observed / grand_total_tokens * 100.0) if grand_total_tokens else 0.0
        cumulative_pct += pct
        top_model, top_count = (agg.model_counter.most_common(1) or [("—", 0)])[0]
        lines.append(
            f"| {rank} | `{family}` | {_fmt(agg.turns)} | {_fmt(len(agg.sessions))} | "
            f"{_fmt(agg.total_input)} | {_fmt(agg.total_output)} | {_fmt(agg.total_cache_read)} | "
            f"{_fmt(agg.total_observed)} | {pct:.1f}% | `{top_model}` ({_fmt(top_count)}) |"
        )
        if cumulative_pct <= 70.0:
            covering_70.append(family)

    lines.append("")
    lines.append(f"_Top families covering ≤70% of observed spend: **{', '.join('`' + f + '`' for f in covering_70) or '—'}**_")
    lines.append("")

    lines.append("## Example prompts by family (top 12 by spend)")
    lines.append("")
    for rank, (family, agg) in enumerate(rows_sorted[:12], start=1):
        lines.append(f"### {rank}. `{family}` — {_fmt(agg.total_observed)} observed tokens ({agg.turns} turns, {len(agg.sessions)} sessions)")
        lines.append("")
        if not agg.example_prompts:
            lines.append("_(no example prompt captured — parent user turn missing or empty)_")
        for i, excerpt in enumerate(agg.example_prompts, start=1):
            lines.append(f"{i}. `{excerpt}`")
        lines.append("")
        mdist = ", ".join(f"`{m}` ({_fmt(c)})" for m, c in agg.model_counter.most_common(4))
        lines.append(f"- Models in use: {mdist}")
        if agg.turns:
            avg_in = agg.total_input // agg.turns
            avg_out = agg.total_output // agg.turns
            lines.append(f"- Avg per turn: input={_fmt(avg_in)}, output={_fmt(avg_out)}")
            if agg.total_cache_read:
                avg_cache = agg.total_cache_read // agg.turns
                lines.append(f"- Avg cache-read per turn: {_fmt(avg_cache)} (cache hit amortizes cost)")
        lines.append("")

    lines.append("## Cross-check")
    lines.append("")
    lines.append("Compare totals against a raw jq pass over the archive:")
    lines.append("")
    lines.append("```bash")
    lines.append("find ~/.claude/projects -name '*.jsonl' -print0 \\")
    lines.append("  | xargs -0 jq -s '[.[] | select(.type==\"assistant\") | .message.usage] | "
                 "{in: map(.input_tokens // 0) | add, out: map(.output_tokens // 0) | add, "
                 "cache_read: map(.cache_read_input_tokens // 0) | add}'")
    lines.append("```")
    lines.append("")
    lines.append("Expected (this run):")
    lines.append("")
    lines.append(f"- `in`    = {_fmt(totals['input_tokens'])}")
    lines.append(f"- `out`   = {_fmt(totals['output_tokens'])}")
    lines.append(f"- `cache_read` = {_fmt(totals['cache_read_tokens'])}")
    lines.append("")
    return "\n".join(lines)


# --- CLI --------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE, help="Claude archive root (default: ~/.claude/projects)")
    parser.add_argument("--output", type=Path, default=None, help="Write markdown to this path instead of stdout")
    parser.add_argument("--limit-files", type=int, default=None, help="Cap files scanned (debugging)")
    args = parser.parse_args(argv)

    if not args.archive.exists():
        print(f"archive not found: {args.archive}", file=sys.stderr)
        return 2

    families, totals = aggregate(args.archive, limit_files=args.limit_files)
    if not families:
        print("no assistant turns found", file=sys.stderr)
        return 1

    markdown = render_markdown(families, totals)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(markdown, encoding="utf-8")
        print(f"wrote {args.output}  ({totals['files_seen']} files, {totals['turns_seen']} turns)", file=sys.stderr)
    else:
        sys.stdout.write(markdown)

    return 0


if __name__ == "__main__":
    sys.exit(main())
