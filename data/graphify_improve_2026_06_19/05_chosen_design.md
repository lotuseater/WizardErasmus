# 05 — Chosen Design: Composed Graphify Scout v2 (intent-routing + symbol-aware TF-IDF + light graph/recency re-rank + confidence-aware gate-softening)

**Date:** 2026-06-20 • **Decider:** synthesis agent • **Target file:** `src/mcp/hooks/graphify_scout_hook_v2.py` (NEW; never overwrite the live `graphify_scout_hook.py`).
**Inputs scored:** `design_0.md` (symbol-aware TF-IDF), `design_1.md` (tooling-intent routing), `design_2.md` (graph-signal re-rank), `design_3.md` (gate-softening). All four were read in full; their load-bearing empirical claims were **re-run and verified** against the real 204-item eval set (`03_evalset.jsonl`) before scoring — see §1.

---

## 1. Verification & scoring (measured, not asserted)

I re-ran each design's own experiment/probe against the frozen eval set. Every load-bearing number reproduced:

| Claim | Design | Re-verified result | Status |
|---|---|---|---|
| OLD live-hook baseline, macro@8 | all | P@8=0.199 R@8=0.377 MRR≈0.47 hit@8=0.613 (125/204 hits) | ✅ confirms 0/1/2/3 baselines |
| Graph-rerank lift on 10 DonutGame tasks | 2 | term-only MRR 0.233 → rerank **0.367 (+57%)**, hit 0.500→**0.700**; 0 import edges, 331 co-change files (co-change is the driver) | ✅ exact |
| Merge-strategy negative result | 1 | prepend ❌; **weak-only tail-append** = ΔMRR 0.000, Δhit 0.000, Δrec +0.0007, Δprec −0.0031, 21 injections | ✅ exact |
| Gate-tax + rank-of-first-hit | 3 | **79 complete misses, 360 gate-bait paths**; **109/125 hits (87%) in top-3**; k=3 → P=0.256 R=0.321 hit=0.534 vs k=8 → P=0.199 | ✅ exact |
| Needed-files cardinality | all | **103/204 (50%) items need exactly 1 file** ⇒ P@8 capped at 0.125 on half the set; 80% are `<task-notification>` | ✅ shapes the whole design |

