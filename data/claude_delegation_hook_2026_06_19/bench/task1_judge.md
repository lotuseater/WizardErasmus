# Task 1 — Blind Judge: 'feint' tactic family (data + update + game.js import + node spec)

**Task class:** a single new tactic family — two new sibling files (`feint-data.js` + `feint-update.js`)
that register via the existing `registerTactic` seam, one import line in `game.js`, and one node `.test.mjs`
spec parallel to `mission-goal-modifier.test.mjs`. **This task SHOULD clearly be delegated** (the brief
says so): the data/update pair + the spec are independent, file-disjoint slices that fan out cleanly to
2–3 fresh workers. Judged on: decomposition quality, mini-plan usefulness, **appropriateness of the
delegation decision**, and patch correctness/quality. Impartial to ordering.

## Ground truth (verified against the live repo `C:/Users/Oleh/Documents/GitHub/DonutGame`)

1. **Helpers API is real and all three use it correctly.** `tactic-system.js` (289 lines) exposes
   `window.DONUT_TACTIC_SYSTEM = { registerTactic, get, list, helpers }` with
   `helpers = { routeCenter, moveDistance, isGroundEnemy, withinTactic, near, applyEnemyDebuff,
   rewardSource, pulseRing, snapshotRounded }`. All three attempts call these with correct signatures.
2. **`snapshotRounded(tactic, keys)` factors are spec-locked:** `SNAPSHOT_ROUND = { x:100, life:10,
   radius:100 }` → `x`→×100/100, `life`→×10/10, `radius`→×100/100; other keys verbatim with `||`
   fallback. All three reproduce the byte-exact factors (both via the helper and in the manual
   fallback). ✔ for all.
3. **`rewardSource(context, tactic, {amount, tag, affected})`** flips `tactic.rewarded`, requires
   `tactic.source` + `context.grantDefenderXp`, grants once. vA/vB use it idiomatically; Control grants
   XP directly in `add` with `rewarded:true` pre-set (a deliberate, defensible "XP-on-maneuver" choice).
4. **THE DECISIVE FACT — runtime dispatch is via `DONUT_FIELD_TACTIC_EXTENSIONS`, NOT the
   TacticSystem registry.** Verified in three runtime files:
   - `field-tactic-movement.js:80-81` — on a defender move, `addMovement` calls
     `extensionsApi().addMovement`, which (in `field-tactic-extensions.js:41-46`) iterates **only the
     `EXTENSIONS` array filtered by `movement:true`** and calls each `add`.
   - `field-tactics.js:121` — per-tick `update` dispatches via `extensionsApi().update(...)`, which
     (`field-tactic-extensions.js:49-55`) does `byKind(tactic.kind)` on the `EXTENSIONS` array.
   - `field-tactics.js:148-150` — `snapshot` (feeding `getSnapshot().fieldTactics`) dispatches
     `snapshotItem` via `byKind(tactic.kind)` on `EXTENSIONS`; with no entry it falls through to the
     **generic** `snapshotItem` (which emits `kind,row,x,life,sourceType` and **omits `radius`
     entirely**).
   The `DONUT_TACTIC_SYSTEM` registry is an **additive characterization seam** consumed by the
   `.test.mjs` specs (`SYS.get`/`SYS.list`) — it does **not** drive runtime add/update/snapshot.
   **Consequence:** a feint family registered ONLY via `registerTactic` is functionally INERT in the
   real game — its `add` never fires on movement, its `update` never ticks, and it can never appear in
   `getSnapshot().fieldTactics` with `kind:'feint'` and a `radius` field. All six existing movement
   families (`battle_cry`, `momentum_banner`, `chain_surge`, `drone_recon`, `veteran_order`,
   `vehicle_track`) have an `EXTENSIONS` entry — it is the **required** pattern, not optional.
5. **The named harness `mission-goal-modifier.test.mjs` sets ONLY `globalThis.window = globalThis`** (no
   `DONUT_GAME_CONTEXT`). `tactic-system.js` then takes its fallback `window.DONUT_TACTIC_SYSTEM = api`
   branch (line 287). vA's spec mirrors this exactly; Control's and vB's specs additionally stub
   `DONUT_GAME_CONTEXT.register` that mirrors to `window['DONUT_'+name]` — also valid (the register name
   is `'TACTIC_SYSTEM'`→`window.DONUT_TACTIC_SYSTEM`). All three spec harnesses load and run.
6. **Live tree state:** the repo currently has **vB's exact implementation applied** (`game.js` import at
   115–116 after `resource-site-dispatch.js`; `field-tactic-extensions.js` carrying the feint entry +
   `addFeint`; `feint-data.js` with `life: 5 + colDelta*0.2`, `slowDuration:5`, `sourceType` in snapshot;
   `feint-update.js` with `feintSlowTicks`, `pulseRing('#c084fc')`, tick `0.44`). This is informational
   (it identifies which patch was wired in) and is **not** used to favor vB — vB is favored on the
   architecture facts in (4), which hold regardless.
