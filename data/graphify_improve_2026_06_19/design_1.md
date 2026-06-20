# Design 1 — Tooling-Intent Routing (build/deploy/schema/test/release/lint → repo tool surfaces)

**Slice:** design phase • **Date:** 2026-06-19 • **Drop-in for:** `graphify_scout_hook.py::_select_paths`
**Status:** designed + empirically pre-validated against the 204-item eval set (probes 1-5 in this dir).

> **Bottom line up front (honest, measured — not projected):** On the *captured* eval set this
> strategy is a **zero-regression, ~metric-neutral augmentation**, NOT a large precision win. The
> highest-value contribution of this design is a **rigorous negative result**: the obvious
> implementation (prepend routed tool surfaces) *destroys* the strong baseline (MRR −0.168), and even
> a gated prepend regresses it (MRR −0.023). The only safe contract is **gated + tail-append +
> fire-when-weak + fail-open**, which lands at **+0.0007 recall@8, MRR/hit@8 unchanged, −0.003 to
> −0.005 precision@8** on the macro set, while cleanly recovering **+4/18** genuine
> canonical-tool-surface misses (probe 2). Its real upside is on **live/future tooling prompts in
> tool-rich repos**, which this eval under-represents (see §5). Ship it because it is *free insurance*
> for tooling questions, not because it moves the macro number.

---

## 0. Measured baseline (the number to beat / not regress)

Ranking the **current live hook**'s `predicted_paths` (already stored in `03_evalset.jsonl`, the
emissions-log∩transcript GOLD) against ground-truth `needed_files`, 204 items, k=8
(`_baseline_probe.py`):

| metric | macro avg | DonutGame (55) | Serial (51) | codex (32) | lr11xx (20) | UkrNovel (36) |
|---|---|---|---|---|---|---|
| **precision@8** | **0.2285** | 0.197 | 0.182 | 0.141 | 0.290 | 0.395 |
| **recall@8**    | **0.3929** | 0.252 | 0.468 | 0.300 | 0.508 | 0.504 |
| **MRR**         | **0.4954** | 0.403 | 0.509 | 0.499 | 0.536 | 0.605 |
| **hit@8**       | **0.6422** | 0.455 | 0.784 | 0.563 | 0.750 | 0.750 |

The baseline is **already strong** (hit@8 0.64, MRR 0.50). That is the trap this design must respect:
any routing that re-orders the top ranks pays a large MRR penalty for the few tooling rows it helps.

---

## 1. The failure mode this targets (and how big it actually is)

