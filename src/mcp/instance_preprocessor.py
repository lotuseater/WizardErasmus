"""
General-purpose instruction preprocessor for Claude Code instances.
Enriches instance instructions with project context before spawning.

Used by: wizard_mcp_server.py tool_create_instance()
NOT used by: team_app (has its own director_preprocessor.py pipeline)

Safety:
- If anything fails, returns the original instruction unchanged
- Adds context as a PREPENDED section, never modifies the user's instruction
- Marks preprocessed instructions with a sentinel so they're not preprocessed twice
- Completely optional — controlled by preprocess=True parameter
"""

import json
import os
import sys
import time

# Import from team_app modules
_team_app_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "team_app")
sys.path.insert(0, _team_app_dir)

try:
    from project_scanner import scan_project, find_relevant_files, get_project_summary
except ImportError:
    scan_project = None
    find_relevant_files = None
    get_project_summary = None

try:
    from local_llm import check_ollama_available, summarize, classify
except ImportError:
    check_ollama_available = None
    summarize = None
    classify = None


# Sentinel marker to prevent double preprocessing
PREPROCESSED_MARKER = "<!-- WIZARD_CONTEXT -->"


def is_already_preprocessed(instruction: str) -> bool:
    """Check if instruction was already preprocessed."""
    return PREPROCESSED_MARKER in instruction


def preprocess_instruction(instruction: str, project_path: str,
                           max_context_chars: int = 800) -> dict:
    """Enrich an instruction with project context.

    Returns:
        {
            "instruction": str,      # enriched instruction (or original on failure)
            "preprocessed": bool,    # whether enrichment was applied
            "context_added": int,    # chars of context prepended
            "relevant_files": int,   # number of relevant files found
            "duration_ms": int,
            "error": str | None,
        }
    """
    t0 = time.time()

    # Safety checks
    if not instruction or not project_path:
        return _unchanged(instruction, t0)

    if is_already_preprocessed(instruction):
        return _unchanged(instruction, t0, note="already preprocessed")

    if not os.path.isdir(project_path):
        return _unchanged(instruction, t0, note="project path not found")

    # Ensure project is scanned (creates .wizard_project_graph.db)
    try:
        if scan_project:
            scan_project(project_path)
    except Exception:
        pass  # Non-fatal — may already be scanned

    # Find relevant files for this instruction
    relevant_files_text = ""
    file_count = 0
    try:
        if find_relevant_files:
            result = find_relevant_files(instruction[:500], project_path, top_k=8)
            files = result.get("files", [])
            file_count = len(files)
            if files:
                parts = []
                for f in files[:8]:
                    parts.append(f"- {f['path']} ({f.get('language', '?')}): {f.get('summary', '')[:80]}")
                relevant_files_text = "\n".join(parts)
    except Exception:
        pass  # Non-fatal

    # Get project summary
    summary_text = ""
    try:
        if get_project_summary:
            result = get_project_summary(project_path)
            summary_text = result.get("summary", "")
    except Exception:
        pass  # Non-fatal

    # Build context section
    if not summary_text and not relevant_files_text:
        return _unchanged(instruction, t0, note="no context generated")

    context_parts = [PREPROCESSED_MARKER]
    if summary_text:
        context_parts.append(f"Project overview: {summary_text}")
    if relevant_files_text:
        context_parts.append(f"Relevant files for your task:\n{relevant_files_text}")
    context_parts.append("---\n")

    context = "\n".join(context_parts)

    # Truncate if too long
    if len(context) > max_context_chars:
        context = context[:max_context_chars] + "\n...\n---\n"

    enriched = context + instruction
    duration = int((time.time() - t0) * 1000)

    return {
        "instruction": enriched,
        "preprocessed": True,
        "context_added": len(context),
        "relevant_files": file_count,
        "duration_ms": duration,
        "error": None,
    }


def _unchanged(instruction: str, t0: float, note: str = None) -> dict:
    return {
        "instruction": instruction,
        "preprocessed": False,
        "context_added": 0,
        "relevant_files": 0,
        "duration_ms": int((time.time() - t0) * 1000),
        "error": note,
    }


# ── CLI entry point ───────────────────────────────────────────────

def main():
    """Read JSON from stdin, preprocess, write JSON to stdout."""
    payload = json.load(sys.stdin)
    result = preprocess_instruction(
        payload.get("instruction", ""),
        payload.get("project_path", ""),
        max_context_chars=payload.get("max_context_chars", 800),
    )
    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
