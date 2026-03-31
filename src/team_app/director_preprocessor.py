"""
Director preprocessor for Wizard Erasmus Team Orchestrator.
Summarizes and classifies worker output before sending to Claude directors.
Saves ~60% of input tokens by compressing raw worker output to compact summaries.

Fallback chain: Ollama local LLM → regex heuristics → pass raw text through.
"""

import json
import os
import re
import subprocess
import sys
import time

# Import local_llm from same directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_llm


# ── Worker Status Classification ──────────────────────────────────

WORKER_STATUSES = ["on_track", "stuck", "error", "done", "needs_help"]

# Regex patterns for heuristic classification (fallback when no LLM)
_DONE_PATTERNS = [
    r"DONE:", r"completed", r"finished", r"all\s+tests\s+pass",
    r"successfully", r"task\s+complete",
]
_ERROR_PATTERNS = [
    r"error:", r"Error:", r"FAILED", r"exception", r"traceback",
    r"cannot\s+find", r"not\s+found", r"permission\s+denied",
    r"syntax\s+error", r"build\s+failed",
]
_STUCK_PATTERNS = [
    r"stuck", r"blocked", r"waiting\s+for", r"can't\s+proceed",
    r"need\s+help", r"unclear", r"confused",
]


def classify_worker_status_heuristic(output: str) -> dict:
    """Regex-based status classification (no LLM needed)."""
    text = output[-500:].lower() if len(output) > 500 else output.lower()

    for pat in _DONE_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            return {"category": "done", "confidence": 0.7, "fallback": True}
    for pat in _ERROR_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            return {"category": "error", "confidence": 0.7, "fallback": True}
    for pat in _STUCK_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            return {"category": "stuck", "confidence": 0.6, "fallback": True}

    # Default: assume on_track if output is growing
    return {"category": "on_track", "confidence": 0.5, "fallback": True}


def classify_worker_status(output: str) -> dict:
    """Classify worker status using LLM with heuristic fallback.
    Self-assessment: classification is always suitable for local model."""
    assessment = local_llm.should_use_local("classify worker status", len(output))
    if not assessment["use_local"]:
        return classify_worker_status_heuristic(output)
    result = local_llm.classify(output[-500:], WORKER_STATUSES)
    if result["fallback"]:
        return classify_worker_status_heuristic(output)
    return result


def summarize_worker_output(worker_id: str, output: str) -> str:
    """Generate 1-sentence summary of worker output.
    Self-assessment: very long or complex output may be better left for Claude."""
    assessment = local_llm.should_use_local("summarize worker output", len(output))
    if not assessment["use_local"]:
        # Too complex — return a truncated excerpt instead of LLM summary
        lines = [l.strip() for l in output.strip().split("\n") if l.strip()]
        return lines[-1][:200] if lines else "(no output)"
    result = local_llm.summarize(output[-1500:], max_words=30)
    if result["fallback"]:
        lines = [l.strip() for l in output.strip().split("\n") if l.strip()]
        return lines[-1][:200] if lines else "(no output)"
    return result["summary"]


# ── Error Classification ──────────────────────────────────────────

ERROR_CATEGORIES = [
    "syntax_error", "runtime_error", "missing_file", "test_failure",
    "build_error", "config_error", "permission_error", "unknown_error",
]


def classify_error(error_text: str) -> dict:
    """Classify an error into a category with suggested fix type."""
    result = local_llm.classify(error_text[-800:], ERROR_CATEGORIES)

    # Map categories to fix suggestions
    fix_map = {
        "syntax_error": "fix_syntax",
        "runtime_error": "debug_logic",
        "missing_file": "create_or_locate_file",
        "test_failure": "fix_test_or_implementation",
        "build_error": "fix_build_config",
        "config_error": "fix_configuration",
        "permission_error": "fix_permissions",
        "unknown_error": "investigate",
    }

    category = result.get("category", "unknown_error")
    return {
        "category": category,
        "suggested_fix_type": fix_map.get(category, "investigate"),
        "confidence": result.get("confidence", 0.5),
        "fallback": result.get("fallback", True),
    }


# ── Commit Message Generation ────────────────────────────────────

def generate_commit_message(diff_text: str) -> dict:
    """Generate a conventional commit message from a diff. Fully local."""
    prompt = (
        "Generate a concise git commit message for this diff. "
        "Use conventional commit format (feat/fix/refactor/docs/test/chore). "
        "One line only, under 72 characters.\n\n"
        f"Diff:\n{diff_text[:2000]}\n\n"
        "Commit message:"
    )
    result = local_llm.generate(prompt, max_tokens=50, temperature=0.2)
    if result["fallback"]:
        # Count changed files from diff
        files = re.findall(r"^[+-]{3} [ab]/(.+)$", diff_text, re.MULTILINE)
        n = len(set(files))
        return {"message": f"chore: update {n} file(s)", "fallback": True}
    msg = result["text"].strip().split("\n")[0]  # First line only
    return {"message": msg, "fallback": False, "duration_ms": result["duration_ms"]}


# ── Main Preprocessing Pipeline ──────────────────────────────────

def preprocess_worker_output(workers: list) -> dict:
    """Main entry point. Compress worker outputs for director consumption.

    Input: [{"id": "worker-1", "output": "...", "status": "running"}]

    Returns: {
        "summary": "Worker 1: implementing auth, on track. ...",
        "classifications": [...],
        "needs_attention": [...],
        "token_savings": {...},
        "fallback": false
    }
    """
    t0 = time.time()
    classifications = []
    summaries = []
    needs_attention = []
    original_chars = 0
    any_llm_used = False

    for w in workers:
        wid = w.get("id", "worker-?")
        output = w.get("output", "")
        original_chars += len(output)

        # Classify status
        cls = classify_worker_status(output)
        if not cls.get("fallback"):
            any_llm_used = True

        classifications.append({
            "id": wid,
            "status": cls["category"],
            "confidence": cls.get("confidence", 0.5),
        })

        # Summarize
        summary = summarize_worker_output(wid, output)
        summaries.append(f"{wid}: {summary} [{cls['category']}]")

        if cls["category"] in ("stuck", "error", "needs_help"):
            needs_attention.append(wid)

    combined_summary = " | ".join(summaries)
    compressed_chars = len(combined_summary)

    return {
        "summary": combined_summary,
        "classifications": classifications,
        "needs_attention": needs_attention,
        "token_savings": {
            "original_chars": original_chars,
            "compressed_chars": compressed_chars,
            "ratio": round(compressed_chars / max(original_chars, 1), 2),
        },
        "duration_ms": int((time.time() - t0) * 1000),
        "fallback": not any_llm_used,
    }


# ── CLI entry point ───────────────────────────────────────────────

def main():
    """Read JSON from stdin, dispatch, write JSON to stdout."""
    payload = json.load(sys.stdin)
    action = payload.get("action", "preprocess")

    if action == "preprocess":
        result = preprocess_worker_output(payload.get("workers", []))
    elif action == "classify_error":
        result = classify_error(payload["error_text"])
    elif action == "commit_message":
        result = generate_commit_message(payload["diff_text"])
    else:
        result = {"error": f"Unknown action: {action}", "fallback": True}

    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
