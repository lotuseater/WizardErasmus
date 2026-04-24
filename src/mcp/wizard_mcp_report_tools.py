from __future__ import annotations

from typing import Any, Callable


DbFactory = Callable[[], Any]


def tool_usage_stats(db_factory: DbFactory) -> dict[str, Any]:
    stats = db_factory().get_tool_usage_stats()
    return {
        "status": "ok",
        **stats,
        "summary": f"{stats['total_invocations']} total tool invocations tracked, "
        f"{len(stats['top_tools'])} unique tools, "
        f"{len(stats['top_transitions'])} transition patterns.",
    }


def codex_history_report(args: dict[str, Any], workflow_audit: Any) -> dict[str, Any]:
    report = workflow_audit.codex_history_report(
        history_path=(args.get("history_path") or "").strip() or None,
        sessions_dir=(args.get("sessions_dir") or "").strip() or None,
        session_sample_limit=int(args.get("session_sample_limit") or 80),
        top_n=int(args.get("top_n") or 15),
    )
    return {"status": "ok", **report}


def memory_hygiene_report(args: dict[str, Any], workflow_audit: Any) -> dict[str, Any]:
    report = workflow_audit.memory_hygiene_report(
        db_path=(args.get("db_path") or "").strip() or None,
        index_path=(args.get("index_path") or "").strip() or None,
        sample_size=int(args.get("sample_size") or 10),
    )
    return {"status": "ok", **report}


def cache_hotspots(args: dict[str, Any], workflow_audit: Any) -> dict[str, Any]:
    report = workflow_audit.cache_hotspots(
        since_days=int(args.get("since_days") or 7),
        agent=(args.get("agent") or "").strip() or None,
        include_test=bool(args.get("include_test", False)),
    )
    return {"status": "ok", **report}
