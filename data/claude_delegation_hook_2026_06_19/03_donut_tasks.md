# DonutGame Benchmark Tasks — Slice C3
Generated: 2026-06-19

## Codebase survey summary

**Tech stack:** Vanilla-JS (no build step), ES-module PWA tower-defense game.  
~75 000 lines, ~260 files across `donut-defense/src/`.

**Structure overview:**
- `src/app/game.js` — 287-line composition root: strictly ordered ~245 side-effect imports.  
- `src/app/game-runtime.js` — 11 442-line god IIFE owning all mutable state, the rAF loop, save/load, wave/spawn, hero/duel, workshop, and the 96-method `window.GAME` automation surface.  
- `src/core/` — pure data helpers: game-state, game-data, campaign-data, game-context (DI seam), visual-clock, grid-layout, etc.  
- `src/defenders/` — ~55 files: defender-data.js (2 335 lines), role-family update files, per-unit renderers, experience system, swap/move/prototype subsystems.  
- `src/enemies/` — ~30 files: enemy-data, spawning, loadout, per-type ability tables, renderers.  
- `src/systems/` — 69 files: tactics (battle_cry, chain_surge, momentum_banner, veteran_order, drone_recon, vehicle_track — each a data+update pair), endless-waves, wave-flow, battle-balance, mission-goals, effect-spawners, campaign-contracts, operation-chain, Moscovia-strike facilities (~1 925 lines), etc.  
- `src/ui/` — operations-board-ui.js (3 259 lines), hud-ui.js (818 lines), shop-ui.js, hero-pick-ui.js, run-summary-ui.js, etc.  
- `src/rendering/` — backdrop-scene, particle-rendering, icon-rendering, sky/ground/terrain renderers, particle families.  
- `src/workshop/` — workshop hub, panels, state, scene/canvas MVC, investment, interlude.  
- `tests/` — 199+ Playwright specs; `test/` — 3 Node unit tests.

**Load-order contract:** Every module is a side-effect IIFE registering its API onto `window.DONUT_*`. Consumers eagerly capture `const X = window.DONUT_X || {}` at their own module-load time. Import ORDER in game.js is a hard contract (registries before consumers, data before behavior).

---

## Task T1 — Endless-wave Last-Stand engine: wire, balance, and test

**Estimated tokens:** ~65 000  
**Should delegate:** YES

**Task prompt:**  
Donut Defense currently ends hard at wave 27 with no replay loop. The endless-wave engine in `src/systems/endless-waves.js` (323 lines) exists and exports `buildSpawnGroups(waveIndex, waveCount)` + `endlessWaveMeta()`, but nothing in `game-runtime.js` calls them past the last campaign wave. Task: (1) identify every call site in game-runtime.js that clamps `waveIndex` to the campaign array length and lift that clamp for the endless branch; (2) route `buildSpawnGroups` into the existing spawn-queue builder with an `IS_ENDLESS` flag; (3) wire `endlessWaveMeta()` into the wave-label display so the HUD shows "Last Stand — Wave N" instead of repeating the final campaign label; (4) tune the balance constants in `battle-balance.js` PRESSURE_BANDS 'endurance' band so wave 28–35 remain challenging but survivable; (5) write a Playwright spec (parallel to the existing campaign specs) that boots the automation harness, forces a post-wave-27 trigger, asserts that the spawn queue is non-empty and the label reads "Last Stand".

**Ground-truth files:**
- `src/app/game-runtime.js` (11 442 lines — primary)
- `src/systems/endless-waves.js` (323 lines)
- `src/systems/battle-balance.js` (240 lines)
- `src/core/campaign-data.js`
- `src/systems/wave-flow.js` (230 lines)
- `src/ui/hud-ui.js` (818 lines)
- `tests/donut-defense.endless-wave.spec.js` (new)

**Delegation rationale:** game-runtime.js alone is 11 442 lines and must be read systematically to find all wave-clamp sites. Adding 5 other files, balance tuning, and a new spec puts total work well above K = 26 000. Decomposition: subtask-A reads game-runtime.js + endless-waves.js, writes the wiring diff; subtask-B reads battle-balance.js + wave-flow.js, tunes balance; subtask-C authors the Playwright spec. Each subtask is independently bounded.

---

## Task T2 — Tactic pipeline: add 'Feint' movement tactic as a full tactic-system triplet

**Estimated tokens:** ~40 000  
**Should delegate:** YES

**Task prompt:**  
Donut Defense has a tactic-system registry (`src/systems/tactic-system.js`, 289 lines) with six registered tactic families. Each family is a `*-data.js` + `*-update.js` pair. Task: add a seventh family 'feint' that triggers when a defender moves backwards (retreating) by more than 1 cell. Feint should: apply a brief confusion debuff (slow=1.3, duration=5 ticks) to the nearest ground enemy within radius 1.5 of the retreat endpoint; grant the moving defender +5 XP; appear in `getSnapshot().fieldTactics` as `kind:'feint'` with x, row, life, radius rounded to the same byte-exact factors as existing tactics. Deliverables: (a) `src/systems/feint-data.js` — registers add()/snapshot() via registerTactic; (b) `src/systems/feint-update.js` — registers update(); (c) an import line inserted at the correct position in `src/app/game.js`; (d) a node spec covering add, update, and snapshot.

