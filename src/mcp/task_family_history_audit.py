from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import task_family_store


HOME = Path.home()
DEFAULT_HISTORY_PATHS = {
    "codex": HOME / ".codex" / "history.jsonl",
    "claude": HOME / ".claude" / "history.jsonl",
}


def _prompt_from_payload(provider: str, payload: dict[str, Any]) -> str:
    if provider == "claude":
        value = payload.get("display")
    else:
        value = payload.get("text")
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1].strip()
    return text


def load_history_prompts(provider: str, history_path: str | None = None) -> list[str]:
    path = Path(history_path).expanduser().resolve() if history_path else DEFAULT_HISTORY_PATHS[provider]
    if not path.is_file():
        return []
    prompts: list[str] = []
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            prompt = _prompt_from_payload(provider, payload)
            if prompt:
                prompts.append(prompt)
    return prompts


def estimate_prompt_tokens(text: str) -> int:
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    if not normalized:
        return 0
    return max(1, int(round(len(normalized) / 4)))


def family_report(provider: str, history_path: str | None = None, *, top_n: int = 20) -> dict[str, Any]:
    prompts = load_history_prompts(provider, history_path=history_path)
    exact_counts: Counter[str] = Counter()
    exact_tokens: Counter[str] = Counter()
    family_rows: dict[str, dict[str, Any]] = {}
    unmatched_examples: list[str] = []

    for prompt in prompts:
        normalized = task_family_store.normalize_prompt(prompt)
        exact_counts[normalized] += 1
        exact_tokens[normalized] += estimate_prompt_tokens(prompt)

        route = task_family_store.classify_prompt(prompt, provider=provider)
        family_id = str(route.get("family_id") or "unclassified")
        row = family_rows.setdefault(
            family_id,
            {
                "family_id": family_id,
                "class": route.get("class") if family_id != "unclassified" else "standard",
                "promotion_source": route.get("promotion_source") if family_id != "unclassified" else "",
                "count": 0,
                "total_prompt_tokens_est": 0,
                "max_prompt_tokens_est": 0,
                "examples": Counter(),
                "match_kinds": Counter(),
            },
        )
        token_est = estimate_prompt_tokens(prompt)
        row["count"] += 1
        row["total_prompt_tokens_est"] += token_est
        row["max_prompt_tokens_est"] = max(int(row["max_prompt_tokens_est"]), token_est)
        row["examples"][normalized] += 1
        row["match_kinds"][str(route.get("match_kind") or "fallback")] += 1
        if family_id == "unclassified" and len(unmatched_examples) < top_n:
            unmatched_examples.append(prompt)

    families_by_id = {str(item.get("id") or ""): item for item in task_family_store.load_families()}
    ranked_families: list[dict[str, Any]] = []
    for family_id, row in family_rows.items():
        family_meta = families_by_id.get(family_id, {})
        ranked_families.append(
            {
                "family_id": family_id,
                "description": family_meta.get("description") or ("No family match" if family_id == "unclassified" else ""),
                "class": row["class"],
                "promotion_source": row["promotion_source"],
                "count": int(row["count"]),
                "total_prompt_tokens_est": int(row["total_prompt_tokens_est"]),
                "avg_prompt_tokens_est": round(int(row["total_prompt_tokens_est"]) / max(1, int(row["count"])), 1),
                "max_prompt_tokens_est": int(row["max_prompt_tokens_est"]),
                "top_examples": [
                    {"prompt": prompt, "count": count}
                    for prompt, count in row["examples"].most_common(5)
                ],
                "match_kinds": dict(row["match_kinds"]),
            }
        )
    ranked_families.sort(key=lambda item: (-int(item["count"]), -int(item["total_prompt_tokens_est"]), str(item["family_id"])))

    top_exact = [
        {
            "prompt": prompt,
            "count": count,
            "total_prompt_tokens_est": int(exact_tokens[prompt]),
        }
        for prompt, count in exact_counts.most_common(top_n)
    ]

    eval_stats = task_family_store.family_eval_stats(provider)
    eval_by_family = {str(item.get("family_id") or ""): item for item in eval_stats}
    for row in ranked_families:
        stats = eval_by_family.get(str(row["family_id"]), {})
        if stats:
            row["eval_runs"] = int(stats.get("runs") or 0)
            row["eval_passes"] = int(stats.get("passes") or 0)
            row["eval_fails"] = int(stats.get("fails") or 0)
            row["eval_inconclusive"] = int(stats.get("inconclusive") or 0)
            row["avg_cheap_ms"] = float(stats.get("avg_cheap_ms") or 0.0)
            row["avg_strong_ms"] = float(stats.get("avg_strong_ms") or 0.0)

    total_prompt_tokens_est = sum(estimate_prompt_tokens(prompt) for prompt in prompts)
    return {
        "provider": provider,
        "history_path": str(Path(history_path).expanduser().resolve()) if history_path else str(DEFAULT_HISTORY_PATHS[provider]),
        "history_entries": len(prompts),
        "total_prompt_tokens_est": total_prompt_tokens_est,
        "families": ranked_families,
        "top_exact_prompts": top_exact,
        "unmatched_examples": unmatched_examples,
        "eval_stats": eval_stats,
    }


