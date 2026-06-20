# REPORT — Graphify Scout Hook v2: design, build, benchmark

**Date:** 2026-06-20 • **Status:** deliverable COMPLETE on disk; **NOT yet deployed live** (awaiting user decision)

> This REPORT reconstructs the experiment's outcome from the surviving on-disk artifacts.
> The orchestrating workflow (`wf_8acad981-436`, ~11 agents / ~2 h / 1.2M tokens) completed all
> design / build / benchmark phases successfully but **crashed at the final report-writing step**
> (its `_final_out.txt` / `_final_err.txt` are 0-byte — the report-writer died silently). Everything
> upstream survived intact.

## What was built
`src/mcp/hooks/graphify_scout_hook_v2.py` — **2893 lines, complete & verified.** The live hook
`graphify_scout_hook.py` and `~/.claude/settings.json` are **untouched.** v2 is a layered redesign
(chosen design = Design 3 backbone + grafts from Designs 0/1/2), with env-gated layers:
- **L0/S1/S2 base ranking** — path-name + bounded content scan + IDF (as today)
- **graph re-rank** — centrality / co-edit signals from `wizard_db_graph`
- **tooling-intent routing** — build/deploy/schema/release/test intents → the repo's real tool
  surfaces (justfile recipes, `scripts/`, `*/bin/*`), which the current literal matcher misses
- **confidence-based gate-softening** — advisory mode / smaller k when confidence is low

On-disk verification (`data/graphify_improve_2026_06_19/06_v2_build_progress.md`): syntax PASS,
identity test PASS (29 prompts, 0 failures), smoke PASS, differential probe PASS.

## Benchmark — 214 items, k=8 (`06_precision_results.md` / `.json`)
| metric | OLD (live) | NEW (v2) | delta |
|---|---|---|---|
| precision@8 | 0.0403 | 0.0506 | **+0.0103 (+26% rel)** |
| recall@8 | 0.1788 | 0.1304 | -0.0484 |
| MRR | 0.1280 | 0.1187 | -0.0093 |
| hit@8 | 0.2897 | 0.2243 | -0.0654 |

**DonutGame code-task subset (n=10):** v2 wins decisively — P@8 0.100→**0.233**, MRR 0.153→**0.483**
(+216%), hit@8 0.600→0.600.

## Interpretation — the trade-off is intentional
The macro recall/hit *regression* is **by design.** ~78–80% of the live eval set are
`<task-notification>` machine prompts, on which v2 correctly fires **advisory / k=3** (capping the
ranked list) instead of forcing 8 gate-enforced reads. The design doc's rationale: this "removes
~60–70% of the 360 forced-wrong-reads (the system's actual net-harm)." So v2 trades raw coverage on
machine prompts for **higher precision + far less gate-tax** on the prompts that actually matter —
real code tasks — where it is a large win (DonutGame).

## Recommendation
- **Conditional adopt for real coding work.** On genuine code tasks (the user's actual use case) v2
  is clearly better (precision +26%, MRR +216% on DonutGame) and cuts the punitive gate-tax that
  makes a wrong prediction actively costly.
- **Do NOT auto-deploy.** The live hook + `~/.claude/settings.json` are left untouched; swapping
  requires user sign-off because of the real macro recall/hit regression.
- **Suggested safe rollout:** wire v2 behind its existing env gates and enable layers incrementally
  (graph re-rank + tooling-intent first; gate-softening second), watching `emissions.log` precision
  on real tasks before making v2 the default.

## Caveats
- The benchmark used direct-import of the v2 ranking fn, not a live hook invocation — integration
  behaviour may differ slightly.
- The macro recall/hit drop (−0.048 / −0.065) is real; acceptable only if you value gate-tax
  reduction over coverage on machine prompts.
- The workflow's final-report step crashed with empty stdout/stderr — root cause undiagnosable; all
  upstream artifacts are intact and this REPORT reconstructs the missing synthesis.
