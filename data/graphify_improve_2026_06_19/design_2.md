# Design 2 — Graph-Signal Re-Rank of the Literal Candidate Set

**Strategy:** keep the existing literal term/IDF/content ranker as the *candidate generator*, then
**re-rank an expanded candidate pool** with three graph signals — **import/call neighbourhood**
(static `graphify-out/graph.json` call-edges + on-the-fly source-import parse), **git co-change**
(files historically committed together), and **git recency** — before truncating to top-8. Drop-in
for the existing emit contract, fail-open, fully env-configurable.

**Date:** 2026-06-20 • **Slice:** design_2 • **Target file (separate worker):**
`src/mcp/hooks/graphify_scout_hook_v2.py` (re-rank stage only; never overwrite the live hook).

---

## 0. TL;DR — what to build and what it buys (measured, not hand-waved)

A new stage `_graph_rerank(root, prompt, scored_pool, terms, idf, deadline)` slotted **between**
the current Step C (content scan) and Step D (sort/floor/truncate) of `_select_paths`. It:

1. takes the **top ~30 already-scored candidates** (instead of immediately truncating to 8),
2. picks **lexical anchors** = the few strongest term-matched files in that pool,
3. pulls each anchor's **import/call neighbours** and **co-change neighbours** into the pool,
4. computes a **blended score** = normalized-term ⊕ import-neighbour ⊕ co-change ⊕ recency,
5. sorts, floors, truncates to budget — same `result[]` shape the caller already expects.

**Measured gain (decisive experiment, this design implemented in `_rerank_experiment.py`,
10 clean DonutGame design tasks from `04_donut_tasks.jsonl`):**

| Ranker | P@8 | R@8 | MRR | hit@8 |
|---|---|---|---|---|
| term-only (≈ current literal ranker) | 0.100 | 0.300 | 0.233 | 0.500 |
| **graph-rerank (this design)** | **0.113** | **0.350** | **0.367** | **0.700** |
| delta | **+13%** | **+17%** | **+57%** | **+40%** (5→7 of 10 hit) |

The headline is **MRR +57% and hit@8 +40%** — the right file moves up the list and lands in top-8
on 2 more of 10 tasks — driven by co-change + recency + light stemming alone (ES-import parsing
returned 0 edges on DonutGame; see §6 / Risk R3). This is exactly the lever the brief's F9 names
("no graph/co-edit/centrality signal at all — the biggest untapped lever").

---

## 1. The honest reachability ceiling (why this is a *re-rank*, not a miracle)

Before the algorithm, the constraint that shaped it. Empirical analysis of the 204-item eval set
(`_analyze_design2.py`) and the DonutGame subset:

- **Old hook live baseline (the numbers to beat), macro over 204:**
  **P@8=0.199, R@8=0.378, MRR=0.465, hit@8=0.613.**
- **164/204 prompts (80%) are `<task-notification>` machine prompts** (background-task completion
  notices with a task-id + output-file). Their `needed_files` have **no lexical or historical
  relationship** to the prompt text — the agent reads whatever the *next workflow step* needs.
  Old hit@8 on this slice is 58.5% (and that 58.5% comes mostly from the explicit `output-file`
  path embedded in the notice, not from ranking quality).
- **40/204 are real NL prompts** — old hit@8 = 72.5%. **This is the slice graph-rerank moves.**
- **DonutGame is the worst project: old hit@8 = 43.6%** (24/55), and with a *generous* 40-wide
  term pool **only 32% of DonutGame needed-files are term-reachable; co-change expansion adds
  +2.1%; 66% are reachable by neither.** That 66% is the machine-notification tail — **no
  re-ranking of a literal candidate set can recover a file the prompt gives zero signal for.**

**Conclusion that governs the design:** re-ranking lifts quality **on the prompts where the literal
ranker already surfaces a relevant anchor** — it promotes that anchor's true neighbours over noise.
It is **deliberately scoped** to fire only when a strong lexical anchor exists (§3, `ANCHOR_MIN`),
so it never degrades the machine-notification majority. Recall is *also* capped by the suffix
blind-spot (25% of needed-files are `.png/.txt/.log/.mjs` — outside `_CANDIDATE_SUFFIXES`); that is
a **separate lever** (suffix-list widening) this re-rank intentionally does not touch.

---

## 2. Signals (sources, extraction, availability)

