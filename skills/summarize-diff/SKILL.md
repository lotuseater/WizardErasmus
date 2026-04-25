---
name: summarize-diff
description: Use when the user asks to summarize the current diff, recap what changed, describe staged or unstaged edits, or produce a compact "what changed" report. Forces a short deterministic format instead of free-form narrative.
---

# Summarize Diff

Use this when the user asks "what changed", "summarize the diff", "describe my edits", or any close paraphrase. The output is intentionally short and structured so it's cheaper than a free-form summary turn.

## Workflow

1. Run `git diff --stat=200` (or `--cached` if the user said staged). Cap output at the most-changed 30 entries; truncate the rest with a `+N more` line.
2. Group entries by top-level directory (`src/`, `tests/`, `docs/`, etc.). One bullet per group.
3. For each group, write **one sentence** that names the changed files and the kind of change inferred from extensions and verbs (added function, edited test, expanded doc).
4. End with a one-line totals row: `total: N files / +A / -D`.

## Output format (strict)

```
## What changed

- **<top-level>/** — <one-sentence summary> (<file count>)
- **<top-level>/** — ...

total: N files / +A / -D
```

## Boundaries

- Word cap: 150 words across all bullets.
- No preamble like "I'll summarize the diff…" — start with the heading.
- Do not invent files that aren't in the diff. If `--stat` shows none, say "no diff" and stop.
- Do not analyze quality, security, or correctness here — that's `/review`.
- Do not run `analyze_git_diff` unless the user explicitly asks for security/quality findings.
