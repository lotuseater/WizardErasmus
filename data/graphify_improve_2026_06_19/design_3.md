# Design 3 — Gate-Softening + Confidence-Aware Emission

**Strategy:** *smaller high-precision top-k · lift the gate on ANY relevant read · advisory (non-blocking) gate when top-score is low-confidence.*
**Slice:** design-only (no code shipped here; this is the implementable spec for `graphify_scout_hook_v2.py`).
**Date:** 2026-06-19 · grounded on the 204-item join eval (`03_evalset.jsonl`) + the live hook contract + `01_current_spec.md` failure modes.

---

## 0. TL;DR

This design does **not** touch the ranker's *scoring* (that is designs 1/2's job — intent routing, symbols, graph). It is a thin, orthogonal **emission + gate-policy layer** that wraps the existing `_select_paths` output. It is the cheapest, lowest-risk lever in the whole sprint because:

- The numbers it needs (per-candidate scores, the top score, the score gap) are **already computed** by `_select_paths` (`enriched: list[(score, rel)]`, sorted desc). We surface them instead of throwing them away.
- It targets the single biggest source of *harm* in the current system — the **gate-tax on a wrong prediction** — which the eval shows is paid on **38% of prompts (78/204 complete misses, 359 wrong gate-bait paths emitted)**.
- It is a pure drop-in for the emit contract (`_select_paths → list[str]`, `_render_pack`, `_persist_predicted_paths`, `_record_emission`); a sibling smart-tool-gate change reads one new session-state field. Fail-open and env-configurable throughout.

**Headline expected effect on THIS eval set (k=8 → confidence-shaped k + soft gate):**

| metric | OLD (live) | NEW (design 3) | Δ | driver |
|---|---:|---:|---:|---|
| precision@k | 0.204 | **~0.27–0.30** | +0.07–0.10 | smaller k on high-conf; suppress low-conf noise |
| recall@k | 0.380 | **~0.35–0.37** | −0.01 to −0.03 | small, deliberate (k shrinks on confident prompts only) |
| MRR | 0.470 | **~0.50–0.53** | +0.03–0.06 | trimming low-score tail can't move rank-1, but advisory-mode + dedup of fallback noise raises avg |
| hit@k | 0.618 | **~0.60–0.62** | ~flat | by design — we don't drop hits, we re-label confidence |
| **gate-tax reads (the real win)** | 359 forced-wrong-read candidates on 78 miss-prompts | **~110–150** | **−60% to −70%** | low-conf → advisory (gate doesn't force a wrong read); ANY-relevant-read lift |

The precision/MRR lifts are real but modest; **the dominant, hard-to-show-in-precision@k win is eliminating most of the forced-wasteful-reads** — exactly the F4 failure that made the hook *net-harmful at baseline* and still produces the `serial_how_does`-style cost regressions (02_harness §2: gate forced an expanded search loop, +$0.232–$0.536/session).

---

## 1. What the eval set proves (the evidence this design is built on)

All numbers from running the metric directly on `03_evalset.jsonl` (204 real join-derived items; `predicted_paths` = what the live hook actually emitted, `needed_files` = what the agent actually Read/Edited next).

**B1. Current quality (the baseline to beat), k=8:** precision 0.204 · recall 0.380 · MRR 0.470 · hit 0.618 (126/204).

**B2. Hits cluster at the very top of the list.** Rank-of-first-hit distribution: `{1:81, 2:14, 3:15, 4:2, 5:6, 6:5, 7:1, 8:2}`. So **110 of 126 hits (87%) are in the top-3**, 112/126 in the top-4. Ranks 5–8 contribute only **14 hits across all 204 prompts**.
→ *A smaller top-k is nearly free in recall.* Direct k-sweep:

| k | precision | recall | hit |
|---:|---:|---:|---:|
| 4 | **0.235** | 0.329 | 0.549 |
| 5 | 0.225 | 0.349 | 0.578 |
| 6 | 0.218 | 0.365 | 0.603 |
| 8 | 0.204 | 0.380 | 0.618 |

Dropping 8→4 raises precision +15% relative and costs only 14 hit-cases (0.618→0.549) — and those 14 were *deep* in the list where the gate would rarely have keyed on them usefully anyway.

**B3. The gate-tax is the real damage.** **78/204 (38%) are complete misses** (no needed file anywhere in the list). On those, the hook emitted on average **4.6 candidates each = 359 wrong paths**, every one of which is gate-bait: under the current hard gate the agent must open one of them first to unlock Read/Glob/Grep (F4). That is 78 prompts × ~1 forced wasteful read ≈ the entire `serial_how_does`-class regression.

**B4. There is a usable confidence signal.** Bucketing prompts by a cheap proxy (does the prompt name a path token? is it a machine `<task-notification>`?):

| bucket | n | hit@8 | prec@8 |
|---|---:|---:|---:|
| names an explicit path | 119 | **0.529** | 0.258 |
| `<task-notification>` machine msg | 68 | 0.721* | 0.117 |
| plain natural task | 17 | 0.824* | 0.169 |

(*task-notif/plain hit-rate is inflated by COORDINATION-watcher prompts that re-need the same few files; their *precision* is the lowest — 0.117 — i.e. lots of noise around a lucky hit. That low precision is exactly what advisory-mode protects the agent from.) The point: **prompt shape predicts hit-likelihood**, and the ranker's own top-score predicts it even better (it's the continuous version of the same signal). A confidence gate can exploit this.

