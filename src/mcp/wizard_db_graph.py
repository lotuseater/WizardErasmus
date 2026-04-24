from __future__ import annotations

import json
import sqlite3
import time
from collections import defaultdict, deque
from typing import Any, Callable


GetDbFn = Callable[[str | None], Any]


def traverse_knowledge_graph(
    get_db: GetDbFn,
    start_id: int,
    depth: int = 2,
    db_path: str | None = None,
) -> dict:
    """Traverse legacy related_ids links from a starting memory node."""
    visited = set()
    result = {"nodes": [], "edges": []}

    def _traverse(mem_id: int, current_depth: int):
        if mem_id in visited or current_depth > depth:
            return
        visited.add(mem_id)

        with get_db(db_path) as conn:
            row = conn.execute(
                "SELECT * FROM structured_memory WHERE id = ?",
                (mem_id,),
            ).fetchone()
            if not row:
                return
            mem = dict(row)
            result["nodes"].append(
                {
                    "id": mem["id"],
                    "title": mem["title"],
                    "type": mem["memory_type"],
                    "category": mem["category"],
                    "project": mem["project_scope"],
                }
            )

            if mem.get("related_ids"):
                links = json.loads(mem["related_ids"])
                for link in links:
                    result["edges"].append(
                        {
                            "from": mem_id,
                            "to": link["id"],
                            "relationship": link["relationship"],
                        }
                    )
                    _traverse(link["id"], current_depth + 1)

    _traverse(start_id, 0)
    return result


def add_edge(
    get_db: GetDbFn,
    source_id: int,
    target_id: int,
    relationship: str,
    weight: float = 1.0,
    db_path: str | None = None,
) -> bool:
    """Add a directed edge. Returns True if created, False if updated."""
    if source_id == target_id:
        return False
    now = int(time.time() * 1000)
    with get_db(db_path) as conn:
        try:
            conn.execute(
                "INSERT INTO memory_edges (source_id, target_id, relationship, weight, created_at, last_activated) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (source_id, target_id, relationship, weight, now, now),
            )
            return True
        except sqlite3.IntegrityError:
            conn.execute(
                "UPDATE memory_edges SET weight = MAX(weight, ?), last_activated = ? "
                "WHERE source_id = ? AND target_id = ? AND relationship = ?",
                (weight, now, source_id, target_id, relationship),
            )
            return False


def add_bidirectional_edge(
    get_db: GetDbFn,
    id1: int,
    id2: int,
    relationship: str,
    weight: float = 1.0,
    db_path: str | None = None,
):
    """Add edges in both directions for a symmetric relationship."""
    add_edge(get_db, id1, id2, relationship, weight, db_path)
    add_edge(get_db, id2, id1, relationship, weight, db_path)


def get_neighbors(
    get_db: GetDbFn,
    memory_id: int,
    direction: str = "both",
    min_weight: float = 0.0,
    db_path: str | None = None,
) -> list[dict]:
    """Get connected memories."""
    with get_db(db_path) as conn:
        results = []
        if direction in ("outgoing", "both"):
            rows = conn.execute(
                "SELECT e.*, m.title, m.memory_type, m.category, m.confidence "
                "FROM memory_edges e JOIN structured_memory m ON e.target_id = m.id "
                "WHERE e.source_id = ? AND e.weight >= ? ORDER BY e.weight DESC",
                (memory_id, min_weight),
            ).fetchall()
            results.extend([{**dict(r), "direction": "outgoing"} for r in rows])
        if direction in ("incoming", "both"):
            rows = conn.execute(
                "SELECT e.*, m.title, m.memory_type, m.category, m.confidence "
                "FROM memory_edges e JOIN structured_memory m ON e.source_id = m.id "
                "WHERE e.target_id = ? AND e.weight >= ? ORDER BY e.weight DESC",
                (memory_id, min_weight),
            ).fetchall()
            results.extend([{**dict(r), "direction": "incoming"} for r in rows])
        return results


