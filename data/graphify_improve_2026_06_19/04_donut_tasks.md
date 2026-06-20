# DonutGame Eval Tasks — Slice U4

**Source repo:** `C:\Users\Oleh\Documents\GitHub\DonutGame`
**Format:** each task has a one-line prompt and the ground-truth files a developer would need to open/edit.
**Purpose:** precision benchmark ground truth for the graphify scout hook (v2 candidate).

---

## Repo structure summary

DonutGame is a ~75k-line, ~260-file vanilla-JS (no build step) ES-module PWA tower-defense game.

Key paths (all relative to `donut-defense/`):

- `src/app/game.js` — composition root (245 side-effect imports, STRICT load-bearing order)
- `src/app/game-runtime.js` — ~8.5k-line IIFE; owns all mutable game state + rAF loop
- `src/core/` — pure data + helpers (game-data, grid-layout, stage-layout, game-context, game-snapshot)
- `src/defenders/` — defender data, per-role update files, XP system, rendering
- `src/enemies/` — enemy data, spawning, abilities, loadouts, rendering
- `src/systems/` — tactics, waves, balance, missions, battlefield queries
- `src/workshop/` — between-runs hub (state, scene/canvas MVC, 7 panels, investment)
- `src/hero/` — hero data, duel, battle, upgrades
- `src/ui/` — HUD, shop, settings, run-summary, adventure, bestiary UI
- `src/audio/` — procedural Web Audio engine (synthesized; zero asset files)
- `src/rendering/` — primitives, sprite loader, render-frame orchestrator, particles
- `tests/` — Playwright spec suite (~314 specs across many buckets)
- `donut-defense/test/` — Node ESM unit tests (3 files, used by key exports)

Architecture note: every module is a side-effect IIFE that registers its API on `window.DONUT_*`. ~138 eager captures at module-load time make import ORDER in `game.js` a hard contract (producer before consumer, registries before consumers).

---

## Tasks

### Task 1 — Bug fix: enemy nameplate collision

**Prompt:** Fix the enemy nameplate collision bug — late-wave nameplate labels overlap unit sprites and each other near the right edge of the battlefield canvas.

**Ground-truth files:**
- `donut-defense/src/enemies/enemy-rendering.js` — nameplate layout logic, label positioning
- `donut-defense/src/enemies/enemy-status-rendering.js` — health/status bar rendering that stacks above nameplates
- `donut-defense/src/rendering/render-frame.js` — per-row draw loop where enemy label layout context is initialized

**Why realistic:** explicitly called out as OPEN in `PLAYTEST_ISSUES.md` issue #13; the fix requires touching the canvas label layout in the enemy rendering layer, plus the frame-level `beginEnemyLabelFrame` call.

---

### Task 2 — Feature: new armored commander enemy

**Prompt:** Add a new enemy type for a heavily-armored tank commander that buffs nearby enemies' speed and armor; wire it into enemy-data and enemy-spawning.

**Ground-truth files:**
- `donut-defense/src/enemies/enemy-data.js` — `ENEMY_TYPES` dict where all enemy stats live
- `donut-defense/src/enemies/enemy-spawning.js` — `spawnEnemy()` + `FLYING_TYPE_IDS`; new boss-type wiring
- `donut-defense/src/enemies/enemy-abilities.js` — `COOLDOWNS` table for new ability cadence

**Why realistic:** follows the established pattern for adding a new boss type; both data and spawning need editing, and the aura buff requires an ability cooldown entry.

---

### Task 3 — Balance tuning: late-game HP scaling

**Prompt:** Tune the battle balance formula so that enemy HP scaling flattens more aggressively after wave 17 to reduce late-game difficulty spike.

**Ground-truth files:**
- `donut-defense/src/systems/battle-balance.js` — `enemyBalanceWave()` and `enemyHpScale()` formulas; `PRESSURE_BANDS` table
- `donut-defense/src/enemies/enemy-spawning.js` — consumes `context.enemyHpScale` to scale spawned HP

**Why realistic:** a balance tuning task is common during playtesting; the scaling formula is entirely in `battle-balance.js` and is consumed by `enemy-spawning.js`.

---

### Task 4 — Feature: new workshop tech (Husaria Charge)

**Prompt:** Add a new workshop tech 'Cossack Husaria Charge' that increases melee defender damage by 15%, wired into the workshop-data tech list and workshop-state cost effects.

**Ground-truth files:**
- `donut-defense/src/workshop/workshop-data.js` — `TECHS` array where all tech definitions live
- `donut-defense/src/workshop/workshop-state.js` — cost/resource computation and tech-unlock state machine
- `donut-defense/src/defenders/defender-damage.js` — melee damage application that the tech effect would gate on

**Why realistic:** adding a new workshop tech always requires both a data-layer entry and a state-layer cost entry; the damage module is the apply-site for the 15% boost.

---

### Task 5 — Bug fix: duel nudge feedback race

**Prompt:** Fix the duel nudge feedback race — the `.duel-nudge` class disappears before the spec can assert it; replace the 260ms CSS class with a persistent data attribute the spec can read synchronously.

