# first_moves Predictor Output Comparison

Generated: 2026-05-01 17:43:34

## Historical Sample

Bounded replay over recent mined prompts with observed first reads.

Run config: corpus `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\data\first_moves_corpus.jsonl`; sample `20`; live limit `8`; auto-live limit `default`; effective auto-live `8`; logic timeout `1500 ms`; overlay `data\first_moves_logic_overlay.json`; lanes `baseline, topic_prefer, cached_overlay, live_bounded, auto`.

| Lane | Sessions | Predicted reads | Hits | Precision | Recall | Avg elapsed ms | Logic adds | Logic hits | Live runs | Live hits | Relaxed budgets | Avg effective timeout ms | Auto live cap skips | Timeouts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 20 | 145 | 22 | 0.1517 | 0.3385 | 903.4 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 0 |
| topic_prefer | 20 | 145 | 22 | 0.1517 | 0.3385 | 872.8 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 0 |
| cached_overlay | 20 | 145 | 22 | 0.1517 | 0.3385 | 1225.5 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 0 |
| live_bounded | 8 | 79 | 8 | 0.1013 | 0.3077 | 2910.2 | 2 | 0 | 8 | 0 | 0 | 0.0 | 0 | 0 |
| auto | 20 | 145 | 22 | 0.1517 | 0.3385 | 1233.3 | 0 | 0 | 0 | 0 | 0 | 0.0 | 12 | 0 |

`Auto live cap skips` is conservative budget telemetry: it counts likely auto-live prompts that were clamped before prediction, not confirmed live Prolog/ProbLog executions.

### Logic Source Quality

Aggregate logic quality: 0/2 (0.0000) logic hits, 0/2 (0.0000) live hits.

| Lane | Logic predicted | Logic hits | Logic precision | Live predicted | Live hits | Live precision |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 0 | 0 | 0.0000 | 0 | 0 | 0.0000 |
| topic_prefer | 0 | 0 | 0.0000 | 0 | 0 | 0.0000 |
| cached_overlay | 0 | 0 | 0.0000 | 0 | 0 | 0.0000 |
| live_bounded | 2 | 0 | 0.0000 | 2 | 0 | 0.0000 |
| auto | 0 | 0 | 0.0000 | 0 | 0 | 0.0000 |
