from __future__ import annotations

import json
import math
import re
from typing import Any, Callable


DbFactory = Callable[[], Any]


def bayesian_confidence(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    task = args["task"]
    hypotheses = args["hypotheses"]
    evidence_items = args.get("evidence", [])
    session_id = args.get("session_id", "default")

    if len(hypotheses) < 2:
        hypothesis_name = hypotheses[0]["name"] if hypotheses else task
        prior = hypotheses[0].get("prior_db", 0.0) if hypotheses else 0.0
        hypotheses = [
            {"name": hypothesis_name, "prior_db": prior},
            {"name": f"Not: {hypothesis_name}", "prior_db": -prior},
        ]

    h_ids = db().create_hypothesis_set(session_id, task, hypotheses)

    results = []
    for hypothesis, hypothesis_id in zip(hypotheses, h_ids):
        current_db = hypothesis.get("prior_db", 0.0)
        last_alpha = None
        last_beta = None
        last_variance = None
        last_probability = None
        last_credible = None
        last_obs_count = 0.0
        for evidence in evidence_items:
            target = evidence.get("supports_hypothesis", hypotheses[0]["name"])
            strength = evidence.get("strength_db", 3.0)
            if target == hypothesis["name"]:
                likelihood_db = strength
            else:
                likelihood_db = -strength / max(len(hypotheses) - 1, 1)
            result = db().update_hypothesis_evidence(
                hypothesis_id, evidence["description"], likelihood_db
            )
            if "current_db" in result:
                current_db = result["current_db"]
            if "alpha" in result:
                last_alpha = result["alpha"]
                last_beta = result["beta"]
                last_variance = result["posterior_variance"]
                last_probability = result["posterior_probability"]
                last_credible = result.get("credible_interval_95")
                last_obs_count = result.get("observation_count", 0.0)

        row = {
            "hypothesis": hypothesis["name"],
            "prior_db": round(hypothesis.get("prior_db", 0.0), 1),
            "posterior_db": round(current_db, 1),
            "level": "HIGH" if current_db > 10 else "MEDIUM" if current_db > 0 else "LOW",
            "id": hypothesis_id,
        }
        if last_alpha is not None:
            row["alpha"] = last_alpha
            row["beta"] = last_beta
            row["posterior_probability"] = last_probability
            row["posterior_variance"] = last_variance
            if last_credible is not None:
                row["credible_interval_95"] = last_credible
            row["observation_count"] = last_obs_count
        results.append(row)

    results.sort(key=lambda row: row["posterior_db"], reverse=True)
    best = results[0]
    second = results[1] if len(results) > 1 else {"posterior_db": -999}
    separation = best["posterior_db"] - second["posterior_db"]

    if best["posterior_db"] < 0:
        recommendation = "STOP — no hypothesis has positive evidence. Gather more information."
    elif separation < 6:
        recommendation = (
            f"UNCERTAIN — top hypotheses within {separation:.0f} db. "
            f"Seek evidence to distinguish '{best['hypothesis']}' from "
            f"'{second.get('hypothesis', '?')}'."
        )
    elif best["posterior_db"] > 10:
        recommendation = (
            f"PROCEED — '{best['hypothesis']}' strongly supported "
            f"({best['posterior_db']:.0f} db)."
        )
    else:
        recommendation = (
            f"CAUTION — '{best['hypothesis']}' moderately supported "
            f"({best['posterior_db']:.0f} db)."
        )

    db().log_calibration(best["posterior_db"], best["level"], task, domain=None)

    return {
        "status": "ok",
        "hypotheses": results,
        "best": best["hypothesis"],
        "separation_db": round(separation, 1),
        "recommendation": recommendation,
        "jaynes_note": "Evidence in decibels: +10db=10:1 odds, +20db=100:1, +30db=1000:1",
    }


def update_evidence(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    result = db().update_hypothesis_evidence(
        int(args["hypothesis_id"]), args["evidence"], float(args["strength_db"])
    )
    return {"status": "ok", **result}


def resolve_hypothesis(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    db().resolve_hypothesis(int(args["hypothesis_id"]), args["outcome"])
    return {
        "status": "ok",
        "message": f"Hypothesis {args['hypothesis_id']} resolved as {args['outcome']}",
    }


def multi_hypothesis(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    problem = args["problem"]
    hypotheses = args["hypotheses"]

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
            query=search_query, memory_type="episodic", max_results=3
        )
        if not memories:
            return 0.0, None

        hypothesis_terms = _terms(name)
        problem_terms = _terms(problem)
        best_match = None
        best_overlap = 0

        for memory in memories:
            memory_text = " ".join(
                [memory.get("title", ""), memory.get("content", ""), memory.get("keywords", "")]
            )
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

        content = " ".join(
            [best_match.get("title", ""), best_match.get("content", "")]
        ).lower()
        if any(word in content for word in ("success", "fixed", "worked")):
            return 3.0, "past success found in relevant memory"
        if any(word in content for word in ("failed", "error", "wrong")):
            return -3.0, "past failure found in relevant memory"
        return 0.0, None

    if len(hypotheses) < 2:
        return {
            "status": "error",
            "message": (
                "Jaynes principle: ALWAYS enumerate at least 2 hypotheses. "
                "What alternative explanations exist?"
            ),
        }

    scored = []
    for hypothesis in hypotheses:
        prior = hypothesis.get("prior_db", 0.0)
        evidence_for = hypothesis.get("evidence_for", [])
        evidence_against = hypothesis.get("evidence_against", [])

        total_db = prior
        evidence_log = []
        for evidence in (evidence_for if isinstance(evidence_for, list) else [evidence_for]):
            if isinstance(evidence, dict):
                total_db += evidence.get("strength_db", 3.0)
                evidence_log.append(
                    f"+{evidence.get('strength_db', 3.0)}db: "
                    f"{evidence.get('description', evidence)}"
                )
            elif isinstance(evidence, str) and evidence:
                total_db += 3.0
                evidence_log.append(f"+3db: {evidence}")
        for evidence in (
            evidence_against if isinstance(evidence_against, list) else [evidence_against]
        ):
            if isinstance(evidence, dict):
                total_db -= evidence.get("strength_db", 3.0)
                evidence_log.append(
                    f"-{evidence.get('strength_db', 3.0)}db: "
                    f"{evidence.get('description', evidence)}"
                )
            elif isinstance(evidence, str) and evidence:
                total_db -= 3.0
                evidence_log.append(f"-3db: {evidence}")

        memory_bonus, memory_reason = _memory_bonus(hypothesis)
        if memory_bonus > 0:
            evidence_log.append(f"+{memory_bonus:.0f}db: {memory_reason}")
        elif memory_bonus < 0:
            evidence_log.append(f"{memory_bonus:.0f}db: {memory_reason}")
        total_db += memory_bonus

        odds = 10 ** (total_db / 10.0)
        probability = odds / (1.0 + odds) if odds < 1e15 else 1.0
        scored.append(
            {
                "hypothesis": hypothesis.get("name", "unnamed"),
                "reasoning": hypothesis.get("reasoning", ""),
                "prior_db": round(prior, 1),
                "posterior_db": round(total_db, 1),
                "probability": round(probability, 3),
                "evidence_log": evidence_log,
                "level": "HIGH" if total_db > 10 else "MEDIUM" if total_db > 0 else "LOW",
            }
        )

    scored.sort(key=lambda item: item["posterior_db"], reverse=True)
    best = scored[0]
    second = scored[1] if len(scored) > 1 else None

    total_weight = sum(item["probability"] for item in scored)
    if total_weight > 0:
        for item in scored:
            item["cisc_weight"] = round(item["probability"] / total_weight, 3)
    agreement = best["probability"] / total_weight if total_weight > 0 else 0
    cisc_action = None
    if agreement < 0.4:
        cisc_action = "LOW AGREEMENT — hypotheses are split. Need more evidence."
    elif agreement > 0.7:
        cisc_action = "HIGH AGREEMENT — strong consensus on best hypothesis."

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

    if all(item["posterior_db"] < -3 for item in scored):
        action = (
            "ALL hypotheses unlikely (< -3 db). You may be missing the real "
            "explanation. Step back and reconsider the problem from scratch."
        )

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


def record_procedure(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    if args.get("success", True):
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
        if result.get("compiled") and result.get("count") == 3:
            steps_text = "\n".join(f"{index + 1}. {step}" for index, step in enumerate(steps))
            db().save_memory(
                memory_type="procedural",
                title=f"Compiled procedure: {args['pattern_name']}",
                content=f"Steps:\n{steps_text}",
                category="procedure",
                keywords=args["pattern_name"].replace("_", ","),
                confidence=0.9,
                source="compiled",
            )
    else:
        db().record_pattern_failure(args["pattern_name"])
        result = {"pattern": args["pattern_name"], "recorded": "failure"}
    return {"status": "ok", **result}


def recall_procedure(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    query = args["query"]
    matches = db().recall_procedure(query=query)
    if matches:
        def _parse_steps(raw: Any) -> Any:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, str):
                parsed = json.loads(parsed)
            return parsed

        first = matches[0]
        return {
            "status": "ok",
            "found": True,
            "pattern": first["pattern_name"],
            "steps": _parse_steps(first["steps"]),
            "success_count": first["success_count"],
            "fail_count": first.get("fail_count", 0),
            "message": (
                f"Compiled procedure found ({first['success_count']} successes). "
                "Follow these steps."
            ),
            "additional_matches": [
                {
                    "pattern": pattern["pattern_name"],
                    "steps": _parse_steps(pattern["steps"]),
                    "success_count": pattern["success_count"],
                }
                for pattern in matches[1:4]
            ],
        }

    memories = db().recall_memories(query=query, memory_type="procedural", max_results=3)
    if memories:
        return {
            "status": "ok",
            "found": True,
            "from_memory": [
                {
                    "title": memory["title"],
                    "content": memory["content"][:500],
                    "confidence": memory["confidence"],
                }
                for memory in memories
            ],
        }

    return {
        "status": "ok",
        "found": False,
        "message": (
            f"No compiled procedure found for '{query}'. Proceed manually and "
            "record the steps."
        ),
    }


def detect_impasse(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    goal = args["original_goal"]
    stuck = args["stuck_on"]
    attempts = int(args.get("attempts", 3))
    approaches = args.get("approaches_tried", [])

    past = db().find_similar_impasse(goal)
    past_resolutions = []
    for impasse in past:
        if impasse.get("resolution"):
            past_resolutions.append(
                {
                    "past_goal": impasse["original_goal"],
                    "past_stuck": impasse["stuck_description"],
                    "resolution": impasse["resolution"],
                }
            )

    impasse_id = db().create_impasse(goal, stuck, attempts)
    subgoal_suggestions = []
    stuck_lower = stuck.lower()

    if any(word in stuck_lower for word in ["compile", "build", "link", "cmake"]):
        subgoal_suggestions = [
            "Isolate the exact error: which file, which line?",
            "Check if dependencies are installed and correct version",
            "Try building with verbose output to see full error chain",
            "Search project memories for similar build issues",
        ]
    elif any(word in stuck_lower for word in ["test", "assert", "fail", "expect"]):
        subgoal_suggestions = [
            "Run the single failing test in isolation with verbose output",
            "Check what the test actually expects vs what it gets",
            "Verify test fixtures/setup are correct",
            "Check if the test worked before and what changed",
        ]
    elif any(word in stuck_lower for word in ["crash", "segfault", "exception", "error"]):
        subgoal_suggestions = [
            "Get the exact error message and stack trace",
            "Reproduce with minimal input",
            "Check if the error is in our code or a dependency",
            "Search memories for this exact error",
        ]
    else:
        subgoal_suggestions = [
            f"Break '{stuck}' into smaller testable steps",
            "Identify the FIRST step that fails and focus only on that",
            "Search for similar solved problems in memories",
            "Try the simplest possible version of the solution",
        ]

    if past_resolutions:
        subgoal_suggestions.insert(
            0,
            f"PAST RESOLUTION FOUND: '{past_resolutions[0]['resolution']}' "
            f"(for similar problem: '{past_resolutions[0]['past_stuck']}')",
        )

    return {
        "status": "ok",
        "impasse_id": impasse_id,
        "original_goal": goal,
        "stuck_on": stuck,
        "attempts": attempts,
        "approaches_tried": approaches,
        "past_resolutions": past_resolutions[:3],
        "subgoal_suggestions": subgoal_suggestions,
        "action": (
            f"STOP RETRYING after {attempts} attempts. "
            f"Create a subgoal to investigate WHY '{stuck}' is happening. "
            "Resolve the subgoal first, then return to the original goal."
        ),
        "message": (
            f"Impasse detected after {attempts} attempts. Stop retrying the same "
            "approach and use a subgoal."
        ),
    }


def abductive_explain(
    args: dict[str, Any],
    *,
    db: DbFactory,
    schema_context_for_text: Callable[..., tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]],
    persist_tool_schema_handoff: Callable[[str, dict[str, Any], dict[str, Any]], list[int]],
) -> dict[str, Any]:
    observations = args["observations"]
    context = args.get("context", "")
    domain = args.get("domain", "general")
    max_h = int(args.get("max_hypotheses", 5))

    if not observations:
        return {"status": "error", "message": "At least one observation required"}

    search_query = " ".join(observations[:3])
    past_memories = db().recall_memories(query=search_query, max_results=5)
    past_impasses = db().find_similar_impasse(search_query)
    schema_query = " ".join(observations[:3]) + (" " + context if context else "")
    matched_schemas, schema_examples, schema_counterexamples = schema_context_for_text(
        schema_query,
        domain,
        max_schemas=3,
        examples_per_schema=2,
    )
    past_memories = schema_examples + past_memories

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

    hypotheses = []
    domain_templates = templates.get(domain, templates["general"])
    schema_templates = []
    for schema in matched_schemas:
        schema_type = schema.get("schema_type", "relation")
        statement = schema.get("canonical_statement") or schema.get("content", "")
        relation_pattern = schema.get("relation_pattern") or schema_type
        roles = schema.get("role_labels", [])
        schema_templates.append(
            (
                f"Schema match: {schema_type}",
                statement,
                3,
                {
                    "schema_memory_id": schema["id"],
                    "schema_type": schema_type,
                    "relation_pattern": relation_pattern,
                    "roles": roles,
                },
            )
        )
    combined_templates = [(name, reasoning, base, None) for name, reasoning, base in domain_templates]
    combined_templates.extend(schema_templates)

    for name, reasoning, base_plausibility, schema_meta in combined_templates:
        obs_lower = [obs.lower() for obs in observations]
        all_h_words = set(name.lower().split()) | set(reasoning.lower().split())

        explained = 0
        for obs in obs_lower:
            if set(obs.split()) & all_h_words:
                explained += 1
        explanatory_power = explained / len(observations) if observations else 0
        simplicity = max(0.1, 1.0 - len(reasoning.split()) / 30)

        memory_boost = 0.0
        for memory in past_memories:
            memory_text = f"{memory.get('title', '')} {memory.get('content', '')}".lower()
            if any(word in memory_text for word in name.lower().split() if len(word) >= 4):
                memory_boost += 0.5
        for impasse in past_impasses:
            resolution = (impasse.get("resolution") or "").lower()
            if any(word in resolution for word in name.lower().split() if len(word) >= 4):
                memory_boost += 1.0
        if schema_meta:
            memory_boost += 0.8

        plausibility = min(1.0, (base_plausibility / 3) + memory_boost * 0.3)
        testability = 0.8
        cost_efficiency = simplicity
        score = (
            explanatory_power * 0.30
            + simplicity * 0.15
            + plausibility * 0.30
            + testability * 0.10
            + cost_efficiency * 0.15
        )

        odds = max(0.01, score) / max(0.01, 1 - score)
        score_db = round(10 * math.log10(max(0.001, odds)), 1)

        row: dict[str, Any] = {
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
            ],
        }
        if schema_meta:
            row["schema_template"] = schema_meta
        hypotheses.append(row)

    hypotheses.sort(key=lambda item: item["score"], reverse=True)
    hypotheses = hypotheses[:max_h]

    if hypotheses:
        top = hypotheses[0]
        separation = top["score_db"] - hypotheses[1]["score_db"] if len(hypotheses) >= 2 else 0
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
        "matched_schemas": [
            {
                "memory_id": schema["id"],
                "schema_type": schema.get("schema_type"),
                "canonical_statement": schema.get("canonical_statement"),
                "relation_pattern": schema.get("relation_pattern"),
            }
            for schema in matched_schemas
        ],
        "schema_examples": [
            {
                "memory_id": memory["id"],
                "title": memory.get("title"),
                "schema_type": (memory.get("grounded_schema") or {}).get("schema_type"),
            }
            for memory in schema_examples
        ],
        "schema_counterexamples": [
            {
                "memory_id": memory["id"],
                "title": memory.get("title"),
                "schema_type": (memory.get("grounded_schema") or {}).get("schema_type"),
            }
            for memory in schema_counterexamples
        ],
        "past_impasse_matches": len(past_impasses),
        "recommendation": recommendation,
        "next_step": "Use multi_hypothesis or bayesian_confidence to evaluate these with evidence",
    }
    schema_ids = persist_tool_schema_handoff("abductive_explain", args, result)
    if schema_ids:
        result["persisted_schema_ids"] = schema_ids
    return result


def memory_revise(
    args: dict[str, Any],
    *,
    db: DbFactory,
    invalidate_current_project_memory_cache: Callable[[], Any],
) -> dict[str, Any]:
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

    return {
        "status": "ok",
        **result,
        "message": ". ".join(msg_parts),
        "cache_invalidation": invalidate_current_project_memory_cache(),
    }


def validate_memory(
    args: dict[str, Any],
    *,
    db: DbFactory,
    invalidate_current_project_memory_cache: Callable[[], Any],
    current_time_ms: int,
) -> dict[str, Any]:
    memory_id = int(args["memory_id"])
    verification_result = args["verification_result"]
    method = args.get("verification_method", "manual_check")
    evidence = args.get("evidence", "")

    if verification_result == "confirmed":
        db().set_epistemic_status(memory_id, "known", method)
        msg = f"Memory #{memory_id} promoted to KNOWN (verified by {method})"
    elif verification_result == "contradicted":
        db().set_epistemic_status(memory_id, "disproven", method)
        db().add_defeater(
            target_id=memory_id,
            target_type="memory",
            defeater_type="rebutting",
            description=f"Contradicted by verification: {evidence[:200]}",
            source_evidence=method,
        )
        msg = f"Memory #{memory_id} demoted to DISPROVEN (rebutting defeater added)"
    elif verification_result == "uncertain":
        db().set_epistemic_status(memory_id, "suspected", method)
        msg = f"Memory #{memory_id} marked as SUSPECTED (verification inconclusive)"
    else:
        return {"status": "error", "message": f"Unknown result: {verification_result}"}

    with db().get_db() as conn:
        conn.execute(
            "INSERT INTO belief_revision_log "
            "(operation, memory_id, new_content, reason, created_at) "
            "VALUES ('validate', ?, ?, ?, ?)",
            (memory_id, evidence[:500], f"Validation via {method}: {verification_result}", current_time_ms),
        )

    return {
        "status": "ok",
        "message": msg,
        "new_status": verification_result,
        "cache_invalidation": invalidate_current_project_memory_cache(),
    }


def add_defeater(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    defeater_id = db().add_defeater(
        target_id=int(args["target_id"]),
        target_type=args.get("target_type", "memory"),
        defeater_type=args["defeater_type"],
        description=args["description"],
        source_evidence=args.get("source_evidence"),
    )
    return {
        "status": "ok",
        "defeater_id": defeater_id,
        "message": f"{args['defeater_type'].capitalize()} defeater #{defeater_id} recorded. "
        f"Memory/hypothesis #{args['target_id']} now has an active defeater.",
    }


def get_defeaters(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    defeaters = db().get_defeaters(
        target_id=int(args["target_id"]),
        target_type=args.get("target_type", "memory"),
    )
    if not defeaters:
        return {
            "status": "ok",
            "defeaters": [],
            "count": 0,
            "message": "No active defeaters. Belief is undefeated.",
        }

    return {
        "status": "ok",
        "defeaters": [
            {
                "id": defeater["id"],
                "type": defeater["defeater_type"],
                "description": defeater["description"],
                "source": defeater.get("source_evidence"),
            }
            for defeater in defeaters
        ],
        "count": len(defeaters),
        "warning": f"This belief has {len(defeaters)} active defeater(s). "
        f"Confidence may be lower than stored value.",
    }


def resolve_impasse(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    impasse_id = int(args["impasse_id"])
    resolution = args["resolution"]
    subgoal = args.get("subgoal_used", "")

    if subgoal:
        db().set_impasse_subgoal(impasse_id, subgoal)
    db().resolve_impasse(impasse_id, resolution)
    db().save_memory(
        memory_type="procedural",
        title=f"Impasse resolution: {resolution[:60]}",
        content=f"Problem: stuck on a task\nSubgoal: {subgoal}\nResolution: {resolution}",
        category="debugging",
        keywords="impasse,stuck,resolution",
        confidence=0.85,
        source="impasse_resolution",
    )
    return {
        "status": "ok",
        "message": f"Impasse #{impasse_id} resolved. Solution saved as procedural memory.",
    }


def chunk_memories(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    threshold = float(args.get("weight_threshold", 3.5))
    min_coact = int(args.get("min_coactivations", 5))
    auto = args.get("auto_chunk", False)

    candidates = db().find_chunkable_memories(threshold, min_coact)
    if not candidates:
        return {
            "status": "ok",
            "candidates": 0,
            "message": "No memories ready for chunking yet. Co-activation needs more time.",
        }

    chunks_created = []
    for candidate in candidates[:5]:
        if not auto:
            continue
        title = f"Chunk: {candidate['source_title'][:30]} + {candidate['target_title'][:30]}"
        content = (
            "Merged from frequently co-activated memories:\n"
            f"1. {candidate['source_title']} ({candidate['source_type']})\n"
            f"2. {candidate['target_title']} ({candidate['target_type']})\n"
            f"Co-activated {candidate['co_activation_count']} times, edge weight {candidate['weight']:.1f}"
        )
        chunk_id = db().chunk_memories(
            candidate["source_id"],
            candidate["target_id"],
            title,
            content,
        )
        chunks_created.append(
            {
                "chunk_id": chunk_id,
                "merged": [candidate["source_title"], candidate["target_title"]],
                "weight": candidate["weight"],
                "coactivations": candidate["co_activation_count"],
            }
        )

    return {
        "status": "ok",
        "candidates": len(candidates),
        "chunks_created": chunks_created if auto else [],
        "candidate_pairs": [
            {
                "source": candidate["source_title"],
                "target": candidate["target_title"],
                "weight": candidate["weight"],
                "coactivations": candidate["co_activation_count"],
            }
            for candidate in candidates[:10]
        ],
        "message": (
            f"Created {len(chunks_created)} chunks"
            if auto
            else f"Found {len(candidates)} candidate pairs for chunking. Set auto_chunk=true to merge them."
        ),
    }


def calibration_stats(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    stats = db().get_calibration_stats(args.get("domain"))
    return {"status": "ok", **stats}


def record_outcome(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    db().resolve_calibration(int(args["calibration_id"]), args["outcome"])
    return {"status": "ok", "message": "Outcome recorded for calibration"}


def record_schema_outcome(
    args: dict[str, Any],
    *,
    db: DbFactory,
    load_recent_schema_ids: Callable[[str], list[int]],
) -> dict[str, Any]:
    outcome = args["outcome"]
    success = outcome == "success" if outcome != "partial" else False

    schema_ids = []
    if args.get("schema_memory_id") is not None:
        schema_ids = [int(args["schema_memory_id"])]
    else:
        session_id = (args.get("session_id") or "").strip()
        if session_id:
            schema_ids = load_recent_schema_ids(session_id)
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
        updates.append(
            {
                "schema_memory_id": updated["id"],
                "schema_type": updated.get("schema_type"),
                "transfer_success_count": updated.get("transfer_success_count"),
                "transfer_failure_count": updated.get("transfer_failure_count"),
                "transfer_success_rate": updated.get("transfer_success_rate"),
                "positive_examples": updated.get("positive_examples", []),
                "negative_examples": updated.get("negative_examples", []),
                "provenance": updated.get("provenance", []),
            }
        )

    result = {
        "status": "ok",
        **updates[0],
        "updated_schemas": updates,
    }
    if created_example_memory:
        result["created_example_memory"] = created_example_memory
    return result