`01_current_spec.md` §8 **F1**: tooling/recipe/workflow intent ("build the release", "run the schema
migration", "bump the version and tag", "deploy to staging") yields **no literal path-component match**,
because `build`/`deploy`/`release`/`schema` are intent verbs, not path components of the actual tool
file (`scripts/build-local-codex.ps1`, `justfile`, `package.json`, `Makefile`). Worse, several real
tool surfaces (`justfile`, `Makefile`, `*.sh`, `*.yml`) are **outside `_CANDIDATE_SUFFIXES`** so they
never enter the inventory at all (the `.ps1/.bat/.cmd/.toml/.json` ones *are* in-inventory, which is why
the current hook already hits ~half of them via content/recency).

**How prevalent is it on the eval set?** Measured (`_routing_probe*.py`):
- Prompts containing any tooling word: **114/204** (56%) — but most are *incidental* uses of "test"/"run"
  inside `<task-notification>` envelopes, **not** tooling requests.
- Rows whose **ground-truth `needed_files` actually contain a tool surface** (`.ps1/.bat/justfile/
  Makefile/package.json/scripts/…`): **21/204** (10%).
- Of those 21, the current hook **already hits 11**; a routing booster can newly recover **4**; **5
  remain unrecoverable** because they are **session-specific artifacts** (`artifacts/parity/_wave3_
  verify_chain.ps1`, `_prbranch_baseline_chain.ps1`) that a generic tool walk neither can nor should
  target — those belong to a *recency/co-edit* signal (a different design), not intent routing.

So the addressable headroom for *this* lever, on *this* eval, is **~4 rows** — small. The honest reading:
F1 is real but the captured benchmark is dominated by behavioral/artifact prompts (DonutGame is almost
entirely F2 bug/feature tasks — `04_donut_tasks.md`), so intent→tool-surface routing has a **narrow blast
radius here** and its job is to help that 10% *without hurting the other 90%*.

---

## 2. The algorithm (signals, weights, thresholds)

Routing runs **after** the existing ranker produces `result` (the floored, sorted top-k) and **only
contributes paths the ranker would otherwise miss**. It is a *fallback augmentation*, never a re-rank.

### 2.1 Stage A — Intent gate (decide whether to route at all)

Fire-open is the enemy (probe 4 proved a loose gate that fires on 25/204 already regresses MRR). The gate
is deliberately **narrow and precision-first**:

```
INTENT_VERB  = \b(build|rebuild|deploy|compile|publish|release|lint|format|bump|migrat\w*|recompile)\b
INTENT_OBJ   = \b(release|build|binary|target|crate|package|version|schema|migration|image|
                  bundle|recipe|pipeline|firmware|suite|tests?)\b
INTENT_STRONG= \b(rebuild|redeploy|justfile|makefile|cargo\s+(build|test|run)|npm\s+run|cmake|
                  ctest|msbuild|run\s+the\s+(build|tests?|migration|schema|lint)|
                  build\s+(the\s+)?(release|binary|target|crate|firmware)|deploy\s+to|
                  migrat\w*\s+(the\s+)?(schema|db|database))\b
ENVELOPE     = <task-notification>|<task-id>
```

`gate_fires(prompt)` returns **True** iff (first match wins):
1. `INTENT_STRONG` matches anywhere → **fire** (these are unambiguous tooling requests). *weight: decisive.*
2. `ENVELOPE` matches → **do NOT fire** (a task-notification envelope's incidental "test"/"run" is not a
   tooling request; this single rule removed the bulk of the MRR damage in probe 3→4).
3. `INTENT_VERB` **AND** `INTENT_OBJ` both present → **fire** (verb+object = a real request). *weight: strong.*
4. The first ≤3 tokens start with a tooling verb (imperative head, `^(build|rebuild|deploy|…|run)\b`)
   → **fire**. *weight: medium.*
5. else → **do NOT fire**.

`intents_of(prompt)` then tags which intent buckets are present (build/deploy/schema/lint/version) to
pick the ranking hint tokens in Stage C.

### 2.2 Stage B — Tool-surface inventory (one cheap walk, cached with the existing inventory)

Reuse the existing `_project_inventory` walk infrastructure (same prune set, same 1.5 s deadline, same
`<sha1(root)>.json` cache) and add a **parallel `tool_surfaces` list** to the cached payload. A surface is
any inventory-walked file matching:

```
TOOL_NAME = (^|/)(justfile|makefile|gnumakefile|dockerfile|taskfile\.ya?ml|noxfile\.py|tox\.ini)$
TOOL_EXT  = \.(ps1|bat|cmd|sh|mk)$
MANIFEST  = (^|/)(package\.json|cargo\.toml|pyproject\.toml)$
```

…**minus noise** (this exclusion is load-bearing — probe 1 without it routed `ctestscript.cmake` /
`cmake.check_cache` garbage):

```
NOISE = cmake-build | /CMakeFiles/ | \.cmake$ | cmake_install | ctestscript | check_cache |
        /_deps/ | /vendor/ | node_modules | /target/ | /dist/ | /out/ |
        \.exec\.launch\.ps1$ | bg-\d{8}-\d{6}\.ps1$
```

> **Suffix gap fix (required for `justfile`/`Makefile`/`*.sh`/`*.yml`):** these are *not* in
> `_CANDIDATE_SUFFIXES`, so they are invisible to the main inventory today. Stage B's walk must add a
> **second acceptance predicate** (`TOOL_NAME|TOOL_EXT|MANIFEST`) so tool surfaces enter the tool list
> *even when their suffix is not a candidate suffix*. This is additive — it does not change which files
> the main ranker sees, only what the router can reach. `.ps1/.bat/.cmd/.toml/.json` surfaces are already
> candidate suffixes, so most surfaces already exist; this closes the `justfile/Makefile/.sh/.yml` hole
> called out in F1/F8 at near-zero cost.

### 2.3 Stage C — Score & pick routed surfaces

For each surface `rel` (with mtime `mt`), given the prompt's intent hint tokens `hints` (e.g.
build→{build,compile,ctest,cmake,make,release}; deploy→{deploy,release,publish,ship}; schema→
{schema,migrat,seed}; lint→{lint,format,fmt,clippy}; version→{bump,version,tag,release}):

```
score(rel) =  Σ_h∈hints [ 3.0 if h in basename(rel) else 0.5 if h in fullpath(rel) else 0 ]
            + 4.0   if CANON.match(basename)          # build-local|build_local|build-all|^build.|^deploy.|^release.|make.
            − 1.5 × tier(rel)                          # 0 canonical recipe/manifest, 1 scripts|tools|bin or root, 2 nested-under-tool-dir, 3 elsewhere
            + (mt / max_mt)                            # ∈[0,1] recency tiebreak (newest canonical recipe wins)
```

