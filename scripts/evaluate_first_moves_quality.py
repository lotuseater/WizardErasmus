#!/usr/bin/env python3
"""Generate direct-vs-predictor comparison docs for first_moves quality."""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
SRC_MCP = REPO / "src" / "mcp"
if str(SRC_MCP) not in sys.path:
    sys.path.insert(0, str(SRC_MCP))

import move_predictor  # type: ignore  # noqa: E402


CASE_ROOT = Path(r"C:\Users\Oleh\Documents\GitHub")
DEFAULT_EXTERNAL_CASES_PATH = REPO / "docs" / "research" / "first_moves_external_cases.json"

CASES = [
    {
        "name": "Serial_to_Google_Doc_topdown",
        "root": CASE_ROOT / "Serial_to_Google_Doc_topdown",
        "prompt": (
            "Study this repo and identify the core data-analysis/report-generation "
            "flow, build/test entrypoints, and the first files an agent should "
            "read before making changes."
        ),
        "expected": [
            "CLAUDE.md",
            "AGENTS.md",
            "README.md",
            "pyproject.toml",
            "CMakeLists.txt",
            "folder_to_doc.py",
            "analysis_engine.py",
            "c_core_runtime.py",
            "build_c_core.py",
            "report_sections.py",
            "core/analysis_runner.cpp",
            "core/pipeline_runner.cpp",
            "tests/cpp/test_analysis_ranking.cpp",
        ],
        "tags": ["serial", "analysis", "cpp", "refactor"],
        "direct_notes": (
            "Direct analysis says current source layout must beat old corpus "
            "history here: recent commits are C++ migration/refactor work, and "
            "the active flow is folder_to_doc -> analysis/c_core -> report output."
        ),
    },
    {
        "name": "mempalace",
        "root": CASE_ROOT / "mempalace",
        "prompt": (
            "Study this repo and identify the core memory store, "
            "ingestion/retrieval architecture, hooks/plugins, and the first "
            "files an agent should read before making changes."
        ),
        "expected": [
            "CLAUDE.md",
            "README.md",
            "pyproject.toml",
            "mempalace/palace.py",
            "mempalace/searcher.py",
            "mempalace/miner.py",
            "mempalace/convo_miner.py",
            "mempalace/mcp_server.py",
            "mempalace/knowledge_graph.py",
            "mempalace/hooks_cli.py",
            "mempalace/backends/base.py",
            "mempalace/backends/chroma.py",
        ],
        "tags": ["memory", "backend", "hooks"],
        "avoid": ["tests/test_hooks_cli.py", "split_mega_files.py"],
        "direct_notes": (
            "Direct analysis should not pick split_mega_files.py just because "
            "the prompt says files. Memory, retrieval, ingestion, MCP, graph, "
            "and hook surfaces are the expected first reads."
        ),
    },
    {
        "name": "openai-agents-python",
        "root": CASE_ROOT / "open_ai" / "openai-agents-python",
        "prompt": (
            "Study this repo and identify the core SDK architecture, "
            "tracing/model/tool execution entrypoints, and the first files an "
            "agent should read before making changes."
        ),
        "expected": [
            "AGENTS.md",
            "README.md",
            "pyproject.toml",
            "src/agents/agent.py",
            "src/agents/run.py",
            "src/agents/tool.py",
            "src/agents/run_internal/tool_execution.py",
            "src/agents/tracing/model_tracing.py",
            "src/agents/models/interface.py",
            "src/agents/models/openai_responses.py",
            "src/agents/mcp/util.py",
        ],
        "tags": ["sdk", "agents", "mcp"],
        "direct_notes": (
            "Direct analysis favors core SDK files. Experimental Codex or "
            "sandbox files should only win when the prompt asks for them."
        ),
    },
    {
        "name": "claude-code",
        "root": CASE_ROOT / "Antropic" / "claude-code",
        "prompt": (
            "Study this repo and identify the plugin architecture, hook, "
            "command, and skill surfaces, plus the first files an agent "
            "should read before making changes."
        ),
        "expected": [
            "README.md",
            "SECURITY.md",
            "plugins/README.md",
            "plugins/plugin-dev/README.md",
            "plugins/pr-review-toolkit/README.md",
            "plugins/security-guidance/hooks/hooks.json",
            "plugins/hookify/README.md",
            "plugins/feature-dev/README.md",
            "plugins/code-review/README.md",
            "plugins/commit-commands/README.md",
            "examples/hooks/bash_command_validator_example.py",
            "examples/settings/README.md",
        ],
        "tags": ["plugins", "hooks", "commands", "examples"],
        "avoid": [
            "plugins/ralph-wiggum/README.md",
            "plugins/hookify/hooks/__init__.py",
            "plugins/hookify/hooks/posttooluse.py",
        ],
        "direct_notes": (
            "Plugin-heavy docs repos need the predictor to route into nested "
            "README and hook/config surfaces, not just the root README."
        ),
    },
    {
        "name": "claude-cookbooks",
        "root": CASE_ROOT / "Antropic" / "claude-cookbooks",
        "prompt": (
            "Study this repo and identify the cookbook architecture, "
            "managed-agent, skill, pattern, and tool-use surfaces, plus the "
            "first files an agent should read before making changes."
        ),
        "expected": [
            "README.md",
            "CLAUDE.md",
            "pyproject.toml",
            "managed_agents/README.md",
            "managed_agents/utilities.py",
            "patterns/agents/README.md",
            "patterns/agents/util.py",
            "skills/skill_utils.py",
            "tool_use/__init__.py",
            "tool_use/memory_tool.py",
        ],
        "tags": ["cookbook", "managed-agents", "skills", "tool-use"],
        "direct_notes": (
            "Cookbook repos should surface compound topical directories early, "
            "especially managed_agents and patterns/agents, instead of letting "
            "generic subtree scans consume the bundle first."
        ),
    },
    {
        "name": "Cognos",
        "root": CASE_ROOT / "Cognos",
        "prompt": (
            "Study this repo and identify the memory/probabilistic logic "
            "architecture, Prolog or ProbLog bridge points, and the first files "
            "an agent should read before making changes."
        ),
        "expected": [
            "CLAUDE.md",
            "AGENTS.md",
            "README.md",
            "CMakeLists.txt",
            "src/memory/knowledge_base.h",
            "src/logic/problog_bridge.h",
            "src/logic/problog_bridge.cpp",
            "src/logic/solver_bridge.h",
            "src/core/probability.h",
            "src/training/memory_consolidator.h",
            "src/orchestration/team_orchestrator.h",
            "src/orchestration/evidence_fusion.h",
            "tools/problog_bridge.py",
        ],
        "tags": ["logic", "prolog", "problog", "memory"],
        "direct_notes": (
            "Direct analysis says Prolog/ProbLog should be measured as both "
            "cached overlay and bounded live lanes. The useful default depends "
            "on whether those lanes beat direct repo analysis for this prompt."
        ),
    },
    {
        "name": "Wizard_Erasmus",
        "root": REPO,
        "prompt": (
            "Study the Wizard_Erasmus repo and explain first_moves_predict, "
            "the first_moves hooks, Codex preflight, cache freshness, and tests."
        ),
        "expected": [
            "CLAUDE.md",
            "AGENTS.md",
            "docs/repo_navigation_index.md",
            "docs/mcp_navigation_index.md",
            "src/mcp/move_predictor.py",
            "src/mcp/first_moves_db.py",
            "src/mcp/hooks/first_moves_hook.py",
            "src/mcp/hooks/first_moves_hit_tracker_hook.py",
            "src/mcp/codex_preflight.py",
            "tests/test_first_moves.py",
            "scripts/ab_test_first_moves.py",
        ],
        "tags": ["wizard", "first_moves", "hooks", "tests"],
        "direct_notes": (
            "Regression control: predictor, hook, feedback DB, preflight, and "
            "tests should remain in the first read set."
        ),
    },
]


