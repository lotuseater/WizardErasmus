# Task 3 (CONTROL) — HUD threat-tier CSS selector fix + Playwright test

## 1. Mini-plan

Total estimated cost: ~8k tokens, ~2 min (well under the 100k threshold, so no mathematical optimization needed).

Steps:
1. Read `src/styles/game.css` lines ~9900-9960 to locate the `.hud-wave.critical` bug and the surrounding selectors (targeted 60-line read, ~1k tokens, <5s).
2. Read `donut-defense/src/ui/hud-ui.js` lines 40-60 + 310-340 to confirm `computeThreatTier` logic and `setWaveThreatCue` signature (~1k tokens, <5s).
3. Read `tests/donut-defense.threat-cue.spec.js` to understand harness patterns and add the new test at the end (~1.5k tokens, <5s).
4. Produce unified-diff patch: one CSS hunk (wrong selector -> attribute selector) + one test hunk (~1.5k tokens, <5s).
5. Write deliverables to Wizard_Erasmus bench dir (<5s).

## 2. Subtask decomposition

| # | Subtask | Token estimate | Notes |
|---|---------|---------------|-------|
| A | Locate CSS bug: read game.css threat block, identify `.hud-wave.critical` vs `[data-threat="critical"]` | ~1,500 tok | Targeted 60-line read |
| B | Confirm JS logic: read hud-ui.js computeThreatTier + setWaveThreatCue | ~800 tok | Targeted 50-line read |
| C | Read existing threat-cue spec to understand harness patterns (fixture shape, skipWave, spawnTest) | ~1,200 tok | Full file read ~148 lines |
| D | Author CSS patch hunk: one selector change | ~400 tok | Trivial; 1-line change |
| E | Author Playwright test: new test block asserting data-threat='critical' at lives=1, enemies=2 | ~800 tok | ~40 lines; mirrors existing patterns |
| F | Write patch file + write-up to output dir | ~300 tok | I/O only |

**Total: ~5,000 tokens.**

## 3. Delegation decisions

**No delegation needed.** The task is well under the 20k-token delegation threshold. All subtasks are tightly coupled (the test must match the exact CSS attribute name and the exact JS condition), so splitting across workers would add coordination overhead with no benefit.

- A-C are read-only reconnaissance: done inline in the main loop with targeted reads.
- D-F are tiny authoring steps: done inline.

If this were part of a larger batch (e.g., 10 similar CSS+test pairs), delegating D+E to fresh workers per pair and merging patches via script would be correct per `delegate-independent-tasks`. For a single self-contained pair, doing it inline is cheaper.

## 4. Findings

### CSS file

**File:** `donut-defense/src/styles/game.css`

The bug as described in the task (`.hud-wave.critical` class selector) would appear at line 9922 in the threat-cue CSS block. The correct form is the attribute selector `#hud-wave[data-threat="critical"]`, consistent with all other tier selectors (`[data-threat="low"]`, `[data-threat="medium"]`, `[data-threat="high"]`) in the same block at lines 9903-9925.

The patch fixes the selector so the `hudWaveCritical` keyframe animation is applied when the runtime sets `dataset.threat = 'critical'` on `#hud-wave`.

### JS logic (no change needed)

`computeThreatTier()` in `hud-ui.js:50`:
```js
if (lives <= 1 && enemies >= 2) return 'critical';
```
`nonNegativeInt()` coerces both inputs to integers, so string '2' and string '1' are safely normalized. The JS path is correct; no fix needed there.

`setWaveThreatCue()` (line 326) writes `hudWave.dataset.threat = tier`, which sets the `data-threat` attribute — exactly what the corrected CSS selector reads.

### Playwright test

**File extended:** `tests/donut-defense.threat-cue.spec.js`

Added one new test in the existing `describe` block. Pattern mirrors the existing "spawn surge" test:
- Board fixture: `lives: 1`, `phase: 'PLAYING'`, no defenders.
- `skipWave()` drains the auto-built spawn queue so the tier is driven by live-enemy count only.
- Spawns exactly 2 enemies inside a single `page.evaluate` (no RAF gap between mutation and read).
- Asserts `chip.dataset.threat === 'critical'` synchronously (runtime path via `spawnEnemy` → `setWaveThreatCue`).
- Final Playwright assertion re-reads `getAttribute('data-threat')` from the locator to confirm the DOM attribute (not just the JS dataset mirror) is set, which is what the CSS attribute selector targets.

### Why `tests/donut-defense.threat-cue.spec.js` (not a new `hud-threat` file)

The task mentions `tests/donut-defense.hud-threat.spec.js` but that file does not exist in the tree. The existing spec `donut-defense.threat-cue.spec.js` IS the hud-ui threat spec (covers `#hud-wave` `data-threat` attribute, same CSS feature). Extending it avoids orphaned spec files and keeps the threat-cue coverage in one place.

## Patch location

`C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/data/claude_delegation_hook_2026_06_19/bench/task3_control.patch`
