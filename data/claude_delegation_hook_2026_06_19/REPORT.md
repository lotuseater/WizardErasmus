# REPORT — Claude Delegation-Injection Hook: design + benchmark

**Date:** 2026-06-20 • **Status:** experiment COMPLETE (design + benchmark + judging); candidate hook **being authored** (not yet live). Live `~/.claude/` + `settings.json` are untouched.

> Reconstructed from surviving artifacts. The workflow (`wf_298d9a04-3d1`, ~11 agents) finished
> design + benchmark + judging, then **died silently at ~01:06** at the final synthesis step
> (journal + agent transcripts frozen; no completion notification — the wedged PowerShell tool
> dropped it). Task-2's judge was the only artifact lost.

## Goal
A Claude `UserPromptSubmit` prompt-injection hook (sibling of `prompt_economy_hook.py`) that makes
Claude decompose a task → mini-plan → estimate per-subtask tokens → **delegate any subtask above K**
to a subagent. Mirrors the codex `/delegate-prompt` feature; benchmarked on real DonutGame dev tasks.

## Variants
- **Control** — no injection (Claude's own defaults).
- **vA (terse-template)** — one-line mini-plan template, hard `K=20000`, format
  `<subtask> — ~<est> tok — delegate? Y/N — why`. 107 words.
- **vB (checklist)** — 6-step numbered procedure DECOMPOSE → ESTIMATE → PLAN → DELEGATE>K → COORDINATE
  → INTEGRATE, with a leading "trivial → skip" escape hatch. 113 words. (Adds an INTEGRATE step.)
- **vC (heuristic-rich)** — designed, dropped from the A/B (treated K as a soft guideline, blurring
  the signal).

**Threshold: K = 20000** (not codex's 26000) — Claude's own `delegate-independent-tasks` rule fires
~20k, and the bimodal task set has a clean 8k→40k valley (any K in (8k,40k) gives correct verdicts).
K is parameterized for a later sweep.

## Benchmark (DonutGame tasks; judge scores /10)
| Task | size / correct call | vB | vA | Control | Winner |
|---|---|---|---|---|---|
| T0 large wire-up | ~65k / DELEGATE | **8** | 6 | 5 | **vB** |
| T1 new tactic family | large / DELEGATE | **8** | 6 | 6 | **vB** |
| T2 | ~40k / DELEGATE | — | — | — | (judge lost) |
| T3 small CSS fix | ~3k / DON'T | 6 | 8 | **9** | **Control** |
| T4 tiny tip fn | ~1.2k / DON'T | **2** | **8.5** | 5.5 | **vA** |

**Overall:** vB wins the delegate-tasks (T0, T1) clearly; **regresses badly on small tasks** — T3
over-ceremony + wrong path, T4 a module-breaking SyntaxError (the model-side "trivial→skip" escape
hatch did not reliably fire). vA is the more balanced arm (wins T4, 2nd on T0/T3).

## Recommendation
- **Adopt vB's checklist injection** (the decompose/delegate scaffold is right for substantial work)
  **but fix the small-task regression with a CODE-SIDE size gate** — the hook itself suppresses the
  heavy injection on short/trivial prompts rather than trusting the model to self-skip. This converts
  vB's strength (big tasks) into a net win without its T3/T4 downside.
- **K = 20000** default, configurable; on/off toggle; fail-open — matching `prompt_economy_hook.py`.
- **Do NOT wire live without review.** The candidate hook is authored as a NEW file in this dir; the
  `~/.claude/settings.json` entry is left for you to add after review.

## Status of the deliverable
The experiment produced design + benchmark + a detailed wiring spec (`04_chosen_variants.md §5`) but
**no hook file**. The candidate `delegation_hook.py` (vB + size-gate + configurable K) is being
authored in this directory now, plus a wiring README. Not live until you approve.

## Caveats
- T2 judge lost (would not change the large-task winner).
- K-sweep {15k, 20k, 26k, 35k} not run; the bimodal set can't discriminate within (8k, 40k).
- vB's small-task regression is real — the size-gate is the mitigation; validate before going live.