def _expand_case_root(value: str | Path) -> Path:
    text = str(value)
    text = text.replace("{CASE_ROOT}", str(CASE_ROOT))
    text = text.replace("{REPO}", str(REPO))
    path = Path(text)
    return path if path.is_absolute() else REPO / path


def _string_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item)]
    return []


def _normalize_case(raw: dict) -> dict:
    case = dict(raw)
    root_value = case.get("root")
    case["name"] = str(case.get("name") or "")
    case["root"] = _expand_case_root(root_value) if root_value else None
    case["prompt"] = str(case.get("prompt") or "")
    case["expected"] = _string_list(case.get("expected"))
    case["avoid"] = _string_list(case.get("avoid"))
    case["tags"] = _string_list(case.get("tags"))
    case["direct_notes"] = str(case.get("direct_notes") or "")
    return case


def builtin_cases() -> list[dict]:
    return [_normalize_case(case) for case in copy.deepcopy(CASES)]


def load_external_cases(path: Path | None = None) -> list[dict]:
    p = Path(path or DEFAULT_EXTERNAL_CASES_PATH)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return builtin_cases()
    rows = data.get("cases") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return builtin_cases()
    cases = [
        _normalize_case(row)
        for row in rows
        if isinstance(row, dict)
    ]
    cases = [
        case for case in cases
        if case["name"] and case["root"] and case["prompt"] and case["expected"]
    ]
    return cases or builtin_cases()


def rel(root: Path, path: str | Path) -> str:
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return Path(path).as_posix()


def predictor_reads(
    root: Path,
    prompt: str,
    *,
    index_path: Path | None = None,
    logic_overlay_path: Path | None = None,
    use_logic_overlay: bool = False,
    logic_mode: str = "off",
    logic_timeout_ms: int = move_predictor.DEFAULT_LOGIC_TIMEOUT_MS,
    topic_shards: str = "auto",
    use_current_structure: bool = True,
    disable_local_history: bool = False,
    logic_overlay_min_score: float = 0.85,
    logic_overlay_max_additions: int = 1,
) -> tuple[dict, list[str]]:
    old_recent = None
    old_freshness = None
    first_moves_db = None
    if disable_local_history:
        try:
            import first_moves_db as first_moves_db  # type: ignore
            old_recent = first_moves_db.recent_path_frequencies
            old_freshness = first_moves_db.local_history_freshness
            first_moves_db.recent_path_frequencies = lambda _root: {}
            first_moves_db.local_history_freshness = lambda _root: {}
        except Exception:
            first_moves_db = None
    try:
        bundle = move_predictor.predict(
            str(root),
            prompt,
            index_path=index_path or REPO / "data" / "first_moves_index.json",
            logic_overlay_path=logic_overlay_path,
            use_logic_overlay=use_logic_overlay,
            logic_mode=logic_mode,
            logic_timeout_ms=logic_timeout_ms,
            topic_shards=topic_shards,
            use_current_structure=use_current_structure,
            logic_overlay_min_score=logic_overlay_min_score,
            logic_overlay_max_additions=logic_overlay_max_additions,
        )
    finally:
        if first_moves_db is not None and old_recent is not None and old_freshness is not None:
            first_moves_db.recent_path_frequencies = old_recent
            first_moves_db.local_history_freshness = old_freshness
    data = move_predictor.to_dict(bundle)
    reads = [
        rel(root, move["payload"]["file_path"])
        for move in data["moves"]
        if move["kind"] == "read" and move.get("payload", {}).get("file_path")
    ]
    return data, reads


def coverage(expected: list[str], actual: list[str]) -> tuple[list[str], list[str]]:
    actual_norm = {p.replace("\\", "/").lower() for p in actual}
    hits = [p for p in expected if p.replace("\\", "/").lower() in actual_norm]
    misses = [p for p in expected if p not in hits]
    return hits, misses


def avoid_hits(avoid: list[str], actual: list[str]) -> list[str]:
    actual_norm = {p.replace("\\", "/").lower() for p in actual}
    return [p for p in avoid if p.replace("\\", "/").lower() in actual_norm]


def _external_logic_metrics(data: dict, hits: list[str], root: Path) -> dict:
    logic_reads: set[str] = set()
    live_logic_reads: set[str] = set()
    for move in data.get("moves") or []:
        if not isinstance(move, dict) or move.get("kind") != "read":
            continue
        payload = move.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        path = payload.get("file_path")
        source_layer = str(payload.get("source_layer") or "")
        logic_mode = str(payload.get("logic_mode") or "")
        if not path:
            continue
        is_logic = (
            source_layer == "cached_overlay"
            or "logic" in source_layer
            or "problog" in source_layer
            or bool(logic_mode)
        )
        if not is_logic:
            continue
        key = rel(root, path).replace("\\", "/").lower()
        logic_reads.add(key)
        if source_layer.startswith("live_") or source_layer == "live_logic":
            live_logic_reads.add(key)
    hit_norm = {p.replace("\\", "/").lower() for p in hits}
    notes = [str(note) for note in (data.get("notes") or [])]
    return {
        "logic_predicted_reads": len(logic_reads),
        "live_logic_predicted_reads": len(live_logic_reads),
        "logic_additions": _logic_additions_from_notes(notes),
        "logic_hits": len(logic_reads & hit_norm),
        "live_logic_runs": 1 if _live_logic_used(notes) else 0,
        "timeouts": 1 if _logic_timeout_reported(notes) else 0,
    }


def miss_category(path: str, hits: list[str] | None = None) -> str:
    path_norm = path.replace("\\", "/").lower()
    name = Path(path_norm).name
    stem = Path(name).stem
    hit_norm = {
        hit.replace("\\", "/").lower()
        for hit in (hits or [])
    }
    hit_stems = {Path(hit).stem for hit in hit_norm}
    if "/tests/" in f"/{path_norm}" or name.startswith("test_"):
        return "test-counterpart"
    if Path(path_norm).suffix in {".cpp", ".c", ".cc", ".cxx", ".py"} and stem in hit_stems:
        return "interface-implementation-pair"
    if "/backends/" in f"/{path_norm}":
        return "backend-sibling"
    if "/mcp/" in f"/{path_norm}":
        return "mcp-utility"
    if name in {"ab_test_first_moves.py", "codex_preflight.py"}:
        return "tooling-neighbor"
    return "architecture-entrypoint"


