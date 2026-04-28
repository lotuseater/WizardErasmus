# first_moves predictor vs. direct exploration — Wizard_Erasmus

Date: 2026-04-28
Prompt: "study the Wizard_Erasmus team_app + console_shell architecture — how does the team workflow controller, agent process, and console shell work together? What invariants and threading models matter?"
Project root: `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`

## What I would actually need to read (direct exploration)

A human or unconstrained Claude doing this task needs:

| # | File | Why |
|---|---|---|
| 1 | `src/team_app/team_workflow_controller.h` | The named subsystem — public API + threading invariants |
| 2 | `src/team_app/team_workflow_controller.cpp` | Implementation; thread interactions |
| 3 | `src/team_app/team_workflow_controller_internal.h` | Internal helpers; private invariants |
| 4 | `src/team_app/team_workflow_delegate.h` | Delegate interface for the controller |
| 5 | `src/team_app/agent_process.h` | Named subsystem — IPC / spawn model |
| 6 | `src/team_app/agent_process.cpp` | Implementation |
| 7 | `src/team_app/agent_process_internal.h` | Internal helpers |
| 8 | `src/team_app/agent_process_stream_json.cpp` | Stream-json transport |
| 9 | `src/team_app/console_shell.h` | Named subsystem — public API |
| 10 | `src/team_app/console_shell.cpp` | Implementation |
| 11 | `src/team_app/console_shell_internal.h` | Mutex review notes apply here |
| 12 | `src/team_app/app_window.h` | Owner of all three subsystems |
| 13 | `CLAUDE.md` | Project conventions |

The mutex/threading details specifically live in `console_shell_internal.h` and `console_shell_internal.cpp` (the 2026-04-10 mutex review covered exactly this).

## Predictor output BEFORE the subsystem-routing layer

Earlier this session, the predictor returned:

```
[0.99] CLAUDE.md
[0.99] AGENTS.md
[0.64] README.md
[0.64] CMakeLists.txt
[0.59] src/team_app/app_window.cpp     (← only 1 of 13 ideal targets)
```

5 reads, none from `console_shell` or `agent_process` directories despite the prompt explicitly naming them. **Hit rate: 1/13 ≈ 7.7%**.

## Predictor output AFTER subsystem-routing + filename-token ranking

Same prompt, predictor re-run with the new layers:

```
[0.99] CLAUDE.md
[0.99] AGENTS.md
[0.64] README.md
[0.64] CMakeLists.txt
[0.59] src/team_app/app_window.cpp
[0.60] .mcp.json                        (cooccurrence)
[0.55] readme.md                        (cooccurrence)
[0.73] src/team_app/team_workflow_controller.h
       ← subsystem `src/team_app` matches prompt;
         filename matches 3 prompt token(s)
```

8 reads, **`team_workflow_controller.h` surfaces at 0.73 confidence with the right reason**. Hit rate: 2/13 ≈ 15.4%, with the highest-relevance hit getting the highest non-baseline confidence in the bundle.

## What's still missing

The predictor only adds `team_workflow_controller.h` because:
- `MAX_FILE_READS = 8` cap reached after 4 baselines + 1 corpus-frequency + 2 cooccurrence + 1 subsystem-routing.
- The subsystem-routing layer caps at **3 files per token**, but the bundle is full before it gets to surface a second (e.g. `console_shell.h`) or third (`agent_process.h`).

Possible follow-up: re-order the prediction layers so subsystem-routing runs BEFORE the corpus-frequency + cooccurrence layers, since the user's *explicit prompt mention* is a stronger signal than generic per-repo statistics. That would push `team_workflow_controller.h`, `console_shell.h`, `agent_process.h` to confidence ~0.73 each, displacing the lower-confidence cooccurrence picks.

Deferred for now — bumping the cap to 8 already covers the most-common case (one named subsystem in the prompt). For multi-subsystem prompts like this one, the user can either (a) phrase as separate prompts per subsystem, or (b) we re-order layers in a follow-up.

## Concrete improvements landed in this round

- `MAX_FILE_READS` 5 → 8 to let new layers fit.
- Subsystem-routing layer (3e) — when a prompt token matches a top-level subdir under `src/`/`lib/`/etc., glob source files there and surface 3.
- Filename-token-overlap ranking inside subsystem routing — files whose name matches multiple prompt tokens (e.g. `team_workflow_controller.h` matches "team", "workflow", "controller") get higher confidence than tiny-but-irrelevant files.
- Lexical-grep fallback (3f) — when high-confidence reads <3, scan source files for prompt tokens and surface matches.

## Files referenced for verification

- `docs/research/first_moves_compare_wizard_erasmus_predictor.md` — the predictor output capture.
- `docs/research/first_moves_predictor_vs_direct_2026_04_28.md` — Cognos comparison from earlier this session.
