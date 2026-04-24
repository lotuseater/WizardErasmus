from __future__ import annotations

import re
from typing import Any, Callable


DbFactory = Callable[[], Any]
CacheInvalidator = Callable[[], dict[str, Any]]


def save_memory(
    args: dict[str, Any],
    *,
    db: DbFactory,
    invalidate_current_project_memory_cache: CacheInvalidator,
) -> dict[str, Any]:
    visibility = args.get("visibility", "global")
    inst_id = args.get("instance_id")

    if visibility == "private" and inst_id:
        mem_id = db().save_memory_private(
            instance_id=inst_id,
            memory_type=args["memory_type"],
            title=args["title"],
            content=args["content"],
            category=args.get("category"),
            keywords=args.get("keywords"),
            confidence=args.get("confidence", 0.8),
            project_scope=args.get("project_scope"),
        )
        cache_invalidation = invalidate_current_project_memory_cache()
        return {
            "status": "ok",
            "memory_id": mem_id,
            "storage": f"instance:{inst_id}",
            "visibility": "private",
            "cache_invalidation": cache_invalidation,
        }

    existing = db().find_duplicate_memory(
        args["title"], args["content"], args.get("memory_type")
    )
    if existing:
        return {
            "status": "ok",
            "memory_id": existing["id"],
            "note": (
                f"Duplicate found: '{existing['title']}' "
                f"(id={existing['id']}). Not saved again."
            ),
        }

    mem_id = db().save_memory(
        memory_type=args["memory_type"],
        title=args["title"],
        content=args["content"],
        category=args.get("category"),
        keywords=args.get("keywords"),
        confidence=args.get("confidence", 0.8),
        project_scope=args.get("project_scope"),
        instance_id=inst_id,
        visibility=visibility,
    )

    content = args["content"].lower()
    title = args["title"].lower()
    facts_generated = 0

    for match in re.finditer(r"(\w+)\s+depends?\s+on\s+(\w+)", content + " " + title):
        fact = f"depends({match.group(1)}, {match.group(2)})"
        db().store_prolog_fact(fact, kb_name="auto_deps", memory_id=mem_id)
        facts_generated += 1

    for match in re.finditer(r"(\w+)\s+requires?\s+(\w+)", content + " " + title):
        fact = f"requires({match.group(1)}, {match.group(2)})"
        db().store_prolog_fact(fact, kb_name="auto_deps", memory_id=mem_id)
        facts_generated += 1

    for match in re.finditer(r"(\w+)\s+caused?\s+(\w+)", content):
        fact = f"causes({match.group(1)}, {match.group(2)})"
        db().store_prolog_fact(fact, kb_name="auto_causal", memory_id=mem_id)
        facts_generated += 1

    for match in re.finditer(r"fixed\s+(?:by\s+)?(\w+)", content):
        db().store_prolog_fact(
            f"fix({match.group(1)})", kb_name="auto_fixes", memory_id=mem_id
        )
        facts_generated += 1

    if args.get("category"):
        db().store_prolog_fact(
            f"memory_category({mem_id}, {args['category']})",
            kb_name="auto_meta",
            memory_id=mem_id,
        )
    db().store_prolog_fact(
        f"memory_type({mem_id}, {args['memory_type']})",
        kb_name="auto_meta",
        memory_id=mem_id,
    )

    contradictions = []
    try:
        contradictions = db().find_contradicting_memories(
            args["content"], args.get("keywords")
        )
        if contradictions:
            for conflict in contradictions[:3]:
                db().add_edge(mem_id, conflict["id"], "contradicts", weight=1.5)
    except Exception:
        pass

    result: dict[str, Any] = {"status": "ok", "memory_id": mem_id}
    if facts_generated > 0:
        result["prolog_facts_generated"] = facts_generated
    if contradictions:
        result["contradictions_detected"] = len(contradictions)
        result["contradiction_warning"] = (
            f"New memory may contradict {len(contradictions)} existing memories. "
            f"Consider using memory_revise for formal belief revision."
        )
        result["conflicting_titles"] = [conflict["title"] for conflict in contradictions[:3]]
    result["cache_invalidation"] = invalidate_current_project_memory_cache()
    return result