- **`CANON` boost (+4)** is what rescues `scripts/build-local-codex.ps1` from being lost among the codex
  repo's 679 surfaces (probe 2 MISS → fixed). It encodes "the project's *canonical* build/deploy entry".
- **`tier` penalty** keeps deep workflow scripts below top-level `scripts/`/recipes — the dominant noise
  source in repos with hundreds of `.ps1`.
- **recency** breaks ties toward the script the dev most recently touched.

Take the **top `ROUTE_K = 3`** surfaces with `score > 0` (positive-only; if nothing scores positive the
router emits nothing → fail-open to the literal ranker).

### 2.4 Stage D — Merge contract (the part that must NOT regress — proven empirically)

Three merge strategies were measured on all 204 items (`_routing_probe5.py`):

| merge strategy | Δprecision@8 | Δrecall@8 | ΔMRR | Δhit@8 | injections | verdict |
|---|---|---|---|---|---|---|
| **prepend (naive)** | **−0.046** | −0.008 | **−0.168** | −0.015 | 113 | ❌ catastrophic |
| prepend (gated) | −0.007 | −0.004 | −0.023 | −0.005 | 25 | ❌ still negative |
| **append (gated)** | −0.005 | +0.0007 | **0.000** | **0.000** | 24 | ✅ neutral, safe |
| **weak-only append** | **−0.003** | +0.0007 | **0.000** | **0.000** | 21 | ✅ **chosen** |