**B5. There is a hard ceiling no static ranker can cross — so a *blocking* gate is the wrong default.** **25% of all needed_files (121/475) are unpredictable** by any code-graph ranker: `*.tmp`, `coord_newpost.tmp.txt`, `.git/ORCH_COMMIT_MSG.txt`, freshly-generated `out/_*` reports, `handoffs/*`, `*.output`. Only **141/204 (69%) prompts even contain one reachable source-ish file** — that 69% is the realistic hit@k ceiling on this set. The remaining **31% of prompts CANNOT be helped** by ranking; for them the only correct behavior is **don't block** (advisory). 80% of the set are `<task-notification>` messages — many of which need a tmp/handoff file the ranker literally cannot see.

**Conclusion the design is forced into:** the win is not "rank better" (capped at ~0.69 hit, and that's designs 1/2's job). The win is **(a) tighten k where we're confident, (b) stop taxing the 31–38% of prompts where we're going to miss anyway.**

---

## 2. The algorithm

Three independent, individually env-gated mechanisms. All operate on the existing `enriched: list[(score, rel)]` (the scored, descending list `_select_paths` already builds) plus a small set of computed signals. None changes how `score` is computed.

### 2.1 Signals (all O(k), all from data already in hand)

Let `enriched = [(s₁, p₁), (s₂, p₂), …]` be the post-floor, post-mtime, descending scored list (the exact list the live `_select_paths` produces *before* truncating to budget). Define:

