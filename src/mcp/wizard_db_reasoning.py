from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Callable


GetDb = Callable[..., Any]
EmbeddingGetter = Callable[[], Any]


def _db_to_probability(db_value: float) -> float:
    odds = 10.0 ** (db_value / 10.0)
    return odds / (1.0 + odds)


def _probability_to_db(p: float) -> float:
    p = max(1e-9, min(1.0 - 1e-9, p))
    import math as _math

    return 10.0 * _math.log10(p / (1.0 - p))


def _beta_variance(alpha: float, beta: float) -> float:
    total = alpha + beta
    if total <= 0.0:
        return 0.0
    return (alpha * beta) / (total * total * (total + 1.0))


def _beta_credible_interval(alpha: float, beta: float, level: float = 0.95) -> tuple[float, float]:
    if alpha <= 0.0 or beta <= 0.0:
        return (0.0, 1.0)
    try:
        from scipy.stats import beta as _beta_dist  # type: ignore

        lo, hi = _beta_dist.interval(level, alpha, beta)
        return (float(max(0.0, lo)), float(min(1.0, hi)))
    except Exception:
        import math as _math

        mean = alpha / (alpha + beta)
        var = _beta_variance(alpha, beta)
        sigma = _math.sqrt(max(var, 0.0))
        if level >= 0.99:
            z = 2.576
        elif level >= 0.95:
            z = 1.96
        elif level >= 0.9:
            z = 1.645
        else:
            z = 1.0
        return (max(0.0, mean - z * sigma), min(1.0, mean + z * sigma))


def _evidence_strength(likelihood_db: float) -> float:
    return max(0.05, abs(float(likelihood_db)) / 10.0)


def _parse_json(payload: str | None) -> Any:
    if not payload:
        return None
    try:
        return json.loads(payload)
    except Exception:
        return None


def create_hypothesis_set(
    get_db: GetDb,
    session_id: str,
    task_context: str,
    hypotheses: list[dict],
    *,
    db_path: str | None = None,
) -> list[int]:
    now = int(time.time() * 1000)
    ids = []
    with get_db(db_path) as conn:
        for hypothesis in hypotheses:
            prior_db = float(hypothesis.get("prior_db", 0.0))
            prior_p = _db_to_probability(prior_db)
            alpha0 = max(1.0, prior_p * 10.0)
            beta0 = max(1.0, (1.0 - prior_p) * 10.0)
            cursor = conn.execute(
                "INSERT INTO bayesian_hypotheses "
                "(session_id, task_context, hypothesis, prior_db, current_db, "
                " alpha, beta, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    task_context,
                    hypothesis["name"],
                    prior_db,
                    prior_db,
                    alpha0,
                    beta0,
                    now,
                ),
            )
            ids.append(cursor.lastrowid)
    return ids


def update_hypothesis_evidence(
    get_db: GetDb,
    hypothesis_id: int,
    evidence_desc: str,
    likelihood_db: float,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM bayesian_hypotheses WHERE id = ?",
            (hypothesis_id,),
        ).fetchone()
        if not row:
            return {"error": "hypothesis not found"}
        hypothesis = dict(row)
        evidence_log = json.loads(hypothesis["evidence_log"])
        evidence_log.append(
            {"description": evidence_desc, "db": likelihood_db, "timestamp": now}
        )
        new_db = hypothesis["current_db"] + likelihood_db
        alpha = float(hypothesis.get("alpha") or 5.0)
        beta = float(hypothesis.get("beta") or 5.0)
        strength = _evidence_strength(likelihood_db)
        if likelihood_db >= 0.0:
            alpha += strength
        else:
            beta += strength

        new_p = alpha / (alpha + beta)
        variance = _beta_variance(alpha, beta)
        ci_lo, ci_hi = _beta_credible_interval(alpha, beta, 0.95)
        observation_count = max(0.0, (alpha + beta) - 10.0)

        conn.execute(
            "UPDATE bayesian_hypotheses "
            "SET current_db = ?, evidence_log = ?, alpha = ?, beta = ? "
            "WHERE id = ?",
            (new_db, json.dumps(evidence_log), alpha, beta, hypothesis_id),
        )
        return {
            "hypothesis": hypothesis["hypothesis"],
            "prior_db": hypothesis["prior_db"],
            "current_db": round(new_db, 2),
            "evidence_count": len(evidence_log),
            "level": "HIGH" if new_db > 10 else "MEDIUM" if new_db > 0 else "LOW",
            "alpha": round(alpha, 4),
            "beta": round(beta, 4),
            "posterior_probability": round(new_p, 4),
            "posterior_variance": round(variance, 6),
            "credible_interval_95": [round(ci_lo, 4), round(ci_hi, 4)],
            "observation_count": round(observation_count, 2),
        }


