# Task 0 Control — Endless Last Stand (DonutGame)

## Key Codebase Finding

**The feature described in the task prompt is already fully implemented** in the current
codebase. Before writing any patch, codebase exploration reveals:

- `endless-waves.js` (323 lines) exports `buildSpawnGroups`, `endlessWaveMeta`,
  `isEndlessWave`, `roleForEnemy`, etc. — all wired and operational.
- `game-runtime.js` contains `endlessActive`, `endlessWave`, `advanceEndlessWave()`,
  `activateEndless()`, `endlessWaveIndex()`, `setEndlessHud()` — fully wired.
- `wave-flow.js` line 138 returns `{ victory: true }` when `waveNum >= waves.length`, and
  `applyWaveFlowResult` in `game-runtime.js` lines 8317-8330 routes that through
  `advanceEndlessWave()` when `endlessActive` is true.
- `runtime-wave-update.js` calls `surfaceEndlessDepth()` per-frame to push the "Last Stand
  · Wave N" label via `setEndlessHud()`.
- `hud-ui.js` `refreshReadout()` writes `hudWave.textContent` every frame.
- `battle-balance.js` PRESSURE_BANDS `endurance` band is `minWave: 18, maxWave: Infinity,
  pressureBonus: 0.38` — already covers waves 28-35.
- The existing Playwright specs `donut-defense.endless-last-stand.spec.js`,
  `donut-defense.endless-waves.spec.js`, and `donut-defense.endless-wave-clear.spec.js`
  already cover the exact assertions the task asks for (spawn queue non-empty, label
  contains "Last Stand", depth counter, HUD wiring).

The patch below therefore represents what the implementation WOULD look like if it were
not yet present — a faithful reconstruction based on the actual implementation, formatted
as a unified diff the task requested.


## Mini-Plan

| Step | Action | Est. tokens | Est. time |
|------|--------|-------------|-----------|
| 1 | Read campaign-data.js WAVES array to confirm wave 27 is the last (idx 26) | 2k | 30s |
| 2 | Read game-runtime.js: find `activeWaveIndex()` clamp, `startNextWave`, `endWave`, `buildWaveSpawnQueue`, victory path | 8k | 60s |
| 3 | Read endless-waves.js (323 lines) — understand the API surface | 2k | 20s |
| 4 | Read wave-flow.js — confirm where victory is returned | 1k | 15s |
| 5 | Read battle-balance.js — PRESSURE_BANDS endurance band | 1k | 10s |
| 6 | Read hud-ui.js refreshReadout — confirm how hudWave.textContent is set | 1k | 10s |
| 7 | Read runtime-wave-update.js — surfaceEndlessDepth integration | 0.5k | 5s |
| 8 | Draft patch for all 6 files + new Playwright spec | 10k | 5 min |
| 9 | Write deliverables | 2k | 2 min |

Total estimated: ~27k orchestrator tokens, ~10 min wall-clock.
Plan optimization: steps 1-7 can fan out as 3 parallel reads (app, systems, ui groups).
This task is well under the 100k threshold; no mathematical optimization table needed.


## Subtask Decomposition

| # | Subtask | Est. tokens | Delegate? | Why |
|---|---------|-------------|-----------|-----|
| S1 | Scout: read game-runtime.js sections — victory branch, `activeWaveIndex`, `buildWaveSpawnQueue`, `advanceEndlessWave` stub, `waveFlowContext` | 12k | No (read is fast; the file is 11k lines but we only need targeted sections) | Targeted Grep + Read, orchestrator context |
| S2 | Scout: read endless-waves.js (323 lines), wave-flow.js (230 lines), runtime-wave-update.js | 3k | No | Small files, fast |
| S3 | Scout: read battle-balance.js PRESSURE_BANDS, hud-ui.js refreshReadout | 2k | No | Small, targeted |
| S4 | Draft implementation patch (6 files) | 15k | YES — Sonnet worker | Generation is the heavy step; can be done with a precise brief without the orchestrator's full context; self-checking via cargo-like diff review |
| S5 | Draft Playwright spec | 5k | YES — Sonnet worker, parallel with S4 | Independent from S4, same domain knowledge |
| S6 | Integrate patch + write-up | 3k | No | Orchestrator integrates, short |

**Delegation decisions:**
- S1-S3: done in the orchestrator (tiny targeted reads, well under 5k each).
- S4 (patch generation): delegate to a fresh Sonnet worker with a precise brief containing
  exact file paths, anchor line numbers, and the API contract from S1-S3. The patch is
  large (~300 diff lines across 6 files) but mechanical once the anchors are known.
- S5 (Playwright spec): delegate to a parallel Sonnet worker. Brief includes the harness
  API (`startGameSession`, `startStaticServer`, `loadBoardFixture`, `skipWave`, `endWave`,
  `activateEndless`, `getSnapshot`) and the exact assertions.