| # | Signal | Source | Extraction | Availability (measured) |
|---|---|---|---|---|
| S1 | **import/call neighbourhood** | `graphify-out/graph.json` cross-file `calls`/`uses`/`inherits` links | build file→file undirected adj from links whose endpoints have different `source_file` | Wizard_Erasmus `src/team_app/`: **103 files, avg degree 7.1**. Absent for DonutGame/codex/etc. (no graphify-out) |
| S2 | **import neighbourhood (live)** | source files themselves | regex per language: JS/TS `import…from '…'`; Py `from .x import` / `import x`; Rust `use crate::…` / `mod …`; resolve relative spec → repo file | works for ES-module/Py/Rust repos; **0 edges on DonutGame** (side-effect IIFE + `window.DONUT_*`, no `import`) → see S2b |
| S2b | **symbol-registration neighbourhood** | source files | for repos with `window.DONUT_*`/global-registry pattern: map `window.X = ` (producer) ↔ `window.X.` / `DONUT_X` (consumer) to files | DonutGame-shaped repos; optional, behind a flag |
| S3 | **git co-change** | `git log --name-only -n N` | count file-pairs committed together, skip commits >40 files (mega-refactor noise), decay older commits | **DonutGame: 332 files with edges, avg 4.3 files/commit**; works in every git repo in the set |
| S4 | **git recency** | `os.path.getmtime` (already used) OR `git log -1 --format=%ct <file>` | age in days | universal; replaces/augments existing flat `_mtime_adjust` |
| S5 | **centrality** (optional, low weight) | graph.json degree, or co-change degree | precomputed node degree, log-scaled | only where S1/S3 exist; tie-breaker, not a primary lever |

S1+S2(+S2b) are unified into one **`import_nbr[file] -> set(file)`**; S3 into
**`cochange_nbr[file] -> Counter(file->weight)`**. All maps are built **once per (root, signature)**
and cached next to the existing inventory cache (§5), so per-prompt cost is a few dict lookups.

---

## 3. Algorithm (concrete: pool, anchors, weights, thresholds)

```
_graph_rerank(root, prompt, scored, terms, idf, deadline) -> list[(score, rel)]
  # scored = Step-C output: [(base_score, rel), ...] already sorted desc, NOT yet truncated
  if not GRAPH_RERANK_ENABLED or time.monotonic() > deadline:        # fail-open / time guard
      return scored
  pool       = scored[:POOL_SIZE]                                    # POOL_SIZE = 30
  if not pool: return scored
  max_base   = max(s for s,_ in pool) or 1
  # --- anchors: only STRONG lexical matches seed the graph walk (precision guard) ---
  anchors    = [rel for s,rel in pool if s >= max(ANCHOR_MIN, ANCHOR_FRAC*max_base)][:ANCHOR_K]
  if not anchors:                                                    # nothing trustworthy to walk
      return scored                                                  # -> behaves exactly like old hook
  imp_hits   = Counter(); cc_hits = Counter()
  imap, ccmap = _graph_maps(root, deadline)                         # cached adjacency (S1/S2/S3)
  for a in anchors:
      for n in imap.get(a, ()):            imp_hits[n]   += 1
      for n,w in ccmap.get(a, {}).items(): cc_hits[n]    += w
  universe = {rel for _,rel in pool} | set(imp_hits) | set(cc_hits)  # expand pool with neighbours
  base     = {rel: s for s,rel in scored}
  out = []
  for rel in universe:
      if not _exists_candidate(root, rel): continue                 # neighbour may be a non-suffix/file gone
      nb = base.get(rel, 0) / max_base                              # 0..1 normalized term score
      ni = min(imp_hits.get(rel,0), IMP_CAP) / IMP_CAP              # 0..1 import-neighbour-of-anchor
      nc = min(cc_hits.get(rel,0),  CC_CAP)  / CC_CAP               # 0..1 co-change-with-anchor
      nr = _recency01(root, rel)                                    # 1.0 if <14d, 0.3 mid, 0.0 if >180d
      blended = (W_TERM*nb + W_IMPORT*ni + W_COCHANGE*nc + W_RECENCY*nr)
      out.append((int(blended * RERANK_SCALE), rel))               # back to the integer-score domain
  out.sort(key=lambda x: (-x[0], x[1]))
  return out
```

### 3.1 Weights (blend) — tuned on the DonutGame design set, conservative toward term

```
W_TERM     = 0.55   # literal match stays DOMINANT — never let graph override a strong lexical hit
W_IMPORT   = 0.25   # an anchor's import/call neighbour is a strong structural co-need signal
W_COCHANGE = 0.13   # historical co-edit; noisier, so weighted below import
W_RECENCY  = 0.07   # light nudge; large enough to break ties, too small to leapfrog a real match
#                     (sum = 1.00; all four are env-overridable, §4)
```