**Ground-truth files:**
- `donut-defense/src/hero/hero-duel.js` — `nudgeAttack()` function (lines ~1038–1059); the 260ms class flash and the new `data-nudge-count` attribute
- `tests/donut-defense.round2-w-duel.spec.js` — spec that asserts `.duel-nudge` appearance; updated to observe the data attribute

**Why realistic:** documented as FIXED in PLAYTEST_ISSUES.md issue #4 with the exact pattern (persistent `data-nudge-count` on the duel root); the real files that were edited are precisely these two.

---

### Task 6 — Feature: XP rank badge in HUD lives counter

**Prompt:** Add XP rank display to the HUD lives counter so veteran defenders show a small rank badge under low-life conditions.

**Ground-truth files:**
- `donut-defense/src/ui/hud-ui.js` — `renderLivesCounter()` and the HUD update path where the change would live
- `donut-defense/src/defenders/defender-experience-data.js` — XP threshold constants and rank labels
- `donut-defense/src/defenders/defender-experience-rendering.js` — existing rank badge draw helpers to reuse

**Why realistic:** the HUD lives counter is in `hud-ui.js`; XP data is SSOT in `defender-experience-data.js`; the rendering helper for rank badges already exists in `defender-experience-rendering.js`.

---

### Task 7 — Feature: new ranged accuracy profile (sniper)

**Prompt:** Extend ranged accuracy profiles with a new 'sniper' profile for a planned long-range cossack variant — add its start, perCell falloff, maxPenalty and closeBonus values to ranged-accuracy.js.

**Ground-truth files:**
- `donut-defense/src/systems/ranged-accuracy.js` — `PROFILES` object where all weapon accuracy tuning lives
- `donut-defense/src/defenders/defender-data.js` — where the new sniper defender type's `type` field and stats would be defined

**Why realistic:** adding a new weapon accuracy profile is a two-file change: the profile table and the unit data that references the profile key.

---

### Task 8 — Feature: procedural audio for battle-cry tactic

**Prompt:** Add procedural audio cues for the battle-cry tactic activation (a short horn burst) and wire it through the audio engine's effect-spawner wrap.

**Ground-truth files:**
- `donut-defense/src/audio/audio-engine.js` — the effect-spawner wrap and synthesized SFX registry; new SFX `battleCryHorn` goes here
- `donut-defense/src/systems/battle-cry-update.js` — tactic update loop where the activation moment fires; the audio call site
- `donut-defense/src/rendering/render-frame.js` — frame context where `DONUT_EFFECT_SPAWNERS` are available (reference point for audio wiring pattern)

**Why realistic:** the audio engine doc says SFX are wired by wrapping `DONUT_EFFECT_SPAWNERS.*`; the tactic update is where the activation fires; the render-frame is the reference for how the audio/effect coordination works.

---

### Task 9 — Bug fix: portrait mobile layout (grid clears shop)

**Prompt:** Fix the portrait mobile layout so the full playable grid clears the bottom shop sheet during WAVE_INTRO phase — adjust gridTop calculation in grid-layout.js for portrait mode.

**Ground-truth files:**
- `donut-defense/src/core/grid-layout.js` — `calculateGrid()` for portrait mode; `verticalBias` and `gridTop` computation
- `donut-defense/src/core/stage-layout.js` — `calculateStage()` portrait branch that feeds `vgaH`/`hudH` into the grid calculation
- `donut-defense/src/app/game-runtime.js` — consumes `gridTop`/`cellH` and drives the WAVE_INTRO phase layout

**Why realistic:** documented as FIXED in PLAYTEST_ISSUES.md issue #12 with the exact files — the three-file chain from stage dimensions to grid positioning to runtime phase gating.

---

### Task 10 — Refactor: add 'recon' shop tab and ROLE_BUCKET entry

**Prompt:** Refactor the shop-ui ROLE_BUCKET mapping to support a new 'recon' bucket for scouting units, and update the SHOP_TABS list to include the new tab.

**Ground-truth files:**
- `donut-defense/src/ui/shop-ui.js` — `ROLE_BUCKET` map and `SHOP_TABS` array; the two-line change lives here
- `donut-defense/src/defenders/defender-data.js` — `DEF_TYPES` array where the new scouting defender's `type: 'recon'` entry would be added
- `donut-defense/src/app/game.js` — composition root where any new `src/defenders/` module import must be inserted in order

**Why realistic:** the shop tab / role-bucket pattern is fully documented in `shop-ui.js` and is the canonical extension point; adding a new type always means touching the defender data + the import order in game.js.

---

## Notes for the benchmark

- All `cwd` values use the repo root `C:\Users\Oleh\Documents\GitHub\DonutGame`.
- All `needed_files[]` entries are repo-relative paths using forward slashes.
- Tasks span: bug fix (1, 5, 9), feature add (2, 4, 6, 7, 8), balance tuning (3), refactor (10).
- Source authority: PLAYTEST_ISSUES.md (issues #4, #12, #13 are real confirmed bugs), ARCHITECTURE.md (module contracts), direct file inspection.
