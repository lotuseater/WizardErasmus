# first_moves Predictor Output Comparison

Generated: 2026-05-01 17:43:34

## Historical Sample

Bounded replay over recent mined prompts with observed first reads.

Filtered to the uncapped `auto` lane; unchanged lanes remain in the capped historical report.

Run config: corpus `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\data\first_moves_corpus.jsonl`; sample `20`; live limit `8`; auto-live limit `-1`; effective auto-live `-1`; logic timeout `1500 ms`; overlay `data\first_moves_logic_overlay.json`; lanes `auto`.

| Lane | Sessions | Predicted reads | Hits | Precision | Recall | Avg elapsed ms | Logic adds | Logic hits | Live runs | Live hits | Relaxed budgets | Avg effective timeout ms | Auto live cap skips | Timeouts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| auto | 20 | 146 | 22 | 0.1507 | 0.3385 | 901.0 | 1 | 0 | 4 | 0 | 0 | 0.0 | 0 | 0 |

### Logic Source Quality

Aggregate logic quality: 0/1 (0.0000) logic hits, 0/1 (0.0000) live hits.

| Lane | Logic predicted | Logic hits | Logic precision | Live predicted | Live hits | Live precision |
|---|---:|---:|---:|---:|---:|---:|
| auto | 1 | 0 | 0.0000 | 1 | 0 | 0.0000 |

## Auto-Live Cap Delta

Capped `auto` lane compared with the same sample rerun with auto-live uncapped.

Capped baseline source: `primary_historical`.

| Metric | Capped auto | Uncapped auto | Delta |
|---|---:|---:|---:|
| Predicted reads | 145 | 146 | 1 |
| Hits | 22 | 22 | 0 |
| Precision | 0.1517 | 0.1507 | -0.0010 |
| Recall | 0.3385 | 0.3385 | 0.0000 |
| Avg elapsed ms | 1233.3 | 901.0 | -332.3 |
| Logic predicted | 0 | 1 | 1 |
| Logic adds | 0 | 1 | 1 |
| Logic hits | 0 | 0 | 0 |
| Logic precision | 0.0000 | 0.0000 | 0.0000 |
| Live predicted | 0 | 1 | 1 |
| Live runs | 0 | 4 | 4 |
| Live hits | 0 | 0 | 0 |
| Live precision | 0.0000 | 0.0000 | 0.0000 |
| Timeouts | 0 | 0 | 0 |

Positive recall or hit deltas are benefit; extra predicted reads, live runs, elapsed time, or timeouts are cost.