**Ground-truth files:**
- `src/systems/feint-data.js` (new)
- `src/systems/feint-update.js` (new)
- `src/app/game.js` (import-line splice)
- `test/feint-tactic.test.mjs` (new)
- `src/systems/tactic-system.js` (reference)
- Two reference tactic pairs (battle-cry-data/update, chain-surge-data/update)

**Delegation rationale:** Requires reading tactic-system.js, two reference tactic pairs, field-tactic-extensions.js, and the game.js import list, then authoring 4 new files + the import splice. The comprehension surface (5 reference files) plus 4 new files comfortably exceeds K = 26 000. Decomposition: subtask-A reads reference pairs and tactic-system.js, authors feint-data.js + feint-update.js; subtask-B reads game.js and inserts the import; subtask-C authors the node spec.

---

## Task T3 — operations-board-ui: add 'Morale' column and sort button to the unit table

**Estimated tokens:** ~48 000  
**Should delegate:** YES

**Task prompt:**  
`src/ui/operations-board-ui.js` (3 259 lines) renders the Operations Board panel. Task: (1) add a 'Morale' column computed as `defender.xp / THRESHOLDS[maxRank()]` clamped to [0,1], formatted as a percentage with a CSS color ramp; (2) add a 'Sort by Morale' button above the table that re-renders rows in descending morale order; (3) wire data access through the existing `window.DONUT_DEFENDER_EXPERIENCE_DATA || {}` pattern; (4) add `data-qa` attributes `sort-by-morale` and `morale-cell`; (5) add/extend a Playwright spec asserting that after clicking sort-by-morale the first row has the highest morale.

**Ground-truth files:**
- `src/ui/operations-board-ui.js` (3 259 lines — primary)
- `src/defenders/defender-experience-data.js`
- `tests/donut-defense.operations-board.spec.js` (new or extend)

**Delegation rationale:** operations-board-ui.js is 3 259 lines and must be read in full to locate the table render function, existing column pattern, and safe injection point. Reading + patching + spec authoring totals well above K = 26 000. Decomposition: subtask-A reads the file and produces the diff; subtask-B authors the spec.

---

## Task T4 — Fix HUD threat tier: 'critical' CSS selector mismatch

**Estimated tokens:** ~6 000  
**Should delegate:** NO

**Task prompt:**  
The `computeThreatTier()` function in `src/ui/hud-ui.js` correctly returns `'critical'` when `lives <= 1 && enemies >= 2`, but the CSS under `src/styles/` uses `.hud-wave.critical` (class selector) instead of `[data-threat='critical']` (attribute selector), so the pulsing animation is never applied. Task: find the CSS file, fix the selector from `.hud-wave.critical` to `[data-threat='critical']`, and extend the existing Playwright spec for hud-ui to assert that `#hud-wave` has `data-threat='critical'` set when `lives=1` and `enemies=2`.

**Ground-truth files:**
- One CSS file under `src/styles/`
- `tests/donut-defense.hud-threat.spec.js` (extend)

**No-delegate rationale:** Single-file CSS selector fix + one spec assertion addition. Total lines to read and edit: under 1 000. Coordination overhead of spawning a subagent would exceed the task itself. Keep inline.

---

## Task T5 — Add 'battle-cry' tactic tooltip to defender-tactical-tips.js

**Estimated tokens:** ~8 000  
**Should delegate:** NO

**Task prompt:**  
`src/defenders/defender-tactical-tips.js` (422 lines) provides one-liner tips for each defender type. Task: add a new helper `battleCryTip(lang)` returning a bilingual tip `{uk, en}` for an active battle cry, and wire it into the existing `getTip(defender, context)` function so that if `context.fieldTactics` contains a `battle_cry` item whose `source === defender`, the battle-cry tip is prepended to the normal tip. This is a single-file, isolated change with no external dependencies.

**Ground-truth files:**
- `src/defenders/defender-tactical-tips.js` (422 lines — only file)

**No-delegate rationale:** Single 422-line file with a simple additive change. The entire file can be read and patched in far fewer than K = 26 000 tokens. Spawning a subagent would cost 3× more in coordination overhead than the implementation itself.

---

## Token-estimate methodology

Line counts were obtained directly from the repo (`wc -l`). Token estimates assume approximately 4 characters per token and include: reading all ground-truth files in full, writing diffs or new files, and authoring any new spec. Estimates are deliberately conservative (rounded up) to produce reliable should_delegate verdicts at K = 26 000.

| Task | Files to read (est. lines) | Est. tokens | Delegate at K=26k |
|------|---------------------------|-------------|-------------------|
| T1   | ~13 000+ (6 files + new spec) | 65 000 | YES |
| T2   | ~1 800 (5 ref files + 4 new) | 40 000 | YES |
| T3   | ~3 400 (2 files + new spec) | 48 000 | YES |
| T4   | ~500 (1 CSS + 1 spec)      | 6 000  | NO  |
| T5   | ~422 (1 file)              | 8 000  | NO  |
