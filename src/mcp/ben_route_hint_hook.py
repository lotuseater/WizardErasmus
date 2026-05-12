#!/usr/bin/env python3
"""UserPromptSubmit hook — route Ben-eligible work to the Ben subagent.

Pattern-matches the user's prompt against trigger phrase classes that match
Ben's job description (surveys, log triage, history search, refactor slice
prep, etc.) and emits a `additionalContext` block formatted as a
``REQUIRED MCP TOOLS`` directive. The orchestrator's
``~/.claude/rules/cognitive-tools.md`` already binds Claude to act on
``REQUIRED`` markers, which makes this structural rather than advisory.

Modes via ``WIZARD_BEN_ROUTE_MODE`` env:
  off       — disable entirely
  hint      — emit advisory ``<ben-route-hint>`` block (DEFAULT)
  required  — emit a stronger ``REQUIRED NEXT ACTION`` directive

Fail-open: any exception emits empty stdout (passthrough) and exits 0 so it
cannot block user prompts.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
# UTF-8 stdout — Windows default cp1251 can't encode em-dashes etc.
# Without this, `print()` raises UnicodeEncodeError → bare-except swallows
# it → the hook silently emits NOTHING. See commit eb5f0cd for context.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

# ---------------------------------------------------------------------------
# Trigger phrase classes
#
# Each tuple is (class_name, regex, default_model). The regex is matched
# case-insensitively against the user's prompt. Classes are tried in order;
# the first match wins so the most specific patterns must come first.
# ---------------------------------------------------------------------------

TRIGGER_CLASSES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "test_failure_triage",
        re.compile(
            r"\b(why (did|does) .{0,40}?(suite|tests?|build|run) .{0,20}?(fail|crash|break)|"
            r"parse (the )?(pytest|ctest|build) (output|log)|"
            r"narrow (the )?culprit|test failure triage|triage (the )?failure)\b",
            re.IGNORECASE,
        ),
        "sonnet",
    ),
    (
        "coupling_analysis",
        re.compile(
            r"\b(who (calls|uses|depends on)|"
            r"who('?s| is) calling|"
            r"what (calls|uses|depends on|references)|"
            r"references? to|callers? of|"
            r"coupling (analysis|map))\b",
            re.IGNORECASE,
        ),
        "sonnet",
    ),
    (
        "refactor_slice_prep",
        re.compile(
            r"\b(extract (these )?methods?|carve out|"
            r"split (the file )?into (TUs|translation units)|"
            r"identify (cohesive )?clusters?|"
            r"prepare (a )?slice|slicing planner)\b",
            re.IGNORECASE,
        ),
        "sonnet",
    ),
    (
        "git_history_search",
        re.compile(
            r"\b(when did (\w+ )*change|who touched|"
            r"git blame|history of (the )?(file|change|commit)|"
            r"when was (\w+ )*(added|removed|introduced))\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "spec_compliance",
        re.compile(
            r"\b(does (the )?(spec|memo|design) (say|match)|"
            r"according to (the )?(spec|memo)|"
            r"spec compliance|compliance (check|audit))\b",
            re.IGNORECASE,
        ),
        "sonnet",
    ),
    (
        "log_triage",
        re.compile(
            r"\b(triage (the )?(log|output|crash)|"
            r"(parse|read) (the )?(crash|error|build) log|"
            r"why (did|does) it (crash|fail)|"
            r"what(\s|')s (in )?the (error|crash) log)\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "memory_recall",
        re.compile(
            r"\b(what did we (decide|discuss|conclude)|"
            r"in (a |the )?last session|"
            r"find (a |the )?memor(y|ies) about|"
            r"recall (notes? )?on)\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "snapshot_diff",
        re.compile(
            r"\b(diff between (the )?(two )?(beacon|snapshot|state)|"
            r"what drifted|snapshot diff|state diff)\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "todo_inventory",
        re.compile(
            r"\b(list (all )?TODOs?|todo inventory|"
            r"find (all )?(FIXMEs?|XXX markers?|pending markers?))\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "dead_code_scan",
        re.compile(
            r"\b(find (all )?(unused|unreferenced|dead) "
            r"(code|functions?|symbols?|files?)|dead code (scan|audit))\b",
            re.IGNORECASE,
        ),
        "sonnet",
    ),
    (
        "stack_trace_mapping",
        re.compile(
            r"\b((stack )?trace says|map (the )?traceback|"
            r"show (me )?the lines? from (the )?(trace|traceback))\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "pr_diff_summary",
        re.compile(
            r"\b(summari[sz]e (the )?(diff|PR|pull request|branch)|"
            r"group (the )?(commits?|changes?)|"
            r"what changed (on|in) (this )?(branch|PR))\b",
            re.IGNORECASE,
        ),
        "sonnet",
    ),
    (
        "repo_onboarding",
        re.compile(
            r"\b(brief me on|introduce me to|"
            r"where (do|should) I add|how does this (repo|project) work|"
            r"orient me)\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "codex_transcript_review",
        re.compile(
            r"\b(read (the )?codex (log|transcript)|"
            r"what did codex do|codex history)\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "build_log_triage",
        re.compile(
            r"\b((parse|read) (the )?(build|cmake|ninja|cargo) (log|output)|"
            r"why didn(’|')t it (compile|build))\b",
            re.IGNORECASE,
        ),
        "sonnet",
    ),
    (
        "settings_audit",
        re.compile(
            r"\b(what does (my )?settings(\.json)? do|"
            r"audit (the )?(hooks?|settings?|config)|"
            r"what hooks are (installed|wired))\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "memory_hygiene",
        re.compile(
            r"\b(survey (the )?memory (dir|folder)|"
            r"stale memor(y|ies)|memory hygiene)\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    (
        "cross_project_pattern",
        re.compile(
            r"\b(how did we solve (this|that|X)? in (repo |project )?\w+|"
            r"cross[- ]project (lookup|search))\b",
            re.IGNORECASE,
        ),
        "sonnet",
    ),
    (
        "dependency_summary",
        re.compile(
            r"\b(what(\s|')s in (the )?(package\.json|Cargo\.toml|"
            r"CMakeLists\.txt|pyproject\.toml|requirements\.txt)|"
            r"dependency (manifest |)summary)\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
    # Catch-all: generic "look through / scan / summarize / what's in / survey"
    # comes LAST so the more specific patterns win.
    (
        "survey_inventory",
        re.compile(
            r"\b(look through|scan (the |through |over )?(?!for\b)|"
            r"summari[sz]e (the )?\w+|"
            r"what(\s|')s in (the )?\w+|"
            r"survey (the )?\w+|inventory (the )?\w+|"
            r"list all (\w+ )*(in|under|inside))\b",
            re.IGNORECASE,
        ),
        "haiku",
    ),
]

MAX_PROMPT_SAMPLE = 280  # chars — keep the echoed phrase short
MEMORY_DIR = r"C:\Users\Oleh\.claude\ben-memory"
MODEL_FILE = r"C:\Users\Oleh\.claude\ben-memory\last_model.txt"


def _mode() -> str:
    val = (os.environ.get("WIZARD_BEN_ROUTE_MODE") or "hint").strip().lower()
    if val in ("off", "0", "false", "no", "disabled"):
        return "off"
    if val in ("required", "deny", "force", "structural"):
        return "required"
    return "hint"


def _event_text(event: dict, *keys: str) -> str:
    for key in keys:
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _persisted_model() -> str:
    """Best-effort read of the persisted model bucket. Default haiku on miss."""
    try:
        with open(MODEL_FILE, "r", encoding="utf-8") as fh:
            val = fh.read().strip().lower()
            if val in ("haiku", "sonnet", "opus"):
                return val
    except OSError:
        pass
    return "haiku"


def _classify(prompt: str) -> tuple[str, str, str] | None:
    """Return (class_name, matched_phrase, default_model) or None."""
    for class_name, pattern, default_model in TRIGGER_CLASSES:
        m = pattern.search(prompt)
        if m:
            phrase = m.group(0)
            if len(phrase) > 80:
                phrase = phrase[:77] + "..."
            return class_name, phrase, default_model
    return None


def _build_hint_block(class_name: str, phrase: str, default_model: str, persisted: str) -> str:
    chosen = default_model if default_model != persisted else persisted
    head = (
        f"<ben-route-hint>\n"
        f"BEN-ELIGIBLE TASK DETECTED (class: {class_name}).\n"
        f"Trigger phrase that matched: \"{phrase}\".\n"
        f"Persisted model: {persisted}. Suggested for this class: {default_model}.\n"
        f"\n"
        f"Suggested next action — offload to Ben so the main thread stays focused:\n"
        f"  Agent(subagent_type=\"ben\", model=\"{chosen}\", description=\"<3-5 words>\","
        f" prompt=\"<self-contained brief>\")\n"
        f"\n"
        f"If you choose a different model than persisted, write the new value to "
        f"{MODEL_FILE} BEFORE invoking, so the next call uses it as default.\n"
        f"</ben-route-hint>"
    )
    return head


def _build_required_block(class_name: str, phrase: str, default_model: str, persisted: str) -> str:
    """Stronger form: emits a REQUIRED MCP TOOLS directive that the
    orchestrator's cognitive-tools rule treats as binding."""
    chosen = default_model if default_model != persisted else persisted
    head = (
        f"<ben-route-required>\n"
        f"REQUIRED MCP TOOLS / NEXT ACTION (class: {class_name}):\n"
        f"  1. Read {MODEL_FILE} (1 line, ≤6 chars).\n"
        f"  2. Pick the model bucket — persisted is `{persisted}`, "
        f"default for class `{class_name}` is `{default_model}`. "
        f"Use `{chosen}` unless you have a specific reason otherwise.\n"
        f"  3. If switching model, Write the new bucket to "
        f"{MODEL_FILE} (no newline) BEFORE the Agent call.\n"
        f"  4. Call Agent(subagent_type=\"ben\", model=\"{chosen}\", "
        f"description=\"<3-5 words>\", prompt=\"<self-contained brief>\").\n"
        f"\n"
        f"Trigger phrase that matched: \"{phrase}\".\n"
        f"This is a structurally-binding directive: do not perform the task in the "
        f"main thread when a Ben-eligible class fires. The orchestrator's "
        f"~/.claude/rules/cognitive-tools.md treats REQUIRED markers as binding.\n"
        f"</ben-route-required>"
    )
    return head