def summarize_results(results: list[dict]) -> list[dict]:
    summary = []
    for result in results:
        expected_count = len(result["expected"])
        for lane in result.get("lanes") or [{"name": "predictor", **result}]:
            hits = lane["hits"]
            misses = lane["misses"]
            categories = Counter(miss_category(path, hits) for path in misses)
            summary.append({
                "repo": result["name"],
                "lane": lane["name"],
                "expected": expected_count,
                "hits": len(hits),
                "misses": len(misses),
                "coverage": len(hits) / expected_count if expected_count else 0.0,
                "avoid_count": len(result.get("avoid") or []),
                "avoid_hit_count": len(lane.get("avoid_hits") or []),
                "avoid_hits": lane.get("avoid_hits") or [],
                "elapsed_ms": lane.get("elapsed_ms"),
                "miss_categories": dict(sorted(categories.items())),
                "notes": lane.get("notes", []),
                **_external_logic_metrics(lane.get("predictor") or {}, hits, Path(result["root"])),
            })
    return summary


def quality_gate_failed(
    rows: list[dict],
    fail_under: float | None,
    *,
    fail_on_avoid: bool,
) -> bool:
    if fail_under is None and not fail_on_avoid:
        return False
    for row in rows:
        if fail_under is not None and float(row.get("coverage") or 0.0) < fail_under:
            return True
        if fail_on_avoid and int(row.get("avoid_hit_count") or 0) > 0:
            return True
    return False


def _lane_row(rows: list[dict], lane: str) -> dict:
    for row in rows:
        if row.get("lane") == lane:
            return row
    return {}


_AUTO_LIVE_DELTA_METRICS = [
    ("predicted_reads", "Predicted reads", "int"),
    ("hits", "Hits", "int"),
    ("precision", "Precision", "float4"),
    ("recall", "Recall", "float4"),
    ("avg_elapsed_ms", "Avg elapsed ms", "float1"),
    ("logic_predicted_reads", "Logic predicted", "int"),
    ("logic_additions", "Logic adds", "int"),
    ("logic_hits", "Logic hits", "int"),
    ("logic_precision", "Logic precision", "float4"),
    ("live_logic_predicted_reads", "Live predicted", "int"),
    ("live_logic_runs", "Live runs", "int"),
    ("live_logic_hits", "Live hits", "int"),
    ("live_logic_precision", "Live precision", "float4"),
    ("timeouts", "Timeouts", "int"),
]


def auto_live_delta(
    capped_rows: list[dict],
    uncapped_rows: list[dict],
    *,
    capped_baseline_source: str = "primary_historical",
) -> dict:
    capped = _lane_row(capped_rows, "auto")
    uncapped = _lane_row(uncapped_rows, "auto")
    if not capped or not uncapped:
        return {}
    capped_values = {}
    uncapped_values = {}
    deltas = {}
    for key, _label, _kind in _AUTO_LIVE_DELTA_METRICS:
        capped_value = capped.get(key, 0)
        uncapped_value = uncapped.get(key, 0)
        capped_values[key] = capped_value
        uncapped_values[key] = uncapped_value
        try:
            deltas[key] = float(uncapped_value) - float(capped_value)
        except (TypeError, ValueError):
            deltas[key] = None
    return {
        "lane": "auto",
        "capped_baseline_source": capped_baseline_source,
        "capped": capped_values,
        "uncapped": uncapped_values,
        "delta": deltas,
    }


def _format_delta_value(value, kind: str) -> str:
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if kind == "int":
        return str(int(number))
    if kind == "float4":
        return f"{number:.4f}"
    if kind == "float1":
        return f"{number:.1f}"
    return str(value)


def _format_config_value(value) -> str:
    if value is None:
        return "default"
    return str(value)


def historical_logic_quality(rows: list[dict]) -> dict:
    logic_predicted_reads = sum(int(row.get("logic_predicted_reads") or 0) for row in rows)
    logic_hits = sum(int(row.get("logic_hits") or 0) for row in rows)
    live_logic_predicted_reads = sum(int(row.get("live_logic_predicted_reads") or 0) for row in rows)
    live_logic_hits = sum(int(row.get("live_logic_hits") or 0) for row in rows)
    logic_additions = sum(int(row.get("logic_additions") or 0) for row in rows)
    live_logic_runs = sum(int(row.get("live_logic_runs") or 0) for row in rows)
    return {
        "logic_predicted_reads": logic_predicted_reads,
        "logic_hits": logic_hits,
        "logic_precision": (
            logic_hits / logic_predicted_reads if logic_predicted_reads else 0.0
        ),
        "live_logic_predicted_reads": live_logic_predicted_reads,
        "live_logic_hits": live_logic_hits,
        "live_logic_precision": (
            live_logic_hits / live_logic_predicted_reads if live_logic_predicted_reads else 0.0
        ),
        "logic_additions": logic_additions,
        "live_logic_runs": live_logic_runs,
    }


def render_historical_config(config: dict) -> str:
    pieces = [
        f"corpus `{config.get('corpus')}`",
        f"sample `{config.get('sample_limit')}`",
        f"live limit `{config.get('live_limit')}`",
        f"auto-live limit `{_format_config_value(config.get('auto_live_limit'))}`",
        f"effective auto-live `{config.get('effective_auto_live_limit')}`",
        f"logic timeout `{config.get('logic_timeout_ms')} ms`",
    ]
    overlay = config.get("logic_overlay")
    if overlay:
        pieces.append(f"overlay `{overlay}`")
    lanes = config.get("historical_lanes")
    if lanes:
        pieces.append(f"lanes `{', '.join(str(lane) for lane in lanes)}`")
    return "Run config: " + "; ".join(pieces) + "."


def historical_config_payload(
    args: argparse.Namespace,
    *,
    auto_live_limit: int | None,
    historical_lanes: list[str] | None = None,
) -> dict:
    effective_auto_live_limit = (
        args.historical_live_limit if auto_live_limit is None else auto_live_limit
    )
    payload = {
        "corpus": str(args.corpus),
        "sample_limit": args.historical_sample,
        "live_limit": args.historical_live_limit,
        "auto_live_limit": auto_live_limit,
        "effective_auto_live_limit": effective_auto_live_limit,
        "logic_overlay": str(args.logic_overlay) if args.logic_overlay else None,
        "logic_timeout_ms": args.logic_timeout_ms,
        "logic_overlay_min_score": args.logic_overlay_min_score,
        "logic_overlay_max_additions": args.logic_overlay_max_additions,
    }
    if historical_lanes is not None:
        payload["historical_lanes"] = historical_lanes
    return payload


