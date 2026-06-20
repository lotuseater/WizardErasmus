# Task 3 (VARIANT B) — HUD threat-tier CSS selector fix + Playwright test

**Injection variant:** VARIANT B "checklist" (6-step DECOMPOSE->INTEGRATE procedure, K=20000)
**Generated:** 2026-06-20

---

## Delegation plan (VARIANT B checklist applied)

### Escape-hatch check

"Big tasks only; one-liners/chat -> skip, no plan." Task 3 is two targeted file edits
(one CSS hunk, one test block addition) with an estimated total well under 20k tokens.
The leading escape-hatch DOES NOT fire here — the task is not a one-liner or a chat turn;
it has a two-file patch + a non-trivial test assertion to design correctly. The checklist
runs, but its conclusion is that ALL subtasks are inline.

---

### (1) DECOMPOSE

| Subtask | Description |
|---------|-------------|
| A — locate CSS bug | Find the `.hud-wave.critical` selector in `src/styles/game.css` and confirm the surrounding threat block; produce the one-line hunk |
| B — confirm JS path | Read `hud-ui.js` `computeThreatTier` + `setWaveThreatCue` to verify the attribute-write path and that no coercion fix is needed |
| C — design + author Playwright test | Extend `tests/donut-defense.hud-threat.spec.js` with a new test asserting `data-threat='critical'` at lives=1, enemies=2; design the fixture, the skipWave+spawnTest sequence, and the two-stage assertion (dataset + getAttribute) |
| D — assemble patch + write deliverables | Emit unified diff + this write-up to the bench dir |

---

### (2) ESTIMATE

| Subtask | Est. tokens | Reasoning |
|---------|-------------|-----------|
| A — locate CSS hunk | ~800 tok | Targeted 60-line read of the threat block in game.css; 1 hunk |
| B — confirm JS path | ~700 tok | Targeted 50-line read of hud-ui.js computeThreatTier + setWaveThreatCue |
| C — design + author test | ~1 500 tok | ~45-line test block; new test design (fixture + evaluate + assertions) |
| D — assemble + write | ~400 tok | I/O only |

**Total: ~3 400 tokens** (well under K=20 000).

---

### (3) PLAN (delegate-or-inline per subtask)

| Subtask | Decision | Why |
|---------|----------|-----|
| A — CSS hunk | **INLINE** | 800 tok << K; tightly coupled to B (attribute name must match) |
| B — JS confirmation | **INLINE** | 700 tok << K; tightly coupled to C (test must assert the exact attribute the runtime sets) |
| C — Playwright test | **INLINE** | 1 500 tok << K; depends on A's corrected selector name + B's JS path shape |
| D — assemble | **INLINE** | 400 tok << K; sequential finalization step |

**No delegation.** Every subtask is below K and all four are sequentially dependent (the
correct attribute value propagates A→B→C→D). Splitting across workers would add inter-worker
coordination overhead with zero time or token benefit.

---

### (4) DELEGATE>K

**No subtask exceeds K=20 000.** No fresh subagent is spawned. All work is done inline in
the orchestrator.

If this task were part of a batch of 10+ similar CSS-selector + test pairs, subtask C for
each pair (the test authoring) would be individually below K but collectively worth
delegating fan-out to concurrent workers (one worker per pair, disjoint spec files, patch
assembly via script). For this single self-contained pair, inline is cheaper.

---

### (5) COORDINATE

Orchestrator reads only what is needed:
- The threat-tier CSS block (~60 lines around line 9919 in `game.css`).
- The `computeThreatTier` function + `setWaveThreatCue` call (~50 lines in `hud-ui.js`).
- The existing test harness patterns in `tests/donut-defense.hud-threat.spec.js` (fixture
  shape, `startGameSession`, `skipWave`, `spawnTest`, `getSnapshot`).

No file is read in full; no worker transcript is pulled into the orchestrator context.

---

### (6) INTEGRATE

All subtasks are inline, so INTEGRATE is a sanity pass before emitting the patch:

- CSS hunk: `#hud-wave[data-threat="critical"]` — attribute selector consistent with the
  surrounding `[data-threat="low"]`, `[data-threat="medium"]`, `[data-threat="high"]` selectors.
  No other hunks needed.