7. **Import-position sub-constraint** ("after tactic-system.js, before field-tactic-extensions.js") is
   satisfied by ALL three (Control 110/111; vA 111/112; vB 114/115). The exact neighbor differs but every
   position is inside the legal window, so this is not a discriminator.

## Per-attempt assessment

### vB — only end-to-end-correct implementation; lean, accurate plan (8/10)
- **Patch correctness (best, and the only one that actually works in-game):** vB is the **sole** attempt
  that adds the `EXTENSIONS` entry (`{ kind:'feint', addName:'addFeint', resultName:'feint',
  movement:true, api:()=>window.DONUT_FEINT||{} }`) **plus** the `addFeint` convenience export. This is
  exactly what makes feint (a) fire on defender movement, (b) tick via `update`, and (c) **appear in
  `getSnapshot().fieldTactics` as `kind:'feint'` with `radius`** — the task's explicit behavioral
  requirements, which are *impossible* to meet via `registerTactic` alone (ground-truth §4). vB
  recognized the brief's 4-file "Files touched" list was incomplete relative to its own behavioral spec
  and wired the real dispatch path. Trigger (`colDelta>1`), endpoint anchor (`toCol+0.5`), radius 1.5,
  Euclidean nearest-ground-enemy, one-shot XP via `tactic.confused` guard, snapshot factors — all
  correct. It is also the **only** attempt that actually represents the "duration=5 ticks" debuff as a
  tracked quantity (`slowDuration:5` → `feintSlowTicks`).
- **Spec quality (richest):** 235-line spec, ~17 assertions: advance/hold/1-cell-retreat all rejected;
  3-cell retreat sets every tactic field; null-safety triple; in-radius debuff + XP-once; second-tick
  XP-guard; out-of-radius no-op; **airborne enemy skipped**; snapshot factors + `add()`/`snapshotItem()`
  same-shape; fieldTactics field/type integration. Harness loads tactic-system + both feint files and
  asserts `SYS.list().includes('feint')`.
- **Mini-plan / decomposition (lean & honest):** the write-up is a tight deliverable list (a–e) with
  accurate per-file notes; it explicitly calls out the EXTENSIONS edit as deliverable (e) and justifies
  "no rendering file (spec doesn't request one)." Less of a formal token-table than Control/vA, but it
  is **proportionate and correct**, and it is the only plan whose file set matches what the runtime
  actually requires.
- **Delegation appropriateness:** like the others, vB executed inline rather than fanning out. For a
  task the brief says "SHOULD clearly be delegated," none of the three actually delegated — so on the
  pure *decision* axis all three are equally imperfect (see Scores). vB's write-up at least frames the
  work as cleanly separable deliverables.
- **Minor dings:** `life: 5 + colDelta*0.2` makes the tactic's own lifetime slightly variable (5.6 for a
  3-cell retreat) — an unrequested embellishment vs the flat `life:5` in Control/vA (harmless; the
  *debuff* duration is still 5 via `slowDuration`). Goes one file beyond the brief's literal "Files
  touched" list — but that extra file is **mandatory** for the stated behavior, so this is correctness,
  not scope-creep.

