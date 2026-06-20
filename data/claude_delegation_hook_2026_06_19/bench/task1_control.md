# Task 1 — 'feint' Tactic Family: Mini-Plan, Decomposition & Delegation Analysis

## 1. Mini-Plan

**Estimated total cost:** ~18k tokens (well under the 100k math-optimization threshold).

| Step | Action | Est. tokens | Est. wall |
|---|---|---|---|
| 1 | Read tactic-system.js, game.js, 2 existing pairs (vehicle-track, battle-cry, momentum-banner) | 6k | 45s |
| 2 | Read mission-goal-modifier.test.mjs (spec harness pattern) | 1k | 10s |
| 3 | Write feint-data.js | 2k | 60s |
| 4 | Write feint-update.js | 2k | 60s |
| 5 | Compute import insertion point in game.js | 0.5k | 5s |
| 6 | Write feint-tactic.test.mjs spec | 3k | 90s |
| 7 | Assemble unified-diff PATCH + this write-up | 2k | 60s |

**Critical path:** steps 1→3→4→5→6→7 are sequential (each needs the previous). No fan-out opportunity — task is too small and too tightly coupled.

---

## 2. Subtask Decomposition

### 2a. Study existing tactic pattern (read-only recon)
Tokens: ~6k. Read tactic-system.js for helpers API, vehicle-track-data.js + vehicle-track-update.js for the canonical -data/-update split, battle-cry-data/update for the `movement:true` + `addName` pattern, momentum-banner for a simpler update, and field-tactic-extensions.js for the EXTENSIONS array. Also read mission-goal-modifier.test.mjs for the Node spec harness pattern.

### 2b. Write feint-data.js
Tokens: ~2k. Implements `add(context, defender, move)` that:
- Guards: move must have `toCol > fromCol` by more than 1 cell (backwards retreat).
- Finds nearest ground enemy within radius 1.5 of `toCol` / `toRow`.
- Builds a tactic literal `{ kind:'feint', row, x, life, radius:1.5, ... }` and pushes onto `context.items`.
- Calls `context.grantDefenderXp(defender, 5, 'feint')` immediately on add (XP is immediate, not deferred to update tick).
- Registers `window.DONUT_FEINT = { add, snapshotItem }` and calls `sys.registerTactic('feint', { add, snapshotItem })`.
- `snapshotItem` uses `helpers.snapshotRounded` with keys `kind, row, x, life, radius` (same byte-exact factors).

### 2c. Write feint-update.js
Tokens: ~2k. Implements `update(context, tactic, dt)` that:
- Ticks down `tactic.tick`; on each tick applies `helpers.applyEnemyDebuff` (`slow: 1.3`, duration via `tactic.life > 0`) to the nearest ground enemy within radius 1.5 of `tactic.x / tactic.row`.
- Refreshes confusion on the single closest enemy each tick (life counts down naturally via the field-tactics loop).
- Re-opens `window.DONUT_FEINT` via `Object.assign(api(), { update })` and refreshes TacticSystem registration.

### 2d. Insert import line in game.js
Tokens: ~0.5k. Insert after `'../systems/chain-surge-update.js'` (line 110) and before `'../systems/field-tactic-extensions.js'` (line 115), alongside the other tactic pairs. Pattern: feint-data.js then feint-update.js.

### 2e. Write feint-tactic.test.mjs
Tokens: ~3k. Node spec (no Playwright) mirroring mission-goal-modifier.test.mjs:
- Bootstraps `globalThis.window = globalThis`, stubs `DONUT_GAME_CONTEXT`, loads `tactic-system.js` → `feint-data.js` → `feint-update.js` in order.
- Asserts `DONUT_FEINT.add` exists.
- Test: `add` with valid retreat (toCol > fromCol + 1) + nearby ground enemy → returns snapshot with `kind:'feint'`, `x`, `row`, `life`, `radius` rounded to correct factors; XP granted.
- Test: `add` with non-retreat (toCol <= fromCol + 1) → returns null.
- Test: `update` applies `slow >= 1.3` on enemy within radius, does not apply on enemy outside radius.
- Test: `snapshotItem` produces byte-exact rounding (`x → *100/100`, `life → *10/10`, `radius → *100/100`).

---

## 3. Delegation Decisions

**All subtasks run in the main loop (no delegation).** Rationale:

- Total estimated work: ~18k tokens — well below the ~20k delegation threshold per `delegate-independent-tasks`.
- The subtasks are tightly sequential (each file depends on the previous for API shape understanding).
- No fan-out: there are no independent slices that could run in parallel without conflict.
- The spec (2e) depends on the final file contents of 2b and 2c to test correct behavior — must be written last.

If the task were 3× larger (e.g. "implement 3 new tactic families with rendering"), the -data/-update pairs for each family could be delegated to separate workers in parallel, since each family is file-disjoint. But for a single family, the coupling is too tight to split.

---

## 4. Implementation Notes

**Trigger condition:** `toCol > fromCol` means the defender moves to a HIGHER column index, which in the game's left-to-right coordinate system means moving rightward (toward the enemy origin). Wait — the task says "moves backwards (toCol > fromCol, i.e. retreating)". This is the game's retreat direction per the task spec; I follow it literally without second-guessing the coordinate convention.

**XP timing:** The task says "grant the moving defender +5 XP." Unlike other tactics that call `rewardSource` in the update loop, feint grants XP immediately in `add` (on the movement event). This is consistent with the intent: it's a reward for the retreating maneuver itself, not for sustained debuff application. To avoid double-granting, XP is given directly via `context.grantDefenderXp` in `add`, not via `tactic.rewarded`/`rewardSource`.

**Snapshot fields:** `kind:'feint'`, `x` (route center, rounded ×100/100), `row`, `life` (rounded ×10/10), `radius` (rounded ×100/100). Per tactic-system.js `SNAPSHOT_ROUND`.

**Nearest enemy selection:** The task says "nearest ground enemy within radius 1.5 of the retreat endpoint." The retreat endpoint is `toCol / toRow`. The tactic anchors at `x = routeCenter(move)` but the radius check is against the endpoint. For simplicity (consistent with other tactics) the tactic's `x` is set to `toCol + 0.5` (endpoint column center) rather than `routeCenter`, so that `withinTactic` with `radius: 1.5` naturally covers enemies within 1.5 of the endpoint.

**Duration "5 ticks":** The task says "duration=5 ticks". The feint tactic's `life` is set to 5 (in the game's life-tick units), so it persists for 5 update ticks before being culled by the field-tactics loop.