def combined_report(
    *,
    codex_history_path: str | None = None,
    claude_history_path: str | None = None,
    top_n: int = 20,
) -> dict[str, Any]:
    return {
        "codex": family_report("codex", history_path=codex_history_path, top_n=top_n),
        "claude": family_report("claude", history_path=claude_history_path, top_n=top_n),
    }


def _markdown_family_rows(rows: list[dict[str, Any]], *, limit: int) -> list[str]:
    lines: list[str] = []
    for row in rows[:limit]:
        header = (
            f"- `{row['family_id']}`: count `{row['count']}`, "
            f"prompt-token-est `{row['total_prompt_tokens_est']}`, "
            f"class `{row['class']}`"
        )
        if row.get("eval_runs"):
            header += (
                f", eval pass/fail/inc `{row.get('eval_passes', 0)}`/"
                f"`{row.get('eval_fails', 0)}`/`{row.get('eval_inconclusive', 0)}`"
            )
        lines.append(header)
        description = str(row.get("description") or "").strip()
        if description:
            lines.append(f"  desc: {description}")
        examples = row.get("top_examples") or []
        if examples:
            preview = "; ".join(f"{item['count']}x {item['prompt'][:90]}" for item in examples[:3])
            lines.append(f"  examples: {preview}")
    return lines or ["- none"]


def render_markdown(report: dict[str, Any], *, top_n: int = 15) -> str:
    lines = [
        "# Codex And Claude Repeated Task Audit",
        "",
        "## Method",
        "",
        "- History sources: `~/.codex/history.jsonl` and `~/.claude/history.jsonl`.",
        "- Prompt-token estimate is heuristic only: normalized prompt character length divided by about four.",
        "- Family classification uses the repo-owned task-family dictionary plus synonym-aware lexical matching from `task_family_store.py`.",
        "- Cheap-vs-strong evaluation stats are shown only where real Codex evaluation runs exist in `artifacts/routing/task_family_eval.sqlite`.",
        "",
    ]
    for provider in ("codex", "claude"):
        payload = report[provider]
        lines.extend(
            [
                f"## {provider.title()}",
                "",
                f"- history path: `{payload['history_path']}`",
                f"- prompts: `{payload['history_entries']}`",
                f"- total prompt-token estimate: `{payload['total_prompt_tokens_est']}`",
                "",
                "### Families By Frequency",
                "",
            ]
        )
        lines.extend(_markdown_family_rows(payload["families"], limit=top_n))
        lines.extend(["", "### Top Exact Prompts", ""])
        for item in payload["top_exact_prompts"][:top_n]:
            lines.append(
                f"- `{item['prompt']}`: count `{item['count']}`, prompt-token-est `{item['total_prompt_tokens_est']}`"
            )
        if payload["unmatched_examples"]:
            lines.extend(["", "### Unmatched Examples", ""])
            for item in payload["unmatched_examples"][:min(10, len(payload["unmatched_examples"]))]:
                lines.append(f"- `{task_family_store.normalize_prompt(item)[:120]}`")
        lines.append("")
    return "\n".join(lines)
