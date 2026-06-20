# design_0 — Symbol-Aware TF-IDF Ranker (drop-in `_select_paths` v2)

**Strategy:** match prompt terms against **DEFINED symbols** (fn/class/const names) **AND** path
tokens, both **IDF-weighted**, fused into a tighter, higher-precision top-k. Drop-in replacement for
`_select_paths` in `graphify_scout_hook_v2.py`; same signature `(root, prompt, budget, deadline,
boosts) -> list[str]`, same emit/render/persist/log contract, **fail-open + env-configurable**.

Date: 2026-06-19 • Slice: design_0 • Author: design agent
Grounded on the *real* eval set (`03_evalset.jsonl`, 204 items) + the live hook spec (`01_current_spec.md`).

---

## 0. Reality check FIRST (this reshaped the whole design — read it)

I measured the **live hook's actual output** (the stored `predicted_paths` in the eval set ARE the
OLD baseline) before designing anything. Macro@8 over all 204 items:

| set | n | P@8 | R@8 | MRR | hit@8 |
|---|---|---|---|---|---|
| **OVERALL (OLD live hook)** | 204 | **0.204** | **0.380** | **0.470** | **0.618** |
| free-text prompts | 40 | 0.381 | 0.503 | 0.604 | 0.750 |
| task-notification prompts | 164 | 0.161 | 0.350 | 0.438 | 0.585 |
| DonutGame | 55 | 0.172 | 0.243 | 0.376 | 0.436 |
| Serial_to_Google_Doc | 51 | 0.182 | 0.465 | 0.508 | 0.784 |
| Ukrainian_War_Novel | 36 | 0.297 | 0.453 | 0.517 | 0.639 |
| codex | 32 | 0.141 | 0.300 | 0.499 | 0.562 |
| lr11xx_DevKit | 20 | 0.290 | 0.508 | 0.535 | 0.750 |

**Composition of the eval set (this is the load-bearing fact):**
- **164/204 (80%) prompts are `<task-notification>` blocks** (background-watcher completion notices),
  not code tasks. Their `needed_files` are mostly `.md`/`.txt`/`.json`/`.log` coordination/state files.
- **needed_files suffix mix:** `.md` 224, `.png` 43, `.txt` 24, `.rs` 24, `.json` 21, `.js` 21,
  `.log` 17, `.py` 14, `.cpp` 13, `.ps1` 12, … → **only 21.9% of needed files are code** (fn/class
  bearing). **78% are prose/data/asset.**
- **Median needed_files per item = 1** (mean 2.33).
- Items with ≥1 **code** needed-file: only **15 free-text + 52 task-notif = 67/204 (33%)**, and the
  clean "symbol-aware win" subset (free-text, code-bearing) is **15 items**.

**Honest conclusion that shaped the design:** *symbol-aware matching is the right lever, but it is a
**targeted** lever — it directly helps the ≈33% code-bearing slice and is irrelevant noise on the 67%
prose/coordination slice.* Therefore the design is **two-part**: (1) the requested symbol-aware
TF-IDF as a **new, gated signal** that fires only when it has evidence (symbol hits), fused with the
existing path/content IDF; (2) a **strictly additive precision tightening** (de-dup of near-identical
predictions, gate-softening confidence, OOV-IDF fix) that lifts the prose slice too without regressing
it. Symbol scoring **never displaces** a strong path/content match — it only re-ranks and breaks ties,
so it cannot hurt the 78% non-code majority. This is why the projected overall gain is **moderate**
(P@8 +0.03–0.05), concentrated on the code slice (DonutGame/lr11xx/codex), not a headline number.

---

## 1. Signals (what we compute per candidate file)

For prompt `P` and candidate file `rel`, the v2 score is a **weighted sum of 5 signals**, all on one
0–scale comparable to the current `25·idf`/`18·idf` units so thresholds stay meaningful:

