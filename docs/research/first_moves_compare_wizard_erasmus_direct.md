# Direct compact study — Wizard_Erasmus first-moves/preflight tooling

Date: 2026-04-28
Scope from `CodexTasks.txt`: only the token-usage / initial repo studying tool thread. No loop launches.

## Recent conversations checked

I inspected only recent artifacts updated in the last 44 hours that matched:
`initial repo studying`, `first_moves`, `first moves`, `preflight`, `token usage`, `save tokens`, `repo studying tool`.

Useful findings:
- Recent Claude hooks show `first_moves_hook fired` context blocks and confirm the feature is active.
- The latest relevant saved comparison notes already identified that the older predictor over-weighted baseline/frequency reads and under-followed prompt-named subsystems.
- Recent Codex/Claude search output was noisy beyond that; no broader conversation reread was needed.

## Compact repo study

A compact direct study for this task needed these repo files first:

| File | Why |
|---|---|
| `CodexTasks.txt` | Confirms the requested token-usage / initial repo studying scope. |
| `docs/repo_navigation_index.md` | Cheap repo map and token-cost hotspots. |
| `docs/mcp_navigation_index.md` | MCP-side map; points directly to benchmark and preflight surfaces. |
| `src/mcp/move_predictor.py` | Core first-moves predictor and ranking logic. |
| `src/mcp/hooks/first_moves_hook.py` | Hook consumer of predictor output. |
| `src/mcp/first_moves_db.py` | Per-repo learned path frequency/hit store. |
| `src/mcp/codex_preflight.py` | Codex preflight wrapper and cache-warm path. |
| `src/mcp/wizard_mcp_server.py` around `first_moves_predict` | MCP wrapper exposed to Codex/Claude. |
| `tests/test_first_moves.py` | Focused predictor/hook/MCP wrapper tests. |
| `src/mcp/test_codex_preflight.py` | Focused preflight tests. |

For the acceptance prompt, a direct compact human-style first read would prioritize:

| File | Why |
|---|---|
| `CLAUDE.md`, `AGENTS.md`, `README.md`, `CMakeLists.txt` | Project rules, repo shape, and build shape. |
| `src/mcp/move_predictor.py` | Core first-steps ranking logic. |
| `src/mcp/hooks/first_moves_hook.py` | Claude hook path and repeated whole-repo explore behavior. |
| `src/mcp/codex_preflight.py` | Codex preflight path where first-moves context is injected beyond session start. |
| `tests/test_first_moves.py` | Predictor, hook, intercept, and MCP wrapper tests. |
| `src/mcp/test_codex_preflight.py` | Codex preflight tests for first-moves and cache-warm behavior. |
| `src/mcp/hooks/first_moves_hit_tracker_hook.py` | Feedback loop for whether prefetched paths are later used. |

## Cognos ideas applied

Cognos retrieval work separates lexical, metadata, focus, phrase, and neighbor-support signals instead of treating all token overlap equally. The directly relevant transfers are:
- IDF-style rare-token weighting, so discriminating prompt terms beat generic words like `tool` or `repo`;
- exact path/filename phrase bonuses, so `codex_preflight` beats loose `codex`/`preflight` overlap;
- source-kind quality signals, so generated/vendor/build files are suppressed;
- neighbor support among related first-moves/preflight files.

## Gap

Before this change, the current predictor had improved beyond the older saved comparison, but still spent the limited read budget on nearby/generic files in some prompts:
- `team_workflow_controller.h`
- `team_workflow_controller_internal.h`
- `console_shell.h`
- `agent_process.h` was sometimes displaced by platform/generic matches before refinement.

The direct study says prompt-named source filenames should be lifted before broad subsystem routing.

## Change Made

Improved the bounded filename-concept routing layer in `src/mcp/move_predictor.py`:
- scans source-bearing roots only (`src`, `tools`, `scripts`, optional tests), pruning build/cache/vendor dirs;
- scores prompt-token containment in repo-relative filenames/paths with IDF-style rare-token weights;
- adds Cognos-style exact phrase bonuses (`team_workflow_controller`, `codex_preflight`, `token_usage`);
- favors public/source files and relevant tests;
- downranks internal/PCH/generated/vendor/platform/benchmark files unless the prompt names that class;
- promotes related first-moves/preflight neighbors such as predictor, hooks, preflight, tests, and hit tracker.

Extended whole-repo study/explore usage:
- `first_moves_hook.py` now documents and preserves repeated same-repo whole-repo explore hints after the canonical first prefetch.
- `codex_preflight.py` now embeds first-moves suggestions for any whole-repo study/explore prompt, not only the start of a Codex session.
- `cache_warm` missing-tool failures are reported as skipped, not as noisy preflight errors.

## Direct-vs-Explore Acceptance

The direct compact study above is the intended minimum for an Explore-style repo study of this tool. The tool output should therefore include:
- baseline repo instructions/build files;
- the predictor;
- the Claude hook;
- the Codex preflight path;
- focused tests;
- feedback/hit tracking.

The current tool output file shows those surfaces in the first 10 reads. It is not exhaustive, but it is at least as informative as the compact Explore-style first read because it points to the implementation, integration hooks, feedback hook, and tests before broad scans.
