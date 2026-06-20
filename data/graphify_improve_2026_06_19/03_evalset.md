# 03_evalset.md — Eval-Set Coverage Note

Generated: 2026-06-19T23:57:47.758806

## Summary

- **Total items:** 204
- **Real (join-derived):** 204
- **Synthetic supplements:** 0

## Join methodology

1. Read all 427 rows from `~/.claude/cache/graphify_scout/emissions.log`
2. For each row's `cwd`, locate the matching project JSONL directory under `~/.claude/projects/`
   by normalising the path (replace `\` with `-`, drop `:`)
3. Compute `sha8(prompt_text)` = first 8 hex chars of SHA-256 of each user-message text
   and match against the emission's `prompt_sha8`
4. For each matched user message, collect the `Read`/`Edit`/`Write`/`Grep` tool calls
   that appear in assistant messages until the next real user turn
5. Convert absolute paths to repo-relative using the emission's `cwd`

## Items per project (cwd)

- `C:\Users\Oleh\Documents\GitHub\DonutGame`: 55 items
- `C:\Users\Oleh\Documents\GitHub\Serial_to_Google_Doc_topdown`: 51 items
- `C:\Users\Oleh\Documents\GitHub\Ukrainian_War_Novel`: 36 items
- `C:\Users\Oleh\Documents\GitHub\open_ai\codex`: 32 items
- `C:\Users\Oleh\Documents\GitHub\lr11xx_DevKit_ranging_demo`: 20 items
- `C:\Users\Oleh\Documents\GitHub\Neural_Networks_Articles`: 9 items
- `C:\Users\Oleh`: 1 items

## Synthetic supplement note

No synthetic items needed; all items are real join results.

## Field schema

Each JSONL line: `{cwd, prompt, predicted_paths[], needed_files[]}`

- `cwd`: working directory at emission time (from `emissions.log`)
- `prompt`: the user prompt text (from transcript, matched by sha8; capped at 2000 chars)
- `predicted_paths`: the graphify scout's emitted candidate paths (repo-relative)
- `needed_files`: ground-truth files actually Read/Edited/Written after the prompt (repo-relative)