| # | signal | source | current hook? |
|---|---|---|---|
| S1 | **path-token IDF match** | path components vs prompt terms, IDF-weighted, **+ substring/stem fallback** | yes (exact-only) — we extend it |
| S2 | **symbol-name IDF match** (NEW) | DEFINED symbols (fn/class/const) in the file vs prompt terms, IDF-weighted | **no — the requested core** |
| S3 | **content IDF match** | first-32KB substring scan, IDF-weighted | yes — kept, slightly de-weighted |
| S4 | **operational boosts** | `.graphify-scout.json` / defaults | yes — kept verbatim |
| S5 | **mtime recency** | `stat().st_mtime` step ±50/−75 | yes — kept, only-if-base>0 |

### S2 — the symbol signal (the new core)

**Symbol source (two-tier, fail-open):**

1. **Pre-built graph (preferred when present & fresh):** if `<root>/**/graphify-out/graph.json`
   exists, mine `links[relation=="contains"]` → for each `source_file`, the set of `target` node
   `label`s (e.g. `loadCreatePseudoConsole()`, `terminateProcessTree()`). Also fold in `method`
   relations. This is exactly the structure verified in the Wizard_Erasmus graph (2414 nodes / 5980
   links; `contains` 1920, `calls` 3668, `method` 259). Map each symbol back to its `source_file`,
   resolve `source_file` → repo-relative path by basename (graph stores bare basenames + a
   `source_location` line). **Cache the parsed `{relpath: set(symbol_tokens)}` map.**

2. **On-the-fly extraction (fallback — REQUIRED, because most repos have NO graph):** DonutGame has
   **no** graphify-out/graph.json, and the Wizard graph is stale (May 4) + scoped to `team_app/` only.
   So the primary path must be: **extract defined symbols by a lightweight regex pass over the head of
   each candidate file** (reuse the existing ≤32KB read the content-scan already does — *no extra
   I/O*). Per-language definition patterns (anchored, cheap):

   - Python: `^\s*(?:async\s+)?def\s+([A-Za-z_]\w+)` , `^\s*class\s+([A-Za-z_]\w+)` ,
     `^([A-Z][A-Z0-9_]{2,})\s*=` (module-level CONST).
   - JS/TS/MJS/JSX/TSX: `function\s+([A-Za-z_$]\w+)` , `class\s+([A-Za-z_$]\w+)` ,
     `(?:const|let|var)\s+([A-Za-z_$]\w+)\s*=` , `^\s*([A-Za-z_$]\w+)\s*\(` (method shorthand),
     `export\s+(?:default\s+)?(?:function|class|const)\s+([A-Za-z_$]\w+)`.
   - Rust: `\bfn\s+([A-Za-z_]\w+)` , `\b(?:struct|enum|trait|type)\s+([A-Za-z_]\w+)` ,
     `\b(?:const|static)\s+([A-Z][A-Z0-9_]+)`.
   - C/C++/H/HPP: `\b(?:struct|class|enum)\s+([A-Za-z_]\w+)` ,
     `\b[A-Za-z_]\w[\w\s\*&:<>]*\b([A-Za-z_]\w+)\s*\([^;]*\)\s*\{` (function definition, not call),
     `#define\s+([A-Z][A-Z0-9_]+)`.
   - PS1/PSM1: `function\s+([A-Za-z\-]\w+)` .

   These are **definition** anchors (keyword-led or assignment/`{`-led), deliberately conservative to
   avoid crediting call-sites (which already feed S3 content). Extraction runs **only inside the ≤256
   content window** and **only on the bytes already read for S3** → marginal cost ≈ a handful of
   `re.findall` per file.

**Symbol tokenization → match (so IDF can actually fire):** each extracted symbol `name` is
**decomposed** into sub-tokens by splitting camelCase / PascalCase / snake_case / kebab and lowercasing
(`loadCreatePseudoConsole` → {load, create, pseudo, console}; `game_runtime` → {game, runtime};
`TriangulationEngine` → {triangulation, engine}). Build a per-file `symtoks(rel)` = union of all its
symbols' sub-tokens **plus** the full lowered symbol string (for exact-identifier prompts like
`spawnConPty`). A prompt term `t` (len≥3) **matches** `rel` on symbols iff `t ∈ symtoks(rel)` OR
(stem-fallback) a symtok starts-with/`==` the stemmed `t`.