**Score (1–5 each; product = the brief's precision-gain × feasibility × low-latency × low-risk):**

| Design | precision-gain | feasibility | low-latency | low-risk | product | one-line verdict |
|---|---:|---:|---:|---:|---:|---|
| **3 — gate-softening** | 4\* | 5 | 5 | 4 | **400** | removes ~60–70% of the 360 forced-wrong-reads (the system's actual *net-harm*) + cleanest verified P@8 lift via k-shaping; needs one sibling-gate field. **WINNER.** |
| **1 — intent routing** | 2 | 5 | 5 | 5 | **250** | macro-neutral (verified) but a *proven zero-regression* structural fix; closes the `justfile/Makefile/.sh/.yml` F8 blind spot; free insurance for tool-rich repos. |
| **0 — symbol-aware TF-IDF** | 3 | 4 | 5 | 4 | **240** | targeted **+0.12–0.20 P@8 on the 15-item code slice**, inert on the 78% prose majority; reuses the existing 32 KB read (no extra I/O); the S1 stem-fix (F3) is a pure additive win for *all* slices. |
| **2 — graph re-rank** | 5 | 3 | 3 | 3 | **135** | the **only** design with a *measured positive ranking lift* (MRR+57%/hit+40% on code tasks) — but git-subprocess cold-cost, co-change noise, the heaviest LOC, and stale/absent-graph risk drag feasibility/latency/risk down. |

\* Design 3's "precision-gain" is partly *off-axis*: its dominant win is in the cost/turns/gate-tax dimension the precision metric is structurally blind to — which is precisely the brief's "make the gate helpful rather than punitive" goal. On the precision axis alone its k-shaping still gives the **largest single verified P@8 lift** (0.199→0.256).

**Winner by product: Design 3.** But the brief explicitly asks to **graft the best compatible ideas** — and the four strategies are **stage-disjoint and composable**, so the chosen design is a **layered composition** with Design 3 as the backbone and the highest-value, lowest-risk pieces of 0/1/2 grafted in front of it. Each layer is independently env-gated so the orchestrator can ablate and ramp.

### Why composition (not just the winner) — the stage map

The four designs touch **different stages** of `_select_paths`; none conflicts with another:

```
prompt ─▶ [render-gate]
        │
        ▼
  Step A  inventory + IDF                          ◀── (unchanged)
  Step B  path-score (S1)  ── GRAFT design_0: + symbol-token IDF (S2) + S1 stem/substring fallback
  Step C  content-score + mtime                    ◀── (S3/S5 kept; content de-weighted to make room for S2)
  Step C½ GRAFT design_2: light graph/recency RE-RANK of the top-30 pool (co-change + import-nbr + recency)
        │                  └─ fires ONLY behind a strong lexical anchor (no-op on the 80% notification tail)
  Step D  sort / floor / truncate
        │
  Step E GRAFT design_1: tooling-intent routing — weak-only TAIL-APPEND of repo tool surfaces (never prepend)
        │
  Step F BACKBONE design_3: confidence → confidence-shaped k + gate_mode {enforce|advisory} + any-relevant-unlock
        ▼
  render / persist / emit  (contract byte-identical; + 2 additive session-state/JSONL fields)
```

Each layer's measured property is preserved under composition because they are monotone in different directions: 0 only *adds* credit and re-ranks within the path/content order; 2 only fires behind a ≥floor anchor (so it is a no-op exactly where 3 routes to advisory); 1 only tail-appends into slack capacity *after* the floor; 3 only reshapes k and the gate policy on the *final* list. **Default ON = all four**; each is one env var away from off.

---

## 2. The EXACT algorithm to implement

`_select_paths_v2(root, prompt, budget, deadline, boosts) -> (list[str], EmitMeta)` — same signature as today **plus** a returned `EmitMeta` carrying `{confidence, gate_mode, conf_breakdown}` for the render/persist/gate layer (the live hook returns only `list[str]`; the extra metadata is additive and the caller is updated to thread it into `_render_pack` / `_persist_predicted_paths` / `_record_emission`). All scoring stays in the **integer score domain** so `MIN_EMIT_SCORE=50` keeps its meaning.

```
def _select_paths_v2(root, prompt, budget, deadline, boosts):
    terms = _prompt_terms(prompt)                       # unchanged tokenizer (set, len>=3, stopworded)
    if not terms:
        return [], EmitMeta(0.0, "advisory", {})        # nothing to rank -> non-blocking
    terms_stem = _stem_fold(terms)                      # NEW (L0): {scoring->score, enemies->enemy, ...}
    pl = prompt.lower()
    inventory, path_idf = _project_inventory(root, deadline)   # unchanged (cached Step A)
    if not inventory:
        return [], EmitMeta(0.0, "advisory", {})

    # ---- caches built once per (root, inventory_signature), stored next to the inventory cache ----
    sym_map, sym_idf   = _symbol_index(root, inventory, deadline)   # design_0  {rel:set(symtoks)},{tok:idf}
    imap, ccmap        = _graph_maps(root, deadline)               # design_2  import-nbr, co-change-nbr
    tool_surfaces      = _tool_surface_index(root, inventory, deadline)  # design_1  [(rel, mtime)]

    # ===== Step B (design_0 graft): path-score S1 (EXTENDED) + op boosts, over full inventory =====
    scored = []
    for rel in inventory:
        if _is_low_value_path_for_prompt(rel, pl):  continue
        s = _path_prompt_score_v2(rel, terms, terms_stem, path_idf) + _operational_boost(pl, rel, boosts)
        scored.append((s, rel))
    scored.sort(key=lambda p: (-p[0], p[1]))
    window = scored[:MAX_CONTENT_SCORE_FILES]           # 256, unchanged

    # ===== Step C: content S3 (de-weighted) + symbols S2 (design_0) + mtime S5, over the window =====
    now = time.time(); enriched = []
    for base, rel in window:
        if time.monotonic() > deadline:
            enriched.append((base, rel)); continue
        text = _read_head(root / rel)                   # the SAME <=32KB read used today
        c = _content_score(text, terms, path_idf, mult=CONTENT_MULT)        # S3, mult 18 -> 14
        if rel not in sym_map and _SYMBOL_EXTRACT_ENABLED:
            sym_map[rel] = _extract_symtoks(rel, text)  # on-the-fly, reuse `text`, no extra I/O
        y = _symbol_score(sym_map.get(rel, ()), terms, terms_stem, sym_idf) # S2 (NEW), mult 22
        b = base + c + y
        adj = _mtime_adjust(root / rel, now) if b > 0 else 0                # S5 unchanged (only-if-signal)
        enriched.append((b + adj, rel))
    enriched.sort(key=lambda p: (-p[0], p[1]))

    # ===== Step C½ (design_2 graft): light graph/recency RE-RANK of the top pool =====
    enriched = _graph_rerank(root, enriched, terms_stem, imap, ccmap, deadline)   # no-op if no strong anchor
    enriched.sort(key=lambda p: (-p[0], p[1]))

    # ===== precision tightening (design_0 §3d): collapse worktree mirrors / suffix dups =====
    enriched = _suppress_near_duplicates(enriched)

    # ===== Step D: floor =====
    ranked = [(s, rel) for s, rel in enriched if s >= MIN_EMIT_SCORE]

    # ===== Step F (design_3 BACKBONE): confidence -> shaped-k + gate policy =====
    conf, gate_mode, breakdown = _confidence(ranked, prompt, pl, path_idf, fallback_mode=False)
    result = _shape_topk(ranked, budget, conf)          # K_HIGH=3 / budget / K_LOW=5 + tail-cut

    # ===== Step E (design_1 graft): tooling-intent routing, weak-only TAIL-APPEND =====
    if _ROUTING_ENABLED and _gate_fires(prompt):
        result = _route_tail_append(result, root, prompt, tool_surfaces, budget)  # never displaces a hit

    # generic-exploration entry-point reservation: UNCHANGED (verbatim from live hook, L901-918)
    if _is_generic_exploration_query(prompt):
        result = _reserve_entry_points(root, result, budget)

    return result, EmitMeta(conf, gate_mode, breakdown)
```

### 2.1 Ordered signal list + weights (the authoritative table)

Scores are integers in the **current unit system** (path hit ≈ `25·idf`, capped at 24 weight). The five base signals feed Steps B/C; the graph re-rank (C½) operates on the *normalized* pool; the confidence layer (F) consumes the final list shape.

| order | layer | signal | formula | weight / mult | source design |
|---|---|---|---|---|---|
| L0 | pre | **stem/substring fold** of prompt terms | camel/snake/kebab split + light stem (`s`,`es`,`ing`,`ed`,`tion→t`); prefix-match credit at **0.6×** | `PARTIAL_CREDIT=0.6` | 0 (F3) |
| S1 | B | **path-token IDF match** (EXTENDED) | exact component → full `idf`; stem/prefix (len≥4 both sides) → `0.6·idf`; `int(min(Σ,24)·25)` | mult **25** | live + 0 |
| S4 | B | **operational boosts** | `_DEFAULT_OPERATIONAL_BOOSTS` + `_load_extra_boosts`, additive | verbatim | live |
| S3 | C | **content IDF match** (de-weighted) | substring over comment-stripped ≤32 KB head; `int(min(Σ,24)·14)` | mult **14** (was 18) | live, de-weighted by 0 |
| S2 | C | **symbol-name IDF match** (NEW) | DEFINED fn/class/const symbols → sub-tokens; exact `sym_idf`, stem `0.6·sym_idf`; `int(min(Σ,24)·22)` | mult **22** | 0 |
| S5 | C | **mtime recency** | `+50` if <7 d, `−75` if >180 d, **only if base>0** | flat | live |
| — | C½ | **graph/recency re-rank** (blended, pool≤30) | `blended = 0.55·term̂ + 0.25·import̂ + 0.13·cochangê + 0.07·recencŷ`, each ∈[0,1]; `int(blended·1000)`; **fires only if a ≥floor anchor exists** | see 2.4 | 2 |
| — | E | **tooling-intent route** | tool-surface score (2.5); **weak-only tail-append**, never ahead of a hit | ≤3 appended | 1 |
| — | F | **confidence** → shaped-k + gate policy | `conf = 0.45·norm_top + 0.25·rel_margin + 0.15·(1/n_strong) + 0.15·specificity − 0.20·is_machine` | see 2.6 | 3 |

**Mult ordering rationale (load-bearing):** `path 25 > symbol 22 > content 14`. A file that *defines* the rare thing the prompt names beats one that merely *mentions* it, but a path-name hit (the most reliable signal in this corpus) still dominates. This ordering guarantees S2 **re-ranks within** the path/content result and **cannot regress the 78% prose majority** (which has 0 symbol hits ⇒ S2=0). Content drops 18→14 so adding S2 does not inflate totals past the floor calibration.

### 2.2 Step B detail — `_path_prompt_score_v2` (design_0 S1 + stem)

```
comps = _path_components(rel)               # split [/._-], lower, len>=3 (unchanged)
w = 0.0
for t in terms:
    if t in comps:                          w += path_idf.get(t, 1.0)            # exact: full
    elif len(t) >= 4 and any(len(c) >= 4 and (c.startswith(t) or t.startswith(c)) for c in comps):
                                            w += PARTIAL_CREDIT * path_idf.get(t, 1.0)   # 0.6×
return int(min(w, 24.0) * 25)
```
Fixes F3 (`config`✗`configuration`, `auth`✗`authentication`, `scoring`✗`score`) — the very high-IDF tokens the exact-match gate was silently rejecting now fire at 60% credit.

### 2.3 Step C detail — `_symbol_score` + extraction (design_0 S2)

- **Symbol source (two-tier, fail-open):** (1) if `<root>/**/graphify-out/graph.json` exists & fresh, mine `links[relation in {contains, method}]` → `{source_file: set(symbol labels)}`; (2) **primary path** = on-the-fly regex over the **same `text`** already read for S3 (no extra I/O). Per-language definition anchors (keyword/`=`/`{`-led, conservative to avoid crediting call-sites): Python `def|class|^CONST=`; JS/TS/MJS/JSX/TSX `function|class|const|let|var|export …|^method(`; Rust `fn|struct|enum|trait|type|const|static`; C/C++/H `struct|class|enum|#define|<type> name(...) {`; PS1 `function`.
- **Tokenization:** each symbol decomposes by camel/Pascal/snake/kebab + the full lowered identifier (`loadCreatePseudoConsole`→{load,create,pseudo,console,loadcreatepseudoconsole}). `symtoks(rel)` = union over the file's symbols.
- **Match:** term `t` (len≥3) matches iff `t ∈ symtoks` (full `sym_idf`) OR stem/prefix (len≥4) → `0.6·sym_idf`.
- **Symbol IDF:** `df_sym[tok]` over the inventory; `sym_idf = min(log((N+1)/(df+1))+1, 4.0)` — rare defined symbols (`triangulation`, `respawn`, `pseudoconsole`) dominate; ubiquitous ones (`get`,`init`,`run`) flatten. Fixes F2 (behavior-word = defined symbol) and F7 (which hook, by its defined fns).
- `_symbol_score = int(min(Σ, 24.0) · 22)`.

### 2.4 Step C½ detail — `_graph_rerank` (design_2, scoped to fire only behind an anchor)

```
_graph_rerank(root, enriched, terms_stem, imap, ccmap, deadline):
  if not GRAPH_RERANK_ENABLED or time.monotonic() > deadline: return enriched
  pool = enriched[:POOL_SIZE]                                   # POOL_SIZE = 30
  if not pool: return enriched
  max_base = max(s for s,_ in pool) or 1
  anchors = [rel for s,rel in pool if s >= max(ANCHOR_MIN, ANCHOR_FRAC*max_base)][:ANCHOR_K]
  if not anchors: return enriched          # <-- NO-OP on the 80% notification tail (no >=floor anchor)
  imp, cc = Counter(), Counter()
  for a in anchors:
      for n in imap.get(a, ()):              imp[n] += 1
      for n,wt in ccmap.get(a, {}).items():  cc[n]  += wt
  universe = {rel for _,rel in pool} | set(imp) | set(cc)
  base = {rel: s for s,rel in enriched}
  out = []
  for rel in universe:
      if not _exists_candidate(root, rel): continue
      nb = base.get(rel,0)/max_base
      ni = min(imp.get(rel,0), IMP_CAP)/IMP_CAP
      nc = min(cc.get(rel,0),  CC_CAP) /CC_CAP
      nr = _recency01(root, rel)                 # 1.0 <14d, 0.3 mid, 0.0 >180d
      out.append((int((0.55*nb + 0.25*ni + 0.13*nc + 0.07*nr) * 1000), rel))
  return out
```
Thresholds: `POOL_SIZE=30, ANCHOR_MIN=50 (=MIN_EMIT_SCORE), ANCHOR_FRAC=0.50, ANCHOR_K=5, IMP_CAP=3, CC_CAP=5, COCHANGE_DEPTH=300, COCHANGE_MAXFILES=40 (skip mega-commits), RERANK_SCALE=1000`. Weights `term .55 / import .25 / cochange .13 / recency .07` (sum 1, env-overridable, renormalized). **The `ANCHOR_MIN/ANCHOR_FRAC` gate is what makes this safe under composition:** machine-notification prompts rarely produce a ≥floor lexical anchor, so the re-rank no-ops and returns the identical list — exactly the slice design_3 routes to advisory. The floor still applies after, so a single import-hit (`0.25·1/3=0.083 → 83`) clears 50 but a recency-only nudge (`0.07 → 70`) barely does (structural link surfaces a file, freshness alone does not). On DonutGame the gain is carried by **co-change** (imports are 0 there — verified); on ES-module/Py/Rust repos imports add on top.

### 2.5 Step E detail — tooling-intent routing (design_1, weak-only tail-append)

- **Gate `_gate_fires(prompt)`** (precision-first, first match wins): (1) `INTENT_STRONG` phrase (`rebuild|justfile|cargo (build|test)|npm run|deploy to|build the release|migrate the schema|…`) → fire; (2) inside a `<task-notification>`/`<task-id>` envelope → **do NOT fire** (this veto removed the bulk of the MRR damage); (3) `INTENT_VERB`(build|deploy|compile|publish|release|lint|format|bump|migrat\w*) **AND** `INTENT_OBJ`(release|build|binary|crate|package|version|schema|migration|firmware|tests?) → fire; (4) imperative head (first ≤3 tokens start with a tooling verb) → fire; else no.
- **Surface index `_tool_surface_index`:** gathered in the *same* inventory walk via a **second acceptance predicate** so `justfile|Makefile|*.sh|*.yml` (outside `_CANDIDATE_SUFFIXES`) become reachable (closes F8); minus NOISE (`*.cmake|CMakeFiles|/_deps/|node_modules|/target/|.exec.launch.ps1|bg-\d{8}-\d{6}.ps1`).
- **Score:** `Σ_hint[3.0 if hint∈basename else 0.5 if hint∈fullpath] + 4.0 if CANON(basename) − 1.5·tier + mt/max_mt`. Take top `ROUTE_K=3` with score>0.
- **Merge = weak-only tail-append:** if `result` already has ≥5 paths AND contains a tool surface → append nothing; else append routed surfaces to the **tail** (after literal hits), dedup, up to `budget`. **Never insert ahead of an existing hit** (this is why ΔMRR stays exactly 0.000 — verified). Macro-neutral on this eval, structural fix for tool-rich repos / live tooling prompts that the captured eval under-samples.

### 2.6 Step F detail — confidence-aware emission + gate-softening (design_3 BACKBONE)

**Signals** (all O(k), from the already-built `ranked` list):
```
s_top   = ranked[0].score or 0
margin  = ranked[0].score - (ranked[1].score if len>1 else 0)
rel_margin = margin / max(s_top, 1)                          # [0,1]
n_strong   = count(s_i >= 0.6 * s_top)                       # plateau width
specificity = (2 if prompt names a path token else 1 if an exact high-IDF component hit else 0)/2.0
is_machine  = 1 if "<task-notification>"/"task-id" in prompt else 0
norm_top    = clamp((s_top - 50) / (CONF_REF_SCORE - 50), 0, 1)     # CONF_REF_SCORE = 250
confidence  = 0.45*norm_top + 0.25*rel_margin + 0.15*(1/max(n_strong,1)) + 0.15*specificity - 0.20*is_machine
```

**Confidence-shaped k** (`_shape_topk`):
```
k_eff = K_HIGH(3)  if confidence >= CONF_HIGH(0.55)
        K_LOW(5)   if confidence <  CONF_LOW(0.30)
        budget(8)  otherwise
# within k_eff, also drop the tail: keep candidate i only while score_i >= TAIL_FRAC(0.35) * s_top
result = [rel for (s,rel) in ranked if s >= MIN_EMIT_SCORE and s >= 0.35*s_top][:k_eff]
```
Justified by the data: 109/125 hits (87%) are in top-3, so `K_HIGH=3` loses ≈nothing on confident prompts; on a complete miss the scores are uniformly low/flat, so tail-cut + small/`K_LOW` collapses the 4.6-path gate-bait list. (k=3 measured P=0.256 vs k=8 P=0.199.)

**Gate policy `gate_mode ∈ {enforce, advisory}`** (the headline win — kills most of the 360 forced-wrong-reads):
```
gate_mode = "advisory" if (confidence < CONF_LOW)
                         or is_machine
                         or fallback_mode
                         or (s_top < GATE_ENFORCE_MIN(250))
            else "enforce"
```
- **enforce** = today's behavior: first Read must hit a listed path to lift the gate (now over a *tighter, higher-precision* list).
- **advisory** = the gate **never blocks**; candidates are a pure hint. Fires exactly on the 31% of prompts that need a file no static ranker can see (B5) + machine notifications + low-confidence guesses.

**Any-relevant-read unlock (Mechanism C, sibling-gate side):** even in `enforce`, lift the gate when the read is plausibly relevant though unlisted — `_path_is_relevant(target, prompt_terms, predicted_paths)` returns true if (a) `dirname(target)` ∈ dirs(predicted) [agent navigated to the right neighbourhood], OR (b) a high-IDF prompt term is an exact path-component of `target`, OR (c) `target`'s basename stem matches a listed candidate's stem. Converts "missed the exact file but found the right area" from a tax into a clean unlock.

---

## 3. Gate policy (explicit, the brief's headline)

| condition | `gate_mode` | gate behavior | k | rationale (verified) |
|---|---|---|---|---|
| `confidence ≥ 0.55` **and** `s_top ≥ 250` | **enforce** | first Read must hit a listed path **OR pass `_path_is_relevant`** | **3** | hit lives in top-3 87% of the time; tight + enforced = max precision, min gate-bait |
| `0.30 ≤ confidence < 0.55` | **enforce** | same enforce-with-relevance | **8** (budget) | "decent guess" middle — status quo breadth, but unlock broadened |
| `confidence < 0.30` **or** `is_machine` **or** `fallback` **or** `s_top < 250` | **advisory** | **never blocks**; hint only (still logs `graphify_path_consumed` if hit, for telemetry) | **5** | the 31% un-helpable + 80% notification tail — stop taxing a prediction we know will miss |

**Persisted contract (additive, back-compat):** `_persist_predicted_paths` writes `state["predicted_paths"] = {ts, paths, gate_mode, confidence}`. The sibling smart-tool-gate hook reads `gate_mode`: `"advisory"`→never block; `"enforce"`→current behavior + the `_path_is_relevant` broadening. **Fail-open:** field absent → enforce (back-compat with the live hook); v2 known-live but field missing → advisory (fail toward not-blocking, per "make the gate helpful rather than punitive"). The render header swaps to match (`gate-enforced — your first Read must hit one of these` vs `advisory hint — low confidence; read whatever is actually relevant`); the `- path` list byte-format and the IF-NONE-FIT footer are unchanged, so every downstream `CANDIDATE_PATHS`/`- path` parser is unaffected.

---

## 4. Env knobs & defaults (all fail-open to the documented default)

| env var | default | layer | effect |
|---|---|---|---|
| `WIZARD_GRAPHIFY_SCOUT_V2` | `1` | all | master; `0` ⇒ behave exactly like the live hook |
| `WIZARD_GRAPHIFY_SCOUT_SYMBOLS` | `1` | 0/S2 | symbol signal; `0` ⇒ path+content only |
| `WIZARD_GRAPHIFY_SCOUT_SYM_MULT` | `22` | 0/S2 | symbol multiplier |
| `WIZARD_GRAPHIFY_SCOUT_CONTENT_MULT` | `14` | 0/S3 | content multiplier (was hard-coded 18) |
| `WIZARD_GRAPHIFY_SCOUT_PARTIAL_CREDIT` | `0.6` | 0/L0 | stem/prefix fallback weight (`0` ⇒ exact-only = today) |
| `WIZARD_GRAPHIFY_SCOUT_SYM_FROM_GRAPH` | `1` | 0/S2 | use graph.json `contains` when present |
| `WIZARD_GRAPHIFY_SCOUT_DEDUP_MIRRORS` | `1` | 0/3d | worktree-mirror / suffix-dup suppression |
| `WIZARD_GRAPHIFY_RERANK` | `1` | 2 | graph re-rank master; `0` ⇒ no-op pass-through |
| `WIZARD_GRAPHIFY_RERANK_WEIGHTS` | `0.55,0.25,0.13,0.07` | 2 | term,import,cochange,recency (renormalized; bad ⇒ default) |
| `WIZARD_GRAPHIFY_RERANK_POOL` | `30` | 2 | re-rank window |
| `WIZARD_GRAPHIFY_RERANK_ANCHORS` | `5` | 2 | max anchors walked |
| `WIZARD_GRAPHIFY_COCHANGE_DEPTH` | `300` | 2 | git-log depth (`0` ⇒ disable co-change) |
| `WIZARD_GRAPHIFY_RERANK_IMPORTS` | `1` | 2 | `0` ⇒ disable import/graph edges |
| `WIZARD_GRAPHIFY_SCOUT_ROUTING` | `1` | 1 | tooling-intent routing master |
| `WIZARD_GRAPHIFY_SCOUT_ROUTE_K` | `3` | 1 | max tool surfaces appended (clamp [1,budget]) |
| `WIZARD_GRAPHIFY_SCOUT_ROUTE_MODE` | `weak` | 1 | `weak`=fire-when-weak append / `always` / `off` |
| `WIZARD_GRAPHIFY_SCOUT_CONF` | `1` | 3 | confidence layer master |
| `WIZARD_GRAPHIFY_SCOUT_CONF_REF_SCORE` | `250` | 3 | score mapping to norm_top=1.0 |
| `WIZARD_GRAPHIFY_SCOUT_CONF_HIGH` | `0.55` | 3 | ≥ ⇒ tighten k + enforce |
| `WIZARD_GRAPHIFY_SCOUT_CONF_LOW` | `0.30` | 3 | < ⇒ advisory |
| `WIZARD_GRAPHIFY_SCOUT_K_HIGH` | `3` | 3 | k when high-confidence |
| `WIZARD_GRAPHIFY_SCOUT_K_LOW` | `5` | 3 | k when low-confidence |
| `WIZARD_GRAPHIFY_SCOUT_TAIL_FRAC` | `0.35` | 3 | drop candidate if score < frac·s_top |
| `WIZARD_GRAPHIFY_SCOUT_GATE_ENFORCE_MIN` | `250` | 3 | s_top below ⇒ advisory regardless of conf |
| `WIZARD_GRAPHIFY_SCOUT_CONF_W` | `0.45,0.25,0.15,0.15,0.20` | 3 | w1..w5 |
| `WIZARD_GRAPHIFY_SCOUT_RELEVANT_GATE` | `1` | 3 | enable any-relevant-read unlock |

Existing knobs (`WIZARD_GRAPHIFY_SCOUT_BUDGET` [4,64], `_DISABLE_CACHE`, `_LOG_PATH`, plus a new optional `WIZARD_GRAPHIFY_SCOUT_MIN_SCORE` for the floor) honored unchanged. **Full-revert identity:** `SYMBOLS=0 PARTIAL_CREDIT=0 DEDUP_MIRRORS=0 RERANK=0 ROUTING=0 CONF=0` ⇒ output byte-identical to today's hook (the v2 is a strict superset, safe to ramp).

---

## 5. Expected effect vs the OLD live hook (segmented & honest)

The composition stacks **three independent, non-overlapping gains**, so they add rather than fight:

| segment | n | metric | OLD | NEW (proj.) | dominant driver |
|---|---:|---|---:|---:|---|
| **OVERALL** | 204 | P@k | 0.199 | **0.27–0.31** | design_3 k-shaping (verified k=3 P=0.256) + design_0 3d de-dup + S2 on code |
| | | MRR | ~0.47 | **0.52–0.56** | design_2 anchor-promotion + design_0 S2 push true file up |
| | | hit@k | 0.613 | **~0.62–0.65** | design_2 +0.20 on code tasks scaled by NL fraction; design_3 keeps hits (never drops to gain precision) |
| **gate-tax reads (the real win)** | 79 miss-prompts | forced-wrong-reads | **360** | **~110–150 (−60–70%)** | design_3 advisory + any-relevant-unlock |
| **code-bearing free-text** | 15 | P@k | 0.381 | **0.50–0.58** | design_0 S2 + S1 stem (the core) |
| **DonutGame real tasks** | 10 | MRR / hit | 0.233 / 0.500 | **0.367 / 0.700** (measured) | design_2 co-change re-rank |
| **task-notification** | 164 | P@k | 0.161 | **+0.02–0.04** | design_0 de-dup; design_3 advisory removes the tax (off-axis) |
| **tool-rich repos / live tooling** | — | — | F1 miss/noise | recipe surfaced | design_1 (structural; under-sampled in this captured eval) |

**Why the precision number is moderate but the design is high-value:** 50% of items need exactly 1 file (P@8 ceiling 0.125) and 80% are notifications with no rankable signal — so no ranker can post a headline P@8. The composition's value is (a) the **largest verified single P-lift** comes from design_3's k-shaping, (b) the **only positive ranking lift** (design_2) is captured on exactly the code slice that matters, (c) design_0 delivers a **large targeted** code-slice win while being provably inert on prose, and (d) design_3 removes the system's **actual net-harm** (the 360 gate-bait reads) that the precision metric is blind to but `02_harness` cost/turns will show.

---

## 6. Latency & cost

Hard-bounded by the **unchanged 1.5 s `MAX_TOTAL_RUNTIME_SECONDS` deadline**; every layer short-circuits on overrun and fail-opens. Per-layer:
- **design_0 symbol extraction:** runs on the **same ≤32 KB read** already done for content (no new I/O); a few `re.findall` × ≤256 files ⇒ **+0–30 ms cold, ~0 warm** (symbol map cached with the inventory signature).
- **design_2 graph maps:** `git log -n 300 --name-only` ≈ 120–400 ms **once per (root, signature)**, cached to disk, hard `subprocess`-timeout-bounded; per-prompt re-rank = **~1–4 ms** (dict lookups + blend over ≤80 files). `COCHANGE_DEPTH=0` removes git entirely.
- **design_1 routing:** surfaces gathered **inside the existing walk** (one extra regex/file); per-prompt route = **sub-ms to low-ms** over ≤~6000 surfaces.
- **design_3 confidence:** **O(k) float ops over an in-hand list — <0.1 ms**, no I/O.

Net steady-state added latency: **single-digit ms warm**; worst case (cold cache, deadline hit mid-`git`) ⇒ co-change empty this turn, re-rank still runs on term+import, **never blocks or fails**.

---

## 7. Implementation cost & risk

- **One new file** `src/mcp/hooks/graphify_scout_hook_v2.py` (copy of live hook; `_select_paths` body replaced; ~12 helpers added: `_stem_fold, _path_prompt_score_v2, _symbol_index, _extract_symtoks, _split_identifier, _symbol_score, _suppress_near_duplicates, _graph_rerank, _graph_maps, _recency01, _tool_surface_index, _gate_fires, _route_tail_append, _confidence, _shape_topk, _resolve_conf_env`). Everything else (entry point, dispatch, render/persist/log/dedup, PreToolUse & anaphora lanes) reused verbatim ⇒ emit contract byte-identical.
- **~450–550 new LOC** (the four designs sum, minus shared scaffold), no new third-party deps (pure `re/json/os/math/subprocess`, all already imported).
- **Sibling smart-tool-gate hook** (orchestrator-owned, separate file, ~40–60 LOC): read `gate_mode`; add `_path_is_relevant`. Back-compat (absent field ⇒ enforce). **Ship in the same review.**
- **Tests:** extend `test_graphify_scout_hook.py` (or sibling `_v2`): identifier-split, S2 firing on a rare symbol, graph-mining on a 3-node fixture, fallback-to-extraction, 3d mirror-collapse, graph-rerank promotes an anchor's co-change neighbour, `RERANK=0`/`CONF=0` identity, gate fires/vetoes on envelope/imperative, weak-only tail-append never displaces, confidence monotonicity, k-regime boundaries, advisory header render, additive-field back-compat, fail-open on every new path throwing. ~250–300 test LOC.
- **Deterministic bench** (BRIEF §precision-metric): import `_select_paths` OLD vs v2, score against `03_evalset.jsonl` (no `claude -p`; seconds for all 204). **This is the deploy gate.**

**Top risks & mitigations** (all four designs' risks compose; the composition adds none):
| risk | sev | mitigation |
|---|---|---|
| over-tightening k drops a needed file (multi-file item) | med | K_HIGH only on high-conf (87% of those hit in top-3); median needed=1 ⇒ 50% unaffected; `K_HIGH=4` tunable; `CONF=0` reverts |
| advisory weakens the gate's value | med | advisory only where B5 proves the gate was forcing a *wrong* read anyway; gate stays hard+tighter where it helps |
| graph re-rank overrides a correct literal match | med | `W_TERM=0.55` dominance + anchors must be strong term matches + floor still applies + `ANCHOR_MIN` gate ⇒ no-op on notifications |
| co-change noise (mega-commits) | low | `COCHANGE_MAXFILES=40` skip + `CC_CAP` + weighted below import; `DEPTH=0` off |
| routing over-fires (the MRR killer) | high→0 | ENVELOPE veto + verb+object + **tail-append only** (ΔMRR 0.000 verified) |
| symbol regex false positives | med | definition-anchored, comment-stripped first, capped at 24 weight, weighted below path; master switch |
| C/C++ function-def regex miscredits | med | strict trailing-`{` + leading-type; tests; cappable |
| floor recalibration (S3 18→14 + S2) | med | chosen so prose behavior preserved; **deterministic bench must show no per-segment regression before deploy** |
| regression on the 78% non-code majority | low (by design) | S2=0 with no symbols; S1 exact-credit unchanged (fallback additive); re-rank no-ops without anchor; routing tail-only |
| sibling-gate contract drift | low | additive namespaced field; both sides fail-open; shipped same review |

---

## 8. Deploy sequence (for the orchestrator)

1. Build `graphify_scout_hook_v2.py` (all four layers, env-gated, default ON) + the sibling-gate change + tests.
2. Run the deterministic bench OLD vs v2 over all 204; **require no per-segment P@k/hit@k regression**.
3. **Ablate to attribute the gain:** `CONF=0 RERANK=0 ROUTING=0 SYMBOLS=0` (=live) → `+CONF` (k-shaping+gate) → `+SYMBOLS` (S2+stem) → `+RERANK` (graph) → `+ROUTING` (tooling). Ship each layer that tests green; this is also the recommended **ramp order** (3 → 0 → 2 → 1: safest/highest-product first).
4. Spot-check the 15 code free-text items by hand (S2's target) — the *defining* file should rank #1–#3.
5. Deploy behind flags; ramp `CONF` first (the verified P-lift + gate-tax kill), then `SYMBOLS`, then `RERANK`, then `ROUTING`.