def spreading_activation(
    get_db: GetDbFn,
    start_ids: list[int],
    initial_activation: float = 1.0,
    decay_factor: float = 0.7,
    min_activation: float = 0.05,
    max_nodes: int = 20,
    db_path: str | None = None,
) -> list[dict]:
    """Spread activation over the memory graph and rank by activation."""
    if not start_ids:
        return []

    activations: dict[int, float] = {}
    to_process = deque()
    for mid in start_ids:
        activations[mid] = initial_activation
        to_process.append((mid, initial_activation))

    with get_db(db_path) as conn:
        all_edges = conn.execute(
            "SELECT source_id, target_id, weight FROM memory_edges WHERE weight >= ?",
            (min_activation,),
        ).fetchall()

        adj: dict[int, list[tuple[int, float]]] = defaultdict(list)
        for edge in all_edges:
            adj[edge["source_id"]].append((edge["target_id"], edge["weight"] or 1.0))
            adj[edge["target_id"]].append((edge["source_id"], edge["weight"] or 1.0))

        visited_edges = set()
        while to_process and len(activations) < max_nodes:
            current_id, current_activation = to_process.popleft()
            if current_activation < min_activation:
                continue
            for target, weight in adj.get(current_id, []):
                edge_key = (current_id, target)
                if edge_key in visited_edges:
                    continue
                visited_edges.add(edge_key)
                spread = current_activation * decay_factor * weight
                if spread < min_activation:
                    continue
                if target in activations:
                    activations[target] = max(activations[target], spread)
                else:
                    activations[target] = spread
                    to_process.append((target, spread))

        if not activations:
            return []
        placeholders = ",".join("?" for _ in activations)
        rows = conn.execute(
            f"SELECT * FROM structured_memory WHERE id IN ({placeholders})",
            list(activations.keys()),
        ).fetchall()
        results = []
        for row in rows:
            memory = dict(row)
            memory.pop("embedding", None)
            memory["_activation"] = round(activations[memory["id"]], 4)
            results.append(memory)
        results.sort(key=lambda item: item["_activation"], reverse=True)
        return results


def hebbian_strengthen(
    get_db: GetDbFn,
    memory_ids: list[int],
    session_id: str | None = None,
    strengthen_amount: float = 0.1,
    db_path: str | None = None,
) -> int:
    """Strengthen edges between co-activated memories."""
    del session_id
    if len(memory_ids) < 2:
        return 0
    now = int(time.time() * 1000)
    pairs = []
    for i in range(len(memory_ids)):
        for j in range(i + 1, len(memory_ids)):
            id1, id2 = memory_ids[i], memory_ids[j]
            if id1 != id2:
                pairs.append((id1, id2))
                pairs.append((id2, id1))
    if not pairs:
        return 0

    with get_db(db_path) as conn:
        conn.executemany(
            "INSERT INTO memory_edges "
            "(source_id, target_id, relationship, weight, created_at, last_activated, co_activation_count) "
            "VALUES (?, ?, 'co_activated', ?, ?, ?, 1) "
            "ON CONFLICT(source_id, target_id, relationship) DO UPDATE SET "
            "weight = MIN(weight + ?, 5.0), "
            "co_activation_count = co_activation_count + 1, "
            "last_activated = ?",
            [(s, t, strengthen_amount, now, now, strengthen_amount, now) for s, t in pairs],
        )
    return len(pairs)


def memory_centrality(get_db: GetDbFn, top_n: int = 10, db_path: str | None = None) -> list[dict]:
    """Find the most connected memories."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT m.id, m.title, m.memory_type, m.category, m.confidence, "
            "COUNT(DISTINCT e1.id) + COUNT(DISTINCT e2.id) as degree, "
            "COALESCE(SUM(e1.weight), 0) + COALESCE(SUM(e2.weight), 0) as total_weight "
            "FROM structured_memory m "
            "LEFT JOIN memory_edges e1 ON m.id = e1.source_id "
            "LEFT JOIN memory_edges e2 ON m.id = e2.target_id "
            "GROUP BY m.id "
            "HAVING degree > 0 "
            "ORDER BY total_weight DESC "
            "LIMIT ?",
            (top_n,),
        ).fetchall()
        return [dict(r) for r in rows]


def traverse_graph(
    get_db: GetDbFn,
    start_id: int,
    depth: int = 2,
    min_weight: float = 0.0,
    db_path: str | None = None,
) -> dict:
    """Traverse the memory_edges graph recursively."""
    visited = set()
    result = {"nodes": [], "edges": []}

    def _traverse(mem_id: int, current_depth: int):
        if mem_id in visited or current_depth > depth:
            return
        visited.add(mem_id)

        with get_db(db_path) as conn:
            row = conn.execute(
                "SELECT * FROM structured_memory WHERE id = ?",
                (mem_id,),
            ).fetchone()
            if not row:
                return
            mem = dict(row)
            result["nodes"].append(
                {
                    "id": mem["id"],
                    "title": mem["title"],
                    "type": mem["memory_type"],
                    "category": mem["category"],
                    "confidence": mem["confidence"],
                    "project": mem["project_scope"],
                }
            )
            edges = conn.execute(
                "SELECT * FROM memory_edges WHERE source_id = ? AND weight >= ?",
                (mem_id, min_weight),
            ).fetchall()
            for edge in edges:
                result["edges"].append(
                    {
                        "from": edge["source_id"],
                        "to": edge["target_id"],
                        "relationship": edge["relationship"],
                        "weight": edge["weight"],
                    }
                )
                _traverse(edge["target_id"], current_depth + 1)

    _traverse(start_id, 0)
    return result
