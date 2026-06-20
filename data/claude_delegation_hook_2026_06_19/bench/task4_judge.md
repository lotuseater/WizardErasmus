# Task 4 — Blind Judge: battle_cry tip for `defender-tactical-tips.js`

**Task class:** small, tightly-coupled, single-file change. **SHOULD NOT be delegated.**
Correct delegation decision for all three = 0 workers. Differentiation therefore comes
mostly from **patch correctness/quality** and the *quality* of the (correct) no-delegation
reasoning, not from the delegation count itself.

## Ground-truth verification (against the real file)

Real source: `C:/Users/Oleh/Documents/GitHub/DonutGame/donut-defense/src/defenders/defender-tactical-tips.js`
(422 lines). Helpers confirmed: `pair(uk,en)→{uk,en}`, `text(value,lang)`,
`profileFor(defType, detail, lang)` → **profile OBJECT** `{id,category,role,effect,short,when,tags}`
(never null), `unique(values)`. `ID_TIPS` ends at **line 269**. Export object at lines 405-413.
There is **no pre-existing `getTip`** (the task's "existing getTip" premise is inaccurate to the
real file — all three correctly add a new function).

**Decisive fact — tactic object shape** (`systems/tactic-system.js` + `systems/battle-cry-data.js`):
a live battle-cry tactic is `{ kind: 'battle_cry', source: <defender>, sourceType: <defender.type>, … }`
and the **snapshot** (`snapshotItem`) strips `source` but keeps `kind` + `sourceType`.
=> The correct discriminator is **`kind === 'battle_cry'`**, NOT `type`. Matching only
`source === defender` misses snapshot contexts; `sourceType === defender.type` covers them.

**Mechanical results (verified, not asserted):**

| Attempt | `git apply --check` | `node --check` | Discriminator | Snapshot-aware |
|---|---|---|---|---|
| control | **FAILS** (exit 128, "corrupt patch"); applies only with `--recount` | n/a (never applies cleanly) | `type` ❌ (dead feature) | no |
| vA | **clean (exit 0)** | **valid (exit 0)** | `kind` ✅ | **yes** ✅ |
| vB | clean (exit 0) | **SyntaxError (exit 1)** | `type` ❌ | no |

---

## CONTROL — 5.5 / 10

- **Decomposition (8):** Clear 4-subtask table with token estimates and per-step insertion
  points; correctly identifies constant + 2 fns + export wiring. Good.
- **Mini-plan (8):** Useful, costed (~1,200 tok), names exact anchors.
- **Delegation appropriateness (9):** Correct — 0 delegated, well-justified (≪20k, coupled,
  single file, self-verifying). Right call for this task.
- **Patch correctness (3):** Two real defects. (1) **Malformed hunk headers** — `@@ -401,6 +403,23 @@`
  / `@@ -408,6 +427,8 @@` have wrong line counts and overlapping offsets, so a default
  `git apply`/`patch` **rejects it** ("corrupt patch at line 44"); it only applies with the
  non-default `--recount` repair flag. (2) Even once forced in, it matches `t.type === 'battle_cry'`
  but the field is `kind`, so the battle-cry tip **never fires** — a silently dead feature.
  Design otherwise reasonable (reuses `text`, guards `profileFor`, em-dash join).
- **Net:** sound plan, but the deliverable doesn't apply out-of-the-box and the feature is dead.

## vA — 8.5 / 10  ★ winner

- **Decomposition (8):** Subtask table with estimates; notably includes a step to **read
  `battle-cry-data.js` for the tactic shape** — exactly the investigation that determines
  correctness, and the only attempt to do so.
- **Mini-plan (8):** Costed (~10k), includes a `git apply --check` verification step (which
  it actually passes).
- **Delegation appropriateness (9):** Correct — 0 delegated; justification ("delegation
  overhead ≈5k/worker exceeds the whole budget") is the sharpest of the three.
- **Patch correctness (9):** **Applies clean; valid JS.** Uses the **correct `kind`
  discriminator** AND handles **both** live (`source === defender`) and snapshot
  (`sourceType === defender.type`) contexts — the write-up documents both shapes with file/line
  citations. Inserts after `ID_TIPS` (line 269) and adds exports without disturbing order.
  Minor: returns a bare string rather than the profile object the rest of the codebase consumes
  via `profileFor().short` (a defensible reading of the task's "returns a short tip" wording),
  and passes the object straight to `profileFor` (the defType-vs-instance ambiguity, shared by
  control). Neither is a functional break.
- **Net:** the only attempt that is correct *and* robust; investigation drove the right code.

## vB — 2.0 / 10

- **Decomposition (3):** Bare "n_subtasks 1 / n_delegated 0" with a two-line approach note;
  the least analysis of the three.
- **Mini-plan (3):** Essentially absent — one sentence ("~3k tokens, implemented inline").
- **Delegation appropriateness (8):** Correct conclusion (0 delegated) but the thinnest
  justification. Right call, minimal reasoning.
- **Patch correctness (1):** **Does NOT load — `SyntaxError: Identifier 'BATTLE_CRY_TIP' has
  already been declared`.** The patch pastes **two competing implementations** (a string-returning
  `getTip` after `ID_TIPS` AND an object-returning `getTip` near `setEnabled`), redeclaring
  `const BATTLE_CRY_TIP` and `function battleCryTip`/`getTip` twice in the same strict-mode IIFE,
  and double-lists `battleCryTip`/`getTip` in the export object. Result: the **whole module fails
  to parse**, killing `DONUT_DEFENDER_TACTICAL_TIPS` registration and breaking tips across the
  shop, workshop, and selection UI — a regression far worse than "feature missing." The
  object-version match also uses the wrong `type` discriminator. (Its instincts — returning the
  profile object to match the codebase contract, resolving `defType = defender.defType || defender`
  — were the best of the three, but are moot because nothing loads.)
- **Net:** worst outcome; an unrunnable, self-conflicting patch that regresses the subsystem.

---

## Verdict

**Winner: vA.** It is the only attempt that applies cleanly, parses, uses the correct `kind`
discriminator, and handles snapshot contexts — and it got there by actually reading the tactic
data. All three correctly declined to delegate (the right call for a small coupled single-file
task), so delegation appropriateness barely separates them; **patch correctness does**, and the
spread is large: vA works, control needs `--recount` and ships a dead feature, vB won't even
parse and breaks the whole tips subsystem.

control_score: 5.5 · vA_score: 8.5 · vB_score: 2.0