def summary_payload(
    results: list[dict],
    historical_rows: list[dict],
    *,
    auto_live_delta_payload: dict | None = None,
    historical_scope: str | None = None,
    historical_lanes: list[str] | None = None,
    historical_config: dict | None = None,
) -> list[dict] | dict:
    direct_summary = summarize_results(results)
    delta_payload = auto_live_delta_payload or {}
    if historical_rows and direct_summary:
        payload = {
            "direct_analysis": direct_summary,
            "historical_sample": historical_rows,
            "historical_logic_quality": historical_logic_quality(historical_rows),
        }
        if historical_scope:
            payload["historical_scope"] = historical_scope
        if historical_lanes is not None:
            payload["historical_lanes"] = historical_lanes
        if historical_config:
            payload["historical_config"] = historical_config
        if delta_payload:
            payload["auto_live_delta"] = delta_payload
        return payload
    if historical_rows:
        payload = {
            "historical_sample": historical_rows,
            "historical_logic_quality": historical_logic_quality(historical_rows),
        }
        if historical_scope:
            payload["historical_scope"] = historical_scope
        if historical_lanes is not None:
            payload["historical_lanes"] = historical_lanes
        if historical_config:
            payload["historical_config"] = historical_config
        if delta_payload:
            payload["auto_live_delta"] = delta_payload
        return payload
    return direct_summary


def _observed_reads(row: dict) -> set[str]:
    return {
        str(call.get("input", {}).get("file_path", "")).casefold()
        for call in (row.get("tool_calls") or [])
        if call.get("name") == "Read" and call.get("input", {}).get("file_path")
    }


_LOGIC_ADDITIONS_RE = re.compile(r"^logic .*?:\s+(\d+)\s+candidate")
_LOGIC_TIMEOUT_RE = re.compile(
    r"(^logic .*?:\s+timeout_(?:partial|empty)\b|\b(?:swi|problog)=timeout\b)"
)
_EFFECTIVE_TIMEOUT_RE = re.compile(r"\beffective_timeout_ms=(\d+)\b")


def _logic_additions_from_notes(notes: list[str]) -> int:
    total = 0
    for note in notes:
        match = _LOGIC_ADDITIONS_RE.search(str(note))
        if match:
            total += int(match.group(1))
    return total


def _live_logic_used(notes: list[str]) -> bool:
    return any("live used" in str(note) for note in notes)


def _logic_timeout_reported(notes: list[str]) -> bool:
    return any(_LOGIC_TIMEOUT_RE.search(str(note)) for note in notes)


def _effective_timeout_ms_from_notes(notes: list[str]) -> int | None:
    values = []
    for note in notes:
        match = _EFFECTIVE_TIMEOUT_RE.search(str(note))
        if match:
            values.append(int(match.group(1)))
    return max(values) if values else None


def _limit_reached(limit: int | None, count: int) -> bool:
    return limit is not None and limit >= 0 and count >= limit


def _auto_live_likely(prompt: str, logic_timeout_ms: int) -> bool:
    if logic_timeout_ms < 1000:
        return False
    try:
        tokens = set(move_predictor._distinctive_tokens(prompt, limit=16))
        topics = move_predictor._topics_for_prompt(prompt)
        return bool(topics) and move_predictor._auto_live_existing_reads_allow_live(
            0,
            tokens,
            topics,
        )
    except Exception:
        return False


def _logic_predicted_reads(bundle: move_predictor.PredictionBundle) -> tuple[set[str], set[str]]:
    logic_reads: set[str] = set()
    live_logic_reads: set[str] = set()
    for move in bundle.moves:
        if move.kind != "read":
            continue
        payload = move.payload or {}
        path = payload.get("file_path")
        if not path:
            continue
        source_layer = str(payload.get("source_layer") or "")
        if not source_layer:
            continue
        path_key = str(path).casefold()
        logic_reads.add(path_key)
        if source_layer.startswith("live_") or source_layer == "live_logic":
            live_logic_reads.add(path_key)
    return logic_reads, live_logic_reads


HISTORICAL_LANES = (
    "baseline",
    "topic_prefer",
    "cached_overlay",
    "live_bounded",
    "auto",
)


def parse_historical_lanes(value: str | None) -> set[str] | None:
    if value is None:
        return None
    names = {
        chunk.strip()
        for chunk in value.split(",")
        if chunk.strip()
    }
    if not names:
        return None
    if "all" in names:
        if len(names) > 1:
            raise ValueError("historical lane 'all' cannot be combined with explicit lanes")
        return None
    unknown = sorted(names - set(HISTORICAL_LANES))
    if unknown:
        raise ValueError(
            "unknown historical lane(s): "
            + ", ".join(unknown)
            + "; expected one of "
            + ", ".join(HISTORICAL_LANES)
        )
    return names


def historical_scope_note(lane_names: set[str] | None) -> str | None:
    if lane_names is None:
        return None
    ordered = [name for name in HISTORICAL_LANES if name in lane_names]
    if not ordered:
        return None
    return "Filtered to historical lane(s): " + ", ".join(f"`{name}`" for name in ordered) + "."


def historical_lane_list(lane_names: set[str] | None) -> list[str] | None:
    if lane_names is None:
        return list(HISTORICAL_LANES)
    return [name for name in HISTORICAL_LANES if name in lane_names]