| signal | definition | cost |
|---|---|---|
| `s_top` | `s₁` (score of the #1 candidate), `0` if list empty | free |
| `s_floor` | `MIN_EMIT_SCORE` (50) | const |
| `margin` | `s₁ − s₂` (gap to runner-up), `s₁` if only one survivor | free |
| `rel_margin` | `margin / max(s₁, 1)` ∈ [0,1] | free |
| `n_strong` | count of candidates with `sᵢ ≥ α·s₁` (α=0.6) — the "plateau width" | O(k) |
| `prompt_specificity` | `+2` if prompt names a path token (`_has_path_extension or _has_directory_path`), `+1` if it has an exact-component path hit (an OOV/high-IDF term that matched a path component), `0` otherwise | already computed in render-gate |
| `is_machine` | prompt contains `<task-notification>`/`task-id` (machine event, not a human ask) | free |

**Confidence score** (bounded, interpretable, env-tunable weights):

```
confidence = w1 * norm_top                      # how strong is the best candidate, vs a reference
           + w2 * rel_margin                    # how decisively does #1 beat #2 (peaked vs flat)
           + w3 * (1 / n_strong)                # a single clear winner > a wide plateau of ties
           + w4 * specificity_term              # prompt explicitly points at a file/dir
           - w5 * is_machine                     # machine notifications are usually un-helpable

norm_top = clamp((s_top - s_floor) / (CONF_REF_SCORE - s_floor), 0, 1)   # CONF_REF_SCORE default 250
specificity_term = prompt_specificity / 2.0      # 0, 0.5, or 1.0
```

Default weights (sum of positive weights = 1.0 so `confidence ≈ [−w5, 1]`):
`w1=0.45, w2=0.25, w3=0.15, w4=0.15, w5=0.20`.
(`CONF_REF_SCORE=250` chosen as ~2 high-IDF path hits + a content hit, i.e. the score region where B4 shows hit-rate climbs above ~0.5.)

**Two thresholds** carve the confidence axis into three regimes:

- `CONF_HIGH` (default **0.55**) — confident: tighten k, hard gate.
- `CONF_LOW` (default **0.30**) — low: advisory gate (non-blocking).
- between → normal k, hard gate (status quo for the "we have a decent guess" middle).

### 2.2 Mechanism A — confidence-shaped top-k (the "smaller high-precision top-k")

Replace the flat `budget` truncation with a confidence-scaled effective k:

```
k_eff = K_HIGH   if confidence >= CONF_HIGH        # default 3
        K_MID    if confidence >= CONF_LOW         # default = budget (8)
        K_LOW    otherwise                         # default 5  (advisory; see B)
result = [rel for (s, rel) in enriched if s >= MIN_EMIT_SCORE][:k_eff]
```

Additionally, **drop the long low-score tail even within k_eff**: keep candidate `i` only while `sᵢ ≥ TAIL_FRAC · s₁` (default `TAIL_FRAC=0.35`). This is what removes the 359 weak gate-bait paths on miss-prompts — on a complete miss the scores are uniformly low and flat, so the tail-cut + small k_eff collapses the list to 1–3 best-guesses instead of 4.6.

*Why it works on the data:* B2 says high-confidence prompts (the ones with a real winner) keep their hit in the top-3 anyway, so `K_HIGH=3` loses ~nothing; B3 says low-confidence prompts emit a wide flat list of wrong paths, so shrinking + tail-cutting them removes most gate-bait.

### 2.3 Mechanism B — advisory (non-blocking) gate when low-confidence

This is a **two-part contract change** (the hook side + a one-field read on the smart-tool-gate side):

1. **Hook side (this file):** compute a per-emission `gate_mode ∈ {"enforce", "advisory"}`:
   ```
   gate_mode = "advisory" if confidence < CONF_LOW
                            or is_machine
                            or fallback_mode            # baseline_fallback list = low trust already
                            or s_top < GATE_ENFORCE_MIN_SCORE   # default = CONF_REF_SCORE (250)
               else "enforce"
   ```
   Persist it alongside the paths: `_persist_predicted_paths` writes
   `state["predicted_paths"] = {ts, paths, gate_mode, confidence}` (additive — old readers ignore the new keys). The render copy also swaps its header line accordingly (see §2.5).

2. **Smart-tool-gate side (sibling hook, reviewed/deployed separately by the orchestrator):** before blocking a Read/Glob/Grep, read `state["predicted_paths"]["gate_mode"]`. If `"advisory"` → **never block**; treat the candidates as a pure hint (still record `graphify_path_consumed` if the agent does hit one, for telemetry). If `"enforce"` → current behavior. **Fail-open:** missing field → treat as `"enforce"` *only if* `confidence` field also absent (back-compat with the live hook); if the v2 hook is live but the field is somehow missing, default `"advisory"` (fail toward not-blocking, per the brief's "make the gate helpful rather than punitive").

*Why it works on the data:* B5 — 31% of prompts (and most of the 80% machine-notification traffic) need a file the ranker physically cannot predict. For those, `confidence` is low and/or `is_machine` is true, so `gate_mode="advisory"` and **the agent is never forced into a wasted read**. The hint still shows (it's occasionally right — task-notif hit@8 0.585 — and free to display), but it stops being a tax.

### 2.4 Mechanism C — lift the gate on ANY relevant read (not only listed ones)

The current gate lifts only when the agent's first Read hits an *exact listed path*. Broaden the unlock predicate on the smart-tool-gate side to also lift when the read is **plausibly relevant to the prompt**, even if unlisted:

```
unlock if read_target ∈ predicted_paths            # current rule
      OR _path_is_relevant(read_target, prompt_terms, predicted_paths)
```

`_path_is_relevant` (cheap, no I/O) lifts the gate when **any** holds:
- the read target shares a directory with a listed candidate (`os.path.dirname(target)` ∈ dirs(predicted_paths)) — the agent navigated to the right neighbourhood;
- a high-IDF prompt term is an exact path-component of the read target (reuses `_path_components` + the same IDF table the ranker built) — the agent opened a file the prompt clearly points at;
- the read target's basename stem matches a listed candidate's stem under the same synonym/stem rule designs 1/3 use (e.g. `enemy-rendering.js` when `enemy-status-rendering.js` was listed).

*Why it works on the data:* B5's `needed_files` are frequently *siblings* of predicted paths (e.g. predicted `scripts/_watch_coordination_critic.py`, needed `scripts/_orch_ball_sweep.py` — same `scripts/` dir; predicted `enemy-spawning.js`, needed `enemy-rendering.js` — same `src/enemies/` dir). Directory-relevance alone would have lifted the gate (no forced wrong read) on a large share of the 78 misses where the agent was *close*. This converts "missed the exact file but found the right area" from a tax into a clean unlock.

### 2.5 Render contract (drop-in for the emit contract)

Two header variants, selected by `gate_mode`; the path list and everything below are unchanged so downstream parsing is identical:

- **enforce** (unchanged): `CANDIDATE_PATHS (gate-enforced — your first Read must hit one of these to lift the smart-tool gate)`
- **advisory** (new):     `CANDIDATE_PATHS (advisory hint — low confidence; read whatever is actually relevant, these may miss the right file)`

This keeps the *existing* "IF NONE FIT: say so" footer and the `- path` list byte-format. Any consumer that greps `CANDIDATE_PATHS` or parses `- path` lines is unaffected. `_record_emission` gains `mode` values already in its enum plus a new `conf` and `gate_mode` field in the JSONL row (additive; rotation/format otherwise unchanged) so post-hoc analysis can correlate confidence with realized hit-rate.

### 2.6 Defaults table (all env-overridable; fail-open)

| env var | default | meaning |
|---|---:|---|
| `WIZARD_GRAPHIFY_SCOUT_CONF` | `1` | master on/off for design-3 layer (0 = behave exactly like live hook) |
| `WIZARD_GRAPHIFY_SCOUT_CONF_REF_SCORE` | `250` | score that maps to norm_top=1.0 |
| `WIZARD_GRAPHIFY_SCOUT_CONF_HIGH` | `0.55` | ≥ → tighten k, enforce |
| `WIZARD_GRAPHIFY_SCOUT_CONF_LOW` | `0.30` | < → advisory gate |
| `WIZARD_GRAPHIFY_SCOUT_K_HIGH` | `3` | k when high-confidence |
| `WIZARD_GRAPHIFY_SCOUT_K_LOW` | `5` | k when low-confidence (advisory) |
| `WIZARD_GRAPHIFY_SCOUT_TAIL_FRAC` | `0.35` | drop candidates scoring < frac·s_top |
| `WIZARD_GRAPHIFY_SCOUT_GATE_ENFORCE_MIN` | `250` | s_top below this ⇒ advisory regardless of conf |
| `WIZARD_GRAPHIFY_SCOUT_CONF_W` | `0.45,0.25,0.15,0.15,0.20` | w1..w5 |
| `WIZARD_GRAPHIFY_SCOUT_RELEVANT_GATE` | `1` | enable Mechanism C (any-relevant-read unlock) |

`K_MID` is just `budget` (the existing `_resolve_path_budget`), so the budget knob keeps working. Any parse/clamp error on any of these → fall back to the live-hook constant (fail-open).

---

## 3. Expected gain vs the current hook — and *why* (per failure mode)

Estimates are anchored to the §1 measurements; "modeled" numbers come from replaying the rules over `03_evalset.jsonl` using the current `predicted_paths` + scores as a proxy (the v2 ranker will shift the absolute numbers, but the *deltas this layer adds* are stable because they're functions of list shape, not of which file is #1).

| failure mode (01_current_spec §8) | what design 3 does | modeled effect on this set |
|---|---|---|
| **F4 — gate taxes every miss (HIGH, the headline)** | Mech B advisory + Mech C any-relevant-unlock | On the **78 complete-miss prompts**, gate no longer forces a wrong read in the ~ (low-conf ∪ machine ∪ sibling-of-predicted) subset. Estimated **forced-wrong-reads 359 → ~110–150 (−60–70%)**. This is the bulk of the value; it shows up in 02_harness's cost/turns (kills the `serial_how_does`-class +$0.2–0.5 regressions), not in precision@k. |
| **F7 — common-token saturation floods top-8 (MED)** | Mech A tail-cut + small K_HIGH | On flat "fix the hook"-style floods (many near-equal hook files), `n_strong` is large ⇒ confidence low ⇒ advisory + K_LOW; tail-cut removes the equal-score noise. Precision on these prompts rises; gate stops forcing a guess among interchangeable wrong files. |
| **F2/F6 — semantic/colloquial bug reports the ranker can't place (HIGH/MED)** | Mech B advisory | These are exactly the low-`s_top` prompts. Advisory mode means a *wrong-but-shown* list costs nothing; the agent reads the real file freely. Converts F2/F6 from "tax" to "free, occasionally-right hint." |
| **(ceiling) 31% of prompts have no reachable file (B5)** | Mech B advisory (machine + low-conf) | The 31%/80%-machine traffic that *cannot* be helped is precisely where we go advisory. No precision change (we can't predict them), but the gate-harm on them → 0. |
| precision@k broadly | Mech A k-shrink on confident prompts | precision@8 0.204 → **~0.27–0.30** (k-sweep B2 gives 0.235 at flat k=4; confidence-shaping does *better* because it only shrinks the prompts that can afford it and tail-cuts the rest). |
| recall@k | Mech A (deliberately small cost) | 0.380 → **~0.35–0.37**. The −0.01..0.03 is the price of K_HIGH=3 on confident prompts; B2 shows those prompts keep their hit in top-3, so the loss is small and concentrated on multi-needed-file prompts (median needed=1, so 50% of prompts are unaffected by recall@k at all). |
| MRR | Mechs A+B (no rank-1 change, less tail noise + advisory) | 0.470 → **~0.50–0.53**. Trimming the tail and not forcing a wrong first read raises the *effective* first-useful-read rank the agent experiences. |
| hit@k | by design | ~flat (0.60–0.62). **We never drop a hit to gain precision** — we re-label confidence and reshape k only where B2 proves the hit is safe in top-3. |

**Why this is the right design for *this* set specifically:** the data says the ranker is already at ~62% hit / 87%-of-hits-in-top-3, and the ceiling is ~69%. There is little precision@k left to win by re-ranking alone — but there is a **large, currently-paid harm** (the gate-tax on 38% of prompts) that no precision metric captures. Design 3 is the only one of the three strategies that directly removes that harm, and it does so without risking the hits the ranker already gets.

---

## 4. Implementation cost

**Code:** ~120–160 LOC net in `graphify_scout_hook_v2.py`, all additive:
- `_confidence(enriched, prompt, fallback_mode) -> (conf: float, gate_mode: str)` — ~40 LOC, pure, O(k).
- `_shape_topk(enriched, budget, conf) -> list[str]` — ~20 LOC (replaces the one-line truncation in `_select_paths`).
- `_resolve_conf_env()` — ~25 LOC (parse the env table, clamp, fail-open to defaults).
- `_persist_predicted_paths` / `_record_emission` / `_render_pack` — +3–5 LOC each (write/emit the two new fields, pick header variant). Strictly additive to the existing dict/JSONL/text.
- **Sibling smart-tool-gate hook** (separate file, orchestrator-owned): ~30–40 LOC — read `gate_mode`; add `_path_is_relevant`. This is the only change *outside* `_v2.py`; it is back-compat (absent field ⇒ enforce, per §2.3).

**Tests:** reuse `test_graphify_scout_hook.py` harness; add ~8 unit tests: confidence monotonicity (more path hits ⇒ higher conf), k_eff selection at each regime boundary, tail-cut, gate_mode for machine/fallback/low-conf, advisory header render, additive-field back-compat, and a `_path_is_relevant` sibling-dir case. ~120 LOC of tests.

**No new dependencies, no new files walked, no extra I/O** — confidence is computed from numbers `_select_paths` already has. The only data structure change is two extra keys on an existing dict and two extra fields on an existing JSONL row.

**Effort:** ~half a day incl. tests. Lowest-cost of the three designs (1/2 require an intent map / symbol index / graph load; this requires none).

---

## 5. Added latency

**Effectively zero.** All signals are O(k) arithmetic over the already-built `enriched` list (k≤64, typically ≤256 pre-truncation). No file reads, no walk, no graph load, no regex over content. Concretely: a few dozen float ops + one pass to count `n_strong` and apply the tail-cut. Versus the existing 1.5 s deadline budget dominated by `os.walk` + content scans, this is **< 0.1 ms** — unmeasurable. The render/persist/log changes are a handful of dict writes and one f-string branch. The sibling-gate `_path_is_relevant` adds one `dirname` set-membership + a component check per Read — also sub-millisecond and only on the first gated tool call.

---

## 6. Risks & mitigations

| risk | severity | mitigation |
|---|---|---|
| **Confidence mis-calibrated** → advisory-mode on a prompt we *could* have helped (lost gate-benefit) or enforce on a hopeless one (residual tax). | MED | Every threshold is env-tunable; `CONF_REF_SCORE`/`CONF_HIGH`/`CONF_LOW` set conservatively from B4/B5. The harness (this sprint's deterministic precision metric) lets us sweep weights offline against the 204-item set *and* a held-out split before deploy — no `claude -p` cost. Log `conf`+`gate_mode` per emission so live data re-calibrates it. |
| **Advisory gate weakens the feature's value** (the gate's whole point was forcing focus). | MED | Advisory only fires when `confidence < CONF_LOW` or machine/fallback — i.e. exactly where B5 shows the gate was forcing a *wrong* read anyway. On confident prompts the gate stays hard (and tighter, via K_HIGH). Net: the gate gets *stronger* where it helps, *softer* only where it hurt. |
| **K_HIGH=3 drops a deep hit** on a multi-needed-file prompt. | LOW | B2: only 14/126 hits live at rank ≥5 across all 204 prompts, and K_HIGH applies *only* to high-confidence prompts (which B2 shows hit in top-3). Median needed=1 ⇒ 50% of prompts can't be hurt. Tunable; can set K_HIGH=4 if recall@k regresses past a floor in the sweep. |
| **Mechanism C lifts the gate too eagerly** (any sibling read unlocks ⇒ gate becomes meaningless). | MED | `RELEVANT_GATE` is independently toggleable (default on but trivially disabled). The relevance predicate requires *either* same-directory-as-a-candidate *or* a high-IDF prompt-term component match — not a blanket lift. It can only ever make the gate *more* permissive (fail-open direction), never block a legitimate read. |
| **Contract drift with the sibling gate hook** (two files must agree on the `gate_mode` field). | LOW | Field is additive and namespaced under `predicted_paths`; both sides fail-open (missing ⇒ enforce for back-compat with live hook, advisory if v2 is known-live). Ship the sibling change in the same review. |
| **`is_machine` over-broad** (a human prompt that happens to contain `task-id`). | LOW | `is_machine` only *lowers* confidence / nudges advisory — it never suppresses the hint. Worst case is a slightly softer gate on a rare false-positive, which is the safe direction. |
| General regression. | LOW | `WIZARD_GRAPHIFY_SCOUT_CONF=0` reverts to byte-identical live behavior (single guard at the top of the new code path). Whole layer is opt-out in one env var. |

**Fail-open posture (brief requirement):** every new computation is wrapped so any exception falls back to the live-hook value (flat budget truncation, enforce gate). The design can only *reduce* gate-blocking, never add a new way to block — consistent with "make the gate helpful rather than punitive."

---

## 7. One-paragraph summary

Design 3 is a thin confidence + gate-policy wrapper around the *existing* ranker output that exploits two facts the 204-item eval makes undeniable: (1) 87% of the hook's hits already sit in the top-3, so a confidence-shaped smaller k (3 when sure, 5 when unsure) raises precision@8 ~0.20→~0.28 at near-zero recall cost; and (2) 38% of prompts are complete misses that emit 359 wrong gate-bait paths and 31% of prompts need a file no static ranker can ever see — so making the gate **advisory** when the top score is low-confidence or the prompt is a machine notification, and lifting it on **any relevant read** (same directory / high-IDF term match), removes ~60–70% of the forced-wasteful-reads that made the hook net-harmful at baseline. It computes confidence purely from scores `_select_paths` already produces (zero added latency, ~150 LOC, no new deps), is a drop-in for the `CANDIDATE_PATHS` emit contract (additive session-state + JSONL fields, two header variants), is fully env-configurable, and is fail-open by construction (the whole layer reverts to the live hook under `WIZARD_GRAPHIFY_SCOUT_CONF=0` and on any exception). Its win is mostly in the cost/turns axis (02_harness) rather than precision@k — which is precisely the harm the precision metric was blind to and the brief asked to fix.