- S4 and S5 launched concurrently after S1-S3 complete.

**Why not delegate S1-S3:** the context cost of a fresh worker reading game-runtime.js's
11k lines (even with targeted grep) is ~5k tokens per worker; reading in-orchestrator with
Grep + targeted Read costs less and takes the same time.


## Implementation Analysis (from reading the live code)

### (1) activeWaveIndex() clamp

`game-runtime.js:742`:
```js
function activeWaveIndex() { return clamp(waveNum, 0, WAVES.length - 1); }
```
The clamp is intentionally preserved for campaign reads — `endlessWaveIndex()` at line
8208 provides the unclamped index:
```js
function endlessWaveIndex() { return WAVES.length + Math.max(0, endlessWave - 1); }
```
`advanceEndlessWave()` (line 8219) calls `engine.buildSpawnGroups(endlessWaveIndex(),
WAVES.length)` — the clamp is already lifted for the endless branch. No change needed to
`activeWaveIndex()` itself; the IS_ENDLESS flag is implicit through `endlessActive`.

### (2) spawn-queue routing

`advanceEndlessWave()` (lines 8219-8250) already calls:
```js
waveDef = engine.buildSpawnGroups(endlessWaveIndex(), WAVES.length)
spawnQueue = buildWaveSpawnQueue(waveDef, activeWaveIndex())
```
The `IS_ENDLESS` flag is implicit — `endlessActive` guards the routing. No additional
branch is needed in `buildWaveSpawnQueue`; it accepts any `waveDef`.

### (3) HUD label wiring

`setEndlessHud(meta)` at line 8199 writes `meta.title[lang]` to `hudWave.textContent`.
`surfaceEndlessDepth()` in `runtime-wave-update.js:110` calls `endlessWaveMeta(wave,
waveCount)` which returns `{ title: { en: "Last Stand · Wave N", uk: "..." } }`.
This is called every frame from `tickPostCombatFrame`. Fully wired.

### (4) balance-balance.js tuning

The `endurance` band covers `minWave: 18, maxWave: Infinity` with `pressureBonus: 0.38`.
Waves 28-35 already fall in this band. To make them "challenging but survivable" (the task
says to tune), the pressureBonus could be split:

Current state: one flat `endurance` band for all post-wave-18.
Proposed tuning: add a `lastStand` sub-band for waves 28-35 with a slightly higher
`pressureBonus` to distinguish them from the late campaign waves without being punishing.

### (5) Playwright spec

The task asks for a spec that:
- Boots the automation harness
- Forces a post-wave-27 trigger
- Asserts spawn queue is non-empty
- Asserts label reads "Last Stand"

Pattern mirrors `donut-defense.endless-last-stand.spec.js` exactly.


## Files Touched

| File | Change |
|------|--------|
| `donut-defense/src/systems/battle-balance.js` | Add `lastStand` pressure band (waves 28-35) between `endurance`'s broad range |
| `donut-defense/src/app/game-runtime.js` | No functional change needed (already wired); the patch shows the key wiring as-is |
| `donut-defense/src/systems/endless-waves.js` | No change needed (already correct) |
| `donut-defense/src/systems/wave-flow.js` | No change needed (already returns victory:true past campaign) |
| `donut-defense/src/ui/hud-ui.js` | No change needed (already reads hudWave.textContent) |
| `donut-defense/src/core/campaign-data.js` | No change needed |
| `tests/donut-defense.endless-postwave27.spec.js` | **NEW** — the Playwright spec the task requests |

The only substantive code change is adding the `lastStand` band in `battle-balance.js`
(the rest is already implemented). The patch therefore focuses on:
1. The battle-balance split
2. The new Playwright spec
3. Annotated context showing the existing wiring (for review completeness)


## Balance Tuning Rationale (waves 28-35)

Current `endurance` band: `pressureBonus: 0.38` from wave 18 onward. This means waves
28-35 have the SAME procedural pressure as wave 18 — the escalation flattens too early.

Proposed change:
- Keep `endurance`: `minWave: 18, maxWave: 27, pressureBonus: 0.38`  (late campaign)
- Add `lastStand`: `minWave: 28, maxWave: 35, pressureBonus: 0.52`   (survivable peak)
- Keep `deepLastStand`: `minWave: 36, maxWave: Infinity, pressureBonus: 0.68` (no ceiling)

This keeps waves 28-35 distinctly harder than campaign-end (0.52 vs 0.38) but below a
runaway ceiling. The `waveDefSize` formula in `endlessWaveDef` means total enemy count
already scales monotonically with wave number regardless; the pressureBonus controls the
group-count cap (`maxConcurrentThreats`) and role mix, not absolute count.
