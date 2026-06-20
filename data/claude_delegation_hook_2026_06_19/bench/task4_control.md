# Task 4 — battle_cry tip (CONTROL, no injection)

## Mini-plan

1. Read `defender-tactical-tips.js` (~422 lines) to understand existing data structures, the `pair()`/`text()` helpers, `profileFor()`, and the export object. (~600 tokens)
2. Identify insertion points: right below the opening `'use strict'` block for the constant; below `setEnabled` for the two new functions; inside the `root.DONUT_DEFENDER_TACTICAL_TIPS` literal for the exports. (~100 tokens)
3. Produce the unified diff covering those three hunks. (~300 tokens)
4. Write the write-up and save both files. (~200 tokens)

Total estimated cost: ~1,200 tokens, <1 min wall-clock. Well under 20k — no delegation needed.

---

## Subtask decomposition

| # | Subtask | Token estimate | Notes |
|---|---------|---------------|-------|
| 1 | Read + parse the file | ~600 tok | One full-file read |
| 2 | Design the change (constant + 2 fns + export wiring) | ~200 tok | Pure reasoning, no I/O |
| 3 | Produce unified diff | ~300 tok | Mechanical text generation |
| 4 | Write outputs | ~100 tok | Two file writes |

---

## Delegation decisions

All four subtasks are handled inline in the main agent. Reasons:

- **Total estimated scope ~1,200 tokens** — well below the ~20k threshold that triggers mandatory delegation (per `delegate-independent-tasks`).
- **Tightly coupled** — every subtask depends on the previous one (read → design → diff → write). There are no independent fan-out opportunities.
- **Single file** — the change is confined to one 422-line JS file; a worker would carry more overhead than the actual edit.
- **Self-verifying** — the diff is short enough to inspect by eye; no build gate is available or needed for a JS file in this game project.

Conclusion: zero subtasks delegated, zero fresh subagents spawned.

---

## Implementation notes

**Constant** (`BATTLE_CRY_TIP`): Defined as an `{ uk, en }` pair immediately after `'use strict'`, reusing the same shape that every other tip in the file uses. Placed above the `root` binding so it is truly module-level and not repeated.

**`battleCryTip(lang)`**: Thin wrapper around `text(BATTLE_CRY_TIP, lang)` — consistent with how every other tip lookup works in the file. Exported directly.

**`getTip(defender, context, lang)`**: 
- Checks `context.fieldTactics` (array-guarded) for an entry where `t.type === 'battle_cry'` and `t.source === defender` (identity check on the instance, matching the task spec "whose source === defender").
- Calls `profileFor(defender, null, lang)` to get the normal tip (`.short`). Passing `null` for `detail` is safe — `profileFor` only uses `detail` for role/effect strings, not for short tips.
- When battle-cry is active: returns `battleCryTip(lang) + ' — ' + base`; otherwise returns `base` unchanged. The em-dash separator keeps the prepend readable in the UI without introducing extra state.

**Export wiring**: Both `battleCryTip` and `getTip` added to `root.DONUT_DEFENDER_TACTICAL_TIPS` alongside the existing exports. No existing exports removed or renamed.

---

## Patch summary (3 hunks)

- **Hunk 1** (`@@ -7`): insert `BATTLE_CRY_TIP` constant after `'use strict'`.
- **Hunk 2** (`@@ -401`): insert `battleCryTip()` and `getTip()` functions after `setEnabled`.
- **Hunk 3** (`@@ -408`): add `battleCryTip` and `getTip` to the exported namespace object.
