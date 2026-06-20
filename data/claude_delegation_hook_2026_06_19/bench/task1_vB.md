# Task 1 vB — Feint Tactic Family

## Summary

Added the seventh tactic family `feint` to the Donut Defense tactic-system registry.
All four deliverables are complete and the test suite passes with `node test/feint-tactic.test.mjs`.

## Deliverables

### (a) `donut-defense/src/systems/feint-data.js` (new)
- IIFE module, mirrors the style of `vehicle-track-data.js` and `battle-cry-data.js`.
- `add(context, defender, move)`: triggers only when `(move.toCol - move.fromCol) > 1`
  (retreat of more than 1 cell). Anchors the tactic at `x = toCol + 0.5` (retreat endpoint),
  sets `radius=1.5`, `slow=1.3`, `slowDuration=5`, `xp=5`. Returns `snapshotItem(tactic)`.
- `snapshotItem(tactic)`: uses `DONUT_TACTIC_SYSTEM.helpers.snapshotRounded` with the
  byte-exact factors (`x`→×100/100, `life`→×10/10, `radius`→×100/100). Falls back to
  manual rounding if helpers are absent.
- Registers `window.DONUT_FEINT = { add, snapshotItem }` and calls
  `DONUT_TACTIC_SYSTEM.registerTactic('feint', { add, snapshotItem })`.

### (b) `donut-defense/src/systems/feint-update.js` (new)
- Re-opens `window.DONUT_FEINT` via `Object.assign(api(), { update })` (same pattern as
  `vehicle-track-update.js`).
- `update(context, tactic, dt)`: tick-gated at 0.44 s. Finds the nearest ground enemy
  within Euclidean radius 1.5 of the tactic anchor. On first hit: applies
  `slowed = Math.max(existing, 1.3)` via `applyEnemyDebuff`, grants +5 XP one-shot via
  `rewardSource`, emits a `#c084fc` pulse ring. `tactic.confused` flag prevents repeat XP.
- Refreshes `DONUT_TACTIC_SYSTEM.registerTactic('feint', {..., update})`.

### (c) `donut-defense/src/app/game.js` (modified)
- Inserted two import lines immediately before `field-tactic-extensions.js`:
  ```js
  import '../systems/feint-data.js';
  import '../systems/feint-update.js';
  ```
  This satisfies the load-order constraint (feint-data loads after tactic-system.js;
  feint-update loads after feint-data; both load before field-tactic-extensions.js).

### (d) `donut-defense/test/feint-tactic.test.mjs` (new)
Mirrors `mission-goal-modifier.test.mjs` harness pattern. Covers:
- **API surface**: `DONUT_FEINT.{add, snapshotItem, update}` and TacticSystem registration.
- **add() trigger logic**: null-safe; no-op for advance, hold, or single-cell retreat;
  fires for retreat > 1 cell; tactic fields set correctly.
- **update() debuff + XP**: slow applied to nearest enemy in radius; +5 XP granted once
  (one-shot guard); no XP when no enemy in radius; airborne enemies skipped.
- **snapshotItem() rounding**: byte-exact factors; shape matches `add()` return.
- **getSnapshot().fieldTactics integration**: all required fields present and typed.

### (e) `donut-defense/src/systems/field-tactic-extensions.js` (modified)
- Added entry to `EXTENSIONS` array:
  `{ kind: 'feint', addName: 'addFeint', resultName: 'feint', movement: true, api: () => window.DONUT_FEINT || {} }`
- Added `addFeint` convenience export on `window.DONUT_FIELD_TACTIC_EXTENSIONS`.

## Approach notes

- Trigger condition: `toCol > fromCol` AND `colDelta > 1` — exactly as specified ("retreating
  by more than 1 cell"). The `field-tactic-movement.js` confirms that `colShift > 0` means
  `intent === 'advance'` (enemy direction), so `toCol > fromCol` is retreat in this grid.
- Proximity: Euclidean distance on `(tactic.x, tactic.row)` vs `(enemy.x, enemy.row)` with
  radius 1.5 — matches the spec's "radius 1.5 of the retreat endpoint".
- XP one-shot: uses `tactic.rewarded` + `rewardSource` helper exactly as other families.
- No rendering file added (spec does not request one); feint produces a pulse ring via
  `pulseRing` helper instead.
- Test count: 17 distinct assertions covering add, update, and snapshot paths.