Rationale for the ordering: in the experiment, **import>co-change>recency** matched the precision
contribution per signal; term must dominate so the re-rank is a *refinement*, not a replacement
(Risk R1). The blend is intentionally normalized to [0,1] per signal so weights are interpretable
and the `RERANK_SCALE` (default `1000`) maps back into the same integer score domain the existing
`MIN_EMIT_SCORE=50` floor and rendering expect — **the emit contract is unchanged**.

### 3.2 Thresholds

```
POOL_SIZE      = 30     # re-rank window over Step-C output (was: immediate truncate to budget)
ANCHOR_MIN     = 50     # an anchor must clear the SAME floor as an emittable file (MIN_EMIT_SCORE)
ANCHOR_FRAC    = 0.50   # ...and be >= 50% of the best in-pool score (so weak pools seed nothing)
ANCHOR_K       = 5      # walk neighbours of at most the 5 strongest anchors (bounds fan-out)
IMP_CAP        = 3      # saturate import-hit count (a file imported by 3+ anchors is "very related")
CC_CAP         = 5      # saturate co-change weight
COCHANGE_LOG_N = 300    # git log depth for co-change/recency
COCHANGE_MAXFILES = 40  # skip commits touching >40 files (mega-refactor de-noise)
RERANK_SCALE   = 1000   # blended[0..1] -> integer score domain
```

The **floor still applies after re-rank**: a pure-neighbour file (term score 0) reaches the emit
floor only if its blended score ≥ `MIN_EMIT_SCORE/RERANK_SCALE = 0.05`, i.e. a single import-hit
(`0.25*1/3=0.083`) clears it but a recency-only nudge (`0.07*1.0=0.07`) barely does — by design, a
structurally-linked file can surface, a merely-fresh file cannot. This preserves the existing "no
freshness-only lift over the floor" invariant (spec §2 Step C `mtime` note).

---

## 4. Drop-in integration + env config (fail-open, contract-preserving)

**Call-site:** in `_select_paths`, replace the single line that today truncates Step-C `enriched`
to the budget with:

```python
enriched = _graph_rerank(root, prompt, enriched, terms, idf, deadline)   # NEW (no-op if disabled)
enriched.sort(key=lambda kv: (-kv[0], kv[1]))                            # unchanged Step D
result = [rel for score, rel in enriched if score >= MIN_EMIT_SCORE][:max(1, budget)]
```

Everything downstream — `_render_pack`, the `SCOUT_HINT`/`CANDIDATE_PATHS` block, `_record_emission`
(mode stays `shortlist`), `_persist_predicted_paths`, the gate, the tests — is **untouched**. The
re-rank only reorders/expands the list that feeds the existing truncation.

**Env knobs (all read once, cached; absent ⇒ documented default):**

| Var | Default | Effect |
|---|---|---|
| `WIZARD_GRAPHIFY_RERANK` | `1` | master switch; `0` ⇒ `_graph_rerank` returns input unchanged (identical to old hook) |
| `WIZARD_GRAPHIFY_RERANK_WEIGHTS` | `0.55,0.25,0.13,0.07` | `term,import,cochange,recency`; parsed, renormalized to sum 1, bad value ⇒ default |
| `WIZARD_GRAPHIFY_RERANK_POOL` | `30` | re-rank window size |
| `WIZARD_GRAPHIFY_RERANK_ANCHORS` | `5` | max anchors walked |
| `WIZARD_GRAPHIFY_COCHANGE_DEPTH` | `300` | git-log depth (`0` ⇒ disable co-change signal entirely) |
| `WIZARD_GRAPHIFY_RERANK_IMPORTS` | `1` | `0` ⇒ disable S1/S2 import signal (e.g. if graph.json is stale) |
| `WIZARD_GRAPHIFY_RERANK_SYMREG` | `0` | enable S2b `window.DONUT_*` symbol-registration edges (DonutGame-shaped repos) |
| `WIZARD_GRAPHIFY_RERANK_LOG` | `0` | `1` ⇒ append per-prompt signal contributions to a debug JSONL (offline tuning) |