def main() -> int:
    mode = _mode()
    if mode == "off":
        return 0

    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    prompt = _event_text(event, "prompt", "userPrompt", "message")
    if not prompt:
        return 0

    # Skip slash commands — those have their own routing.
    if prompt.lstrip().startswith("/"):
        return 0

    # Skip very short prompts ("ok", "go on", "yes") — they aren't
    # task descriptions and the regex catch-all would false-positive.
    if len(prompt.split()) < 3:
        return 0

    sample = prompt[:MAX_PROMPT_SAMPLE]
    classified = _classify(sample)
    if classified is None:
        return 0

    class_name, phrase, default_model = classified
    persisted = _persisted_model()

    if mode == "required":
        block = _build_required_block(class_name, phrase, default_model, persisted)
    else:
        block = _build_hint_block(class_name, phrase, default_model, persisted)

    # Dedup identical consecutive emits (same trigger class + model →
    # same block). Each emit is ~500 chars; suppressing repeats saves
    # cache_read across turns where the user's prompt repeatedly matches
    # the same trigger class.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent / "hooks"))
        from hook_output_dedup import should_emit  # type: ignore
        if not should_emit(f"ben_route_hint:{class_name}", block):
            return 0
    except Exception:
        pass

    try:
        print(json.dumps({"additionalContext": block}, ensure_ascii=False))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