- JS path: `setWaveThreatCue` writes `hudWave.dataset.threat = tier`, which sets the DOM
  attribute `data-threat` (dataset writes always update the attribute). `computeThreatTier`
  is correct — `nonNegativeInt()` coerces string inputs, so the QA harness string-vs-number
  concern is already handled upstream. No JS fix needed.
- Test: two-phase assertion — `chip.dataset.threat` read synchronously inside `page.evaluate`
  (no RAF gap) and then `getAttribute('data-threat')` read via the Playwright locator (confirms
  the DOM *attribute* form, which is what the CSS selector sees). Both phases required; the
  first proves the runtime path sets the value; the second proves it is the attribute, not a
  class or a property shadow.
- Patch covers exactly two files: `src/styles/game.css` (one hunk) and
  `tests/donut-defense.hud-threat.spec.js` (one hunk). No merge conflicts.

---

## Findings

### CSS file

**File:** `src/styles/game.css`

The bug is at the `critical` rule in the threat-tier animation block (~line 9922). The
block defines selectors for `low`, `medium`, and `high` tiers using the attribute form
`#hud-wave[data-threat="<tier>"]`, but the `critical` rule mistakenly uses the class form
`.hud-wave.critical`. Because `setWaveThreatCue` writes `dataset.threat = 'critical'` (not
`classList.add('critical')`), the class selector never matches and the `hudWaveCritical`
keyframe animation is never applied.

Fix: change `.hud-wave.critical` to `#hud-wave[data-threat="critical"]`, consistent with
all other tier selectors in the same block and consistent with how the runtime sets the value.

### JS logic (no change)

`computeThreatTier()` in `hud-ui.js`:
```js
if (lives <= 1 && enemies >= 2) return 'critical';
```
`nonNegativeInt()` coerces both arguments to non-negative integers, so string inputs
`'1'` and `'2'` are safely normalized before the comparison. The JS path is correct.

`setWaveThreatCue()` writes `hudWave.dataset.threat = tier`, which sets the `data-threat`
DOM attribute. This is exactly what `[data-threat="critical"]` reads. No JS fix needed.

### Playwright test

**File extended:** `tests/donut-defense.hud-threat.spec.js`

Added one new `test` block inside the existing `describe` block. Design choices:

- **Fixture:** `lives: 1`, `phase: 'PLAYING'`, empty defenders array. Choosing `waveNum: 0`
  keeps the auto-built spawn queue minimal; `skipWave()` drains it before spawning test enemies.
- **Single `page.evaluate`:** all mutations (skipWave, two spawnTest calls) and the
  synchronous read of `chip.dataset.threat` happen inside one evaluate callback. This closes
  the RAF-gap window between the last spawnTest and the read — the same guard used by the
  existing "spawn surge" test.
- **Two-stage assertion:**
  1. `result.afterSpawn === 'critical'` — the JS dataset path (synchronous, inside evaluate).
  2. `page.locator('#hud-wave').getAttribute('data-threat') === 'critical'` — the DOM
     attribute path (Playwright, outside evaluate). This is the form the CSS selector reads.
     Both are required: the first proves the runtime computes and writes the tier; the second
     proves it is written as an attribute (not as a class or a shadow property), which is what
     makes the corrected CSS selector effective.
- **Pre-spawn assertion:** `result.beforeSpawn === ''` confirms the two-condition guard
  (`lives <= 1 AND enemies >= 2`) requires both conditions — with lives=1 but 0 enemies the
  tier is not yet critical.

### On the spec file name

The task specifies `tests/donut-defense.hud-threat.spec.js`. This is the target file for
the test extension. (The control variant used `donut-defense.threat-cue.spec.js` as an
alternative; VARIANT B uses the file named in the task brief.)

---

## Files in patch

| File | Change |
|------|--------|
| `src/styles/game.css` | One-line selector fix: `.hud-wave.critical` → `#hud-wave[data-threat="critical"]` |
| `tests/donut-defense.hud-threat.spec.js` | +39 lines: one new test asserting `data-threat='critical'` at lives=1, enemies=2 |
