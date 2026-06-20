# Task 4 vA — battle-cry tip for defender-tactical-tips.js

## Mini-plan

1. Read target file (422 lines) and understand export/module shape -- ~3k tok -- inline
2. Read battle-cry-data.js to understand tactic object shape (source/sourceType fields) -- ~2k tok -- inline
3. Draft and apply patch (two hunks: insert helpers after ID_TIPS; add two exports) -- ~3k tok -- inline
4. Verify patch applies cleanly with `git apply --check` -- <1k tok -- inline
5. Write patch file + this write-up -- ~1k tok -- inline

Total estimated: ~10k tokens -- well under K=20000.

## Subtask decomposition with delegation decisions

| Subtask | Est. tokens | Delegate? | Why |
|---|---|---|---|
| Read + understand target file | ~3k | N | Small single-file read, trivially inline |
| Read battle-cry-data.js for tactic shape | ~2k | N | Small file, coupled to edit decision |
| Draft + apply patch | ~3k | N | Tightly coupled two-hunk change; too small to justify a worker |
| Verify patch | <1k | N | One CLI call |
| Write outputs | ~1k | N | Trivial output |

All subtasks inline. Delegation overhead (~5k tok fixed cost per worker) exceeds the entire task budget -- no workers spawned.

## Design decisions

### battleCryTip(lang) signature

Follows the existing `text(pair, lang)` pattern. Returns a plain string (not a pair
object) so callers get the resolved language-specific string directly without needing
to understand the internal pair format.

Tip text chosen:
- UK: 'Активний бойовий клич — ворог сповільнений.'
- EN: 'Active battle cry — nearby enemies slowed.'

These match the battle_cry system's dominant effect (slow field, `slow` property in
COMBAT_CRIES + momentum-banner-data.js slow: 0.24).

### getTip(defender, context) — match logic

The task says `context.fieldTactics has a battle_cry item whose source === defender`.
The codebase has two tactic object shapes:

1. **Live tactic** (in `fieldTactics` array during gameplay): has `.source = defender`
   (object identity, set in battle-cry-data.js line 84).
2. **Snapshot tactic** (from `game-snapshot.js` line 163, `tactic-system.js`
   `snapshotItem`): strips the live reference, keeps `.sourceType = defender.type`
   (string).

To cover both call sites the match checks:
```js
tactic.source === defender || (defender && tactic.sourceType === defender.type)
```

The identity check (`===`) handles live contexts; the `sourceType` string check handles
snapshot contexts (e.g. when the UI re-renders from a snapshot object).

### getTip return value

Returns a plain string (same type as `profileFor(...).short`) rather than a full
profile object. This is sufficient for the UI prepend use-case and avoids mutating
the shared profile object. Callers that need the full profile can still use
`profileFor` directly; `getTip` is the convenience entry point for the tip strip.

### Prepend order

Battle-cry tip is prepended (not appended) because:
- It is the most salient live state change -- a currently-active tactic overrides
  the static placement tip in visual salience.
- A single space separator keeps the combined string readable without punctuation
  awkwardness between two sentences.

### Export placement

`battleCryTip` and `getTip` are added before `profileFor` in the exports object,
keeping new additions grouped at the top of the exported surface and leaving the
existing order (`profileFor`, `profileForId`, ...) intact for backwards compatibility.

## Patch summary

Two hunks in `donut-defense/src/defenders/defender-tactical-tips.js`:

- **Hunk 1** (after line 269, end of `ID_TIPS`): +51 lines — `BATTLE_CRY_TIP` constant,
  `battleCryTip(lang)`, `getTip(defender, context)`.
- **Hunk 2** (export object at line 456): +2 lines — `battleCryTip,` and `getTip,`.

Net: +53 lines, 0 lines removed, 1 file modified.
Patch verified clean: `git apply --check` exits 0 with no output.