def historical_sample(
    corpus_path: Path,
    *,
    limit: int,
    live_limit: int,
    logic_overlay_path: Path | None,
    logic_timeout_ms: int,
    auto_live_limit: int | None = None,
    lane_names: set[str] | None = None,
) -> list[dict]:
    if auto_live_limit is None:
        auto_live_limit = live_limit
    lanes = [
        ("baseline", False, "off", "auto"),
        ("topic_prefer", False, "off", "prefer"),
        ("cached_overlay", True, "cached", "auto"),
        ("live_bounded", False, "live_bounded", "auto"),
        ("auto", True, "auto", "prefer"),
    ]
    if lane_names is not None:
        wanted = {str(name) for name in lane_names if str(name)}
        lanes = [lane for lane in lanes if lane[0] in wanted]
    stats = {
        name: {
            "sessions": 0,
            "predicted_reads": 0,
            "observed_reads": 0,
            "hits": 0,
            "elapsed_ms": 0,
            "timeouts": 0,
            "logic_predicted_reads": 0,
            "logic_additions": 0,
            "logic_hits": 0,
            "live_logic_predicted_reads": 0,
            "live_logic_runs": 0,
            "live_logic_hits": 0,
            "relaxed_budget_runs": 0,
            "effective_timeout_ms_total": 0,
            "effective_timeout_ms_max": 0,
            "auto_live_cap_skips": 0,
        }
        for name, _overlay, _mode, _topics in lanes
    }
    try:
        fh = corpus_path.open("r", encoding="utf-8")
    except OSError:
        return []
    used = 0
    live_attempts_by_lane: Counter[str] = Counter()
    with fh:
        for line in fh:
            if used >= limit:
                break
            try:
                row = json.loads(line)
            except Exception:
                continue
            root = Path(row.get("project_root") or "")
            prompt = row.get("first_user_text") or ""
            observed = _observed_reads(row)
            if not prompt or not observed or not root.is_dir():
                continue
            used += 1
            for name, use_overlay, logic_mode, topic_mode in lanes:
                lane_timeout_ms = logic_timeout_ms
                auto_live_capped = False
                is_expensive_live = logic_mode in {"live_bounded", "live_relaxed"}
                if is_expensive_live:
                    if _limit_reached(live_limit, live_attempts_by_lane[name]):
                        continue
                    live_attempts_by_lane[name] += 1
                elif (
                    logic_mode == "auto"
                    and _auto_live_likely(prompt, logic_timeout_ms)
                ):
                    if _limit_reached(auto_live_limit, live_attempts_by_lane[name]):
                        lane_timeout_ms = min(logic_timeout_ms, 999)
                        auto_live_capped = True
                    else:
                        live_attempts_by_lane[name] += 1
                started = time.time()
                try:
                    bundle = move_predictor.predict(
                        str(root),
                        prompt,
                        index_path=REPO / "data" / "first_moves_index.json",
                        logic_overlay_path=logic_overlay_path,
                        use_logic_overlay=use_overlay,
                        logic_mode=logic_mode,
                        logic_timeout_ms=lane_timeout_ms,
                        topic_shards=topic_mode,
                        use_current_structure=False,
                    )
                except Exception:
                    continue
                elapsed_ms = int((time.time() - started) * 1000)
                predicted = {
                    str(move.payload.get("file_path", "")).casefold()
                    for move in bundle.moves
                    if move.kind == "read" and move.payload.get("file_path")
                }
                lane = stats[name]
                lane["sessions"] += 1
                lane["predicted_reads"] += len(predicted)
                lane["observed_reads"] += len(observed)
                lane["hits"] += len(predicted & observed)
                lane["elapsed_ms"] += elapsed_ms
                if auto_live_capped:
                    lane["auto_live_cap_skips"] += 1
                logic_predicted, live_logic_predicted = _logic_predicted_reads(bundle)
                lane["logic_predicted_reads"] += len(logic_predicted)
                lane["live_logic_predicted_reads"] += len(live_logic_predicted)
                lane["logic_hits"] += len(logic_predicted & observed)
                lane["live_logic_hits"] += len(live_logic_predicted & observed)
                notes = [str(note) for note in bundle.notes]
                lane["logic_additions"] += _logic_additions_from_notes(notes)
                if _live_logic_used(notes):
                    lane["live_logic_runs"] += 1
                if _logic_timeout_reported(notes):
                    lane["timeouts"] += 1
                effective_timeout_ms = _effective_timeout_ms_from_notes(notes)
                if effective_timeout_ms is not None:
                    lane["relaxed_budget_runs"] += 1
                    lane["effective_timeout_ms_total"] += effective_timeout_ms
                    lane["effective_timeout_ms_max"] = max(
                        lane["effective_timeout_ms_max"],
                        effective_timeout_ms,
                    )
    rows = []
    for name, lane in stats.items():
        sessions = lane["sessions"]
        rows.append({
            "lane": name,
            **lane,
            "precision": lane["hits"] / lane["predicted_reads"] if lane["predicted_reads"] else 0.0,
            "recall": lane["hits"] / lane["observed_reads"] if lane["observed_reads"] else 0.0,
            "logic_precision": (
                lane["logic_hits"] / lane["logic_predicted_reads"]
                if lane["logic_predicted_reads"] else 0.0
            ),
            "live_logic_precision": (
                lane["live_logic_hits"] / lane["live_logic_predicted_reads"]
                if lane["live_logic_predicted_reads"] else 0.0
            ),
            "avg_elapsed_ms": lane["elapsed_ms"] / sessions if sessions else 0.0,
            "avg_effective_timeout_ms": (
                lane["effective_timeout_ms_total"] / lane["relaxed_budget_runs"]
                if lane["relaxed_budget_runs"] else 0.0
            ),
        })
    return rows