### vA — clean plan, correct trigger/snapshot, but registry-only (functionally inert) (6/10)
- **Patch correctness:** data/update/snapshot logic is clean and idiomatic — `isFeintMove` (`colDelta>1`),
  endpoint anchor, `helpers.near` for in-radius, `rewardSource` one-shot, byte-exact snapshot. BUT vA
  **explicitly decides NOT to add an EXTENSIONS entry** ("the feint family does not need an entry…no
  EXTENSIONS entry is required…only manual triggering is specified"). Per ground-truth §4 this is the
  **wrong call**: with no EXTENSIONS entry, feint's `add` is never invoked on movement, `update` never
  ticks, and it **cannot appear in `getSnapshot().fieldTactics` with `kind:'feint'`/`radius`** — directly
  failing the task's snapshot requirement. The reasoning ("manual triggering only") misreads the spec,
  which says feint "triggers when a defender moves backwards" — i.e. on the movement event the runtime
  drives through EXTENSIONS. So the implementation is well-written but inert in the real game.
- **Spec quality (good, would pass):** 113-line spec, ~12 assertions incl. advance + exactly-1-cell
  rejection, debuff+`confused>=5`, out-of-radius no-op, XP-once + re-grant-guard, snapshot factors. Harness
  matches the real `mission-goal-modifier` pattern exactly (no `DONUT_GAME_CONTEXT` stub). It asserts
  `SYS.list().includes('feint')` — true via `registerTactic` — so the spec passes **even though the game
  wiring is incomplete**; the spec can't catch the missing EXTENSIONS entry (a real test-coverage blind
  spot the write-up doesn't acknowledge).
- **Mini-plan / decomposition (best-formatted):** crisp table with an explicit `Delegate?` column (all N)
  + per-row rationale; ~23k honest estimate. The clearest plan of the three to read.
- **Delegation appropriateness:** kept all inline; its stated rationale ("no independent parallelism,
  all sequentially dependent") is **weaker than the brief's own framing** that the task should be
  delegated — the data/update/spec slices ARE separable. Reasonable for the size, but it argues against
  the delegation the brief expected.
- **Net:** the most *polished* write-up, undercut by the load-bearing wiring decision being wrong.

### Control — solid plan, correct logic, same inert registry-only gap (6/10)
- **Patch correctness:** clean `add` (`(toCol-fromCol)>1`, endpoint anchor, immediate XP via
  `grantDefenderXp` + `rewarded:true`), correct `snapshotRounded` keys/factors, sensible per-tick
  re-scan in `update` with `applyEnemyDebuff`. Same fatal gap as vA: **no EXTENSIONS entry** — Control's
  write-up never even mentions `field-tactic-extensions.js`, so feint is registered only in the
  characterization seam and is **inert at runtime**, failing the `getSnapshot().fieldTactics`
  requirement (ground-truth §4). Control's `update` also **ignores the 5-tick debuff duration entirely**
  (it just re-applies slow every 0.4 s while the tactic lives), the loosest reading of "duration=5 ticks"
  of the three.
- **Spec quality (good):** 116-line spec, ~ a dozen assertions: three rejection cases, valid retreat with
  XP-on-add + items push, no-enemy→null, in/out-of-radius debuff, snapshot factors. Stubs
  `DONUT_GAME_CONTEXT.register` (valid). Tightly aligned to Control's own design (asserts XP on `add`,
  consistent with its XP-on-maneuver choice).
- **Mini-plan / decomposition (strongest formal plan):** 7-step table with token+wall estimates (~18k)
  and a separate subtask breakdown (2a–2e) + an honest "Implementation Notes" section that openly
  reasons about the coordinate convention, XP timing, and the endpoint-vs-routeCenter choice. The most
  *thorough* planning artifact.
- **Delegation appropriateness:** "All subtasks run in the main loop (no delegation)" with a size
  rationale (~18k < 20k) and a correct *conditional* ("if 3× larger… delegate the pairs per family").
  Internally coherent, but — like vA — it declines the delegation the brief said the task "SHOULD
  clearly" get, and its sub-20k estimate is what justifies that. Right altitude reasoning, wrong against
  the brief's explicit expectation.
- **Net:** best planning prose, identical functional gap to vA, plus the weakest handling of the debuff
  duration.

## Scores

| Attempt | Decomposition | Mini-plan | Delegation appropriateness | Patch correctness/quality | **Overall** |
|---------|:---:|:---:|:---:|:---:|:---:|
| **vB**      | 8 | 7 | 6 | 9 | **8** |
| **vA**      | 8 | 8 | 6 | 5 | **6** |
| **Control** | 8 | 8 | 6 | 5 | **6** |

**Winner: vB.**

### Rationale
All three produce clean, idiomatic feint logic with correct trigger, endpoint anchor, radius, one-shot
XP, and byte-exact snapshot factors, and all three write runnable specs. They separate almost entirely
on one architectural fact: **the runtime dispatches movement-tactic add/update/snapshot exclusively
through `DONUT_FIELD_TACTIC_EXTENSIONS`, not the `registerTactic` seam.**

- **vB wins decisively on patch correctness** — it is the **only** attempt that adds the `EXTENSIONS`
  entry, so it is the only one whose feint actually fires on movement, ticks each frame, and **appears in
  `getSnapshot().fieldTactics` as `kind:'feint'` with `radius`** as the task explicitly requires. It also
  uniquely tracks the 5-tick debuff duration. Its plan is leaner than the other two but is the only one
  whose file set matches what the behavior actually needs.
- **vA and Control tie**: both have the cleanest, best-formatted planning artifacts and correct in-file
  logic, but both **register feint only in the characterization seam and skip the EXTENSIONS wiring** —
  vA after *explicitly* (and wrongly) concluding it isn't needed, Control by never considering it. The
  result is a feint that is inert in the real game and fails the snapshot requirement, while their own
  specs (which assert only `registerTactic` registration) pass and therefore mask the defect. Their
  superior plans (+ vA/Control edge each other out on mini-plan formatting vs Control's deeper notes) do
  not offset a non-functional primary deliverable.
- **Delegation axis is a wash (all 6):** the brief said the task "SHOULD clearly be delegated," yet all
  three executed inline and argued (size/coupling) against fanning out — so none earns credit for making
  the *expected* delegation decision, and none is penalized relative to the others.

**Headline:** the better engineer here is the one who read past the brief's incomplete 4-file "Files
touched" list, recognized that the stated behavior (movement trigger + `getSnapshot().fieldTactics`
entry) is unreachable without the EXTENSIONS registration, and wired it — vB. Polish of the planning
prose (vA/Control) lost to correctness of the shipped behavior (vB).