def get_hypotheses(
    get_db: GetDb,
    *,
    session_id: str | None = None,
    task_context: str | None = None,
    status: str = "active",
    db_path: str | None = None,
) -> list[dict]:
    with get_db(db_path) as conn:
        conditions = []
        params = []
        if session_id:
            conditions.append("session_id = ?")
            params.append(session_id)
        if task_context:
            conditions.append("task_context LIKE ?")
            params.append(f"%{task_context}%")
        if status:
            conditions.append("status = ?")
            params.append(status)
        where = " AND ".join(conditions) if conditions else "1=1"
        rows = conn.execute(
            f"SELECT * FROM bayesian_hypotheses WHERE {where} ORDER BY current_db DESC",
            params,
        ).fetchall()
        return [dict(row) for row in rows]


def resolve_hypothesis(
    get_db: GetDb, hypothesis_id: int, outcome: str, *, db_path: str | None = None
) -> None:
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE bayesian_hypotheses SET status = 'resolved', outcome = ?, resolved_at = ? "
            "WHERE id = ?",
            (outcome, now, hypothesis_id),
        )


def log_calibration(
    get_db: GetDb,
    predicted_db: float,
    predicted_level: str,
    action_description: str,
    *,
    domain: str | None = None,
    db_path: str | None = None,
) -> int:
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO calibration_log "
            "(predicted_db, predicted_level, action_description, domain, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (predicted_db, predicted_level, action_description, domain, now),
        )
        return cursor.lastrowid


def resolve_calibration(
    get_db: GetDb, cal_id: int, actual_outcome: str, *, db_path: str | None = None
) -> None:
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE calibration_log SET actual_outcome = ?, resolved_at = ? WHERE id = ?",
            (actual_outcome, now, cal_id),
        )


def get_calibration_stats(
    get_db: GetDb, *, domain: str | None = None, db_path: str | None = None
) -> dict[str, Any]:
    with get_db(db_path) as conn:
        conditions = ["actual_outcome IS NOT NULL"]
        params = []
        if domain:
            conditions.append("domain = ?")
            params.append(domain)
        where = " AND ".join(conditions)
        rows = conn.execute(
            f"SELECT predicted_level, actual_outcome FROM calibration_log WHERE {where}",
            params,
        ).fetchall()

        if not rows:
            return {"total": 0, "message": "No resolved calibration entries yet"}

        stats = {
            "HIGH": {"total": 0, "correct": 0},
            "MEDIUM": {"total": 0, "correct": 0},
            "LOW": {"total": 0, "correct": 0},
        }
        for row in rows:
            level = row["predicted_level"]
            if level in stats:
                stats[level]["total"] += 1
                if row["actual_outcome"] == "success":
                    stats[level]["correct"] += 1

        result = {"total": len(rows), "by_level": {}}
        for level, data in stats.items():
            if data["total"] > 0:
                result["by_level"][level] = {
                    "total": data["total"],
                    "correct": data["correct"],
                    "accuracy": round(data["correct"] / data["total"], 3),
                }
        return result


def record_pattern_step(
    get_db: GetDb,
    pattern_name: str,
    steps: list[str],
    *,
    duration_ms: int | None = None,
    preconditions: list[str] | None = None,
    postconditions: list[str] | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    now = int(time.time() * 1000)
    steps_json = json.dumps(steps)
    pre_json = json.dumps(preconditions) if preconditions else None
    post_json = json.dumps(postconditions) if postconditions else None
    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM production_patterns WHERE pattern_name = ?",
            (pattern_name,),
        ).fetchone()
        if row:
            existing = dict(row)
            new_count = existing["success_count"] + 1
            if duration_ms and existing["avg_duration_ms"]:
                avg = (
                    existing["avg_duration_ms"] * existing["success_count"] + duration_ms
                ) / new_count
            else:
                avg = duration_ms or existing["avg_duration_ms"]
            update_pre = pre_json or existing.get("preconditions")
            update_post = post_json or existing.get("postconditions")
            conn.execute(
                "UPDATE production_patterns SET success_count = ?, avg_duration_ms = ?, "
                "preconditions = COALESCE(?, preconditions), "
                "postconditions = COALESCE(?, postconditions), "
                "last_used = ? WHERE id = ?",
                (new_count, avg, update_pre, update_post, now, existing["id"]),
            )
            compiled = new_count >= 3
            return {
                "pattern": pattern_name,
                "count": new_count,
                "compiled": compiled,
                "preconditions": preconditions or _parse_json(existing.get("preconditions")),
                "postconditions": postconditions or _parse_json(existing.get("postconditions")),
                "message": f"Pattern '{pattern_name}' seen {new_count} times"
                + (" — COMPILED as procedure" if compiled else ""),
            }

        conn.execute(
            "INSERT INTO production_patterns "
            "(pattern_name, steps, preconditions, postconditions, "
            "success_count, avg_duration_ms, last_used, created_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
            (pattern_name, steps_json, pre_json, post_json, duration_ms, now, now),
        )
        return {
            "pattern": pattern_name,
            "count": 1,
            "compiled": False,
            "message": f"New pattern '{pattern_name}' recorded (1/3 for compilation)",
        }


def record_pattern_failure(
    get_db: GetDb, pattern_name: str, *, db_path: str | None = None
) -> None:
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE production_patterns SET fail_count = fail_count + 1 WHERE pattern_name = ?",
            (pattern_name,),
        )


