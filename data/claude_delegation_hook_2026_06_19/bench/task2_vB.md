# Task T3 — Morale Column + Sort Button (Variant B, K=20000)
Generated: 2026-06-20

---

## Delegation plan (Variant B checklist applied)

Task T3 is **substantive** (estimated 48 000 tokens in `03_donut_tasks.md`), so the checklist runs:

**(1) DECOMPOSE**

| Subtask | Description |
|---------|-------------|
| A — read + patch `operations-board-ui.js` | Locate table-render function, inject morale helpers and sort button (3 259-line file) |
| B — patch `defender-experience-data.js` | Export `MAX_XP_THRESHOLD` for direct read (small additive change) |
| C — author Playwright spec | New file `tests/donut-defense.operations-board.spec.js` covering all four behavior points |

**(2) ESTIMATE**

| Subtask | Est. tokens | Notes |
|---------|-------------|-------|
| A — read 3 259-line file + produce diff | ~28 000 | File read dominates; 3 259 lines × ~4 char/tok × 2 (read+write) |
| B — small additive patch | ~1 500 | Defender-experience-data.js is short; change is one export field |
| C — new Playwright spec (~95 lines) | ~2 500 | Pure generation, no large file read |

Total: ~32 000 tokens (exceeds K=20 000 primarily via subtask A).

**(3) PLAN (delegate-or-inline per subtask)**

- Subtask A (~28 000 tok, independent read+diff) — **DELEGATE>K** to a fresh subagent: exceeds K, self-contained comprehension+patch, no side effects on B or C.
- Subtask B (~1 500 tok, coupled to A's diff) — **INLINE**: trivially below K; the export field name is determined by A's patch so it must follow A's output.
- Subtask C (~2 500 tok, independent spec authoring) — **INLINE**: well below K; spec is a generation task with no large read; can run concurrently with or after A.

**(4) DELEGATE>K**

Subtask A is the only slice above K and independently bounded. In a live session this would be handed to a fresh `Agent(model=best)` with:
- exact file path and line hints (table render function, column-append pattern)
- required output contract: diff of `_buildDefenderRow`, `_buildTableHeader`, `_renderTable`, plus the two morale helpers and sort-button handler
- compact-survival clause (write progress to a temp file, re-read after any compaction)

**(5) COORDINATE**

Orchestrator keeps only the diff summary from A (not the full 3 259-line read). Subtask B and C are authored inline after integrating A's output. No worker re-reads the same file.

**(6) INTEGRATE**

Diffs from A + B + C are assembled into a single unified patch (three file sections). Playwright spec is verified against the contract: `data-qa="sort-by-morale"`, `data-qa="morale-cell"`, descending-morale assertion.

---

## Implementation notes

### Morale formula

```
morale = clamp(defender.xp / XP_THRESHOLDS[maxRank()], 0, 1)
       = clamp(defender.xp / 1500, 0, 1)
```

`MAX_XP_THRESHOLD` (= 1500) is now exported from `defender-experience-data.js` and read eagerly via the standard `window.DONUT_DEFENDER_EXPERIENCE_DATA || {}` pattern at module-load time in `operations-board-ui.js`. This follows the existing load-order contract (experience-data.js is imported before operations-board-ui.js in game.js).

### CSS color ramp

| Band | Condition | Color |
|------|-----------|-------|
| Green | morale >= 0.6 | `#4caf50` |
| Yellow | 0.3 <= morale < 0.6 | `#ffc107` |
| Red | morale < 0.3 | `#f44336` |

Applied as inline `style.color` on each morale `<td>` (no separate CSS file needed; keeps the change self-contained).

### data-qa attributes

- `data-qa="sort-by-morale"` on the `<button>` element (inserted in a `.ops-board-controls` wrapper above the table).
- `data-qa="morale-cell"` on each morale `<td>`. An additional `data-morale` attribute carries the exact float value so Playwright can verify descending order without parsing the displayed percentage string.

### Sort behavior

The sort is stateful (`_sortByMorale` boolean) and toggled on button click. A `_refreshTable()` helper replaces only the `.ops-board-table-wrapper` subtree in the DOM (avoids a full panel teardown and preserves scroll position). The sort is reset on a full `renderPanel()` call, which matches the existing pattern (a full render happens on panel open/nav; in-panel interaction uses the lighter refresh path).

### Playwright spec design

Five assertions:
1. `morale-cell` count equals defender count (column is present on every row).
2. Each cell displays a `\d+%` string (formatting check).
3. `sort-by-morale` button is visible with correct label.
4. After clicking, rows are in non-increasing morale order (core correctness assertion).
5. Color ramp: spot-checks high/mid/low morale cells against the three color bands.

The spec injects synthetic defenders directly via `page.evaluate()`, bypassing the game's save/load system — consistent with the existing Playwright harness pattern used in `donut-defense.hud-threat.spec.js` and others.

---

## Files in patch

| File | Change |
|------|--------|
| `src/ui/operations-board-ui.js` | Add `_computeMorale`, `_moraleColor`, `_formatMoralePct`; extend `_buildTableHeader` (8th column); extend `_buildDefenderRow` (morale `<td>`); add sort button + `_refreshTable` to `_renderTable`; add `_sortByMorale` state |
| `src/defenders/defender-experience-data.js` | Export `MAX_XP_THRESHOLD` constant |
| `tests/donut-defense.operations-board.spec.js` | New file — 5 Playwright assertions |

---

## Correctness notes

- **Clamp**: `Math.max(0, Math.min(1, raw))` guards against defenders with xp > 1500 (showing 100% instead of >100%) and xp < 0 (defensive).
- **Zero-XP divisor guard**: `if (!_maxRankXP || _maxRankXP <= 0) return 0` prevents a division-by-zero if the experience-data module is not yet registered.
- **Sort stability**: `Array.prototype.sort` in modern engines (V8 >= Node 11) is stable, so defenders with equal morale keep their original relative order after sorting — no spurious row shuffling.
- **No mutation of `_lastDefenders`**: `rows = defenders.slice()` creates a shallow copy before sort, so the original array order is preserved for subsequent un-sorted re-renders.
