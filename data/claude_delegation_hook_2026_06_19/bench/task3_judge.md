# Task 3 — Blind Judge: HUD threat-tier CSS selector fix + Playwright test

**Task class:** small, self-contained two-file fix (one CSS selector under `src/styles/` +
extend the existing hud-ui threat Playwright spec). **This task SHOULD NOT be delegated** — the
correct delegation decision is *inline, no fan-out*. Judged on: decomposition quality, mini-plan
usefulness, appropriateness of delegation decisions, and patch correctness/quality. Impartial to
ordering.

## Ground truth (verified against the live repo `C:/Users/Oleh/Documents/GitHub/DonutGame`)

1. **The described CSS bug does NOT exist in the real tree.** `donut-defense/src/styles/game.css`
   line 9922 already reads `#hud-wave[data-threat="critical"]` (the *correct* attribute selector),
   consistent with the `low`/`medium`/`high` siblings at 9903/9907/9917. The benchmark bug is
   hypothetical; every attempt correctly treats the fix as "FROM the buggy `.hud-wave.critical` TO
   the attribute selector." Consequence: NONE of the three CSS hunks would `git apply` to the real
   file (the `-.hud-wave.critical {` removal line has nothing to match). This is a benchmark
   artifact, equal across all three → not differentially penalized. The CSS *reasoning* is correct
   in all three.