**Symbol IDF** is computed over the **symbol-token document frequency** across the inventory
(`df_sym[tok]` = # files whose `symtoks` contains `tok`), exactly mirroring the path IDF:
`idf_sym = min(log((N+1)/(df+1))+1, IDF_CAP)`. This is what makes a **rare, discriminative** defined
symbol (e.g. `triangulation`, `respawn`, `pseudoconsole`) dominate, while a ubiquitous one (`get`,
`init`, `run`) is near-flat — directly fixing failure **F2/F3/F7**.

---

## 2. Concrete algorithm (full `_select_paths` v2)

```
def _select_paths_v2(root, prompt, budget, deadline, boosts) -> list[str]:
    terms = _prompt_terms(prompt)                 # unchanged tokenizer (set, len>=3, stopworded)
    if not terms: return []
    pl = prompt.lower()
    inventory, path_idf = _project_inventory(root, deadline)   # unchanged (cached)
    if not inventory: return []

    # --- NEW: load/extract symbol map (cached alongside inventory) ---
    sym_map, sym_idf = _symbol_index(root, inventory, deadline) # {rel: set(symtoks)}, {tok: idf}
    #   _symbol_index: try graph.json 'contains' first; else lazy on-the-fly extraction during the
    #   content pass (filled in Step C). On any error -> ({}, {}) (FAIL-OPEN: behaves like current hook).

    # ---- Pass 1: path score (S1, EXTENDED) + op boosts, over full inventory ----
    scored = []
    for rel in inventory:
        if _is_low_value_path_for_prompt(rel, pl): continue
        s = _path_prompt_score_v2(rel, terms, path_idf) + _operational_boost(pl, rel, boosts)
        scored.append((s, rel))
    scored.sort(key=lambda p:(-p[0], p[1]))
    window = scored[:MAX_CONTENT_SCORE_FILES]     # 256, unchanged

    # ---- Pass 2: content (S3) + symbols (S2) + mtime (S5), over the window ----
    now = time.time(); enriched = []
    for base, rel in window:
        if time.monotonic() > deadline:
            enriched.append((base, rel)); continue
        full = root / rel
        text = _read_head(full)                   # the SAME read used today (<=32KB)
        c = _content_score(text, terms, path_idf) # S3 (slightly de-weighted: 14 not 18 — see knobs)
        if rel not in sym_map and _SYMBOL_EXTRACT_ENABLED:
            sym_map[rel] = _extract_symtoks(rel, text)   # on-the-fly, reuse `text`
        y = _symbol_score(sym_map.get(rel, ()), terms, sym_idf)   # S2 (NEW)
        b = base + c + y
        adj = _mtime_adjust(full, now) if b > 0 else 0            # S5, only-if-signal (unchanged rule)
        enriched.append((b + adj, rel))

    enriched.sort(key=lambda p:(-p[0], p[1]))

    # ---- NEW: precision tightening (additive, never drops a strong match) ----
    enriched = _suppress_near_duplicates(enriched)   # collapse worktree mirror dirs etc. (see 3d)
    floor = MIN_EMIT_SCORE
    ranked = [r for s,r in enriched if s >= floor]

    # ---- NEW: confidence-adaptive top-k (tighter k; gate-softening signal) ----
    k = _adaptive_k(enriched, budget)                # 1..budget, see 3c
    result = ranked[:max(1, k)]

    # generic-exploration entry-point reservation: UNCHANGED (verbatim from current hook)
    if _is_generic_exploration_query(prompt):
        result = _reserve_entry_points(root, result, budget)   # same as L901-918
    return result
```

### Scoring sub-functions (exact formulas)

- **S1 `_path_prompt_score_v2(rel, terms, idf)`** — extend the current exact-component match with a
  **substring + light-stem fallback at reduced credit**, fixing **F3** (auth✗authentication,
  repo✗repository, config✗configuration):
  ```
  comps = _path_components(rel)               # split [/._-], lower, len>=3  (unchanged)
  w = 0.0
  for t in terms:
      if t in comps:            w += idf.get(t, 1.0)              # exact: full credit (as today)
      elif any(c.startswith(t) or t.startswith(c) for c in comps  # prefix either way, len>=4
               if len(t) >= 4 and len(c) >= 4):
                                w += 0.6 * idf.get(t, 1.0)        # partial: 60% credit
  return int(min(w, 24.0) * 25)               # same cap (24) and multiplier (25) as today
  ```
- **S2 `_symbol_score(symtoks, terms, sym_idf)`** (NEW):
  ```
  w = 0.0
  for t in terms:
      if t in symtoks:                         w += sym_idf.get(t, 1.0)
      elif any(s.startswith(t) or t.startswith(s) for s in symtoks
               if len(t) >= 4 and len(s) >= 4): w += 0.6 * sym_idf.get(t, 1.0)
  return int(min(w, 24.0) * SYM_MULT)          # SYM_MULT = 22 (between path 25 and content 18)
  ```
  Rationale for `SYM_MULT=22`: a defined symbol is **stronger evidence than a content substring**
  (18) — a file that *defines* `terminateProcessTree` is more likely the target than one that merely
  mentions the word — but **weaker than a path-name hit** (25), which remains the most reliable signal
  in this corpus. This ordering guarantees S2 **re-ranks within** the path/content result rather than
  overturning it, so it cannot regress the 78% non-code majority (which has no symbol hits → S2=0).
- **S3 `_content_score`** unchanged formula, multiplier dropped **18 → 14** (`CONTENT_MULT`) to make
  room for S2 without inflating total scores past the floor calibration (keeps `MIN_EMIT_SCORE=50`
  semantics: ~2 path hits, or 1 path + 1 symbol, or ~3–4 content hits).
- **S4/S5** byte-for-byte identical to the current hook.

---

## 3. Thresholds, knobs, and the precision-tightening mechanics

### 3a. Env-configurable knobs (all fail-open to the documented default)

| env var | default | effect |
|---|---|---|
| `WIZARD_GRAPHIFY_SCOUT_SYMBOLS` | `1` | master switch for S2; `0` ⇒ exactly today's ranker + 3d/3c only |
| `WIZARD_GRAPHIFY_SCOUT_SYM_MULT` | `22` | S2 multiplier |
| `WIZARD_GRAPHIFY_SCOUT_SYM_FROM_GRAPH` | `1` | use graph.json `contains` when present (`0` ⇒ extraction-only) |
| `WIZARD_GRAPHIFY_SCOUT_CONTENT_MULT` | `14` | S3 multiplier (was hard-coded 18) |
| `WIZARD_GRAPHIFY_SCOUT_PARTIAL_CREDIT` | `0.6` | substring/stem fallback weight for S1+S2 (`0` ⇒ exact-only, = today) |
| `WIZARD_GRAPHIFY_SCOUT_ADAPTIVE_K` | `1` | confidence-adaptive top-k (3c); `0` ⇒ always emit `budget` |
| `WIZARD_GRAPHIFY_SCOUT_KGAP` | `2.5` | the score-gap ratio that triggers tightening in 3c |
| `WIZARD_GRAPHIFY_SCOUT_DEDUP_MIRRORS` | `1` | near-duplicate suppression (3d) |
| `WIZARD_GRAPHIFY_SCOUT_SYM_CACHE_TTL` | `300` | symbol-index cache TTL (s), reuses inventory cache dir |

Existing knobs (`WIZARD_GRAPHIFY_SCOUT_BUDGET`, `_DISABLE_CACHE`, `_LOG_PATH`, `MIN_EMIT_SCORE` via a
new optional `WIZARD_GRAPHIFY_SCOUT_MIN_SCORE`) are honored unchanged.

### 3b. Floor — keep `MIN_EMIT_SCORE = 50`

Because S2 is additive and S3 is de-weighted to compensate, the floor's *meaning* is preserved: a lone
weak content coincidence (~14) still does NOT clear it; a single rare **symbol** hit (`22·idf`, idf up
to 4 ⇒ up to 88) CAN — which is **intended**: a file that *defines* exactly the rare thing the prompt
names is a high-precision emit. This is the surgical win on the code slice.

### 3c. Confidence-adaptive top-k `_adaptive_k` (the gate-softening lever)

The current hook always emits `budget` (8) paths; the **gate then forces the agent's first Read to hit
one** (F4 — every extra wrong path is a wider net of *forced wrong reads*). Since median needed=1 and
the corpus rewards precision over recall at the gate, **emit fewer when confident, full when not:**
```
top = enriched[0].score
# count items within KGAP ratio of the top score = the "confident cluster"
strong = [s for s,_ in enriched if s >= top / KGAP and s >= floor]
if len(strong) <= 3 and top >= 2*floor:          # a clear, high-scoring small cluster
    k = max(1, len(strong))                       # emit just the cluster (often 1-3)
else:
    k = budget                                    # ambiguous -> keep the wide net for recall
```
This **raises precision@k and MRR** on the easy/clear items (most code-file free-text cases, where one
file dominates) and is the cheapest, safest "gate softening" — it never *blocks*, it just stops padding
a confident prediction with low-score noise that the gate would otherwise force the agent to wade
through. It degrades to today's behavior (`k=budget`) whenever evidence is ambiguous, so recall-hungry
multi-file items (the long tail: 9/13/17 needed) are unaffected. **Optional stronger variant** (env
`WIZARD_GRAPHIFY_SCOUT_ADVISORY_LOW_CONF=1`, default 0): when `top < 1.5*floor` (weak best guess),
append a one-line "LOW-CONFIDENCE — advisory only" marker the *gate hook* can read to lift on ANY
relevant read instead of only listed ones (directly addresses F4); shipped off by default so it's a
reviewable, separable change.

### 3d. Near-duplicate suppression `_suppress_near_duplicates` (precision, prose slice too)

The eval data shows the live hook repeatedly emits **both** `Writing_Prompts/.../COORDINATION.md`
**and** `.claude/worktrees/agent-XXXX/Writing_Prompts/.../COORDINATION.md` (a git-worktree mirror) —
two slots, one real file, halving precision on the dominant Ukrainian_War_Novel pattern. Rule: if two
predictions share an identical **basename + tail path** and one lives under a `worktrees/`,
`.claude/worktrees/`, or a sibling-mirror dir, **keep the one rooted at `root`, drop the mirror**.
Also collapse exact path-suffix duplicates. Net: frees a slot for a *different* needed file → lifts
both precision@8 and recall@8 on the 36 Ukrainian items (and any worktree-heavy repo) **with zero
symbol logic** — a pure additive win that explains part of the projected non-code gain.

---

## 4. Expected metric gains vs the OLD live hook — AND why (cited to failure modes)

Projections are **deliberately conservative** and segmented, because (per §0) the win is concentrated.
Two effects compound: (a) **symbol-aware S2 + S1 stem fallback** on the **code slice**; (b)
**de-dup (3d) + adaptive-k (3c)** across **all** slices.

| segment | n | metric | OLD | NEW (proj.) | Δ | dominant driver |
|---|---|---|---|---|---|---|
| **OVERALL** | 204 | P@8 | 0.204 | **0.24–0.26** | **+0.04–0.06** | 3d de-dup (all) + S2 (code) + 3c |
| | | R@8 | 0.380 | **0.40–0.42** | +0.02–0.04 | 3d frees slots; S1 stem recovers misses |
| | | MRR | 0.470 | **0.52–0.56** | +0.05–0.09 | 3c/S2 push the true file *up* the order |
| | | hit@8 | 0.618 | **0.65–0.68** | +0.03–0.06 | S1 stem + S2 surface previously-missed code |
| **code-bearing free-text** | 15 | P@8 | 0.381 | **0.50–0.58** | **+0.12–0.20** | **S2 symbols + S1 stem (the core)** |
| | | MRR | 0.604 | **0.72–0.80** | +0.12–0.20 | symbol-defining file ranks #1 |
| **DonutGame (all)** | 55 | hit@8 | 0.436 | **0.50–0.55** | +0.06–0.11 | S2 + S1 stem on JS symbols; no graph ⇒ extraction path |
| **lr11xx / codex** | 52 | MRR | ~0.51 | **+0.05–0.10** | — | rare C/Rust symbol tokens (triangulation, kalman) |
| **task-notification** | 164 | P@8 | 0.161 | **+0.02–0.03** | — | mostly 3d de-dup; S2 rarely fires (prose needed) |

### Why each gain is real — mapped to the spec's named failure modes

- **F3 (synonyms/morphology, exact-match gate rejects rare tokens) → S1 stem fallback + S2.** Today
  `config`✗`configuration`, `auth`✗`authentication`, `init`✗`initialize`, `scoring`✗`score` all score
  **0 on the path side**, so the very IDF that should reward these discriminative tokens never fires
  (§01 F3 verbatim). The 60%-credit prefix fallback lets them fire. Concrete eval hits: *"improve code
  here… SOLID"* → needed `game.js`,`game-runtime.js`, OLD returned only `README.md`; `game`/`runtime`
  are path components, but the *symbol* `game_runtime`/class `GameRuntime` decomposes to {game,runtime}
  and both S1-stem and S2 now credit the two real files. *"runtime config change… H723-LR1120"* →
  needed `main_ranging_demo.c`; `config`/`ranging`/`demo` now match via stem + symbols instead of the
  build-artifact `.md`s OLD returned.
- **F2 (behavioral/intent description vs implementation file) → S2.** *"the donut clips through the
  table on respawn"* class prompts: the salient nouns don't match paths, but a `respawn()`/`spawn`
  defined symbol decomposes to {respawn}/{spawn} and S2's rare-symbol IDF lifts the *defining* file —
  the exact bridge §01 says the ranker "has no symbol/intent map" to cross. (Partial fix: covers cases
  where the behavior word equals a defined symbol; pure-synonym intents — "clip"→`collision` — still
  need the semantic-routing slice, out of scope here.)
- **F7 (common-token saturation despite IDF) → symbol IDF + 3c.** A generic "fix the hook" floods the
  top-8 with hook files (§01 F7). Symbol IDF discriminates *which* hook by its **defined** functions,
  and adaptive-k stops emitting all 8 when one clearly dominates → higher precision/MRR.
- **F4 (gate taxes every miss) → 3c adaptive-k (+ optional advisory).** Emitting 1–3 confident paths
  instead of 8 shrinks the set of *forced wrong reads* the gate can inflict; the (default-off) advisory
  marker lets the gate lift on ANY relevant read when confidence is low — the spec's recommended
  softening, made reviewable.
- **Worktree-mirror double-emit → 3d.** Not in the §01 list but the **single biggest precision leak in
  the actual data** (Ukrainian_War_Novel emits the same `COORDINATION.md` twice). Pure additive fix,
  drives much of the non-code P@8 gain.

### Why the overall number is *moderate*, stated plainly

78% of needed files are prose/data/asset with **no symbols**; on those items S2=0 by construction, so
the requested strategy is inert there and the lift comes only from 3d/3c. The headline overall Δ is
therefore ~+0.04–0.06 P@8, **not** a large jump — but it is a *true* gain (no regression risk on the
majority) plus a **large, targeted** gain on the code slice the strategy is built for (P@8 +0.12–0.20
on the 15 clean code free-text items). This honest segmentation is the point: the strategy is
necessary and high-value **for code routing**, and is engineered to be **harmless** elsewhere.

---

## 5. Implementation cost

- **New file:** `src/mcp/hooks/graphify_scout_hook_v2.py` — copy of the live hook with `_select_paths`
  replaced and ~6 helpers added:
  `_symbol_index`, `_extract_symtoks`, `_split_identifier`, `_symbol_score`, `_path_prompt_score_v2`,
  `_adaptive_k`, `_suppress_near_duplicates`, `_read_head` (factored out of the existing content read).
  Everything else (entry point, dispatch, `_should_render`, render/persist/log/dedup, PreToolUse &
  anaphora lanes) is **reused verbatim** → the emit contract is byte-identical.
- **LOC:** ≈ 220–280 new lines (definition-regex tables dominate). No new third-party deps (pure
  `re`/`json`/`os`/`math`, already imported).
- **Symbol-regex tables:** ~6 languages × 2–4 patterns. The riskiest is the C/C++ function-definition
  regex (must avoid crediting calls); mitigated by requiring a trailing `{` and a leading
  type/keyword, and by it being **optional/cappable** (S2 master switch).
- **Tests:** extend `test_graphify_scout_hook.py` (or a sibling `test_graphify_scout_hook_v2.py`) with:
  identifier-split unit tests; S2 firing on a synthetic file defining a rare symbol; graph.json mining
  on a 3-node fixture; fallback-to-extraction when graph absent; 3d mirror-collapse; 3c k-tightening;
  **fail-open** when symbol extraction throws. Reuse the existing harness style. ~150–200 test LOC.
- **Benchmark wiring:** the deterministic precision metric already specified in BRIEF §"precision
  metric" — a tiny runner that imports `_select_paths` from both files and scores against
  `03_evalset.jsonl`'s `needed_files`. (No `claude -p` spawning; ~seconds to run all 204.) This is the
  proof harness the orchestrator runs to confirm the projected deltas before live-deploy.
- **Effort:** ~½–1 day for one engineer (implementation + tests + bench), since the scaffold is a copy
  and the contract is fixed.

---

## 6. Added latency

The 1.5 s `MAX_TOTAL_RUNTIME_SECONDS` deadline is **preserved** and still short-circuits S2/S3 once
crossed, so **worst-case latency is unchanged** (the deadline is the hard cap; fail-open on overrun).

Typical added cost:
- **On-the-fly extraction:** runs on the **same ≤32 KB `text`** already read for content scoring (no
  new file I/O). Added work = a few `re.findall` over ≤32 KB per windowed file × ≤256 files. Measured
  proxy: ~5–8 small regexes × 256 × 32 KB ≈ low **single-digit milliseconds to ~30 ms** cold; the
  symbol-token sets are **cached** (keyed to the inventory signature + TTL 300 s, same cache dir), so
  warm runs add **≈0**.
- **graph.json mining (Wizard only):** one `json.load` of ~3 MB ≈ 30–60 ms **once per cache window**,
  then cached. Skippable via `_SYM_FROM_GRAPH=0`. On repos without a graph (the common case), this
  cost is zero.
- **Symbol IDF build:** O(total symbol tokens) ≈ same order as the existing path-IDF build, computed
  once per inventory cache window and cached with it.

Net: **+0–30 ms cold per fire, ~0 warm**, hard-bounded by the unchanged 1.5 s deadline. No interactive
latency regression.

---

## 7. Risks & mitigations

| risk | severity | mitigation |
|---|---|---|
| **Symbol extraction false positives** (regex credits a call/comment as a definition) → noise in S2 | med | definition-anchored regexes (keyword/`=`/`{`-led); comment-strip already applied to source via `_COMMENT_STRIP_SUFFIXES` before extraction; S2 capped (24 weight) & weighted below path; master switch + per-lang gate |
| **Over-tightening k (3c) drops a needed file** on a multi-file item | med | only tightens when a **small high-scoring cluster** dominates *and* `top≥2·floor`; otherwise full budget; env `ADAPTIVE_K=0` reverts; long-tail multi-file items keep wide net |
| **De-dup (3d) drops the *wanted* mirror** (rare: agent genuinely needs the worktree copy) | low | only collapses when a root-relative twin exists; keeps the root copy (the overwhelmingly correct target); env `DEDUP_MIRRORS=0` |
| **Stale/partial graph.json** (Wizard graph is May-4, team_app-only) misattributes symbols | low | graph is *additive* enrichment, never the sole source; basename→path resolution skips ambiguous/absent files; extraction fallback covers the rest; `_SYM_FROM_GRAPH=0` to ignore entirely |
| **C/C++ function-def regex** miscredits | med | strict trailing-`{` + leading-type requirement; covered by tests; cappable; worst case = a few spurious low-IDF symbol tokens, bounded by the 24-weight cap |
| **Floor recalibration** (de-weighting S3 18→14 + adding S2) shifts what clears 50 | med | chosen so prose behavior is preserved (a lone content coincidence still < floor); validated by the deterministic bench on all 204 before deploy; `MIN_SCORE` env to retune |
| **Regression on the 78% non-code majority** | low (by design) | S2=0 when no symbols; S1 exact-credit unchanged (fallback is *additional* credit, monotonic ↑); only cross-cutting change is 3d/3c which are conservative + env-gated → bench gate must show **no per-segment regression** before live-deploy |
| **Latency spike on a pathological repo** | low | unchanged 1.5 s deadline short-circuits everything; fail-open exit 0 |
| **Fail-open contract** | — | `_symbol_index`/`_extract_symtoks` wrapped so any exception ⇒ `({},{})` ⇒ ranker degrades exactly to today's path+content scorer; top-level try/except → `sys.exit(0)` retained |

---

## 8. Drop-in & contract guarantees (explicit)

- **Same function signature** `_select_paths(root, prompt, budget, deadline, boosts) -> list[str]`;
  v2 only changes this function's body + adds private helpers. All callers (`_handle_user_prompt_submit`
  L1588, anaphora prepend, baseline fallback, render/persist/log) are untouched.