def get_compiled_patterns(
    get_db: GetDb, *, min_count: int = 3, db_path: str | None = None
) -> list[dict]:
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM production_patterns WHERE success_count >= ? "
            "AND (fail_count * 2) < success_count "
            "ORDER BY success_count DESC",
            (min_count,),
        ).fetchall()
        return [dict(row) for row in rows]


def find_matching_pattern(
    get_db: GetDb, step_prefix: str, *, db_path: str | None = None
) -> list[dict]:
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM production_patterns WHERE success_count >= 3 "
            "AND steps LIKE ? ORDER BY success_count DESC LIMIT 5",
            (f'["{step_prefix}%',),
        ).fetchall()
        return [dict(row) for row in rows]


def recall_procedure(get_db: GetDb, query: str, *, db_path: str | None = None) -> list[dict]:
    patterns = get_compiled_patterns(get_db, db_path=db_path)
    exact = [pattern for pattern in patterns if pattern["pattern_name"] == query]
    if exact:
        return exact

    prefix = find_matching_pattern(get_db, query, db_path=db_path)
    if prefix:
        return prefix

    query_words = {word.lower() for word in query.split() if len(word) >= 3}
    if query_words:
        scored = []
        for pattern in patterns:
            name_words = {
                word.lower()
                for word in pattern["pattern_name"].replace("-", "_").split("_")
            }
            steps_text = (pattern.get("steps") or "").lower()
            name_overlap = len(query_words & name_words)
            steps_overlap = sum(1 for word in query_words if word in steps_text)
            total = name_overlap + steps_overlap * 0.5
            if total > 0:
                scored.append((total, pattern))
        scored.sort(key=lambda item: (-item[0], -item[1].get("success_count", 0)))
        if scored:
            return [item[1] for item in scored[:5]]

    return []


def create_impasse(
    get_db: GetDb,
    original_goal: str,
    stuck_description: str,
    *,
    attempts: int = 0,
    db_path: str | None = None,
) -> int:
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO impasse_log "
            "(original_goal, stuck_description, attempts, created_at) "
            "VALUES (?, ?, ?, ?)",
            (original_goal, stuck_description, attempts, now),
        )
        return cursor.lastrowid


def set_impasse_subgoal(
    get_db: GetDb, impasse_id: int, subgoal: str, *, db_path: str | None = None
) -> None:
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE impasse_log SET subgoal = ?, status = 'investigating' WHERE id = ?",
            (subgoal, impasse_id),
        )


def resolve_impasse(
    get_db: GetDb, impasse_id: int, resolution: str, *, db_path: str | None = None
) -> None:
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        conn.execute(
            "UPDATE impasse_log SET resolution = ?, status = 'resolved', resolved_at = ? "
            "WHERE id = ?",
            (resolution, now, impasse_id),
        )


def find_similar_impasse(
    get_db: GetDb,
    get_embedding_mod: EmbeddingGetter,
    goal: str,
    *,
    db_path: str | None = None,
) -> list[dict]:
    mod = get_embedding_mod()
    goal_emb = None
    if mod is not None:
        try:
            goal_emb = mod.embed_text(goal)
        except Exception:
            pass

    words = [word.lower() for word in goal.strip().split() if len(word) >= 3]

    with get_db(db_path) as conn:
        try:
            rows = conn.execute(
                "SELECT * FROM impasse_log WHERE status = 'resolved' "
                "ORDER BY resolved_at DESC LIMIT 50"
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower() and "impasse_log" in str(exc).lower():
                return []
            raise

        if not rows:
            return []

        scored = []
        if goal_emb is not None and mod is not None:
            texts = []
            for row in rows:
                impasse = dict(row)
                texts.append(
                    f"{impasse.get('original_goal', '')} {impasse.get('stuck_description', '')}"
                )
            try:
                model = mod.get_model()
                if model is not None:
                    import numpy as np

                    vecs = model.encode(texts, normalize_embeddings=True)
                    goal_vec = np.frombuffer(goal_emb, dtype=np.float32)
                    sims = vecs @ goal_vec
                    for index, row in enumerate(rows):
                        impasse = dict(row)
                        impasse["_score"] = float(sims[index])
                        scored.append(impasse)
                    scored.sort(key=lambda impasse: impasse["_score"], reverse=True)
                    return scored[:5]
            except Exception:
                pass

        for row in rows:
            impasse = dict(row)
            text = f"{impasse.get('original_goal', '')} {impasse.get('stuck_description', '')}"
            if words:
                text_lower = text.lower()
                matches = sum(1 for word in words if word in text_lower)
                if matches > 0:
                    impasse["_score"] = matches / len(words)
                    scored.append(impasse)

        scored.sort(key=lambda impasse: impasse["_score"], reverse=True)
        return scored[:5]


def get_open_impasses(get_db: GetDb, *, db_path: str | None = None) -> list[dict]:
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM impasse_log WHERE status != 'resolved' ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]
