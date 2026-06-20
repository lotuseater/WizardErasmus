# 06 — graphify_scout_hook_v2.py build progress (bank-as-you-go)

**Worker:** implementation agent (Opus) • **Date:** 2026-06-20
**Target:** NEW file `src/mcp/hooks/graphify_scout_hook_v2.py` — drop-in replacement, never overwrite live hook, never edit settings.json.

## State
- [x] Read BRIEF, 05_chosen_design, live hook (1683 L), 02_harness, design_0/_rerank_experiment/_routing_probe5.
- [x] Confirmed data shapes:
  - graph.json: `links[]` with `relation in {contains,method}`, `source_file` = BARE BASENAME (e.g. `agent_process.cpp`), `target` = node id; node `label` = symbol e.g. `loadCreatePseudoConsole()`.
  - eval row: `{cwd, prompt, predicted_paths, needed_files}`; 204 rows; donut tasks `{cwd,prompt,needed_files}`.
- [x] Write v2 file (all 4 layers env-gated, default ON; full-revert identity when all off).
- [x] Syntax-check (py -3.14 AST + py_compile) PASS; import-smoke PASS (`_select_paths_v2`+`EmitMeta` exported, v2 default ON).
- [x] Identity check PASS: with `WIZARD_GRAPHIFY_SCOUT_V2=0`, v2 `_select_paths` outputs + `_render_pack` bytes EXACTLY equal live across 29 prompts (test `_v2_identity_test.py`, 0 failures).
- [x] Smoke check PASS: v2 ON returns valid `(list[str], EmitMeta)` with gate_mode∈{enforce,advisory} for all 29 prompts.
- [x] Differential probe PASS: v2 ON measurably re-ranks (enemy-rendering.js promoted via symbols; run-summary-ui.js/package.json via graph; mirror dup collapsed); machine-notification → conf 0.41 → gate=advisory; specific queries conf ~0.6 enforce k=3.
- [x] Render-framing: enforce header byte-identical to live; advisory header differs ONLY in the header line (per-path `- {path}` lines + footers identical).
- [x] Return JSON {v2_path, changelog}.

## Wiring summary (additive, drop-in safe)
- `_handle_user_prompt_submit`: calls `_select_paths_v2` when `_v2_enabled()` (else live `_select_paths`); fail-open to live on any v2 exception. Threads gate_mode→`_render_pack`; gate_mode+confidence→`_record_emission`/`_persist_predicted_paths` ONLY when v2 on (None otherwise ⇒ byte-identical JSONL/state to live).
- `_render_pack(paths,cwd,exact=False,gate_mode="enforce")`: advisory swaps ONLY the CANDIDATE_PATHS header line; default enforce == live verbatim.
- `_record_emission(...,gate_mode=None,confidence=None)`: extra keys only when provided (superset schema).
- `_persist_predicted_paths(...,gate_mode=None,confidence=None)`: writes gate_mode/confidence into `state["predicted_paths"]` for the SIBLING gate hook (design_3 Mechanism C); omitted when v2 off.
- Exact-path, anaphora, PreToolUse, fallback, dedup lanes: UNCHANGED. Baseline-fallback fire forces advisory only when v2 on.
- DONE 2026-06-20. Identity test file: `_v2_identity_test.py` (kept for re-verification).

## Build approach (decided)
Copy live hook verbatim; ADD helpers; REPLACE `_select_paths` call-site in `_handle_user_prompt_submit`
with a v2 path that returns `(paths, EmitMeta)`; thread `gate_mode/confidence` into `_render_pack`,
`_persist_predicted_paths`, `_record_emission` ADDITIVELY. Keep exact-path, anaphora, PreToolUse,
fallback, dedup lanes verbatim. `<context_pack>` `- path` list byte-format unchanged.

## Key contract invariants to preserve (verified against live hook)
- stdin: `_read_input()` json; CLI: `main()` dispatch on `hook_event_name`/`tool_name`; exit 0 fail-open.
- UTF-8 stdout reconfigure at top.
- env `WIZARD_GRAPHIFY_SCOUT=0` disables entirely.
- `_record_emission` JSONL schema {ts,cwd,prompt_sha8,mode,n,paths} — ADD optional gate_mode/confidence (extra keys, back-compat).
- `_persist_predicted_paths` state["predicted_paths"]={ts,paths} — ADD gate_mode,confidence.
- floor MIN_EMIT_SCORE=50 stays meaningful (content mult 18->14, symbol mult 22 additive).
- Master `WIZARD_GRAPHIFY_SCOUT_V2=0` => behave exactly like live hook (calls live `_select_paths`).

## Exact weights/thresholds (from 05 §2.1 + reference probes)
- L0 stem fold PARTIAL_CREDIT=0.6 (camel/snake/kebab split + light stem s/es/ing/ed/tion->t).
- S1 path mult 25 (exact full idf; stem/prefix len>=4 both -> 0.6*idf; cap 24).
- S3 content mult 14 (was 18).
- S2 symbol mult 22 (sym_idf cap 4.0; exact full, stem 0.6).
- S5 mtime +50 <7d / -75 >180d, only if base>0.
- C½ graph rerank: POOL=30 ANCHOR_MIN=50 ANCHOR_FRAC=0.5 ANCHOR_K=5 IMP_CAP=3 CC_CAP=5
  COCHANGE_DEPTH=300 COCHANGE_MAXFILES=40 weights term .55/import .25/cochange .13/recency .07 *1000.
  NO-OP if no anchor >= max(50, 0.5*maxbase). recency01: 1.0<14d / 0.3 mid / 0.0>180d.
- E routing: gate_fires (INTENT_STRONG -> fire; ENVELOPE veto; VERB+OBJ; imperative head); weak-only
  tail-append ROUTE_K=3, never displace a hit, surfaces = justfile/Makefile/*.sh/*.yml/*.ps1/manifests.
- F confidence: conf = 0.45*norm_top + 0.25*rel_margin + 0.15*(1/n_strong) + 0.15*specificity - 0.20*is_machine.
  norm_top=clamp((s_top-50)/(250-50),0,1). K_HIGH=3 (conf>=0.55) / K_LOW=5 (conf<0.30) / budget else.
  tail-cut keep score>=0.35*s_top. gate_mode=advisory if conf<0.30 or is_machine or fallback or s_top<250.

## Gotchas
- graph.json source_file is basename only -> map symbol set by BASENAME (multiple rels may share basename; union onto each).
- Symbol extraction primary path = on-the-fly regex on the SAME <=32KB head already read for content (no extra I/O).
- git co-change via subprocess; HARD timeout-bound; COCHANGE_DEPTH=0 disables; fail-open empty.
- All new helpers wrapped fail-open: any exception in a layer => degrade to prior stage, never raise.