- **Same emit shape:** `_render_pack` (`SCOUT_HINT`/`EXACT_MATCH`), `_record_emission` JSONL row
  (`{ts,cwd,prompt_sha8,mode,n,paths}`), `_persist_predicted_paths`, `_dedup_should_emit` — all reused
  verbatim. The gate sees the identical `predicted_paths` contract (now just tighter/cleaner).
- **Fail-open everywhere:** every new code path degrades to the current ranker on error; with
  `WIZARD_GRAPHIFY_SCOUT_SYMBOLS=0` + `ADAPTIVE_K=0` + `DEDUP_MIRRORS=0` the output is **identical to
  today's hook** — i.e. the v2 is a strict superset, safe to ship behind flags and ramp.
- **Env-configurable:** every new behavior has an env knob with a documented default (§3a); UTF-8 I/O,
  Windows path normalization, and `py -3.14` invocation all preserved.

---

## 9. Recommended validation before live-deploy (for the orchestrator)

1. Run the deterministic bench (`_select_paths` OLD-import vs v2-import) over all 204 items; confirm
   **per-segment** deltas match §4 and **no segment regresses** P@8/hit@8.
2. Ablate: `SYMBOLS=0` (isolates 3c+3d), then `+SYMBOLS` (isolates S2), then `+PARTIAL_CREDIT`
   (isolates F3 fix) — attribute the gain to each lever; ship only the levers that test green.
3. Spot-check the 15 code free-text items by hand (the strategy's target) — verify the *defining* file
   now ranks #1–#3.
4. Deploy behind flags; ramp `SYMBOLS`/`ADAPTIVE_K` on after the bench confirms green.
