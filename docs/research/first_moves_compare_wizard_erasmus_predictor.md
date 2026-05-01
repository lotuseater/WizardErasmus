# first_moves / preflight tool output — Wizard_Erasmus

Date: 2026-04-28

## first_moves / preflight output after Cognos-inspired scoring change

Command:

```powershell
python src\mcp\codex_preflight.py --prompt "study the Wizard_Erasmus repo and explain the initial repo studying token-saving tool, first_moves hooks, Codex preflight, and tests" --cwd C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus --session-id first-moves-whole-repo-acceptance-cognos-final --json
```

Returned first-moves read suggestions inside `<codex-preflight>`:

| # | Kind | Path | Confidence | Reason |
|---|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline |
| 2 | read | `AGENTS.md` | 0.95 | project baseline |
| 3 | read | `README.md` | 0.60 | project baseline |
| 4 | read | `CMakeLists.txt` | 0.60 | project baseline |
| 5 | read | `src/mcp/hooks/first_moves_hook.py` | 0.86 | rare/path tokens + first_moves hook alias |
| 6 | read | `tests/test_first_moves.py` | 0.86 | rare/path tokens + first_moves tests alias |
| 7 | read | `src/mcp/test_codex_preflight.py` | 0.86 | rare/path tokens + exact path phrase |
| 8 | read | `src/mcp/codex_preflight.py` | 0.86 | rare/path tokens + exact path phrase |
| 9 | read | `src/mcp/move_predictor.py` | 0.86 | first_moves predictor alias |
| 10 | read | `src/mcp/hooks/first_moves_hit_tracker_hook.py` | 0.86 | rare/path tokens + feedback-hook alias |

Coverage against the direct compact study:
- Hits the two project instruction files and build entrypoint.
- Hits the core predictor, Claude hook, Codex preflight, preflight tests, first-moves tests, and hit-tracking hook.
- This is at least as informative as a compact Explore-style first read for this tool because it identifies the implementation, integration points, feedback hook, and validation lane before any broad scan.

## Codex preflight output

Command:

```powershell
python src\mcp\codex_preflight.py --prompt "Read CodexTasks.txt and focus only on the token-usage / initial repo studying tool part. Compare direct compact WizardErasmus study against first_moves / preflight output and improve clear gap." --cwd C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus --session-id first-moves-compare --json
```

Relevant non-first-moves output:

```json
{
  "status": "ok",
  "cache_hit": false,
  "pulse": {
    "action_type": "research",
    "needs_prepare_context": true,
    "context_budget": "rich",
    "summary": "Cognitive pulse: 3 relevant memories, 3 signals, context=rich."
  },
  "prepare_context_ran": true,
  "should_inject_preflight": true,
  "warm": {
    "status": "skipped",
    "reason": "cache_warm_tool_unavailable"
  }
}
```

Interpretation:
- Preflight correctly decides this task deserves rich context and emits a compact block.
- The cache-warming side path is fail-open and now classifies missing `cache_warm` registration as skipped instead of a noisy error.

## Difference analysis

Direct compact study wanted prompt-named implementation APIs before generic repo-history picks.

The older predictor output favored:
- baseline files,
- corpus/local frequency (`app_window.cpp`),
- broad `team_app` subsystem matches.

The first Cognos-style attempt exposed one extra ranking issue: absolute-path project-name matches and generic `token`/`codex` matches could over-promote benchmark files. The final version scores repo-relative paths, downranks unrequested benchmarks, and adds explicit first_moves/preflight aliases. The current output now aligns with the direct study for the first-step tool's main job: it surfaces the relevant code and tests early enough that a model can read them before spending tokens on broad exploration.

The new whole-repo behavior also means this appears on later Codex study/explore turns, not only at session start.

## Verification

```powershell
python -m pytest -q tests\test_first_moves.py -k "prompt_named_source_filenames or predict_uses_baseline_files or no_index_no_crash"
```

Result from the earlier focused ranking check: `3 passed, 46 deselected`.

Final focused checks:

```powershell
python -m pytest -q tests\test_first_moves.py
python -m pytest -q src\mcp\test_codex_preflight.py src\mcp\test_codex_cli_wrapper.py -k "preflight"
```

Results: `54 passed`; `9 passed, 54 deselected`.
