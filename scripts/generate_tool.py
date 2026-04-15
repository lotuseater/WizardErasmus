#!/usr/bin/env python3
"""Template generator for promoting detected tool patterns into skills, hooks, or scripts.

Reads promotion candidate JSON (from data/promotion_candidates/ or data/promotions.json)
and produces one of three output types:
  - skill .md  — Claude Code skill definition
  - hook .py   — PreToolUse/PostToolUse/UserPromptSubmit hook
  - script .py — standalone automation script

Expected input schema (promotion candidate):
{
    "pattern_id": "string",           # unique identifier
    "name": "string",                 # human-readable name (snake_case)
    "description": "string",          # one-line description
    "output_type": "skill|hook|script",
    "pattern": ["Tool1", "Tool2"],    # tool sequence from trace detection
    "frequency": 63,                  # how often pattern was observed
    "avg_success_rate": 1.0,          # 0.0-1.0
    "avg_token_cost": 1336.6,         # average tokens per invocation
    "score": 84206.0,                 # composite promotion score
    "hook_event": "PreToolUse",       # (hook only) which event to listen on
    "trigger_condition": "string",    # (skill only) when to trigger
    "parameters": {}                  # additional parameters for template
}

The raw candidate format from detect_patterns.py is also accepted — missing fields
get sensible defaults.

Usage:
    python scripts/generate_tool.py <candidate.json> [--output-dir DIR] [--type skill|hook|script]
    python scripts/generate_tool.py data/promotion_candidates/candidates_2026-04-14.json --index 0
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import textwrap
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _default_name(candidate: dict) -> str:
    pattern = candidate.get("pattern", [])
    if pattern:
        tools = "_".join(t.lower() for t in pattern[:4])
        return f"{tools}_x{candidate.get('frequency', 0)}"
    return f"promoted_{int(time.time())}"


def _enrich_candidate(raw: dict) -> dict:
    candidate = dict(raw)
    if "pattern_id" not in candidate:
        candidate["pattern_id"] = _slugify(candidate.get("name", "") or _default_name(candidate))
    if "name" not in candidate:
        candidate["name"] = _default_name(candidate)
    if "description" not in candidate:
        pattern = candidate.get("pattern", [])
        freq = candidate.get("frequency", 0)
        candidate["description"] = (
            f"Auto-promoted pattern: {' -> '.join(pattern)} "
            f"(observed {freq}x, score {candidate.get('score', 0):.0f})"
        )
    if "output_type" not in candidate:
        candidate["output_type"] = "script"
    if "hook_event" not in candidate:
        candidate["hook_event"] = "PreToolUse"
    if "trigger_condition" not in candidate:
        candidate["trigger_condition"] = f"When executing {' -> '.join(candidate.get('pattern', []))}"
    if "parameters" not in candidate:
        candidate["parameters"] = {}
    return candidate


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

def generate_skill(candidate: dict) -> str:
    c = _enrich_candidate(candidate)
    pattern_str = " -> ".join(c.get("pattern", []))
    steps_lines = "\n".join(
        f"{i+1}. Call `{tool}` with appropriate parameters"
        for i, tool in enumerate(c.get("pattern", []))
    )
    params_json = json.dumps(c.get("parameters", {}), indent=2)
    return textwrap.dedent(f"""\
        ---
        name: {c['name']}
        description: >
          {c['description']}
        trigger: >
          {c['trigger_condition']}
        ---

        # {c['name']}

        Auto-promoted from detected pattern: `{pattern_str}`
        - Frequency: {c.get('frequency', 0)} observations
        - Success rate: {c.get('avg_success_rate', 0):.0%}
        - Avg token cost: {c.get('avg_token_cost', 0):.0f}

        ## Steps

        When triggered, execute these tools in sequence:

        {steps_lines}

        ## Parameters

        {params_json}
    """)


def generate_hook(candidate: dict) -> str:
    c = _enrich_candidate(candidate)
    slug = _slugify(c["name"])
    hook_event = c.get("hook_event", "PreToolUse")
    pattern_tools = c.get("pattern", [])
    tool_check = " or ".join(
        f'tool_name == "{t}"' for t in set(pattern_tools)
    ) if pattern_tools else "True"

    return textwrap.dedent(f"""\
        #!/usr/bin/env python3
        \"\"\"{hook_event} hook: {c['name']}

        Auto-generated from promoted pattern: {' -> '.join(pattern_tools)}
        Frequency: {c.get('frequency', 0)} | Success: {c.get('avg_success_rate', 0):.0%}
        Score: {c.get('score', 0):.0f}

        Fail-open: any exception exits silently.
        \"\"\"

        from __future__ import annotations

        import json
        import sys


        def main() -> None:
            try:
                event = json.load(sys.stdin)
            except Exception:
                return

            tool_name = event.get("tool_name", "")
            tool_input = event.get("tool_input", {{}}) or {{}}

            try:
                if not ({tool_check}):
                    return

                # Pattern-specific logic here.
                # Customize this section for the promoted behavior.
                pass

            except Exception:
                pass


        if __name__ == "__main__":
            main()
    """)


def generate_script(candidate: dict) -> str:
    c = _enrich_candidate(candidate)
    pattern_tools = c.get("pattern", [])

    return textwrap.dedent(f"""\
        #!/usr/bin/env python3
        \"\"\"{c['name']} — auto-promoted script.

        Pattern: {' -> '.join(pattern_tools)}
        Frequency: {c.get('frequency', 0)} | Success: {c.get('avg_success_rate', 0):.0%}
        Score: {c.get('score', 0):.0f}

        Usage:
            python scripts/{_slugify(c['name'])}.py [--project-path PATH]
        \"\"\"

        from __future__ import annotations

        import argparse
        import json
        import os
        import sys
        from pathlib import Path


        def run(project_path: str = ".") -> dict:
            \"\"\"Execute the promoted pattern sequence.\"\"\"
            results = {{}}
            steps = {json.dumps(pattern_tools)}

            for i, tool in enumerate(steps):
                print(f"Step {{i+1}}/{{len(steps)}}: {{tool}}")
                # Implement tool-specific invocation here.
                results[f"step_{{i+1}}"] = {{"tool": tool, "status": "placeholder"}}

            return results


        def main():
            parser = argparse.ArgumentParser(description="{c['description']}")
            parser.add_argument("--project-path", default=".", help="Project root")
            parser.add_argument("--dry-run", action="store_true", help="Show plan without executing")
            args = parser.parse_args()

            if args.dry_run:
                print(f"Would execute: {' -> '.join(pattern_tools)}")
                return

            results = run(args.project_path)
            print(json.dumps(results, indent=2))


        if __name__ == "__main__":
            main()
    """)


_GENERATORS = {
    "skill": generate_skill,
    "hook": generate_hook,
    "script": generate_script,
}


def generate(candidate: dict, output_type: str | None = None) -> tuple[str, str]:
    c = _enrich_candidate(candidate)
    otype = output_type or c.get("output_type", "script")
    generator = _GENERATORS.get(otype)
    if not generator:
        raise ValueError(f"Unknown output_type: {otype!r}. Must be one of: {list(_GENERATORS)}")

    content = generator(c)
    ext = ".md" if otype == "skill" else ".py"
    filename = _slugify(c["name"]) + ext
    return filename, content


def load_candidates(path: str) -> list[dict]:
    with open(path) as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and "candidates" in data:
        return data["candidates"]
    return [data]


def main():
    parser = argparse.ArgumentParser(
        description="Generate skill/hook/script from promotion candidate JSON")
    parser.add_argument("input", help="Path to candidate JSON file")
    parser.add_argument("--index", type=int, default=None,
                        help="Index of candidate in array (default: generate all)")
    parser.add_argument("--type", choices=["skill", "hook", "script"], default=None,
                        help="Override output type")
    parser.add_argument("--output-dir", default=None,
                        help="Directory to write generated files (default: auto)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print to stdout instead of writing files")
    args = parser.parse_args()

    candidates = load_candidates(args.input)
    if args.index is not None:
        if args.index >= len(candidates):
            print(f"Error: index {args.index} out of range (have {len(candidates)} candidates)")
            sys.exit(1)
        candidates = [candidates[args.index]]

    for candidate in candidates:
        filename, content = generate(candidate, args.type)
        if args.dry_run:
            print(f"--- {filename} ---")
            print(content)
            continue

        otype = args.type or _enrich_candidate(candidate).get("output_type", "script")
        if args.output_dir:
            out_dir = Path(args.output_dir)
        elif otype == "skill":
            out_dir = _PROJECT_ROOT / "skills"
        elif otype == "hook":
            out_dir = _PROJECT_ROOT / "src" / "mcp" / "hooks"
        else:
            out_dir = _PROJECT_ROOT / "scripts"

        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / filename
        with open(out_path, "w", newline="\n") as f:
            f.write(content)
        print(f"Generated: {out_path}")

    print(f"Done. {len(candidates)} file(s) generated.")


if __name__ == "__main__":
    main()