def recall_memories(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    max_results = int(args.get("max_results", 10))
    inst_id = args.get("instance_id")
    source = args.get("source")

    if inst_id:
        memories = db().recall_memories_scoped(
            instance_id=inst_id,
            query=args.get("query"),
            memory_type=args.get("memory_type"),
            category=args.get("category"),
            max_results=max_results,
        )
        if source:
            memories = [memory for memory in memories if memory.get("source") == source]
    else:
        memories = db().recall_memories(
            query=args.get("query"),
            memory_type=args.get("memory_type"),
            category=args.get("category"),
            max_results=max_results,
            source=source,
        )

    if memories and args.get("query"):
        seed_ids = [memory["id"] for memory in memories[:3]]
        try:
            activated = db().spreading_activation(
                seed_ids, decay_factor=0.5, max_nodes=max_results
            )
            existing_ids = {memory["id"] for memory in memories}
            for activated_memory in activated:
                if (
                    activated_memory["id"] not in existing_ids
                    and len(memories) < max_results
                ):
                    activated_memory["_source"] = "spreading_activation"
                    memories.append(activated_memory)
                    existing_ids.add(activated_memory["id"])
        except Exception:
            pass

        recalled_ids = [memory["id"] for memory in memories[:5]]
        if len(recalled_ids) >= 2:
            try:
                db().hebbian_strengthen(recalled_ids)
            except Exception:
                pass

    if memories and args.get("query"):
        try:
            memories = db().tfidf_score_memories(args["query"], memories)
        except Exception:
            pass

    for memory in memories:
        if "_score" in memory:
            memory["score"] = memory.pop("_score")

    defeated_memories = []
    for memory in memories:
        memory["epistemic_status"] = memory.get("epistemic_status", "believed")
        try:
            defeaters = db().get_defeaters(memory["id"], "memory")
            if defeaters:
                memory["active_defeaters"] = len(defeaters)
                memory["defeater_warning"] = (
                    f"Has {len(defeaters)} active defeater(s) — verify before acting"
                )
                defeated_memories.append(memory["id"])
        except Exception:
            pass

    result: dict[str, Any] = {
        "status": "ok",
        "memories": memories,
        "count": len(memories),
    }
    if defeated_memories:
        result["defeated_memory_ids"] = defeated_memories
        result["warning"] = (
            f"{len(defeated_memories)} returned memories have active defeaters. "
            f"Use get_defeaters to inspect, or validate_memory to re-verify."
        )
    return result


def validate_memory_simple(
    args: dict[str, Any],
    *,
    db: DbFactory,
    invalidate_current_project_memory_cache: CacheInvalidator,
) -> dict[str, Any]:
    db().validate_memory(int(args["memory_id"]))
    cache_invalidation = invalidate_current_project_memory_cache()
    return {"status": "ok", "cache_invalidation": cache_invalidation}


def link_memories(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    db().link_memories(int(args["id1"]), int(args["id2"]), args["relationship"])
    return {"status": "ok"}


def memory_stats(*, db: DbFactory) -> dict[str, Any]:
    stats = db().memory_stats()
    return {"status": "ok", **stats}


def memory_audit(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    sample_size = max(1, int(args.get("sample_size", 5)))
    check_paths = bool(args.get("check_paths", True))
    report = db().memory_audit(sample_size=sample_size, check_paths=check_paths)
    return {"status": "ok", **report}


def sync_memory_index(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    index_path = (args.get("index_path") or "").strip() or None
    report = db().sync_memory_index(index_path=index_path)
    return {"status": "ok", **report}


def embed_memories(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    batch_size = max(1, int(args.get("batch_size", 50)))
    return db().embed_all_memories(batch_size=batch_size)


def decay_memories(args: dict[str, Any], *, db: DbFactory) -> dict[str, Any]:
    max_age = int(args.get("max_age_days", 180))
    decayed = db().decay_memories(max_age_days=max_age)
    return {"status": "ok", "memories_decayed": decayed}


def delete_memory(
    args: dict[str, Any],
    *,
    db: DbFactory,
    invalidate_current_project_memory_cache: CacheInvalidator,
) -> dict[str, Any]:
    db().delete_memory(int(args["memory_id"]))
    cache_invalidation = invalidate_current_project_memory_cache()
    return {"status": "ok", "cache_invalidation": cache_invalidation}