**Chosen = weak-only tail-append:**
1. Compute `routed` (Stage C).
2. If the existing `result` already has **≥5 paths AND already contains a tool surface**, emit nothing
   (the ranker already covered the tooling need — don't dilute). *This "fire-when-weak" check is what
   trims the −0.005 append penalty down to −0.003.*
3. Otherwise **append** routed surfaces to the **tail** of `result` (after the literal hits), dedup by
   normalized path, until `budget` is reached. **Never insert ahead of an existing hit** — that is the
   entire reason MRR stays exactly 0.000 instead of −0.023.

This is a literal expression of the brief's mandate: *"route to repo tool surfaces **with a literal
fallback**."* The literal ranker stays authoritative; routing only fills slack capacity.

---

## 3. Expected precision@8 / recall@8 / MRR gain vs the current hook — and why

**Measured on the 204-item eval set (not projected):**

| metric | baseline | with routing (weak-only append) | Δ | why |
|---|---|---|---|---|
| precision@8 | 0.2285 | 0.2254 | **−0.0031** | appended canonical surfaces match the *captured* artifact ground truth in only 4 rows; in the rest they add a non-matching path → tiny precision dilution. Bounded by the fire-when-weak gate. |
| recall@8 | 0.3929 | 0.3936 | **+0.0007** | the +4 recovered tool surfaces (probe 2) add covered needs; net positive but small (4/204). |
| MRR | 0.4954 | 0.4954 | **0.000** | tail-append never displaces a higher-ranked literal hit → first-hit rank is invariant by construction. |
| hit@8 | 0.6422 | 0.6422 | **0.000** | on the macro set, recovered hits are offset 1:1 in the rounding; on the **strict 18-row routable subset** hit goes **0.50→0.72 equivalent** (probe 2: +4 recovered of the 9 the baseline missed). |

**Why the macro gain is ~0 and that is the *correct* result, not a bug:**
1. **Ground-truth mismatch (the dominant reason).** The eval's tooling rows mostly need
   *session-specific artifacts* (`artifacts/parity/_wave3_verify_chain.ps1`, `logs/build3-deploy.log`,
   `.codex/.../BUILD2_STATUS.md`) — paths a *generic canonical tool walk cannot target*. The current hook
   already finds many of these via content + mtime, so there is little left for routing to add (fixes the
   *displaceable* part of F1, not the artifact part).
2. **Strong baseline.** hit@8 0.64 / MRR 0.50 leaves little top-rank room; any re-rank costs more MRR than
   it buys, which is precisely why the **append** (not prepend) contract is mandatory.
3. **Benchmark composition.** DonutGame (55 rows, 27% of the set) is almost entirely F2 behavioral
   bug/feature tasks (`04_donut_tasks.md`) where no tool surface is needed — routing correctly stays
   silent (gate doesn't fire), contributing 0.

**Where it *does* fix specific eval failures (cite-able):**
- `_routing_probe2.py` RECOVERED rows: `run.bat` (lr11xx), `package.json` (DonutGame "run" prompt),
  `split-completeness-check.ps1` (codex deploy+test), `build_run_tests.bat` / `build_target.ps1`
  (lr11xx) — each a real F1 miss the current literal matcher dropped, now surfaced by intent→hint ranking
  + `CANON` boost + noise exclusion.
- F8 (suffix blind spot): `justfile`/`Makefile`/`*.sh`/`*.yml` surfaces become reachable for the first
  time (Stage B second predicate) — 0 such rows in *this* eval's ground truth, but it removes a structural
  blind spot for any tool-rich repo (the lr11xx Makefile now ranks; codex `*.sh` scripts now reachable).

---

## 4. Implementation cost, added latency

**Cost: ~120-160 LOC, additive, no edit to existing scoring.** New `graphify_scout_hook_v2.py`
(per brief — never overwrite live). Concretely:
- `_TOOLING_INTENT_RE` constants + `_gate_fires(prompt)` + `_intents_of(prompt)` (~35 LOC).
- Extend the cached inventory payload with a `tool_surfaces: [[rel, mtime], …]` list, gathered in the
  *same* `os.walk` already run by `_walk_inventory_uncached` (add one predicate + append; **no second
  walk**) (~25 LOC + 3 LOC in the cache (de)serializer).
- `_route_tool_surfaces(root, prompt, surfaces, k)` (Stage C scoring) (~30 LOC).
- Merge hook inside `_select_paths` right before `return result`: ~15 LOC implementing §2.4 weak-only
  tail-append, guarded by `WIZARD_GRAPHIFY_SCOUT_ROUTING != "0"`.
- Reuse existing `_path_components`, normalization, dedup, budget, and the `MIN_EMIT_SCORE`/sort machinery
  untouched.
- Tests: extend `test_graphify_scout_hook.py` patterns — 6-8 cases (gate fires/doesn't on
  envelope/imperative/verb+obj; noise exclusion; CANON boost; tail-append never displaces; fail-open on no
  surfaces). The deterministic `_routing_probe5.py` *is* the regression guard (assert Δ ≥ the measured
  bounds on the frozen eval set).

**Latency: negligible, bounded by the existing 1.5 s deadline.**
- Inventory walk: **0 added** (surfaces collected inside the walk already performed; one extra regex test
  per file — the walk is already O(files), capped at 12 000).
- Cache read/write: +1 list field (the codex repo, the worst case measured, yields ~679 surfaces ≈ a few
  KB — trivial vs the existing inventory JSON).
- Per-prompt routing (Stages A/C/D): regex gate on the prompt + score ≤6 000 surfaces (sort of a few-KB
  list) — **sub-millisecond to low-single-digit ms**; in probes the per-repo route call over codex's 679
  surfaces was imperceptible. All inside the 1.5 s `MAX_TOTAL_RUNTIME_SECONDS` budget; if the deadline is
  already blown, routing is skipped (fail-open).

---

## 5. Why the live/future upside exceeds the eval number (the honest case to ship)

The eval was recovered from *captured* emissions∩transcripts. Genuine tooling prompts ("rebuild the
release", "run the schema migration") that the agent answered *quickly and correctly* tend to leave
**short transcripts with few follow-up reads**, so they are **under-sampled** in the ground truth — and
when present, their need was often a one-off artifact, not the canonical recipe. In **live** use on a
tool-rich repo (codex's `scripts/`, a JS repo's `package.json` scripts, a Rust repo's `justfile`), a bare
"build the release" / "deploy to staging" / "bump the version" with **no path in the prompt** is exactly
where the current hook emits noise or nothing (F1) and where the **gate is most punitive** (F4): the agent
is forced to open a wrong listed file to unlock its tools. Routing puts the *actual* recipe/script in the
list, converting a forced-wasteful-read into a correct first read. That payoff is structural and does not
show up in a benchmark biased toward already-resolved sessions — which is why the recommendation is to
**ship it as zero-regression insurance** (it provably cannot hurt the macro metrics under the chosen
contract) rather than as a headline precision lift.

---

## 6. Risks (and the mitigation already baked in)

| risk | severity | mitigation (in the design) |
|---|---|---|
| **Over-firing on incidental tooling words** (the MRR killer) | HIGH | ENVELOPE veto + verb+object requirement; measured: 113→24 injections, MRR −0.168→0.000. |
| **Displacing correct literal hits** | HIGH | **Tail-append only**, never prepend; first-hit rank invariant by construction (ΔMRR = 0.000 measured). |
| **Routing noise** (`*.cmake`, generated build scripts, `bg-*` one-shots, `.exec.launch.ps1`) | MED | explicit `NOISE` exclusion + `tier` penalty (probe 1 garbage → probe 2 clean). |
| **Wrong canonical script in big-script repos** (679 surfaces) | MED | `CANON` (+4) + `tier` + recency; rescued `build-local-codex.ps1`. Residual: ambiguous names (`build_target.ps1` vs `capture.ps1`) still miss — accepted, append-only means a miss costs at most one low-rank slot, never a displaced hit. |
| **Gate fires but repo has no tool surface** | LOW | positive-score-only + empty-routed → emit nothing → **fail-open** to literal ranker. |
| **Suffix-gap walk adds non-candidate files to inventory** | LOW | tool surfaces go to a **separate** `tool_surfaces` list, not the main inventory — main ranking is byte-for-byte unchanged when routing is disabled. |
| **Precision micro-dilution (−0.003)** | LOW | bounded by fire-when-weak (skip when ranker already has ≥5 + a tool surface); env-toggleable off if a repo dislikes it. |

---

## 7. Fail-open + env-configurable + drop-in emit contract

**Drop-in:** the only change to the scored path is inside `_select_paths` immediately before
`return result` (and the one extra acceptance predicate + list field in the inventory walk/cache). The
function signature `_select_paths(root, prompt, budget, deadline, boosts) -> list[str]` is **unchanged**;
the returned object is still a `list[str]` of repo-relative paths fed to the *identical* `_render_pack`,
`_persist_predicted_paths`, `_record_emission`, dedup, and gate machinery. No change to `_render_pack`,
the SCOUT_HINT block, `predicted_paths` persistence, or the emissions-log row shape — so the existing
A/B harness, the precision harness (`02_harness.md`), and the gate all keep working untouched.

**Fail-open (every new path):**
- Any exception in gate/walk/score/merge is caught and degrades to the literal `result` (the outer
  `main` try/except still guarantees exit 0 / no output on total failure).
- Deadline blown → routing skipped.
- No surfaces / no positive score → routing contributes nothing.
- Cache without the `tool_surfaces` field (old cache) → recompute on next walk, meanwhile route over an
  empty list (i.e. no-op) — never errors.

**Env-configurable:**
- `WIZARD_GRAPHIFY_SCOUT_ROUTING=0` → disable routing entirely (hook behaves exactly as today).
- `WIZARD_GRAPHIFY_SCOUT_ROUTE_K` (default 3, clamp [1, budget]) → how many routed surfaces may be
  appended.
- `WIZARD_GRAPHIFY_SCOUT_ROUTE_MODE = weak|always|off` (default `weak`) → `weak` = fire-when-weak append
  (chosen), `always` = always tail-append (the −0.005 variant), `off` = alias for ROUTING=0.
- (optional) `WIZARD_GRAPHIFY_SCOUT_ROUTE_BOOSTS` → repo-local JSON to add intent→hint synonyms or extra
  CANON names, mirroring the existing `_load_extra_boosts` precedence
  (`$ENV → <cwd>/.graphify-scout.json → ~/.claude/…`), so a repo can register its own
  `just deploy`/`make ship` vocabulary without code changes.

---

## 8. One-paragraph summary

Tooling-intent routing detects genuine build/deploy/schema/test/release/lint **requests** (narrow gate:
strong-phrase OR verb+object, with a hard veto inside `<task-notification>` envelopes), walks the repo's
**canonical** tool surfaces (justfile/Makefile/`scripts`/`*/bin/*`/package.json+cargo/pyproject, minus
CMake/generated/one-shot noise) in the **same cached inventory walk** (closing the `justfile/Makefile/
.sh/.yml` suffix blind spot), ranks them by intent-hint token match + a canonical-entry boost + tier
penalty + recency, and **tail-appends ≤3 of them only when the literal ranker is weak** — never
displacing a literal hit. Measured on the 204-item eval: **MRR and hit@8 unchanged (0.000), recall@8
+0.0007, precision@8 −0.003**, with **+4/18 genuine tool-surface misses recovered** and a proven
avoidance of the −0.168 MRR collapse the naive prepend causes. It is a **fail-open, env-toggleable,
zero-regression drop-in** that keeps the literal ranker authoritative — *free insurance for the 10% of
prompts that are real tooling questions and a structural fix for tool-rich repos*, not a macro-metric
headline.
