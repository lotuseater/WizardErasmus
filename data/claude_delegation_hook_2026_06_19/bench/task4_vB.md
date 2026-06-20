# Task 4 vB — battle_cry tip for defender-tactical-tips.js

## Deliverables

### n_subtasks
1

### n_delegated
0

### patch_path
C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/data/claude_delegation_hook_2026_06_19/bench/task4_vB.patch

## Summary

Added `battleCryTip(lang)` exported helper and `getTip(defender, context, lang)` wiring function to `src/defenders/defender-tactical-tips.js`.

`battleCryTip(lang)` returns the battle cry string for the given language:
- uk: 'Бойовий клич — ворог сповільнений'
- en: 'Active battle cry — nearby enemies slowed'

`getTip(defender, context, lang)` is the new primary tip-retrieval entry point. It:
1. Resolves the defender's `defType` (handles both raw defType and a defender object with a `.defType` property)
2. Calls the existing `profileFor` to build the normal tip profile
3. Checks `context.fieldTactics` for an entry whose `type === 'battle_cry'` and `source === defender`
4. If found, prepends the battle cry tip text to `profile.short` and adds `'battle_cry'` to `profile.tags`

Both `battleCryTip` and `getTip` are exported on `root.DONUT_DEFENDER_TACTICAL_TIPS`.

Internal helper `hasBattleCry(defender, context)` encapsulates the fieldTactics lookup.

## Approach

Task estimated at ~3k tokens (single 422-line file, no external dependencies, mechanical addition). Implemented inline in the main context — delegation would cost more overhead than the work itself.