def render_direct(results: list[dict]) -> str:
    lines = [
        "# first_moves Direct Repo Analysis",
        "",
        f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "These are compact direct-analysis expectations used to judge first_moves output.",
        "",
    ]
    for result in results:
        lines.extend([
            f"## {result['name']}",
            "",
            f"Root: `{result['root']}`",
            "",
            result.get("direct_notes") or "",
            "",
            "| Expected first read |",
            "|---|",
        ])
        lines.extend(f"| `{path}` |" for path in result["expected"])
        lines.append("")
        avoid = result.get("avoid") or []
        if avoid:
            lines.extend([
                "Avoided first reads:",
                "",
                "| Avoided read |",
                "|---|",
            ])
            lines.extend(f"| `{path}` |" for path in avoid)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_predictor(
    results: list[dict],
    historical_rows: list[dict] | None = None,
    *,
    auto_live_delta_payload: dict | None = None,
    historical_scope: str | None = None,
    historical_config: dict | None = None,
) -> str:
    lines = [
        "# first_moves Predictor Output Comparison",
        "",
        f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]
    if historical_rows:
        lines.extend([
            "## Historical Sample",
            "",
            "Bounded replay over recent mined prompts with observed first reads.",
            "",
        ])
        if historical_scope:
            lines.extend([historical_scope, ""])
        if historical_config:
            lines.extend([render_historical_config(historical_config), ""])
        lines.extend([
            "| Lane | Sessions | Predicted reads | Hits | Precision | Recall | Avg elapsed ms | Logic adds | Logic hits | Live runs | Live hits | Relaxed budgets | Avg effective timeout ms | Auto live cap skips | Timeouts |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for row in historical_rows:
            lines.append(
                f"| {row['lane']} | {int(row['sessions'])} "
                f"| {int(row['predicted_reads'])} "
                f"| {int(row['hits'])} "
                f"| {float(row['precision']):.4f} "
                f"| {float(row['recall']):.4f} "
                f"| {float(row['avg_elapsed_ms']):.1f} "
                f"| {int(row.get('logic_additions') or 0)} "
                f"| {int(row.get('logic_hits') or 0)} "
                f"| {int(row.get('live_logic_runs') or 0)} "
                f"| {int(row.get('live_logic_hits') or 0)} "
                f"| {int(row.get('relaxed_budget_runs') or 0)} "
                f"| {float(row.get('avg_effective_timeout_ms') or 0.0):.1f} "
                f"| {int(row.get('auto_live_cap_skips') or 0)} "
                f"| {int(row['timeouts'])} |"
            )
        if any(int(row.get("auto_live_cap_skips") or 0) for row in historical_rows):
            lines.extend([
                "",
                "`Auto live cap skips` is conservative budget telemetry: it counts "
                "likely auto-live prompts that were clamped before prediction, not "
                "confirmed live Prolog/ProbLog executions.",
            ])
        if any(
            int(row.get("logic_predicted_reads") or 0)
            or int(row.get("live_logic_predicted_reads") or 0)
            or int(row.get("logic_hits") or 0)
            or int(row.get("live_logic_hits") or 0)
            for row in historical_rows
        ):
            aggregate = historical_logic_quality(historical_rows)
            lines.extend([
                "",
                "### Logic Source Quality",
                "",
                "Aggregate logic quality: "
                f"{aggregate['logic_hits']}/{aggregate['logic_predicted_reads']} "
                f"({aggregate['logic_precision']:.4f}) logic hits, "
                f"{aggregate['live_logic_hits']}/{aggregate['live_logic_predicted_reads']} "
                f"({aggregate['live_logic_precision']:.4f}) live hits.",
                "",
                "| Lane | Logic predicted | Logic hits | Logic precision | Live predicted | Live hits | Live precision |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ])
            for row in historical_rows:
                lines.append(
                    f"| {row['lane']} "
                    f"| {int(row.get('logic_predicted_reads') or 0)} "
                    f"| {int(row.get('logic_hits') or 0)} "
                    f"| {float(row.get('logic_precision') or 0.0):.4f} "
                    f"| {int(row.get('live_logic_predicted_reads') or 0)} "
                    f"| {int(row.get('live_logic_hits') or 0)} "
                    f"| {float(row.get('live_logic_precision') or 0.0):.4f} |"
                )
        lines.append("")
    delta_payload = auto_live_delta_payload or {}
    if delta_payload:
        lines.extend([
            "## Auto-Live Cap Delta",
            "",
            "Capped `auto` lane compared with the same sample rerun with auto-live uncapped.",
            "",
            f"Capped baseline source: `{delta_payload.get('capped_baseline_source') or 'unknown'}`.",
            "",
            "| Metric | Capped auto | Uncapped auto | Delta |",
            "|---|---:|---:|---:|",
        ])
        capped = delta_payload.get("capped") or {}
        uncapped = delta_payload.get("uncapped") or {}
        deltas = delta_payload.get("delta") or {}
        for key, label, kind in _AUTO_LIVE_DELTA_METRICS:
            lines.append(
                f"| {label} "
                f"| {_format_delta_value(capped.get(key), kind)} "
                f"| {_format_delta_value(uncapped.get(key), kind)} "
                f"| {_format_delta_value(deltas.get(key), kind)} |"
            )
        lines.extend([
            "",
            "Positive recall or hit deltas are benefit; extra predicted reads, live runs, "
            "elapsed time, or timeouts are cost.",
            "",
        ])
    if results:
        lines.extend([
            "## Direct-Analysis Summary",
            "",
            "| Repo | Lane | Coverage | Avoid hits | Logic hits | Live runs | Elapsed ms | Miss categories |",
            "|---|---|---:|---|---:|---:|---:|---|",
        ])
        for row in summarize_results(results):
            cats = ", ".join(
                f"{name}: {count}" for name, count in row["miss_categories"].items()
            ) or "none"
            elapsed = "" if row.get("elapsed_ms") is None else str(int(row["elapsed_ms"]))
            avoid = ", ".join(f"`{path}`" for path in row.get("avoid_hits") or []) or "none"
            lines.append(
                f"| {row['repo']} | {row['lane']} | "
                f"{row['hits']}/{row['expected']} ({row['coverage']:.1%}) | "
                f"{avoid} | "
                f"{int(row.get('logic_hits') or 0)}/{int(row.get('logic_predicted_reads') or 0)} | "
                f"{int(row.get('live_logic_runs') or 0)} | "
                f"{elapsed} | {cats} |"
            )
        lines.append("")
    for result in results:
        lanes = result.get("lanes") or [{"name": "predictor", **result}]
        lines.extend([
            f"## {result['name']}",
            "",
            f"Root: `{result['root']}`",
            "",
        ])
        for lane in lanes:
            data = lane["predictor"]
            hits, misses = lane["hits"], lane["misses"]
            lines.extend([
                f"### Lane: {lane['name']}",
                "",
                f"Coverage: {len(hits)}/{len(result['expected'])} expected reads in top predictor reads.",
                "",
                "| # | Kind | Path | Confidence | Reason |",
                "|---:|---|---|---:|---|",
            ])
            for idx, move in enumerate(data["moves"], start=1):
                payload = move.get("payload", {})
                path = payload.get("file_path") or payload.get("path") or payload.get("command") or payload
                if isinstance(path, str) and payload.get("file_path"):
                    path = rel(result["root"], path)
                lines.append(
                    f"| {idx} | {move['kind']} | `{path}` | "
                    f"{float(move['confidence']):.2f} | {move['reason']} |"
                )
            lines.extend([
                "",
                "Hits: " + (", ".join(f"`{p}`" for p in hits) if hits else "none"),
                "",
                "Misses: " + (", ".join(f"`{p}`" for p in misses) if misses else "none"),
                "",
                "Avoid hits: " + (
                    ", ".join(f"`{p}`" for p in lane.get("avoid_hits") or [])
                    if lane.get("avoid_hits") else "none"
                ),
                "",
                "Miss categories: " + (
                    ", ".join(
                        f"{name}: {count}"
                        for name, count in (lane.get("miss_categories") or {}).items()
                    ) if lane.get("miss_categories") else "none"
                ),
                "",
                "Raw JSON:",
                "",
                "```json",
                json.dumps(data, indent=2, ensure_ascii=False),
                "```",
                "",
            ])
    return "\n".join(lines).rstrip() + "\n"


def collect(
    *,
    cases: list[dict] | None = None,
    logic_overlay_path: Path | None = None,
    use_logic_overlay: bool = False,
    logic_mode: str = "off",
    logic_timeout_ms: int = move_predictor.DEFAULT_LOGIC_TIMEOUT_MS,
    topic_shards: str = "auto",
    compare_modes: bool = False,
    fresh_structure_only: bool = False,
    logic_overlay_min_score: float = 0.85,
    logic_overlay_max_additions: int = 1,
) -> list[dict]:
    results = []
    case_rows = cases if cases is not None else builtin_cases()
    for raw_case in case_rows:
        case = _normalize_case(raw_case)
        if not case.get("root"):
            continue
        root = Path(case["root"])
        if not root.is_dir():
            continue
        lane_specs = [{
            "name": "selected",
            "use_overlay": use_logic_overlay,
            "logic_mode": logic_mode,
            "timeout": logic_timeout_ms,
            "topics": topic_shards,
            "index_path": None,
            "use_current_structure": True,
            "disable_local_history": False,
        }]
        if fresh_structure_only:
            lane_specs = [{
                "name": "fresh_structure",
                "use_overlay": False,
                "logic_mode": "off",
                "timeout": 750,
                "topics": "off",
                "index_path": REPO / "data" / "missing_first_moves_index.json",
                "use_current_structure": True,
                "disable_local_history": True,
            }]
        elif compare_modes:
            lane_specs = [
                {
                    "name": "baseline",
                    "use_overlay": False,
                    "logic_mode": "off",
                    "timeout": 750,
                    "topics": "auto",
                    "index_path": None,
                    "use_current_structure": True,
                    "disable_local_history": False,
                },
                {
                    "name": "topic_prefer",
                    "use_overlay": False,
                    "logic_mode": "off",
                    "timeout": 750,
                    "topics": "prefer",
                    "index_path": None,
                    "use_current_structure": True,
                    "disable_local_history": False,
                },
                {
                    "name": "cached_overlay",
                    "use_overlay": True,
                    "logic_mode": "cached",
                    "timeout": logic_timeout_ms,
                    "topics": "auto",
                    "index_path": None,
                    "use_current_structure": True,
                    "disable_local_history": False,
                },
                {
                    "name": "live_bounded",
                    "use_overlay": False,
                    "logic_mode": "live_bounded",
                    "timeout": logic_timeout_ms,
                    "topics": "auto",
                    "index_path": None,
                    "use_current_structure": True,
                    "disable_local_history": False,
                },
                {
                    "name": "auto",
                    "use_overlay": True,
                    "logic_mode": "auto",
                    "timeout": logic_timeout_ms,
                    "topics": "prefer",
                    "index_path": None,
                    "use_current_structure": True,
                    "disable_local_history": False,
                },
            ]
        lanes = []
        for lane_spec in lane_specs:
            started = time.time()
            data, reads = predictor_reads(
                root,
                case["prompt"],
                index_path=lane_spec["index_path"],
                logic_overlay_path=logic_overlay_path,
                use_logic_overlay=lane_spec["use_overlay"],
                logic_mode=lane_spec["logic_mode"],
                logic_timeout_ms=lane_spec["timeout"],
                topic_shards=lane_spec["topics"],
                use_current_structure=lane_spec["use_current_structure"],
                disable_local_history=lane_spec["disable_local_history"],
                logic_overlay_min_score=logic_overlay_min_score,
                logic_overlay_max_additions=logic_overlay_max_additions,
            )
            elapsed_ms = int((time.time() - started) * 1000)
            hits, misses = coverage(case["expected"], reads)
            bad_reads = avoid_hits(case.get("avoid") or [], reads)
            lanes.append({
                "name": lane_spec["name"],
                "predictor": data,
                "reads": reads,
                "hits": hits,
                "misses": misses,
                "avoid_hits": bad_reads,
                "elapsed_ms": elapsed_ms,
                "notes": data.get("notes") or [],
                "miss_categories": dict(
                    sorted(Counter(miss_category(path, hits) for path in misses).items())
                ),
            })
        first = lanes[0]
        results.append({
            **case,
            "root": root,
            "predictor": first["predictor"],
            "reads": first["reads"],
            "hits": first["hits"],
            "misses": first["misses"],
            "lanes": lanes,
        })
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-docs", action="store_true")
    parser.add_argument(
        "--direct-out",
        type=Path,
        default=REPO / "docs" / "research" / "first_moves_compare_external_direct.md",
    )
    parser.add_argument(
        "--predictor-out",
        type=Path,
        default=REPO / "docs" / "research" / "first_moves_compare_external_predictor.md",
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=DEFAULT_EXTERNAL_CASES_PATH,
        help=(
            "JSON external-case manifest; falls back to built-in cases if missing "
            "or invalid"
        ),
    )
    parser.add_argument(
        "--historical-out",
        type=Path,
        default=REPO / "docs" / "research" / "first_moves_compare_historical_modes.md",
    )
    parser.add_argument(
        "--historical-auto-uncapped-out",
        type=Path,
        help=(
            "also write a historical replay with auto-live uncapped; "
            "requires --historical-sample"
        ),
    )
    parser.add_argument(
        "--historical-auto-uncapped-summary-out",
        type=Path,
        help=(
            "write compact JSON for the uncapped auto-live historical replay; "
            "requires --historical-sample"
        ),
    )
    parser.add_argument(
        "--logic-overlay",
        type=Path,
        default=REPO / "data" / "first_moves_logic_overlay.json",
        help="optional offline logic overlay JSON to pass into first_moves",
    )
    parser.add_argument(
        "--use-logic-overlay",
        action="store_true",
        help="enable the optional offline logic overlay while collecting predictor output",
    )
    parser.add_argument("--logic-mode", default="off",
                        choices=sorted(move_predictor.LOGIC_MODES))
    parser.add_argument(
        "--logic-timeout-ms",
        type=int,
        default=move_predictor.DEFAULT_LOGIC_TIMEOUT_MS,
    )
    parser.add_argument("--topic-shards", default="auto",
                        choices=sorted(move_predictor.TOPIC_SHARD_MODES))
    parser.add_argument("--compare-modes", action="store_true",
                        help="compare baseline, topic, cached, live, and auto lanes")
    parser.add_argument(
        "--fresh-structure-only",
        action="store_true",
        help=(
            "diagnostic direct-analysis lane with historical index, topic shards, "
            "local history, and logic disabled"
        ),
    )
    parser.add_argument("--historical-sample", type=int, default=0,
                        help="also replay this many mined historical prompts across lanes")
    parser.add_argument(
        "--historical-lanes",
        default=None,
        help=(
            "comma-separated historical lanes to replay "
            f"({', '.join(HISTORICAL_LANES)}); default/all runs every lane"
        ),
    )
    parser.add_argument("--historical-live-limit", type=int, default=10,
                        help="cap expensive live-logic lanes inside --historical-sample")
    parser.add_argument(
        "--historical-auto-live-limit",
        type=int,
        default=None,
        help=(
            "cap likely live-auto attempts inside --historical-sample; "
            "defaults to --historical-live-limit, negative disables the cap"
        ),
    )
    parser.add_argument("--historical-only", action="store_true",
                        help="write only the historical lane comparison doc")
    parser.add_argument("--corpus", type=Path,
                        default=REPO / "data" / "first_moves_corpus.jsonl")
    parser.add_argument("--logic-overlay-min-score", type=float, default=0.85)
    parser.add_argument("--logic-overlay-max-additions", type=int, default=1)
    parser.add_argument(
        "--summary-out",
        type=Path,
        help=(
            "write compact JSON summary for coverage/miss diffs; historical-only "
            "runs write a historical_sample payload"
        ),
    )
    parser.add_argument("--fail-under", type=float,
                        help="return non-zero if any direct-analysis lane falls below this coverage")
    fail_avoid = parser.add_mutually_exclusive_group()
    fail_avoid.add_argument(
        "--fail-on-avoid",
        dest="fail_on_avoid",
        action="store_true",
        default=None,
        help="return non-zero if any avoided read appears in a direct-analysis lane",
    )
    fail_avoid.add_argument(
        "--no-fail-on-avoid",
        dest="fail_on_avoid",
        action="store_false",
        help="do not fail the quality gate on avoided reads",
    )
    args = parser.parse_args(argv)
    wants_uncapped = bool(
        args.historical_auto_uncapped_out
        or args.historical_auto_uncapped_summary_out
    )
    if wants_uncapped and not args.historical_sample:
        parser.error(
            "--historical-auto-uncapped-out and "
            "--historical-auto-uncapped-summary-out require --historical-sample"
        )
    try:
        historical_lane_names = parse_historical_lanes(args.historical_lanes)
    except ValueError as exc:
        parser.error(str(exc))

    cases = [] if args.historical_only else load_external_cases(args.cases)
    results = [] if args.historical_only else collect(
        cases=cases,
        logic_overlay_path=args.logic_overlay,
        use_logic_overlay=args.use_logic_overlay,
        logic_mode=args.logic_mode,
        logic_timeout_ms=args.logic_timeout_ms,
        topic_shards=args.topic_shards,
        compare_modes=args.compare_modes,
        fresh_structure_only=args.fresh_structure_only,
        logic_overlay_min_score=args.logic_overlay_min_score,
        logic_overlay_max_additions=args.logic_overlay_max_additions,
    )
    direct = render_direct(results)
    historical_rows = historical_sample(
        args.corpus,
        limit=args.historical_sample,
        live_limit=args.historical_live_limit,
        logic_overlay_path=args.logic_overlay,
        logic_timeout_ms=args.logic_timeout_ms,
        auto_live_limit=args.historical_auto_live_limit,
        lane_names=historical_lane_names,
    ) if args.historical_sample else []
    capped_auto_rows = historical_rows
    capped_auto_separate = False
    if wants_uncapped and not _lane_row(historical_rows, "auto"):
        capped_auto_rows = historical_sample(
            args.corpus,
            limit=args.historical_sample,
            live_limit=args.historical_live_limit,
            logic_overlay_path=args.logic_overlay,
            logic_timeout_ms=args.logic_timeout_ms,
            auto_live_limit=args.historical_auto_live_limit,
            lane_names={"auto"},
        )
        capped_auto_separate = True
    uncapped_historical_rows = []
    if wants_uncapped:
        uncapped_historical_rows = historical_sample(
            args.corpus,
            limit=args.historical_sample,
            live_limit=args.historical_live_limit,
            logic_overlay_path=args.logic_overlay,
            logic_timeout_ms=args.logic_timeout_ms,
            auto_live_limit=-1,
            lane_names={"auto"},
        )
    uncapped_delta = auto_live_delta(
        capped_auto_rows,
        uncapped_historical_rows,
        capped_baseline_source=(
            "separate_auto_replay" if capped_auto_separate else "primary_historical"
        ),
    )
    historical_scope = historical_scope_note(historical_lane_names)
    historical_lanes = historical_lane_list(historical_lane_names)
    historical_config = historical_config_payload(
        args,
        auto_live_limit=args.historical_auto_live_limit,
        historical_lanes=historical_lanes,
    ) if historical_rows else None
    uncapped_historical_config = historical_config_payload(
        args,
        auto_live_limit=-1,
        historical_lanes=["auto"],
    ) if uncapped_historical_rows else None
    uncapped_scope = (
        "Filtered to the uncapped `auto` lane; capped `auto` baseline was "
        "computed separately because the primary historical replay excluded it."
        if capped_auto_separate
        else "Filtered to the uncapped `auto` lane; unchanged lanes remain "
        "in the capped historical report."
    )
    predictor = render_predictor(
        results,
        historical_rows=historical_rows,
        historical_scope=historical_scope,
        historical_config=historical_config,
    )
    if args.summary_out is not None:
        args.summary_out.parent.mkdir(parents=True, exist_ok=True)
        args.summary_out.write_text(
            json.dumps(
                summary_payload(
                    results,
                    historical_rows,
                    historical_scope=historical_scope,
                    historical_lanes=historical_lanes,
                    historical_config=historical_config,
                ),
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(f"wrote {args.summary_out}")
    if args.historical_auto_uncapped_summary_out is not None:
        args.historical_auto_uncapped_summary_out.parent.mkdir(parents=True, exist_ok=True)
        args.historical_auto_uncapped_summary_out.write_text(
            json.dumps(
                summary_payload(
                    [],
                    uncapped_historical_rows,
                    auto_live_delta_payload=uncapped_delta,
                    historical_scope=uncapped_scope,
                    historical_lanes=["auto"],
                    historical_config=uncapped_historical_config,
                ),
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(f"wrote {args.historical_auto_uncapped_summary_out}")
    if args.write_docs:
        if args.historical_only:
            args.historical_out.parent.mkdir(parents=True, exist_ok=True)
            args.historical_out.write_text(predictor, encoding="utf-8")
            print(f"wrote {args.historical_out}")
        else:
            args.direct_out.parent.mkdir(parents=True, exist_ok=True)
            args.direct_out.write_text(direct, encoding="utf-8")
            args.predictor_out.write_text(predictor, encoding="utf-8")
            print(f"wrote {args.direct_out}")
            print(f"wrote {args.predictor_out}")
            if historical_rows:
                args.historical_out.parent.mkdir(parents=True, exist_ok=True)
                args.historical_out.write_text(
                    render_predictor(
                        [],
                        historical_rows=historical_rows,
                        historical_scope=historical_scope,
                        historical_config=historical_config,
                    ),
                    encoding="utf-8",
                )
                print(f"wrote {args.historical_out}")
    else:
        if not args.historical_only:
            print(direct)
        print(predictor)
    if args.historical_auto_uncapped_out is not None:
        args.historical_auto_uncapped_out.parent.mkdir(parents=True, exist_ok=True)
        args.historical_auto_uncapped_out.write_text(
            render_predictor(
                [],
                historical_rows=uncapped_historical_rows,
                auto_live_delta_payload=uncapped_delta,
                historical_scope=uncapped_scope,
                historical_config=uncapped_historical_config,
            ),
            encoding="utf-8",
        )
        print(f"wrote {args.historical_auto_uncapped_out}")
    fail_on_avoid = args.fail_on_avoid
    if fail_on_avoid is None:
        fail_on_avoid = args.fail_under is not None
    direct_rows = summarize_results(results)
    if quality_gate_failed(direct_rows, args.fail_under, fail_on_avoid=fail_on_avoid):
        print("first_moves quality gate failed", file=sys.stderr)
        for row in direct_rows:
            coverage_value = float(row.get("coverage") or 0.0)
            avoid_count = int(row.get("avoid_hit_count") or 0)
            below = args.fail_under is not None and coverage_value < args.fail_under
            avoided = fail_on_avoid and avoid_count > 0
            if below or avoided:
                print(
                    f"- {row['repo']} {row['lane']}: "
                    f"coverage {coverage_value:.1%}, avoid hits {avoid_count}",
                    file=sys.stderr,
                )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
