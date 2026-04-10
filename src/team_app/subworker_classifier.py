"""
Subworker task complexity classifier for Wizard Erasmus Team App.

Classifies subworker task sections by complexity and recommends
model/effort levels. Also provides escalation decisions when
subworkers struggle.

Called from C++ via AgentManager::runPythonScript().
Reads JSON from stdin, writes JSON to stdout.
"""

import json
import os
import sys


# ── Model tiers ──────────────────────────────────────────────────────

STRONG_MODEL = os.environ.get(
    "WIZARD_STRONG_MODEL", "best")
LIGHT_MODEL = os.environ.get(
    "WIZARD_LIGHT_MODEL", STRONG_MODEL)
DEFAULT_MODEL = os.environ.get(
    "WIZARD_DEFAULT_MODEL", STRONG_MODEL)

# ── Keyword sets for complexity classification ───────────────────────

_SIMPLE_KEYWORDS = {
    "review", "format", "formatting", "docs", "documentation",
    "rename", "lint", "linting", "typo", "comment", "comments",
    "verify", "check", "checking", "move", "copy", "list", "count",
    "cleanup", "clean up", "spelling", "whitespace", "style",
    "readme", "changelog", "license", "trivial", "simple",
    "log", "logging", "print", "cosmetic",
}

_COMPLEX_KEYWORDS = {
    "implement", "implementation", "debug", "debugging",
    "security", "vulnerability", "architect", "architecture",
    "refactor", "refactoring", "create", "build", "building",
    "fix", "fixing", "diagnose", "diagnosis", "design",
    "optimize", "optimization", "performance", "concurrency",
    "threading", "async", "integration", "migrate", "migration",
    "rewrite", "restructure", "algorithm", "cryptograph",
    "authentication", "authorization", "injection", "exploit",
}


def classify_task(section: str, worker_assignment: str = "") -> dict:
    """Classify a subworker task section by complexity.

    Returns: {complexity, recommended_model, confidence, reason}
    """
    text = (section + " " + worker_assignment).lower()

    simple_hits = [kw for kw in _SIMPLE_KEYWORDS if kw in text]
    complex_hits = [kw for kw in _COMPLEX_KEYWORDS if kw in text]

    # Complex keywords take priority when both match
    if complex_hits and len(complex_hits) >= len(simple_hits):
        top_keyword = max(complex_hits, key=len)
        return {
            "complexity": "complex",
            "recommended_model": STRONG_MODEL,
            "confidence": min(0.6 + 0.1 * len(complex_hits), 0.95),
            "reason": f"complex: {top_keyword}",
        }

    if simple_hits and not complex_hits:
        top_keyword = max(simple_hits, key=len)
        return {
            "complexity": "simple",
            "recommended_model": LIGHT_MODEL,
            "confidence": min(0.6 + 0.1 * len(simple_hits), 0.95),
            "reason": f"simple: {top_keyword}",
        }

    if simple_hits and complex_hits:
        # Mixed signals — lean toward complex for safety
        return {
            "complexity": "moderate",
            "recommended_model": DEFAULT_MODEL,
            "confidence": 0.5,
            "reason": f"mixed signals: simple({', '.join(simple_hits[:2])}), complex({', '.join(complex_hits[:2])})",
        }

    # No keyword matches — default to strong model
    return {
        "complexity": "moderate",
        "recommended_model": DEFAULT_MODEL,
        "confidence": 0.4,
        "reason": "no strong complexity signal",
    }


def _is_strong_model(model_name: str) -> bool:
    lower = (model_name or "").strip().lower()
    return lower == STRONG_MODEL.lower() or lower == "best" or "opus" in lower


def should_escalate(status: str, stall_count: int,
                    current_model: str) -> dict:
    """Decide whether to escalate a struggling subworker.

    Returns: {escalate, new_model, reason}
    """
    # Already on strongest model — nowhere to go
    if _is_strong_model(current_model):
        return {
            "escalate": False,
            "new_model": current_model,
            "reason": "already on strongest model",
        }

    # Escalation triggers
    if status == "review_rejected":
        return {
            "escalate": True,
            "new_model": STRONG_MODEL,
            "reason": "review rejected — escalating for higher quality",
        }

    if status == "stuck" or status == "needs_help":
        return {
            "escalate": True,
            "new_model": STRONG_MODEL,
            "reason": f"{status} — escalating to unblock",
        }

    if status == "stalled" and stall_count >= 2:
        return {
            "escalate": True,
            "new_model": STRONG_MODEL,
            "reason": f"stalled {stall_count} times — escalating",
        }

    if status == "stalled" and stall_count < 2:
        return {
            "escalate": False,
            "new_model": current_model,
            "reason": f"stalled only {stall_count} time(s) — retry first",
        }

    return {
        "escalate": False,
        "new_model": current_model,
        "reason": f"status '{status}' does not warrant escalation",
    }


# ── CLI entry point ──────────────────────────────────────────────────

def main():
    """Read JSON from stdin, dispatch, write JSON to stdout."""
    payload = json.load(sys.stdin)
    action = payload.get("action", "classify_task")

    if action == "classify_task":
        result = classify_task(
            payload.get("section", ""),
            payload.get("worker_assignment", ""),
        )
    elif action == "should_escalate":
        result = should_escalate(
            payload.get("status", ""),
            payload.get("stall_count", 0),
            payload.get("current_model", ""),
        )
    else:
        result = {"error": f"Unknown action: {action}"}

    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
