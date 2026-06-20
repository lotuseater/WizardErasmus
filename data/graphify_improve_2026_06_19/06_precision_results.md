# 06 — Precision/Recall Bench: OLD (live hook) vs NEW (v2 candidate)

Generated: 2026-06-20T01:41:01 • method: **direct-import** (no `claude -p` spawning) • k = 8

- Items scored: **214** (skipped 0: missing cwd or empty needed_files)
- NEW emitted an **advisory** gate on 167 items (confidence-softening; rest enforce)
- OLD = live `graphify_scout_hook.py` `_select_paths(...)` ranking (what the hook emits for shortlist prompts).
- NEW = candidate `graphify_scout_hook_v2.py` `_select_paths_v2(...)` ranking (WIZARD_GRAPHIFY_SCOUT_V2=1).

## Macro-averages

| metric | OLD | NEW | Δ (NEW−OLD) |
|--------|-----|-----|-------------|
| precision@8 | 0.0403 | 0.0506 | ++0.0103 |
| recall@8 | 0.1788 | 0.1304 | -0.0484 |
| MRR | 0.1280 | 0.1187 | -0.0093 |
| hit@8 | 0.2897 | 0.2243 | -0.0654 |

## Per-source breakdown

### 03_evalset.jsonl  (n=204)

| metric | OLD | NEW |
|--------|-----|-----|
| precision@8 | 0.0374 | 0.0417 |
| recall@8 | 0.1736 | 0.1246 |
| MRR | 0.1268 | 0.1009 |
| hit@8 | 0.2745 | 0.2059 |

### 04_donut_tasks.jsonl  (n=10)

| metric | OLD | NEW |
|--------|-----|-----|
| precision@8 | 0.1000 | 0.2333 |
| recall@8 | 0.2833 | 0.2500 |
| MRR | 0.1533 | 0.4833 |
| hit@8 | 0.6000 | 0.6000 |

## Notes

- Path matching: normalized repo-relative, forward slashes, case-insensitive (Windows), leading `./` stripped.
- precision@8 = |pred∩needed|/|pred| ; recall@8 = |pred∩needed|/|needed| ; MRR = 1/(rank of first needed) ; hit@8 = any needed in top-8.
- Macro = unweighted mean across scored items. Same eval set for OLD and NEW.
- Full per-item predictions + scores: `06_precision_results.json`.
