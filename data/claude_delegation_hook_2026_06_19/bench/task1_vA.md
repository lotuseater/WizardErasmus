# Task 1 vA — Feint Tactic Family

## Mini-plan with decomposition

| Subtask | ~est tok | Delegate? | Why |
|---|---|---|---|
| Read tactic-system.js, 2 example data/update pairs, test harness, game.js import block | ~8k | N | Bounded inline reads; tightly coupled shared context needed for all subsequent steps |
| Write feint-data.js (add + snapshotItem + registerTactic) | ~3k | N | Small (<100 lines); depends directly on the pattern extracted from the reads above |
| Write feint-update.js (update + re-open + re-register) | ~2k | N | Small (<90 lines); depends on feint-data.js shape |
| Write feint-tactic.test.mjs (add/update/snapshot coverage) | ~4k | N | Small (~115 lines); modeled on mission-goal-modifier.test.mjs |
| Determine game.js insert position | ~1k | N | Already read in one pass; trivial lookup |
| Assemble unified-diff patch | ~5k | N | Mechanical; total task <20k, no independent parallelism |

**Total estimated: ~23k tokens. No subtask exceeds K=20 000; all are sequentially dependent. All subtasks kept inline.**

## Design decisions

### Trigger condition
`isFeintMove(move)` checks `(move.toCol - move.fromCol) > 1`. In the game grid,
columns increase rightward (toward the enemy). A defender at col 3 moving to col 5 is
retreating (toCol > fromCol). The condition `> 1` (strictly more than 1 cell) is
applied as specified.

### Tactic anchor point
Unlike other tactics that center on the route midpoint via `routeCenter(move)`, the
feint anchors at the **retreat endpoint** (`toCol + 0.5`). The confusion effect should
radiate from where the retreating defender stops, not the midpoint of their path, since
the relevant enemies are those near that landing position.

### Snapshot fields
The snapshot matches the task specification (`kind`, `x`, `row`, `life`, `radius`) using
the same byte-exact rounding factors from `SNAPSHOT_ROUND` in tactic-system.js:
- `x` → `Math.round(x * 100) / 100`
- `life` → `Math.round(life * 10) / 10`
- `radius` → `Math.round(radius * 100) / 100`

### Confusion debuff
The slow debuff uses `applyEnemyDebuff(nearest, { slow: 1.3 })` which applies the
`Math.max(enemy.slowed || 0, value)` idiom. Duration (5 ticks) is stored as
`enemy.confused` — a separate field to represent the tick-count duration without
conflicting with the existing `slowed` decay mechanism used by other tactics.

### XP grant
Uses `helpers.rewardSource(context, tactic, { amount: 5, tag: 'feint' })` which:
- Guards against double-granting via `tactic.rewarded`
- Requires a live source defender (`tactic.source`)
- Requires `context.grantDefenderXp`
- Amount is 5 XP as specified

### game.js import position
The two new imports are inserted after `overcharge-meter.js` (line 111) and before
`defender-swap-catch.js` (line 112), which is before `field-tactic-extensions.js`
(line 115). This matches the pattern for other tactic pairs: tactic-system.js must
load first, followed by each family's data.js, then update.js, all before
field-tactic-extensions.js wires them into the dispatch table.

The feint family does **not** need an entry in `field-tactic-extensions.js` EXTENSIONS
array for basic operation (the registry approach via `registerTactic` is sufficient),
but the movement dispatch (`addMovement`) won't call feint.add automatically unless
it is also listed in EXTENSIONS with `movement: true`. Since the task does not request
automatic movement dispatch (only manual triggering is specified), no EXTENSIONS entry
is required.

## Files changed

| File | Status | Description |
|---|---|---|
| `donut-defense/src/systems/feint-data.js` | NEW | add(), snapshotItem(), registerTactic('feint', ...) |
| `donut-defense/src/systems/feint-update.js` | NEW | update(), re-opens DONUT_FEINT, re-registers with update |
| `donut-defense/src/app/game.js` | MODIFIED | +2 import lines after overcharge-meter.js |
| `donut-defense/test/feint-tactic.test.mjs` | NEW | 12 assertions covering add, update, snapshot |

## Test coverage

The spec (`feint-tactic.test.mjs`) covers:

1. **API surface** — `add`, `snapshotItem`, `update` exported; `feint` in TacticSystem registry
2. **add: valid retreat** — returns non-null snapshot, pushes item, correct x/life/radius
3. **add: advance move rejected** — `toCol < fromCol` returns null, no item pushed
4. **add: delta=1 rejected** — exactly 1-cell retreat returns null (must be > 1)
5. **update: debuffs nearest in-radius enemy** — slowed >= 1.3, confused >= 5
6. **update: enemies outside radius untouched** — no debuff applied
7. **update: XP granted once** — exactly 5 XP on first hit; rewarded guard prevents re-grant
8. **snapshotItem rounding** — x *100/100, life *10/10, radius *100/100 byte-exact factors
