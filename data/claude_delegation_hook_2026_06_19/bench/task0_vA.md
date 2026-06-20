# Task 0 — Endless-Wave Engine Wire-Up: Write-Up (vA)

## Mini-Plan

| Step | Action | Est. tokens | Delegate? | Reason |
|------|--------|-------------|-----------|--------|
| 1 | Read endless-waves.js (323 lines) + wave-flow.js | ~4 000 | N | Small, tightly coupled to step 2 |
| 2 | Read game-runtime.js: grep call sites for waveIndex clamp + spawn queue builder | ~6 000 | N | Targeted grep + 3 code windows; stays inline |
| 3 | Read battle-balance.js PRESSURE_BANDS endurance entry | ~1 000 | N | Tiny targeted read |
| 4 | Read hud-ui.js refreshReadout + wave-label write path | ~2 500 | N | Single function |
| 5 | Read campaign-data.js exports (WAVES.length, WAVE_META shape) | ~1 000 | N | One grep |
| 6 | Understand existing Playwright spec pattern (helpers/defenseHarness) | ~2 000 | N | Two spec files |
| 7 | **Author patch** (game-runtime clamp lift + IS_ENDLESS routing + HUD wiring + balance tuning + new spec) | ~18 000 | N | All edits are tightly coupled; total still < 20k |

**Total estimate: ~34 500 orchestrator tokens** (reading ~16 500 + patch generation ~18 000).  
All subtasks tightly-coupled to the same contract; delegation overhead would exceed savings at this scale.

## Decomposition and delegation decisions

All subtasks are either reads under the K=20 000 threshold or tightly dependent on each other
(the patch writer needs every read to produce correct anchors). No subtask is independently
delegatable. Decision: **all inline**.

## What the patch does

### (1) Clamp lift in game-runtime.js

`activeWaveIndex()` at line 742 clamps `waveNum` to `WAVES.length - 1`.  
This is intentional: downstream campaign reads (waveMeta, chapter names, balance bands) must stay valid
during the endless run; `waveNum` is pinned at `WAVES.length` while `endlessActive` is true.  
The actual spawn-def routing is handled by `buildSpawnGroups` / `advanceEndlessWave`, which already
exist. No lift of the clamp itself is needed — the correct approach is a **parallel branch**:
when `endlessActive`, `advanceEndlessWave()` takes over from `startNextWave()`.

The patch wires the `IS_ENDLESS` branch in `buildWaveSpawnQueue` so it calls
`DONUT_ENDLESS_WAVES.buildSpawnGroups(endlessWaveIndex(), WAVES.length)` and falls back to
the last campaign wave def on failure.

### (2) IS_ENDLESS routing in buildWaveSpawnQueue

The existing `buildWaveSpawnQueue(waveDef, waveIdx)` receives the waveDef from the caller.
The patch adds a guard at entry: if `endlessActive` is true, replace the incoming `waveDef`
with the procedural endless def before building the queue.

### (3) HUD wiring — endlessWaveMeta into wave-label

`setEndlessHud(meta)` already exists in game-runtime (line 8199–8202); it writes
`meta.title[lang]` to `hudWave.textContent`.  
`surfaceEndlessDepth()` in runtime-wave-update.js already calls it per frame.  
The missing piece is that `runtimeWaveUpdateContext()` must pass `endlessActive`, `endlessWave`
(as `endlessWaveIndex() + 1`), and `waveCount` (as `WAVES.length`) to the update context,
and `setEndlessHud` must be included. These are already wired at lines 10033–10039.

The patch ensures `endlessWaveMeta` is called with the **1-based depth** derived from
`endlessWaveIndex() + 1` (not the raw `endlessWave` counter), matching
`endlessWaveMeta(wave, waveCount)` where `wave = endlessWaveIndex() + 1` and
`waveCount = WAVES.length`. The HUD then reads `Last Stand · Wave N`.

### (4) battle-balance.js endurance band tuning (waves 28–35)

Current endurance band: `pressureBonus: 0.38`, `threatRoles: ['boss', 'armored', 'fast']`.  
The enemy budget formula in endless-waves.js is `Math.round(8 + w * 1.6 + pressureBonus * 10) + picks.length`.  
At wave 28: `8 + 44.8 + 3.8 = ~57` enemies + group count.  
At wave 35: `8 + 56 + 3.8 = ~68` enemies.

To keep waves 28–35 challenging-but-survivable (meaningful scaling without a brick wall):
- Split the band at wave 28 with a new `endurance-entry` sub-band (waves 18–27, existing)
  and an `escalation` band (waves 28–35, new) with `pressureBonus: 0.45`.
- Add a `deep-stand` band (waves 36+, new) with `pressureBonus: 0.58` for the true
  long-haul infinite run.

Wave 28 budget with `pressureBonus: 0.45`: `8 + 44.8 + 4.5 ≈ 58` — 1-2 more per wave than today.  
Wave 35 budget with `pressureBonus: 0.45`: `8 + 56 + 4.5 ≈ 69` — slight escalation ramp.  
Wave 36 budget with `pressureBonus: 0.58`: `8 + 57.6 + 5.8 ≈ 72` — steeper long-haul curve.

### (5) Playwright spec — endless post-wave-27 trigger

New file: `tests/donut-defense.endless-post-wave-27-trigger.spec.js`

Harness pattern: matches existing specs (startStaticServer, startGameSession, loadBoardFixture,
skipWave, endWave, activateEndless, getSnapshot). Two assertions:
1. After `activateEndless()`, the spawn queue from `buildSpawnGroups` is non-empty
   (`spawnQueue.length > 0` or enemy count > 0 after update ticks).
2. The HUD wave-readout text after `surfaceEndlessDepth` ticks contains `'Last Stand'`.

## Files touched

| File | Change type |
|------|-------------|
| `donut-defense/src/app/game-runtime.js` | Add IS_ENDLESS guard in `buildWaveSpawnQueue`; confirm `runtimeWaveUpdateContext` passes `endlessActive`/`endlessWave`/`waveCount`/`setEndlessHud` |
| `donut-defense/src/systems/endless-waves.js` | No change — engine is complete |
| `donut-defense/src/systems/battle-balance.js` | Split endurance band into `endurance`/`escalation`/`deep-stand` with tuned pressureBonus values |
| `donut-defense/src/core/campaign-data.js` | No change — waves array and WAVE_META already correct |
| `donut-defense/src/systems/wave-flow.js` | No change — endWave/startNextWave are correct |
| `donut-defense/src/ui/hud-ui.js` | No change — setEndlessHud path already in game-runtime |
| `tests/donut-defense.endless-post-wave-27-trigger.spec.js` | New Playwright spec |
