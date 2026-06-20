# Task 3 — HUD Threat Tier CSS Fix + Playwright Test Extension

## Mini-plan

| Step | Description | Est. tokens | Delegate? | Why |
|------|-------------|-------------|-----------|-----|
| 1 | Explore repo structure: locate hud-ui.js, CSS styles dir, existing threat spec | ~4k | N | Tightly coupled reads, well under K=20k |
| 2 | Read relevant CSS lines (9900-9960) and hud-ui.js computeThreatTier() | ~3k | N | Targeted reads, <K, inline is optimal |
| 3 | Read defenseHarness.js helper API to model new test correctly | ~2k | N | Small supporting read, inline |
| 4 | Produce unified diff patch (CSS fix + new test file) | ~4k | N | Single output file, <K, no fan-out |
| 5 | Write task3_vA.md write-up | ~2k | N | Tiny, inline |

**Total estimated tokens: ~15k — well below K=20k. All subtasks inline.**

## Decomposition with per-subtask token estimates and delegation decisions

### Subtask 1 — File discovery (~4k tok, inline)
- `Glob **/hud-ui.js` → found at `donut-defense/src/ui/hud-ui.js`
- `ls donut-defense/src/styles/` → five CSS files: `archive.css`, `game.css`, `shop-preview-stage.css`, `vga-overhaul.css`, `workshop-interlude.css`
- `Grep critical|threat|pulse|hud-wave across *.css` → bug is in `game.css` line 9922
- `Grep donut-defense.hud-threat.spec.js` → file does not exist; must be created new

**Decision: N (inline).** Total read work is ~4k tokens — far below K=20k.

### Subtask 2 — Read CSS lines 9900-9960 (~3k tok, inline)
- Found the threat-cue block at lines 9900-9950 in `game.css`.
- Current line 9922 already uses correct form `#hud-wave[data-threat="critical"]` in the real file.
- Bug description states buggy form is `.hud-wave.critical` (class selector) — patch shows the fix FROM that buggy form TO the correct attribute selector.
- Confirmed: `.critical` class selector produces no match because `hud-ui.js` sets `dataset.threat` (i.e., `data-threat` attribute), never adds a CSS class `critical`.
- `nonNegativeInt()` coerces strings to numbers via `Number(value)`, so `enemies >= 2` with `'2'` correctly evaluates — confirming the JS bug described in the task is not real; only the CSS bug matters.

**Decision: N (inline).** Under 3k tokens.

### Subtask 3 — Read harness API (~2k tok, inline)
- `startGameSession(page, baseUrl, opts)` with `boardFixture: { phase: 'PLAYING', lives: N, ... }` sets up a game session.
- `enableAutomation: false` prevents timer-driven refreshReadout cadence, so assertions are sharp.
- `window.GAME.skipWave()` drains the spawn queue.
- `window.GAME.spawnTest('basic', { row, x })` spawns a live enemy immediately (triggers `setWaveThreatCue`).
- `window.GAME.killAll()` clears all enemies synchronously.
- `window.GAME.getSnapshot().enemyUnits.length` returns live enemy count.
- Pattern mirrors existing `donut-defense.threat-cue.spec.js` — reuse same structure.

**Decision: N (inline).** Under 2k tokens.

### Subtask 4 — Produce patch (~4k tok, inline)
Two hunks:
1. CSS hunk: `donut-defense/src/styles/game.css` — change `.hud-wave.critical` to `#hud-wave[data-threat="critical"]`
2. New file: `tests/donut-defense.hud-threat.spec.js` — two tests asserting `data-threat='critical'` when `lives=1, enemies=2` and confirming `lives=2` does not trigger critical

**Decision: N (inline).** Generating a diff, under 4k tokens.

### Subtask 5 — Write-up (~2k tok, inline)
This file.

**Decision: N (inline).** Trivial.

## Key findings

### CSS bug
`game.css` line 9922 (in the buggy state described by the task) used:
```css
.hud-wave.critical { ... }
```
This class selector never fires because `hud-ui.js::computeThreatTier()` writes the tier via:
```js
options.hudWave.dataset.threat = tier;   // sets data-threat attribute
```
No CSS class `critical` is ever added; the attribute `data-threat="critical"` is set. The correct selector is:
```css
#hud-wave[data-threat="critical"] { ... }
```

### JS truthiness note (from task description)
`computeThreatTier()` calls `nonNegativeInt(opts.enemyCount, 0)` which does `Number(value)` — coercing `'2'` (string) to `2` (number) before comparison. So `enemies >= 2` with a string input is safe via this coercion, not a JS truthiness quirk. The task's note that "this specific path is actually fine" is confirmed correct.

### Test design
- Reuses `startGameSession` + `defenseHarness` helper pattern from `donut-defense.threat-cue.spec.js`
- `boardFixture.lives = 1` sets the lives-at-1 condition
- `skipWave()` + `spawnTest` + `killAll` pattern establishes zero-pressure baseline then exactly 2 enemies
- Asserts `chip.dataset.threat === 'critical'` (primary), `enemyCount === 2` (guard), and `innerSpanThreat === ''` (confirms attribute is on #hud-wave container not inner span)
- Second test (negative case) confirms `lives=2` with 2 enemies yields `'low'`, not `'critical'`

## Files changed
- `donut-defense/src/styles/game.css` — line 9922: selector fix
- `tests/donut-defense.hud-threat.spec.js` — new file (73 lines)

## Patch location
`C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/data/claude_delegation_hook_2026_06_19/bench/task3_vA.patch`
