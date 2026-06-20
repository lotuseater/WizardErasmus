# Task 2 Control — Morale Column + Sort Button for Operations Board

## Mini-Plan

The task adds a unit-stats sub-panel to `operations-board-ui.js`.
The file is a large IIFE (3 259 lines) that already exports `window.DONUT_OPERATIONS_BOARD`
and has a `render(options)` function that builds DOM for the `WAVE_INTRO` phase.

Key facts discovered:
- `DONUT_DEFENDER_EXPERIENCE_DATA` exposes `thresholds` (= `[0, 20, 55, 110, 190]`) and
  `ranks`; the file pattern for reading it is already used by `defender-experience.js`:
  `const DATA = window.DONUT_DEFENDER_EXPERIENCE_DATA || {};`
- The `render(options)` accepts `options.defenders` (already forwarded to adventure-ui.js
  from the same call-site `renderOperationsBoard()`). We must add `defenders` to that
  call-site or pattern-match the existing `window.DONUT_DEFENDER_EXPERIENCE_DATA` approach.
- The `loadBoardFixture` tests pass `defenders: []`, so the panel must handle an empty
  array gracefully.
- Morale = `defender.xp / THRESHOLDS[maxRank()]` clamped `[0,1]`.
  `maxRank() = THRESHOLDS.length - 1 = 4`, so denominator = `THRESHOLDS[4] = 190`.
- Defender objects have `.xp`, `.xpRank`, `.type`, `.name` (from type registry), `.level`
  (optional — not in the core data model; use `xpRank` for "level").

Steps:
1. Add morale-related constants near the top of the IIFE
   (`MORALE_DENOM`, `MORALE_GREEN`, `MORALE_YELLOW`).
2. Add pure helper functions `computeMorale`, `moraleColor`, `moralePercent`.
3. Add `renderDefenderMoraleTable(defenders, lang)` — builds a `<table>` with thead
   (Name / Type / Level / Morale), one `<tbody>`, a Sort button above the table,
   and assigns `data-qa="sort-by-morale"` / `data-qa="morale-cell"` attributes.
4. Call `renderDefenderMoraleTable` from `render()` just before `root.replaceChildren`.
5. Wire data access via `window.DONUT_DEFENDER_EXPERIENCE_DATA || {}` already done via
   the `DATA` / `THRESHOLDS` constants.
6. Add the Playwright spec test at the bottom of the existing spec file.

## Subtask Decomposition

| # | Subtask | Token est. | Notes |
|---|---------|-----------|-------|
| T1 | Read & understand operations-board-ui.js (render fn + helpers) | 8 000 | Already done in main context |
| T2 | Read defender-experience-data.js for threshold values | 500 | Done |
| T3 | Read existing spec file structure (helpers, test patterns) | 6 000 | Done |
| T4 | Design morale helpers + table renderer (pure logic) | 4 000 | Simple math + DOM builder |
| T5 | Produce unified diff for operations-board-ui.js | 5 000 | 3 insertion sites |
| T6 | Produce unified diff for spec file (new test at bottom) | 3 000 | ~50 lines |

Total: ~26 500 tokens — below the 20k per-worker threshold, so this fits in-context.

## Delegation Decisions

All subtasks are small enough to handle in one pass:

- **T1–T3** (reading) — done directly in orchestrator context; the files are small enough
  that reading them here costs less than spawning and briefing a worker.
- **T4–T6** (design + patch generation) — handled inline. A worker would cost an extra
  ~3 000 tokens of overhead (briefing + structured return) which exceeds the generation
  cost itself for a 3-site patch.
- **No delegation needed** for this task. Total work is ~26 k tokens and fully sequential
  (each step depends on the previous), so parallel fan-out gives no speedup.

If the file were 10 000+ lines or needed 5+ disjoint edit sites across multiple files
simultaneously, delegation to 2-3 disjoint-slice workers would be beneficial.

## Patch

See `task2_control.patch` (unified diff against the DonutGame repo tree).
