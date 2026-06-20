# Task 2 — Morale Column + Sort-by-Morale Button (variant A)

## Mini-plan

| Step | Est. tokens | Delegate? | Why |
|------|-------------|-----------|-----|
| Read operations-board-ui.js (3 259 lines) in targeted chunks | ~6 000 | N | Tightly coupled read — must understand render(), createNode(), window patterns |
| Read defender-experience-data.js (27 lines) | ~300 | N | Trivial |
| Read defender-data.js / defender-experience.js for shape | ~1 500 | N | Need to confirm d.xp, d.defType, d.level properties |
| Read game-runtime.js targeted (renderOperationsBoard call site) | ~800 | N | Single grep + 30-line read |
| Read existing Playwright spec (last 50 lines) | ~500 | N | Need boundary to append new tests |
| Craft patch for operations-board-ui.js | ~5 000 | N | Single coherent change, must stay coupled to read context |
| Craft patch for game-runtime.js | ~200 | N | One-line addition |
| Craft patch for test file (2 new tests) | ~2 500 | N | Tightly coupled to above changes |
| Write files | ~500 | N | Mechanical |

Total: ~17 300 tokens — below K=20 000 threshold; all subtasks tightly coupled (render function, data shape, pass-through, tests all interlock), so delegation would add more overhead than it saves.

---

## Decomposition with token estimates and delegation decisions

All subtasks stay INLINE because:
- The three changed files are tightly coupled: the test exercises the exact `data-qa` attributes set by the JS, the JS reads `options.defenders` fed from `game-runtime.js`.
- No subtask exceeds ~6 k tokens on its own.
- Fan-out would require a shared brief of the defender object shape and render function signature — at that point the brief itself is longer than the work.

---

## Design decisions

### Morale formula
`morale = defender.xp / THRESHOLDS[maxRank()]` clamped to [0, 1].

`THRESHOLDS` is `[0, 20, 55, 110, 190]` (from `defender-experience-data.js`), so the cap is `190`.
The formula is evaluated at render time from the live defender objects; no extra state is needed.

### Data access pattern
The task says "wire through `window.DONUT_DEFENDER_EXPERIENCE_DATA || {}`". The file already reads several other global objects that way (`ATOMIC_DEFUSAL`, `RESOURCE_SITE_DISPATCH`, `OPERATION_CHAIN`). We follow the same idiom:

```js
const EXP_DATA = window.DONUT_DEFENDER_EXPERIENCE_DATA || {};
```

Then inside `defenderMorale()`:
```js
const thresholds = EXP_DATA.thresholds || [0, 20, 55, 110, 190];
const cap = thresholds[thresholds.length - 1] || 1;
```

### Defenders passed to render
`game-runtime.js` already has the `defenders` array in scope inside `renderOperationsBoard()`. We add `defenders` to the options object passed to `OPERATIONS_BOARD.render()`. This is a purely additive change — the existing render function ignores unknown options, so existing callers are safe.

### DOM structure
```
<div class="operations-board-unit-stats-section" data-qa="unit-stats-section">
  <button class="operations-board-sort-morale-btn" data-qa="sort-by-morale">Sort by Morale</button>
  <div class="operations-board-unit-stats-wrap">
    <table class="operations-board-unit-stats-table" data-qa="unit-stats-table">
      <thead><tr><th>Name</th><th>Type</th><th>Level</th><th>Atk</th><th>Morale</th></tr></thead>
      <tbody>
        <tr>
          …
          <td class="morale-green" data-qa="morale-cell" data-morale="1">100%</td>
        </tr>
      </tbody>
    </table>
  </div>
</div>
```

The section is appended after the operation-card-list. `replaceChildren()` is already used by `render()` so the section is rebuilt on each re-render; clicking sort only re-renders the inner table.

### CSS colour ramp
- `morale-green`: morale >= 0.6
- `morale-yellow`: 0.3 <= morale < 0.6
- `morale-red`: morale < 0.3

CSS classes are applied to each `<td data-qa="morale-cell">`. The game's existing CSS (`game.css`) would need `.morale-green`, `.morale-yellow`, `.morale-red` rules — that is a trivial one-liner addition per class (not included in this diff as the task did not specify CSS file; the `data-qa` hooks and class names are the load-bearing artifacts).

### Sort behaviour
Clicking the button toggles `sortByMorale` (local closure variable). On each click, `renderUnitStatsTable()` is called with the current `sortByMorale` state and `defenders.slice().sort(...)` produces a new ordering. The original `defenders` array is not mutated.

### data-qa attributes
- Button: `data-qa="sort-by-morale"` (also set via `dataset.qa` and `setAttribute` for completeness)
- Each morale cell: `data-qa="morale-cell"` + `data-morale="<float>"` for Playwright `evaluateAll` reads

---

## Files touched

| File | Change |
|------|--------|
| `donut-defense/src/ui/operations-board-ui.js` | +~100 lines: `EXP_DATA` constant, `defenderMorale()`, `moraleColor()`, `defenderDisplayName()`, `renderUnitStatsTable()`, `buildUnitStatsSection()`, updated `render()` |
| `donut-defense/src/app/game-runtime.js` | +1 line: `defenders` added to `OPERATIONS_BOARD.render()` options |
| `tests/donut-defense.operations-board.spec.js` | +70 lines: 2 new Playwright tests appended at end of file |

Patch saved to: `task2_vA.patch` (unified-diff format, no tree mutation).
