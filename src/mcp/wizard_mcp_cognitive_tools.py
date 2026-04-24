from __future__ import annotations

import json
from typing import Any, Callable


DbFactory = Callable[[], Any]


def prepare_context(
    args: dict[str, Any],
    *,
    db: DbFactory,
    schema_context_for_text: Callable[..., tuple[list[dict], list[dict], list[dict]]],
    schema_examples_for_schema: Callable[..., list[dict]],
) -> dict[str, Any]:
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

    seen_ids: set[int] = set()

    def _dedup(mems: list[dict[str, Any]]) -> list[dict[str, Any]]:
        unique = []
        for memory in mems:
            if memory["id"] not in seen_ids:
                seen_ids.add(memory["id"])
                unique.append(memory)
        return unique

    compiled_procedure = None
    compiled_patterns = db().get_compiled_patterns()
    task_words = set(task.lower().split())
    for pattern in compiled_patterns:
        name_words = set(pattern["pattern_name"].replace("_", " ").lower().split())
        if task_words & name_words:
            compiled_procedure = {
                "pattern": pattern["pattern_name"],
                "steps": json.loads(pattern["steps"]),
                "success_count": pattern["success_count"],
                "message": (
                    f"Compiled procedure found ({pattern['success_count']} successes). "
                    "Follow these steps."
                ),
            }
            break

    schemas: list[dict[str, Any]] = []
    schema_examples: list[dict[str, Any]] = []
    schema_counterexamples: list[dict[str, Any]] = []
    try:
        schemas, schema_examples, schema_counterexamples = schema_context_for_text(
            task, domain, max_schemas=3, examples_per_schema=2
        )
        schemas = _dedup(schemas)
    except Exception:
        schemas = []
        schema_examples = []
        schema_counterexamples = []

    memories = _dedup(schema_examples + db().recall_memories(query=task, max_results=5))
    if domain:
        domain_memories = _dedup(db().recall_memories(category=domain, max_results=3))
        memories.extend(domain_memories)

    procedures = _dedup(
        db().recall_memories(query=task, memory_type="procedural", max_results=3)
    )
    episodes = _dedup(
        db().recall_memories(query=task, memory_type="episodic", max_results=3)
    )
    antipatterns = _dedup(db().recall_memories(category="antipattern", max_results=5))

    past_impasses = db().find_similar_impasse(task)
    impasse_warnings = []
    for impasse in past_impasses[:2]:
        if impasse.get("resolution"):
            impasse_warnings.append(
                {
                    "past_problem": impasse["stuck_description"][:100],
                    "resolution": impasse["resolution"][:200],
                    "message": "Past impasse on similar task — solution is known",
                }
            )

    try:
        db().decay_memories()
    except Exception:
        pass

    def _compact_text(text: str, max_len: int) -> tuple[str, bool]:
        compact = " ".join((text or "").split())
        if len(compact) > max_len:
            return compact[:max_len] + "...", True
        return compact, False

    def _fmt(memory: dict[str, Any], max_len: int = 180) -> dict[str, Any]:
        entry = {
            "title": memory["title"],
            "type": memory["memory_type"],
            "confidence": memory["confidence"],
        }
        content_preview, truncated = _compact_text(memory["content"], max_len)
        entry["content"] = content_preview
        if truncated:
            entry["truncated"] = True
        if "_score" in memory:
            entry["relevance_score"] = memory["_score"]
        return entry

    def _fmt_schema(memory: dict[str, Any]) -> dict[str, Any]:
        entry = _fmt(memory, max_len=220)
        entry["id"] = memory.get("id")
        entry["schema_type"] = memory.get("schema_type")
        entry["relation_pattern"] = memory.get("relation_pattern")
        entry["roles"] = memory.get("role_labels", [])
        entry["transfer_success_rate"] = memory.get("transfer_success_rate")
        entry["grounded_examples"] = len(
            schema_examples_for_schema(memory, domain, max_results=4)
        )
        return entry

    def _fmt_schema_example(memory: dict[str, Any]) -> dict[str, Any]:
        entry = _fmt(memory, max_len=220)
        entry["id"] = memory.get("id")
        grounded_schema = memory.get("grounded_schema") or {}
        entry["schema_memory_id"] = grounded_schema.get("memory_id")
        entry["schema_type"] = grounded_schema.get("schema_type")
        entry["relation_pattern"] = grounded_schema.get("relation_pattern")
        return entry

    def _cap(items: list[dict[str, Any]], limit: int) -> tuple[list[dict[str, Any]], int]:
        hidden = max(0, len(items) - limit)
        return items[:limit], hidden

    formatted_schemas, hidden_schemas = _cap(
        [_fmt_schema(memory) for memory in schemas], section_limits["schemas"]
    )
    formatted_schema_examples, hidden_schema_examples = _cap(
        [_fmt_schema_example(memory) for memory in schema_examples],
        section_limits["schema_examples"],
    )
    formatted_schema_counterexamples, hidden_schema_counterexamples = _cap(
        [_fmt_schema_example(memory) for memory in schema_counterexamples],
        section_limits["schema_counterexamples"],
    )
    formatted_memories, hidden_memories = _cap(
        [_fmt(memory) for memory in memories], section_limits["relevant_memories"]
    )
    formatted_procedures, hidden_procedures = _cap(
        [_fmt(memory) for memory in procedures], section_limits["procedures"]
    )
    formatted_episodes, hidden_episodes = _cap(
        [_fmt(memory) for memory in episodes], section_limits["past_episodes"]
    )
    formatted_warnings, hidden_warnings = _cap(
        [_fmt(memory) for memory in antipatterns], section_limits["warnings"]
    )

    briefing: dict[str, Any] = {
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
    omitted_counts = {key: value for key, value in omitted_counts.items() if value > 0}
    if omitted_counts:
        briefing["omitted_counts"] = omitted_counts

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
        for impasse in impasse_warnings[: section_limits["past_impasse_resolutions"]]:
            compact_impasses.append(
                {
                    "past_problem": _compact_text(impasse.get("past_problem", ""), 80)[0],
                    "resolution": _compact_text(impasse.get("resolution", ""), 140)[0],
                    "message": impasse.get("message"),
                }
            )
        briefing["past_impasse_resolutions"] = compact_impasses
        hidden_impasses = max(
            0, len(impasse_warnings) - section_limits["past_impasse_resolutions"]
        )
        if hidden_impasses > 0:
            briefing.setdefault("omitted_counts", {})[
                "past_impasse_resolutions"
            ] = hidden_impasses

    return {"status": "ok", "briefing": briefing}


def check_antipatterns(
    args: dict[str, Any],
    *,
    db: DbFactory,
    prolog_available: bool,
    prolog_kbs: dict[str, Any],
    prolog_module: Any,
) -> dict[str, Any]:
    warnings = []
    action = args["proposed_action"].lower()
    lines = args.get("lines_changed", 0)
    is_retry = args.get("is_retry", False)
    modifies_config = args.get("modifies_config", False)

    if lines and lines > 50:
        warnings.append(
            {
                "pattern": "large_rewrite",
                "severity": "high",
                "message": (
                    f"Changing {lines} lines at once. Break into incremental "
                    "steps and verify each."
                ),
                "suggestion": "Use bridge approach: change <50 lines, test, then proceed.",
            }
        )

    if is_retry:
        warnings.append(
            {
                "pattern": "retry_same_fix",
                "severity": "high",
                "message": (
                    "This is a retry of a previous attempt. Try a fundamentally "
                    "different approach."
                ),
                "suggestion": (
                    "List all approaches tried, identify root cause, try something new."
                ),
            }
        )

    if modifies_config and any(
        word in action for word in ["workaround", "hack", "override", "force", "skip"]
    ):
        warnings.append(
            {
                "pattern": "tool_workaround",
                "severity": "medium",
                "message": (
                    "This looks like a tool workaround. Consider upgrading the tool "
                    "instead."
                ),
                "suggestion": (
                    "Try: pip install X --upgrade, or update the tool version directly."
                ),
            }
        )

    if any(
        phrase in action
        for phrase in [
            "while we're at it",
            "also refactor",
            "clean up",
            "improve",
            "add comments",
            "add docstrings",
            "add type hints",
        ]
    ):
        warnings.append(
            {
                "pattern": "scope_creep",
                "severity": "medium",
                "message": "This may be scope creep. Re-read the original request.",
                "suggestion": (
                    "Only do what was asked. Save improvements for a separate task."
                ),
            }
        )

    if any(word in action for word in ["explore", "search", "investigate", "understand"]):
        stop_words = {
            "the",
            "a",
            "an",
            "is",
            "to",
            "and",
            "or",
            "in",
            "for",
            "of",
            "investigate",
            "explore",
            "search",
            "understand",
            "check",
            "look",
            "find",
            "about",
            "how",
            "what",
            "why",
            "issues",
            "problems",
        }
        content_words = [word for word in action.split() if word.lower() not in stop_words]
        search_query = " ".join(content_words) if content_words else args["proposed_action"]
        memories = db().recall_memories(query=search_query, max_results=1)
        if memories:
            warnings.append(
                {
                    "pattern": "re_research",
                    "severity": "low",
                    "message": (
                        f"Memory already exists about this: '{memories[0]['title']}'. "
                        "Read it first."
                    ),
                    "suggestion": "Check recall_memories before exploring.",
                }
            )

    if prolog_available:
        try:
            ap_kb_name = "_antipatterns"
            if ap_kb_name not in prolog_kbs:
                ap_rules = [
                    f"lines_changed({lines or 0})",
                    f"is_retry({'yes' if is_retry else 'no'})",
                    f"modifies_config({'yes' if modifies_config else 'no'})",
                    "antipattern(large_rewrite) :- lines_changed(N), N > 50",
                    "antipattern(retry_same_fix) :- is_retry(yes)",
                    "antipattern(config_hack) :- modifies_config(yes)",
                    "risky(Action) :- antipattern(large_rewrite)",
                    "risky(Action) :- antipattern(retry_same_fix)",
                ]
                kb = prolog_module.KnowledgeBase(ap_kb_name)
                kb(ap_rules)
                prolog_kbs[ap_kb_name] = kb
            else:
                kb = prolog_kbs[ap_kb_name]
                kb(
                    [
                        f"lines_changed({lines or 0})",
                        f"is_retry({'yes' if is_retry else 'no'})",
                        f"modifies_config({'yes' if modifies_config else 'no'})",
                    ]
                )
        except Exception:
            pass

    return {
        "status": "ok",
        "safe_to_proceed": len(warnings) == 0,
        "warnings": warnings,
        "warning_count": len(warnings),
    }


def reflect(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    goal = args["goal"]
    current = args["current_state"]
    attempts = args.get("attempts_on_current_step", 1)

    result = {"on_track": True, "circular_detected": False, "recommendations": []}

    if attempts >= 3:
        result["circular_detected"] = True
        result["on_track"] = False
        result["recommendations"].append(
            "IMPASSE DETECTED (SOAR pattern): You've tried this step 3+ times. "
            "STOP RETRYING. Use detect_impasse tool to create a subgoal. "
            "Decompose the blocking issue and resolve it independently."
        )
        past_impasses = db().find_similar_impasse(goal)
        if past_impasses:
            for impasse in past_impasses[:2]:
                if impasse.get("resolution"):
                    result["recommendations"].append(
                        f"PAST RESOLUTION: '{impasse['resolution']}' "
                        f"(for: '{impasse['stuck_description'][:60]}')"
                    )

    problem_keywords = ["error", "failed", "broken", "crash", "bug", "wrong"]
    if any(keyword in current.lower() for keyword in problem_keywords):
        result["recommendations"].append(
            "Problems detected in current state. Before retrying, ensure you "
            "understand the root cause."
        )

    stop_words = {
        "the",
        "a",
        "an",
        "is",
        "to",
        "and",
        "or",
        "in",
        "for",
        "of",
        "on",
        "it",
        "this",
        "that",
        "was",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "will",
        "would",
        "could",
        "should",
        "can",
        "i",
        "am",
        "are",
        "we",
        "my",
        "not",
        "no",
        "but",
        "with",
        "from",
    }
    goal_words = set(goal.lower().split()) - stop_words
    current_words = set(current.lower().split()) - stop_words
    actions = args.get("actions_taken", "")
    if actions:
        current_words |= set(actions.lower().split()) - stop_words
    overlap = goal_words & current_words
    if len(overlap) < len(goal_words) * 0.2 and len(goal_words) > 3:
        result["recommendations"].append(
            "Possible GOAL DRIFT: Original request mentioned concepts not in "
            "current state. Re-read the original request and verify you're still "
            "working toward it."
        )

    if not result["on_track"] or result["circular_detected"]:
        title = f"Reflection: issues detected while working on '{goal[:50]}'"
        content = (
            f"Goal: {goal}\nState: {current}\nIssues: "
            f"{'; '.join(result['recommendations'])}"
        )
        existing = db().find_duplicate_memory(title, content)
        if not existing:
            db().save_memory(
                memory_type="episodic",
                title=title,
                content=content,
                category="debugging",
                keywords="reflection,stuck,circular",
                confidence=0.7,
                source="auto",
            )

    return {"status": "ok", **result}


def confidence_check(
    args: dict[str, Any],
    *,
    db: DbFactory,
    assess_action: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    evidence_db = 0.0
    concerns = []

    if args.get("have_read_target", False):
        evidence_db += 6.0
    else:
        evidence_db -= 10.0
        concerns.append("Haven't read the target file — read it first (-10 db)")

    if args.get("similar_failed_before", False):
        evidence_db -= 6.0
        concerns.append("Similar action failed before — try different approach (-6 db)")

    if args.get("dependencies_clear", False):
        evidence_db += 3.0
    else:
        evidence_db -= 6.0
        concerns.append("Dependencies unclear — verify prerequisites (-6 db)")

    stop_words = {
        "the",
        "a",
        "an",
        "is",
        "to",
        "and",
        "or",
        "in",
        "for",
        "of",
        "edit",
        "modify",
        "change",
        "update",
        "add",
        "remove",
        "fix",
    }
    action_words = [
        word for word in args["action"].lower().split() if word not in stop_words
    ]
    search_query = " ".join(action_words) if action_words else args["action"]
    memories = db().recall_memories(
        query=search_query, memory_type="episodic", max_results=3
    )
    for memory in memories:
        content = memory.get("content", "").lower()
        if any(keyword in content for keyword in ["failed", "error", "wrong", "broke"]):
            evidence_db -= 3.0
            concerns.append(f"Past issue: {memory['title']} (-3 db)")
        elif any(
            keyword in content for keyword in ["success", "fixed", "worked", "resolved"]
        ):
            evidence_db += 3.0

    procedures = db().recall_memories(
        query=search_query, memory_type="procedural", max_results=1
    )
    if procedures:
        evidence_db += 6.0

    past_impasses = db().find_similar_impasse(args["action"])
    if past_impasses:
        evidence_db += 3.0

    world = args.get("world_assumption", "closed")
    if world == "open" and not memories:
        evidence_db -= 3.0
        concerns.append(
            "Open world assumption + no prior knowledge → extra uncertainty (-3 db)"
        )

    for memory in memories:
        status = memory.get("epistemic_status", "believed")
        if status == "known":
            evidence_db += 1.0
        elif status == "suspected":
            evidence_db -= 1.0
            concerns.append(
                f"Memory '{memory['title'][:30]}' has status 'suspected' (-1 db)"
            )
        elif status == "disproven":
            evidence_db -= 2.0
            concerns.append(
                f"Memory '{memory['title'][:30]}' is DISPROVEN — ignore it (-2 db)"
            )

    odds = 10 ** (evidence_db / 10.0)
    probability = odds / (1.0 + odds) if odds < 1e15 else 1.0
    score = max(0.0, min(1.0, probability))

    level = "HIGH" if evidence_db > 6 else "MEDIUM" if evidence_db > -3 else "LOW"

    result: dict[str, Any] = {
        "confidence": round(score, 2),
        "evidence_db": round(evidence_db, 1),
        "level": level,
        "concerns": concerns,
        "recommendation": (
            f"Proceed normally ({evidence_db:+.0f} db)"
            if level == "HIGH"
            else f"Proceed with caution, state assumptions ({evidence_db:+.0f} db)"
            if level == "MEDIUM"
            else f"STOP — address concerns before proceeding ({evidence_db:+.0f} db)"
        ),
    }

    db().log_calibration(evidence_db, level, args["action"])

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
        pass

    return {"status": "ok", **result}