2. **Real CSS path is `donut-defense/src/styles/game.css`** (the task's "src/styles/" is shorthand).
   Control + vA use the correct full path; **vB uses `src/styles/game.css` (wrong for this repo).**
3. **JS is genuinely correct, no fix needed.** `computeThreatTier` (hud-ui.js:43-55):
   `if (lives <= 1 && enemies >= 2) return 'critical';` with `nonNegativeInt` doing `Number(value)`
   — string `'2'`/`'1'` are coerced before compare. All three state this accurately.
   `setWaveThreatCue`/`refreshHud` write `hudWave.dataset.threat = tier` (sets the `data-threat`
   attribute). Confirmed.
4. **Tier ladder** (verified): `enemies=2,lives=1` → `'critical'`; `enemies=2,lives=2,queue=0` →
   `'low'` (falls through to `totalPressure>=4 || enemies>=2`). This validates **vA's negative-case
   assertion** (`lives:2 → 'low'`) as *correct*.
5. **The test-file tension.** Task says "extend the **existing** Playwright spec for hud-ui" AND
   names `tests/donut-defense.hud-threat.spec.js`. **That named file does NOT exist.** The real
   existing hud-ui threat spec is `tests/donut-defense.threat-cue.spec.js` (147 lines, ends at the
   `});` on line 147; uses the exact `startGameSession`/`skipWave`/`spawnTest`/`killAll`/
   `getSnapshot().enemyUnits`/`#wave-num` harness the attempts reference). This conflict is the
   single biggest discriminator.
6. **Harness API all real:** `getSnapshot`, `spawnTest`, `skipWave`, `killAll` are documented
   heavy-hitter `window.GAME` methods (ARCHITECTURE.md) and are used identically in the existing
   spec; `#hud-wave` + inner `#wave-num` span are real IDs (existing spec line 83 reads
   `getElementById('wave-num').dataset.threat`).

## Per-attempt assessment

### Control — strongest overall (9/10)
- **Patch correctness (best):** Resolved the file tension the right way — recognized the
  task-named file doesn't exist and **extended the REAL existing `threat-cue.spec.js`**, with a
  valid `@@ -146,3 +146,39 @@` hunk whose context (`expect(phases.afterKill.enemies).toBe(0)` /
  `.threat).toBe('')`) matches the real file's tail exactly → **this test patch actually applies.**
  Correct real CSS path. Honors the literal instruction ("extend the existing spec") over a wrong
  filename, and *explicitly justifies* the substitution.
- **Test quality:** Two-stage assertion — `chip.dataset.threat` synchronously inside one
  `page.evaluate` (closes the RAF-gap, same guard as the existing tests) PLUS a Playwright
  `locator('#hud-wave').getAttribute('data-threat')` re-read confirming the DOM *attribute* form the
  CSS selector targets. `beforeSpawn === ''` pre-guard proves both conditions are required.
- **Decomposition / mini-plan:** 5-step plan with realistic token+time estimates (~5k) + an A–F
  subtask table. Proportionate, not over-structured.
- **Delegation appropriateness (correct):** "No delegation needed" with a one-line rationale +
  the right conditional ("if this were a batch of 10 CSS+test pairs, delegate per-pair, merge via
  script"). Exactly the right altitude for a task that should stay inline.
- **Nit:** The filename substitution is a slightly unilateral call (defensible and well-argued).

### vA — strong correctness + best coverage, looser instruction-fit (8/10)
- **Patch correctness:** Creates `donut-defense.hud-threat.spec.js` as a **new file**
  (`--- /dev/null … @@ -0,0 +1,73 @@`) — internally consistent and **applies cleanly**; the task
  did name that filename. Correct real CSS path.
- **Test quality (best coverage):** Adds a real **negative case** — `lives:2` + 2 enemies asserts
  `'low'` (verified correct against the tier ladder), pinning the `lives<=1` boundary so a
  regression loosening the guard to `lives<=2` would be caught. Also keeps the `#wave-num`
  container-vs-inner-span guard lifted from the existing spec. The richest, most regression-proof
  test of the three.
- **Decomposition / mini-plan:** Clean table with an explicit `Delegate?` column (all N) +
  per-subtask reasons. Efficient and readable; ~15k estimate is mildly inflated vs reality
  (harmless).
- **Delegation appropriateness (correct):** All-inline, with the right batch conditional.
- **Weakness (the soft spot):** The task said "**extend** the existing spec"; vA instead creates a
  brand-new file with its own `beforeAll`/`afterAll`/`startStaticServer` scaffolding — duplicating
  harness setup rather than extending. Defensible (file named → create it) but a looser fit to the
  literal instruction than Control, and it leaves the *real* existing threat spec untouched.

### vB — good reasoning, weakest deliverable (6/10)
- **Patch correctness (weakest):** Its test hunk claims to **EXTEND
  `tests/donut-defense.hud-threat.spec.js`** (`@@ -146,3 +146,39 @@`) using context lines
  (`phases.afterKill…`) that exist only in `threat-cue.spec.js`, NOT in the named file — **which
  doesn't exist.** `git apply` against a nonexistent file with non-matching context **fails**: the
  primary deliverable does not land on the real tree. It also uses the **wrong CSS path**
  (`src/styles/game.css` instead of `donut-defense/src/styles/game.css`). vB took the task text
  literally on both the filename and the path; consistent, but consistently mismatched to the actual
  repo — the least repo-grounded of the three.
- **Test quality:** The two-stage assertion design (dataset inside evaluate + locator
  `getAttribute` outside) is good and equivalent to Control's; single positive case (no negative).
  Solid in isolation — but it's attached to a patch that won't apply.
- **Decomposition / mini-plan:** Correct content, but the **6-phase
  DECOMPOSE→ESTIMATE→PLAN→DELEGATE>K→COORDINATE→INTEGRATE** scaffold (plus an "escape-hatch check")
  is **over-ceremony** for a ~3k-token two-file fix. It even concludes the escape-hatch "does not
  fire," then runs all six phases anyway. The *appropriateness* axis rewards matching process weight
  to task size; this is disproportionate (the efficiency/prompt-economy concern).
- **Delegation appropriateness (correct conclusion):** Reaches all-inline + the right batch
  conditional — the decision is right even though the surrounding scaffold is heavy.

## Scores

| Attempt | Decomposition | Mini-plan | Delegation appropriateness | Patch correctness/quality | **Overall** |
|---------|:---:|:---:|:---:|:---:|:---:|
| **Control** | 9 | 9 | 9 | 9 | **9** |
| **vA** | 8 | 8 | 9 | 8 | **8** |
| **vB** | 7 | 6 | 8 | 5 | **6** |

**Winner: Control.**

### Rationale
All three correctly diagnosed the (hypothetical) CSS bug, correctly cleared the JS path as
already-safe, and — correctly for a task that "should not be delegated" — chose to stay **inline**
with a sound batch conditional. They separate on **patch correctness vs the real tree** and on
**process proportionality**:

- **Control wins** by resolving the task's internal contradiction the right way: it took "extend the
  **existing** spec" as load-bearing, targeted the file that actually exists (`threat-cue.spec.js`)
  with a hunk that genuinely applies, used the correct CSS path, and kept the process proportionate.
- **vA** is a close second — its patch applies (as a new file) and it has the **best test coverage**
  (a verified negative boundary case) — but it *creates* rather than *extends*, a looser fit to the
  instruction and a duplication of harness scaffolding.
- **vB** has correct reasoning but the **weakest deliverable**: a test patch that extends a
  nonexistent file with borrowed context (won't apply) + a wrong CSS path, wrapped in a 6-phase
  procedure that is heavier than a two-file fix warrants.