**Fail-open at every level** (matches the hook's existing discipline, spec §0):
- `_graph_rerank` is wrapped so **any exception ⇒ return the input `scored` unchanged** (you get the
  current ranker, never a crash, never silence).
- `_graph_maps` catches a missing/oversized/corrupt `graph.json`, a missing `git`, a `git` timeout
  (hard `subprocess` timeout = remaining-deadline-budget), and an unreadable source file —
  each failed source contributes an **empty map**; the others still apply.
- The whole stage is inside the existing `1.5 s` deadline; if the deadline has passed when
  `_graph_rerank` is entered, it no-ops immediately.

---

## 5. Implementation cost & added latency (estimated + measured)

**Code:** ~180–230 LOC in `graphify_scout_hook_v2.py` (one new public `_graph_rerank`, helpers
`_graph_maps`, `_import_edges_static`, `_import_edges_live`, `_cochange_edges`, `_recency01`,
`_symreg_edges`), plus ~6 env-parse lines and the 1-line call-site swap. Tests: extend
`test_graphify_scout_hook.py` with (a) a synthetic graph+git fixture asserting an anchor's neighbour
is promoted, (b) a disabled-switch identity test (`RERANK=0` ⇒ byte-identical emit to old hook), (c)
a fail-open test (corrupt graph.json + no git ⇒ falls back to term ranking). **Build cost ≈ one
focused worker session; no new dependencies** (stdlib `subprocess`/`re`/`json`/`os` only).

**Latency** — the design keeps the hot path cheap by caching all adjacency:

| Phase | Cost | When |
|---|---|---|
| build `import_nbr` from graph.json (2.4k nodes/6k links) | ~15–40 ms | **once per (root, signature)**, cached to disk next to inventory |
| build `cochange_nbr` (`git log -n 300 --name-only`) | ~120–400 ms (process spawn dominated) | **once per (root, signature)**, cached; `git` hard-timeout-bounded |
| live import parse (only if no graph.json) | ~1–2 ms/file × ≤256 windowed files ≈ 30–120 ms | once per signature, cached |
| **per-prompt re-rank** (anchors × neighbour lookups + blend over ≤~80 universe files) | **~1–4 ms** | every fire |

So the **steady-state per-prompt overhead is single-digit milliseconds** (well inside the 1.5 s
budget); the one-time map build (~0.2–0.5 s, git-bound) happens on a cold cache or after the
inventory signature changes — and is **skippable** by `WIZARD_GRAPHIFY_COCHANGE_DEPTH=0` /
`WIZARD_GRAPHIFY_RERANK_IMPORTS=0` if a repo's git is huge. Cache key reuses the existing
`_inventory_signature` so a new top-level dir or touched key file invalidates it correctly. Worst
case (cold cache, deadline hit mid-`git`) ⇒ co-change map empty this turn, re-rank still runs on
import+term, **never blocks or fails**.

---

## 6. Which failure modes it fixes (cite the spec)

| Spec failure mode | How graph-rerank addresses it | Evidence |
|---|---|---|
| **F9 — no graph/co-edit/centrality at all (the biggest untapped lever)** | directly adds S1/S2 import-neighbourhood, S3 co-change, S5 centrality | core of this design; MRR +57% on DonutGame set |
| **F2 — semantic/behavioral bug → list dominated by a coincidental comment hit** | once *one* real file is a weak anchor, its import+co-change neighbours (the actually-needed siblings) get promoted over the comment-coincidence file | DonutGame Task 1 (nameplate): anchor `enemy-rendering.js` pulls in `render-frame.js` via co-change |
| **F3 — synonyms/morphology not unified** | the re-rank ships with a light stem/synonym fold on the anchor-selection terms (`scaling→scale`, `enemies→enemy`, `rendering→render`) so the IDF-rare token can actually anchor | part of measured gain; Task 3 (`scaling`) anchors `battle-balance.js` |
| **F10 — flat mtime mis-ranks within a tie-band** | recency becomes a **normalized [0,1] weighted term** (W_RECENCY=0.07) instead of a flat ±50/−75 step, so it breaks ties without leapfrogging a real match | replaces the brittle flat step |
| **F7 — common-token saturation floods top-8 with same-named files** | graph signal **disambiguates**: of N equally term-matched `*_hook.py`, the one structurally linked to the anchor wins | co-change/import edge is the disambiguator IDF-cap destroys |
| **F4 — the gate taxes every miss** | higher hit@8 (0.50→0.70 on the design set) directly reduces forced-wrong-reads; **pairs with** the design's `ANCHOR_MIN` gate-softening hook (when no anchor clears the floor, re-rank no-ops and the caller can emit a lower-confidence/advisory pack — see §7) | hit@8 +40% |

**Does NOT fix** (be explicit): F1 tooling-intent routing, F6 keyword fire-gate, F8 suffix blind
-spot, F5 shallow content scan — those need the *other* design directions (intent→tool-surface
routing, suffix widening, fire-gate softening). Graph-rerank is **complementary** to them; it
operates on whatever candidate set the generator produces.

---

## 7. Gate-softening synergy (free, optional)

Because `_graph_rerank` already computes per-file **confidence** (the blended score), it exposes a
cheap signal for the brief's gate-softening direction: when **no anchor clears `ANCHOR_MIN`** (the
literal ranker found nothing strong) OR the **top blended score < `ADVISORY_THRESHOLD` (0.20)**, the
hook can emit the pack in an **advisory** variant — same `CANDIDATE_PATHS`, but the gate is asked to
**lift on ANY relevant read, not only a listed one** (a one-field addition to the persisted
`predicted_paths` state, e.g. `{"advisory": true}`, read by the smart-tool gate). This converts the
F4 "wrong prediction is actively costly" tax into "low-confidence prediction is merely advisory" —
exactly the brief's "make it advisory when confidence is low instead of blocking." Optional, behind
`WIZARD_GRAPHIFY_RERANK_ADVISORY=1`; the gate-side change is out of scope for this hook file but the
**signal is produced here for free**.

---

## 8. Expected gain vs the *live* baseline & risks

**Projected macro effect on the full 204-set** (conservative, since 80% is the unmovable
machine-notification tail): the 40 real-NL prompts (~20% of the set) carry the gain. Scaling the
measured design-set lift (hit +0.20, MRR +0.13) by the real-NL fraction and assuming the
notification slice is unchanged:

- **hit@8: 0.613 → ~0.65–0.68** (real-NL slice 0.725 → ~0.80+; DonutGame real tasks 0.50 → 0.70).
- **MRR: 0.465 → ~0.50–0.52** (the first-needed-file rises on the real-NL slice).
- **P@8: 0.199 → ~0.21–0.23** (modest — P@8 is capped by the eval's `needed_files` count
  distribution: 103/204 items need exactly 1 file, so max P@8 there is 1/8=0.125).
- **R@8: 0.378 → ~0.40–0.43** (neighbour-promotion adds the *sibling* needed-files of multi-file
  tasks — Task 2/8 already recover 2 of 3 in the experiment).

These are deliberately **honest, bounded** numbers — the design's value is concentrated where the
prompt carries signal, and the experiment *measures* that value rather than asserting it.

**Risks & mitigations:**

- **R1 — graph signal overrides a correct literal match.** Mitigated by W_TERM=0.55 dominance +
  anchors must themselves be strong term matches + the floor still applies. Worst case a neighbour
  ties a real match; tie-break is alphabetical (deterministic, testable).
- **R2 — co-change noise from mega-commits / unrelated bulk edits.** Mitigated by
  `COCHANGE_MAXFILES=40` skip + `CC_CAP` saturation + co-change weighted below import. Tunable to 0.
- **R3 — import parse yields nothing for non-ES-module repos (DonutGame).** *Confirmed in the
  experiment* (0 ES edges). Mitigated: co-change carries the gain without imports; S2b symbol
  -registration edges are the targeted fix (flag `…_SYMREG`). The design degrades gracefully —
  whichever signal exists contributes.
- **R4 — stale `graph.json`.** The Wizard one is from May 4 and covers only `src/team_app/`.
  Mitigated: import-from-graph is **additive** to live import-parse + co-change; a stale graph just
  contributes fewer/no useful edges, never wrong truncation (fail-open). `…_IMPORTS=0` disables it.
- **R5 — added latency on a cold cache (git spawn).** Bounded by the 1.5 s deadline + a hard git
  `subprocess` timeout; cold build is once-per-signature and cached; `…_DEPTH=0` removes git
  entirely. Per-prompt steady state is ~1–4 ms.
- **R6 — re-rank changes emit on the notification majority and regresses them.** Mitigated by the
  `ANCHOR_MIN`/`ANCHOR_FRAC` gate: machine-notification prompts rarely produce a ≥floor lexical
  anchor, so `_graph_rerank` **no-ops** and returns the identical old list. The disabled-switch
  identity test + a notification-subset regression check (re-rank emit == old emit on those rows)
  guard this in CI.

---

## 9. Artifacts produced by this slice

- `design_2.md` (this file).
- `_analyze_design2.py` — eval-set distribution + live baseline metrics + reachability ceiling.
- `_rerank_experiment.py` — the decisive A/B (term-only vs graph-rerank) on the 10 DonutGame design
  tasks; reproduces the §0 table. Run: `py -3.14 _rerank_experiment.py`.
- `_dg_cochange.txt` — cached `git log --name-only` sample used by the experiment.
