# first_moves Predictor Output Comparison

Generated: 2026-05-01 20:31:33

## Direct-Analysis Summary

| Repo | Lane | Coverage | Avoid hits | Logic hits | Live runs | Elapsed ms | Miss categories |
|---|---|---:|---|---:|---:|---:|---|
| Serial_to_Google_Doc_topdown | baseline | 13/13 (100.0%) | none | 0/0 | 0 | 2880 | none |
| Serial_to_Google_Doc_topdown | topic_prefer | 13/13 (100.0%) | none | 0/0 | 0 | 1858 | none |
| Serial_to_Google_Doc_topdown | cached_overlay | 13/13 (100.0%) | none | 0/0 | 0 | 2052 | none |
| Serial_to_Google_Doc_topdown | live_bounded | 13/13 (100.0%) | none | 0/0 | 1 | 3741 | none |
| Serial_to_Google_Doc_topdown | auto | 13/13 (100.0%) | none | 0/0 | 0 | 2476 | none |
| mempalace | baseline | 12/12 (100.0%) | none | 0/0 | 0 | 1764 | none |
| mempalace | topic_prefer | 12/12 (100.0%) | none | 0/0 | 0 | 1143 | none |
| mempalace | cached_overlay | 12/12 (100.0%) | none | 0/0 | 0 | 1649 | none |
| mempalace | live_bounded | 12/12 (100.0%) | none | 0/0 | 1 | 1648 | none |
| mempalace | auto | 12/12 (100.0%) | none | 0/0 | 0 | 2069 | none |
| openai-agents-python | baseline | 11/11 (100.0%) | none | 0/0 | 0 | 5808 | none |
| openai-agents-python | topic_prefer | 11/11 (100.0%) | none | 0/0 | 0 | 4157 | none |
| openai-agents-python | cached_overlay | 11/11 (100.0%) | none | 0/1 | 0 | 6532 | none |
| openai-agents-python | live_bounded | 11/11 (100.0%) | none | 0/1 | 1 | 7887 | none |
| openai-agents-python | auto | 11/11 (100.0%) | none | 0/1 | 0 | 7322 | none |
| claude-code | baseline | 12/12 (100.0%) | none | 0/0 | 0 | 2208 | none |
| claude-code | topic_prefer | 12/12 (100.0%) | none | 0/0 | 0 | 1933 | none |
| claude-code | cached_overlay | 12/12 (100.0%) | none | 0/0 | 0 | 1410 | none |
| claude-code | live_bounded | 12/12 (100.0%) | none | 0/0 | 1 | 2061 | none |
| claude-code | auto | 12/12 (100.0%) | none | 0/0 | 0 | 1800 | none |
| claude-cookbooks | baseline | 10/10 (100.0%) | none | 0/0 | 0 | 2232 | none |
| claude-cookbooks | topic_prefer | 10/10 (100.0%) | none | 0/0 | 0 | 1105 | none |
| claude-cookbooks | cached_overlay | 10/10 (100.0%) | none | 0/0 | 0 | 772 | none |
| claude-cookbooks | live_bounded | 10/10 (100.0%) | none | 0/1 | 1 | 2232 | none |
| claude-cookbooks | auto | 10/10 (100.0%) | none | 0/0 | 0 | 1421 | none |
| Cognos | baseline | 13/13 (100.0%) | none | 0/0 | 0 | 2027 | none |
| Cognos | topic_prefer | 13/13 (100.0%) | none | 0/0 | 0 | 2144 | none |
| Cognos | cached_overlay | 13/13 (100.0%) | none | 0/0 | 0 | 1892 | none |
| Cognos | live_bounded | 13/13 (100.0%) | none | 0/0 | 1 | 3422 | none |
| Cognos | auto | 13/13 (100.0%) | none | 0/0 | 0 | 2768 | none |
| Wizard_Erasmus | baseline | 11/11 (100.0%) | none | 0/0 | 0 | 5892 | none |
| Wizard_Erasmus | topic_prefer | 11/11 (100.0%) | none | 0/0 | 0 | 5470 | none |
| Wizard_Erasmus | cached_overlay | 11/11 (100.0%) | none | 0/0 | 0 | 6835 | none |
| Wizard_Erasmus | live_bounded | 11/11 (100.0%) | none | 0/0 | 1 | 8547 | none |
| Wizard_Erasmus | auto | 11/11 (100.0%) | none | 0/0 | 0 | 6564 | none |

## Serial_to_Google_Doc_topdown

Root: `C:\Users\Oleh\Documents\GitHub\Serial_to_Google_Doc_topdown`

### Lane: baseline

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 1.00) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 1.00) |
| 3 | read | `README.md` | 0.65 | project baseline (README.md) (+local repo history weight 1.00) |
| 4 | read | `pyproject.toml` | 0.65 | project baseline (pyproject.toml) (+local repo history weight 1.00) |
| 5 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 6 | read | `folder_to_doc.py` | 0.89 | current report-generation CLI entrypoint |
| 7 | read | `analysis_engine.py` | 0.89 | current repo Python orchestration entrypoint |
| 8 | read | `c_core_runtime.py` | 0.89 | current repo Python/C runtime bridge |
| 9 | read | `report_sections.py` | 0.89 | current report-section generation entrypoint |
| 10 | read | `core/analysis_runner.cpp` | 0.86 | filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation) |
| 11 | read | `tests/cpp/test_analysis_ranking.cpp` | 0.86 | filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test) |
| 12 | read | `core/pipeline_runner.cpp` | 0.86 | filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation) |
| 13 | read | `src/analysis_engine.cpp` | 0.86 | filename/path score 12.0 (rare/path tokens analysis; current repo architecture) |
| 14 | read | `build_c_core.py` | 0.86 | filename/path score 11.2 (rare/path tokens core,build; current repo architecture) |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `pyproject.toml`, `CMakeLists.txt`, `folder_to_doc.py`, `analysis_engine.py`, `c_core_runtime.py`, `build_c_core.py`, `report_sections.py`, `core/analysis_runner.cpp`, `core/pipeline_runner.cpp`, `tests/cpp/test_analysis_ranking.cpp`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=58fddf5b258e)",
    "topic shards: 1 candidate(s)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\README.md"
      },
      "confidence": 0.65,
      "reason": "project baseline (README.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\pyproject.toml"
      },
      "confidence": 0.65,
      "reason": "project baseline (pyproject.toml) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\folder_to_doc.py"
      },
      "confidence": 0.89,
      "reason": "current report-generation CLI entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\analysis_engine.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python orchestration entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\c_core_runtime.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python/C runtime bridge"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\report_sections.py"
      },
      "confidence": 0.89,
      "reason": "current report-section generation entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\analysis_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\tests\\cpp\\test_analysis_ranking.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\pipeline_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\src\\analysis_engine.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens analysis; current repo architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\build_c_core.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.2 (rare/path tokens core,build; current repo architecture)"
    }
  ]
}
```

### Lane: topic_prefer

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 1.00) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 1.00) |
| 3 | read | `README.md` | 0.65 | project baseline (README.md) (+local repo history weight 1.00) |
| 4 | read | `pyproject.toml` | 0.65 | project baseline (pyproject.toml) (+local repo history weight 1.00) |
| 5 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 6 | read | `folder_to_doc.py` | 0.89 | current report-generation CLI entrypoint |
| 7 | read | `analysis_engine.py` | 0.89 | current repo Python orchestration entrypoint |
| 8 | read | `c_core_runtime.py` | 0.89 | current repo Python/C runtime bridge |
| 9 | read | `report_sections.py` | 0.89 | current report-section generation entrypoint |
| 10 | read | `core/analysis_runner.cpp` | 0.86 | filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation) |
| 11 | read | `tests/cpp/test_analysis_ranking.cpp` | 0.86 | filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test) |
| 12 | read | `core/pipeline_runner.cpp` | 0.86 | filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation) |
| 13 | read | `src/analysis_engine.cpp` | 0.86 | filename/path score 12.0 (rare/path tokens analysis; current repo architecture) |
| 14 | read | `build_c_core.py` | 0.86 | filename/path score 11.2 (rare/path tokens core,build; current repo architecture) |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `pyproject.toml`, `CMakeLists.txt`, `folder_to_doc.py`, `analysis_engine.py`, `c_core_runtime.py`, `build_c_core.py`, `report_sections.py`, `core/analysis_runner.cpp`, `core/pipeline_runner.cpp`, `tests/cpp/test_analysis_ranking.cpp`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=58fddf5b258e)",
    "topic shards: 1 candidate(s)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\README.md"
      },
      "confidence": 0.65,
      "reason": "project baseline (README.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\pyproject.toml"
      },
      "confidence": 0.65,
      "reason": "project baseline (pyproject.toml) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\folder_to_doc.py"
      },
      "confidence": 0.89,
      "reason": "current report-generation CLI entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\analysis_engine.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python orchestration entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\c_core_runtime.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python/C runtime bridge"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\report_sections.py"
      },
      "confidence": 0.89,
      "reason": "current report-section generation entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\analysis_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\tests\\cpp\\test_analysis_ranking.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\pipeline_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\src\\analysis_engine.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens analysis; current repo architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\build_c_core.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.2 (rare/path tokens core,build; current repo architecture)"
    }
  ]
}
```

### Lane: cached_overlay

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 1.00) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 1.00) |
| 3 | read | `README.md` | 0.65 | project baseline (README.md) (+local repo history weight 1.00) |
| 4 | read | `pyproject.toml` | 0.65 | project baseline (pyproject.toml) (+local repo history weight 1.00) |
| 5 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 6 | read | `folder_to_doc.py` | 0.89 | current report-generation CLI entrypoint |
| 7 | read | `analysis_engine.py` | 0.89 | current repo Python orchestration entrypoint |
| 8 | read | `c_core_runtime.py` | 0.89 | current repo Python/C runtime bridge |
| 9 | read | `report_sections.py` | 0.89 | current report-section generation entrypoint |
| 10 | read | `core/analysis_runner.cpp` | 0.86 | filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation) |
| 11 | read | `tests/cpp/test_analysis_ranking.cpp` | 0.86 | filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test) |
| 12 | read | `core/pipeline_runner.cpp` | 0.86 | filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation) |
| 13 | read | `src/analysis_engine.cpp` | 0.86 | filename/path score 12.0 (rare/path tokens analysis; current repo architecture) |
| 14 | read | `build_c_core.py` | 0.86 | filename/path score 11.2 (rare/path tokens core,build; current repo architecture) |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `pyproject.toml`, `CMakeLists.txt`, `folder_to_doc.py`, `analysis_engine.py`, `c_core_runtime.py`, `build_c_core.py`, `report_sections.py`, `core/analysis_runner.cpp`, `core/pipeline_runner.cpp`, `tests/cpp/test_analysis_ranking.cpp`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=58fddf5b258e)",
    "topic shards: 1 candidate(s)",
    "logic overlay skipped: repo fingerprint mismatch"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\README.md"
      },
      "confidence": 0.65,
      "reason": "project baseline (README.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\pyproject.toml"
      },
      "confidence": 0.65,
      "reason": "project baseline (pyproject.toml) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\folder_to_doc.py"
      },
      "confidence": 0.89,
      "reason": "current report-generation CLI entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\analysis_engine.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python orchestration entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\c_core_runtime.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python/C runtime bridge"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\report_sections.py"
      },
      "confidence": 0.89,
      "reason": "current report-section generation entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\analysis_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\tests\\cpp\\test_analysis_ranking.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\pipeline_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\src\\analysis_engine.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens analysis; current repo architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\build_c_core.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.2 (rare/path tokens core,build; current repo architecture)"
    }
  ]
}
```

### Lane: live_bounded

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 1.00) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 1.00) |
| 3 | read | `README.md` | 0.65 | project baseline (README.md) (+local repo history weight 1.00) |
| 4 | read | `pyproject.toml` | 0.65 | project baseline (pyproject.toml) (+local repo history weight 1.00) |
| 5 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 6 | read | `folder_to_doc.py` | 0.89 | current report-generation CLI entrypoint |
| 7 | read | `analysis_engine.py` | 0.89 | current repo Python orchestration entrypoint |
| 8 | read | `c_core_runtime.py` | 0.89 | current repo Python/C runtime bridge |
| 9 | read | `report_sections.py` | 0.89 | current report-section generation entrypoint |
| 10 | read | `core/analysis_runner.cpp` | 0.86 | filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation) |
| 11 | read | `tests/cpp/test_analysis_ranking.cpp` | 0.86 | filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test) |
| 12 | read | `core/pipeline_runner.cpp` | 0.86 | filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation) |
| 13 | read | `src/analysis_engine.cpp` | 0.86 | filename/path score 12.0 (rare/path tokens analysis; current repo architecture) |
| 14 | read | `build_c_core.py` | 0.86 | filename/path score 11.2 (rare/path tokens core,build; current repo architecture) |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `pyproject.toml`, `CMakeLists.txt`, `folder_to_doc.py`, `analysis_engine.py`, `c_core_runtime.py`, `build_c_core.py`, `report_sections.py`, `core/analysis_runner.cpp`, `core/pipeline_runner.cpp`, `tests/cpp/test_analysis_ranking.cpp`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=58fddf5b258e)",
    "topic shards: 1 candidate(s)",
    "logic overlay skipped: repo fingerprint mismatch",
    "logic live_bounded: 1 candidate(s)",
    "logic live_bounded: live used (swi=ok, problog=skipped_budget)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\README.md"
      },
      "confidence": 0.65,
      "reason": "project baseline (README.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\pyproject.toml"
      },
      "confidence": 0.65,
      "reason": "project baseline (pyproject.toml) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\folder_to_doc.py"
      },
      "confidence": 0.89,
      "reason": "current report-generation CLI entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\analysis_engine.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python orchestration entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\c_core_runtime.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python/C runtime bridge"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\report_sections.py"
      },
      "confidence": 0.89,
      "reason": "current report-section generation entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\analysis_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\tests\\cpp\\test_analysis_ranking.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\pipeline_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\src\\analysis_engine.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens analysis; current repo architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\build_c_core.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.2 (rare/path tokens core,build; current repo architecture)"
    }
  ]
}
```

### Lane: auto

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 1.00) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 1.00) |
| 3 | read | `README.md` | 0.65 | project baseline (README.md) (+local repo history weight 1.00) |
| 4 | read | `pyproject.toml` | 0.65 | project baseline (pyproject.toml) (+local repo history weight 1.00) |
| 5 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 6 | read | `folder_to_doc.py` | 0.89 | current report-generation CLI entrypoint |
| 7 | read | `analysis_engine.py` | 0.89 | current repo Python orchestration entrypoint |
| 8 | read | `c_core_runtime.py` | 0.89 | current repo Python/C runtime bridge |
| 9 | read | `report_sections.py` | 0.89 | current report-section generation entrypoint |
| 10 | read | `core/analysis_runner.cpp` | 0.86 | filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation) |
| 11 | read | `tests/cpp/test_analysis_ranking.cpp` | 0.86 | filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test) |
| 12 | read | `core/pipeline_runner.cpp` | 0.86 | filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation) |
| 13 | read | `src/analysis_engine.cpp` | 0.86 | filename/path score 12.0 (rare/path tokens analysis; current repo architecture) |
| 14 | read | `build_c_core.py` | 0.86 | filename/path score 11.2 (rare/path tokens core,build; current repo architecture) |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `pyproject.toml`, `CMakeLists.txt`, `folder_to_doc.py`, `analysis_engine.py`, `c_core_runtime.py`, `build_c_core.py`, `report_sections.py`, `core/analysis_runner.cpp`, `core/pipeline_runner.cpp`, `tests/cpp/test_analysis_ranking.cpp`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=58fddf5b258e)",
    "topic shards: 1 candidate(s)",
    "logic overlay skipped: repo fingerprint mismatch"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\README.md"
      },
      "confidence": 0.65,
      "reason": "project baseline (README.md) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\pyproject.toml"
      },
      "confidence": 0.65,
      "reason": "project baseline (pyproject.toml) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\folder_to_doc.py"
      },
      "confidence": 0.89,
      "reason": "current report-generation CLI entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\analysis_engine.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python orchestration entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\c_core_runtime.py"
      },
      "confidence": 0.89,
      "reason": "current repo Python/C runtime bridge"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\report_sections.py"
      },
      "confidence": 0.89,
      "reason": "current report-section generation entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\analysis_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.5 (rare/path tokens core,analysis; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\tests\\cpp\\test_analysis_ranking.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 16.4 (rare/path tokens analysis,test; source-kind boost; current analysis ranking test)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\core\\pipeline_runner.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 14.5 (rare/path tokens core; current repo architecture; current core runner implementation)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\src\\analysis_engine.cpp"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens analysis; current repo architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown\\build_c_core.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.2 (rare/path tokens core,build; current repo architecture)"
    }
  ]
}
```

## mempalace

Root: `C:\Users\Oleh\Documents\GitHub\mempalace`

### Lane: baseline

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 4 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 5 | read | `mempalace/mcp_server.py` | 0.89 | current memory MCP server entrypoint |
| 6 | read | `mempalace/hooks_cli.py` | 0.86 | filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture) |
| 7 | read | `mempalace/palace.py` | 0.86 | filename/path score 9.3 (current repo memory architecture) |
| 8 | read | `mempalace/searcher.py` | 0.86 | filename/path score 8.8 (current repo memory architecture) |
| 9 | read | `mempalace/convo_miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 10 | read | `mempalace/miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 11 | read | `mempalace/knowledge_graph.py` | 0.86 | filename/path score 7.8 (current repo memory architecture) |
| 12 | read | `mempalace/README.md` | 0.85 | read in 100% of past sessions in this project |
| 13 | read | `mempalace/backends/chroma.py` | 0.83 | filename/path score 6.8 (current repo memory architecture) |
| 14 | read | `mempalace/backends/base.py` | 0.78 | mentioned in README.md architecture notes |

Hits: `CLAUDE.md`, `README.md`, `pyproject.toml`, `mempalace/palace.py`, `mempalace/searcher.py`, `mempalace/miner.py`, `mempalace/convo_miner.py`, `mempalace/mcp_server.py`, `mempalace/knowledge_graph.py`, `mempalace/hooks_cli.py`, `mempalace/backends/base.py`, `mempalace/backends/chroma.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=07c5064985ae)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\mcp_server.py"
      },
      "confidence": 0.89,
      "reason": "current memory MCP server entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\hooks_cli.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\palace.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\searcher.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\convo_miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\knowledge_graph.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\README.md"
      },
      "confidence": 0.85,
      "reason": "read in 100% of past sessions in this project"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\chroma.py"
      },
      "confidence": 0.8340000000000001,
      "reason": "filename/path score 6.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\base.py"
      },
      "confidence": 0.78,
      "reason": "mentioned in README.md architecture notes"
    }
  ]
}
```

### Lane: topic_prefer

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 4 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 5 | read | `mempalace/mcp_server.py` | 0.89 | current memory MCP server entrypoint |
| 6 | read | `mempalace/hooks_cli.py` | 0.86 | filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture) |
| 7 | read | `mempalace/palace.py` | 0.86 | filename/path score 9.3 (current repo memory architecture) |
| 8 | read | `mempalace/searcher.py` | 0.86 | filename/path score 8.8 (current repo memory architecture) |
| 9 | read | `mempalace/convo_miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 10 | read | `mempalace/miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 11 | read | `mempalace/knowledge_graph.py` | 0.86 | filename/path score 7.8 (current repo memory architecture) |
| 12 | read | `mempalace/README.md` | 0.85 | read in 100% of past sessions in this project |
| 13 | read | `mempalace/backends/chroma.py` | 0.83 | filename/path score 6.8 (current repo memory architecture) |
| 14 | read | `mempalace/backends/base.py` | 0.78 | mentioned in README.md architecture notes |

Hits: `CLAUDE.md`, `README.md`, `pyproject.toml`, `mempalace/palace.py`, `mempalace/searcher.py`, `mempalace/miner.py`, `mempalace/convo_miner.py`, `mempalace/mcp_server.py`, `mempalace/knowledge_graph.py`, `mempalace/hooks_cli.py`, `mempalace/backends/base.py`, `mempalace/backends/chroma.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=07c5064985ae)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\mcp_server.py"
      },
      "confidence": 0.89,
      "reason": "current memory MCP server entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\hooks_cli.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\palace.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\searcher.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\convo_miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\knowledge_graph.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\README.md"
      },
      "confidence": 0.85,
      "reason": "read in 100% of past sessions in this project"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\chroma.py"
      },
      "confidence": 0.8340000000000001,
      "reason": "filename/path score 6.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\base.py"
      },
      "confidence": 0.78,
      "reason": "mentioned in README.md architecture notes"
    }
  ]
}
```

### Lane: cached_overlay

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 4 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 5 | read | `mempalace/mcp_server.py` | 0.89 | current memory MCP server entrypoint |
| 6 | read | `mempalace/hooks_cli.py` | 0.86 | filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture) |
| 7 | read | `mempalace/palace.py` | 0.86 | filename/path score 9.3 (current repo memory architecture) |
| 8 | read | `mempalace/searcher.py` | 0.86 | filename/path score 8.8 (current repo memory architecture) |
| 9 | read | `mempalace/convo_miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 10 | read | `mempalace/miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 11 | read | `mempalace/knowledge_graph.py` | 0.86 | filename/path score 7.8 (current repo memory architecture) |
| 12 | read | `mempalace/README.md` | 0.85 | read in 100% of past sessions in this project |
| 13 | read | `mempalace/backends/chroma.py` | 0.83 | filename/path score 6.8 (current repo memory architecture) |
| 14 | read | `mempalace/backends/base.py` | 0.78 | mentioned in README.md architecture notes |

Hits: `CLAUDE.md`, `README.md`, `pyproject.toml`, `mempalace/palace.py`, `mempalace/searcher.py`, `mempalace/miner.py`, `mempalace/convo_miner.py`, `mempalace/mcp_server.py`, `mempalace/knowledge_graph.py`, `mempalace/hooks_cli.py`, `mempalace/backends/base.py`, `mempalace/backends/chroma.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=07c5064985ae)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\mcp_server.py"
      },
      "confidence": 0.89,
      "reason": "current memory MCP server entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\hooks_cli.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\palace.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\searcher.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\convo_miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\knowledge_graph.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\README.md"
      },
      "confidence": 0.85,
      "reason": "read in 100% of past sessions in this project"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\chroma.py"
      },
      "confidence": 0.8340000000000001,
      "reason": "filename/path score 6.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\base.py"
      },
      "confidence": 0.78,
      "reason": "mentioned in README.md architecture notes"
    }
  ]
}
```

### Lane: live_bounded

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 4 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 5 | read | `mempalace/mcp_server.py` | 0.89 | current memory MCP server entrypoint |
| 6 | read | `mempalace/hooks_cli.py` | 0.86 | filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture) |
| 7 | read | `mempalace/palace.py` | 0.86 | filename/path score 9.3 (current repo memory architecture) |
| 8 | read | `mempalace/searcher.py` | 0.86 | filename/path score 8.8 (current repo memory architecture) |
| 9 | read | `mempalace/convo_miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 10 | read | `mempalace/miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 11 | read | `mempalace/knowledge_graph.py` | 0.86 | filename/path score 7.8 (current repo memory architecture) |
| 12 | read | `mempalace/README.md` | 0.85 | read in 100% of past sessions in this project |
| 13 | read | `mempalace/backends/chroma.py` | 0.83 | filename/path score 6.8 (current repo memory architecture) |
| 14 | read | `mempalace/backends/base.py` | 0.78 | mentioned in README.md architecture notes |

Hits: `CLAUDE.md`, `README.md`, `pyproject.toml`, `mempalace/palace.py`, `mempalace/searcher.py`, `mempalace/miner.py`, `mempalace/convo_miner.py`, `mempalace/mcp_server.py`, `mempalace/knowledge_graph.py`, `mempalace/hooks_cli.py`, `mempalace/backends/base.py`, `mempalace/backends/chroma.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=07c5064985ae)",
    "logic live_bounded: live used (swi=ok, problog=skipped_budget)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\mcp_server.py"
      },
      "confidence": 0.89,
      "reason": "current memory MCP server entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\hooks_cli.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\palace.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\searcher.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\convo_miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\knowledge_graph.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\README.md"
      },
      "confidence": 0.85,
      "reason": "read in 100% of past sessions in this project"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\chroma.py"
      },
      "confidence": 0.8340000000000001,
      "reason": "filename/path score 6.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\base.py"
      },
      "confidence": 0.78,
      "reason": "mentioned in README.md architecture notes"
    }
  ]
}
```

### Lane: auto

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 4 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 5 | read | `mempalace/mcp_server.py` | 0.89 | current memory MCP server entrypoint |
| 6 | read | `mempalace/hooks_cli.py` | 0.86 | filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture) |
| 7 | read | `mempalace/palace.py` | 0.86 | filename/path score 9.3 (current repo memory architecture) |
| 8 | read | `mempalace/searcher.py` | 0.86 | filename/path score 8.8 (current repo memory architecture) |
| 9 | read | `mempalace/convo_miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 10 | read | `mempalace/miner.py` | 0.86 | filename/path score 8.3 (current repo memory architecture) |
| 11 | read | `mempalace/knowledge_graph.py` | 0.86 | filename/path score 7.8 (current repo memory architecture) |
| 12 | read | `mempalace/README.md` | 0.85 | read in 100% of past sessions in this project |
| 13 | read | `mempalace/backends/chroma.py` | 0.83 | filename/path score 6.8 (current repo memory architecture) |
| 14 | read | `mempalace/backends/base.py` | 0.78 | mentioned in README.md architecture notes |

Hits: `CLAUDE.md`, `README.md`, `pyproject.toml`, `mempalace/palace.py`, `mempalace/searcher.py`, `mempalace/miner.py`, `mempalace/convo_miner.py`, `mempalace/mcp_server.py`, `mempalace/knowledge_graph.py`, `mempalace/hooks_cli.py`, `mempalace/backends/base.py`, `mempalace/backends/chroma.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=07c5064985ae)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\mcp_server.py"
      },
      "confidence": 0.89,
      "reason": "current memory MCP server entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\hooks_cli.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 12.0 (rare/path tokens hooks; current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\palace.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\searcher.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\convo_miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\miner.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.3 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\knowledge_graph.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\README.md"
      },
      "confidence": 0.85,
      "reason": "read in 100% of past sessions in this project"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\chroma.py"
      },
      "confidence": 0.8340000000000001,
      "reason": "filename/path score 6.8 (current repo memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\mempalace\\mempalace\\backends\\base.py"
      },
      "confidence": 0.78,
      "reason": "mentioned in README.md architecture notes"
    }
  ]
}
```

## openai-agents-python

Root: `C:\Users\Oleh\Documents\GitHub\open_ai\openai-agents-python`

### Lane: baseline

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `AGENTS.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `src/agents/run.py` | 0.89 | current SDK runner entrypoint |
| 5 | read | `src/agents/mcp/util.py` | 0.86 | filename/path score 8.6 (low-signal path tokens; current SDK architecture) |
| 6 | read | `src/agents/run_internal/tool_execution.py` | 0.86 | filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture) |
| 7 | read | `src/agents/tracing/model_tracing.py` | 0.86 | filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture) |
| 8 | read | `src/agents/agent.py` | 0.86 | filename/path score 11.1 (low-signal path tokens; current SDK architecture) |
| 9 | read | `src/agents/tool.py` | 0.86 | filename/path score 10.8 (low-signal path tokens; current SDK architecture) |
| 10 | read | `src/agents/models/interface.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 11 | read | `src/agents/models/openai_provider.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 12 | read | `src/agents/models/openai_chatcompletions.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 13 | read | `src/agents/models/openai_responses.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 14 | read | `src/agents/realtime/handoffs.py` | 0.80 | filename/path score 6.1 (low-signal path tokens; current SDK architecture) |

Hits: `AGENTS.md`, `README.md`, `pyproject.toml`, `src/agents/agent.py`, `src/agents/run.py`, `src/agents/tool.py`, `src/agents/run_internal/tool_execution.py`, `src/agents/tracing/model_tracing.py`, `src/agents/models/interface.py`, `src/agents/models/openai_responses.py`, `src/agents/mcp/util.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=ba523e8de531)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run.py"
      },
      "confidence": 0.89,
      "reason": "current SDK runner entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\mcp\\util.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.6 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run_internal\\tool_execution.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tracing\\model_tracing.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\agent.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.1 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tool.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 10.8 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\interface.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_provider.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_chatcompletions.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_responses.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\realtime\\handoffs.py"
      },
      "confidence": 0.804,
      "reason": "filename/path score 6.1 (low-signal path tokens; current SDK architecture)"
    }
  ]
}
```

### Lane: topic_prefer

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `AGENTS.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `src/agents/run.py` | 0.89 | current SDK runner entrypoint |
| 5 | read | `src/agents/mcp/util.py` | 0.86 | filename/path score 8.6 (low-signal path tokens; current SDK architecture) |
| 6 | read | `src/agents/run_internal/tool_execution.py` | 0.86 | filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture) |
| 7 | read | `src/agents/tracing/model_tracing.py` | 0.86 | filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture) |
| 8 | read | `src/agents/agent.py` | 0.86 | filename/path score 11.1 (low-signal path tokens; current SDK architecture) |
| 9 | read | `src/agents/tool.py` | 0.86 | filename/path score 10.8 (low-signal path tokens; current SDK architecture) |
| 10 | read | `src/agents/models/interface.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 11 | read | `src/agents/models/openai_provider.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 12 | read | `src/agents/models/openai_chatcompletions.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 13 | read | `src/agents/models/openai_responses.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 14 | read | `src/agents/realtime/handoffs.py` | 0.80 | filename/path score 6.1 (low-signal path tokens; current SDK architecture) |

Hits: `AGENTS.md`, `README.md`, `pyproject.toml`, `src/agents/agent.py`, `src/agents/run.py`, `src/agents/tool.py`, `src/agents/run_internal/tool_execution.py`, `src/agents/tracing/model_tracing.py`, `src/agents/models/interface.py`, `src/agents/models/openai_responses.py`, `src/agents/mcp/util.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=ba523e8de531)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run.py"
      },
      "confidence": 0.89,
      "reason": "current SDK runner entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\mcp\\util.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.6 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run_internal\\tool_execution.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tracing\\model_tracing.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\agent.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.1 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tool.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 10.8 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\interface.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_provider.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_chatcompletions.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_responses.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\realtime\\handoffs.py"
      },
      "confidence": 0.804,
      "reason": "filename/path score 6.1 (low-signal path tokens; current SDK architecture)"
    }
  ]
}
```

### Lane: cached_overlay

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `AGENTS.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `src/agents/run.py` | 0.89 | current SDK runner entrypoint |
| 5 | read | `src/agents/mcp/util.py` | 0.86 | filename/path score 8.6 (low-signal path tokens; current SDK architecture) |
| 6 | read | `src/agents/run_internal/tool_execution.py` | 0.86 | filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture) |
| 7 | read | `src/agents/tracing/model_tracing.py` | 0.86 | filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture) |
| 8 | read | `src/agents/agent.py` | 0.86 | filename/path score 11.1 (low-signal path tokens; current SDK architecture) |
| 9 | read | `src/agents/tool.py` | 0.86 | filename/path score 10.8 (low-signal path tokens; current SDK architecture) |
| 10 | read | `src/agents/models/interface.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 11 | read | `src/agents/models/openai_provider.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 12 | read | `src/agents/models/openai_chatcompletions.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 13 | read | `src/agents/models/openai_responses.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 14 | read | `src/agents/sandbox/memory/interface.py` | 0.81 | offline logic overlay; SWI selected; ProbLog p=0.90 |

Hits: `AGENTS.md`, `README.md`, `pyproject.toml`, `src/agents/agent.py`, `src/agents/run.py`, `src/agents/tool.py`, `src/agents/run_internal/tool_execution.py`, `src/agents/tracing/model_tracing.py`, `src/agents/models/interface.py`, `src/agents/models/openai_responses.py`, `src/agents/mcp/util.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=ba523e8de531)",
    "logic overlay: 1 candidate(s)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run.py"
      },
      "confidence": 0.89,
      "reason": "current SDK runner entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\mcp\\util.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.6 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run_internal\\tool_execution.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tracing\\model_tracing.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\agent.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.1 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tool.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 10.8 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\interface.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_provider.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_chatcompletions.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_responses.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\sandbox\\memory\\interface.py",
        "source_layer": "cached_overlay",
        "logic_mode": "cached"
      },
      "confidence": 0.8054220000000001,
      "reason": "offline logic overlay; SWI selected; ProbLog p=0.90"
    }
  ]
}
```

### Lane: live_bounded

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `AGENTS.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `src/agents/run.py` | 0.89 | current SDK runner entrypoint |
| 5 | read | `src/agents/mcp/util.py` | 0.86 | filename/path score 8.6 (low-signal path tokens; current SDK architecture) |
| 6 | read | `src/agents/run_internal/tool_execution.py` | 0.86 | filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture) |
| 7 | read | `src/agents/tracing/model_tracing.py` | 0.86 | filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture) |
| 8 | read | `src/agents/agent.py` | 0.86 | filename/path score 11.1 (low-signal path tokens; current SDK architecture) |
| 9 | read | `src/agents/tool.py` | 0.86 | filename/path score 10.8 (low-signal path tokens; current SDK architecture) |
| 10 | read | `src/agents/models/interface.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 11 | read | `src/agents/models/openai_provider.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 12 | read | `src/agents/models/openai_chatcompletions.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 13 | read | `src/agents/models/openai_responses.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 14 | read | `src/agents/sandbox/memory/interface.py` | 0.81 | offline logic overlay; SWI selected; ProbLog p=0.90 |

Hits: `AGENTS.md`, `README.md`, `pyproject.toml`, `src/agents/agent.py`, `src/agents/run.py`, `src/agents/tool.py`, `src/agents/run_internal/tool_execution.py`, `src/agents/tracing/model_tracing.py`, `src/agents/models/interface.py`, `src/agents/models/openai_responses.py`, `src/agents/mcp/util.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=ba523e8de531)",
    "logic live_bounded: 1 candidate(s)",
    "logic live_bounded: live used (swi=timeout, problog=skipped_budget)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run.py"
      },
      "confidence": 0.89,
      "reason": "current SDK runner entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\mcp\\util.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.6 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run_internal\\tool_execution.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tracing\\model_tracing.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\agent.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.1 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tool.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 10.8 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\interface.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_provider.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_chatcompletions.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_responses.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\sandbox\\memory\\interface.py",
        "source_layer": "cached_overlay",
        "logic_mode": "live_bounded"
      },
      "confidence": 0.8054220000000001,
      "reason": "offline logic overlay; SWI selected; ProbLog p=0.90"
    }
  ]
}
```

### Lane: auto

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `AGENTS.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `src/agents/run.py` | 0.89 | current SDK runner entrypoint |
| 5 | read | `src/agents/mcp/util.py` | 0.86 | filename/path score 8.6 (low-signal path tokens; current SDK architecture) |
| 6 | read | `src/agents/run_internal/tool_execution.py` | 0.86 | filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture) |
| 7 | read | `src/agents/tracing/model_tracing.py` | 0.86 | filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture) |
| 8 | read | `src/agents/agent.py` | 0.86 | filename/path score 11.1 (low-signal path tokens; current SDK architecture) |
| 9 | read | `src/agents/tool.py` | 0.86 | filename/path score 10.8 (low-signal path tokens; current SDK architecture) |
| 10 | read | `src/agents/models/interface.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 11 | read | `src/agents/models/openai_provider.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 12 | read | `src/agents/models/openai_chatcompletions.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 13 | read | `src/agents/models/openai_responses.py` | 0.86 | filename/path score 9.1 (rare/path tokens model; current SDK architecture) |
| 14 | read | `src/agents/sandbox/memory/interface.py` | 0.81 | offline logic overlay; SWI selected; ProbLog p=0.90 |

Hits: `AGENTS.md`, `README.md`, `pyproject.toml`, `src/agents/agent.py`, `src/agents/run.py`, `src/agents/tool.py`, `src/agents/run_internal/tool_execution.py`, `src/agents/tracing/model_tracing.py`, `src/agents/models/interface.py`, `src/agents/models/openai_responses.py`, `src/agents/mcp/util.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=ba523e8de531)",
    "logic auto: 1 candidate(s)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run.py"
      },
      "confidence": 0.89,
      "reason": "current SDK runner entrypoint"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\mcp\\util.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.6 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\run_internal\\tool_execution.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 20.2 (rare/path tokens execution; exact path phrase; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tracing\\model_tracing.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 17.9 (rare/path tokens tracing,model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\agent.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.1 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\tool.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 10.8 (low-signal path tokens; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\interface.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_provider.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_chatcompletions.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\models\\openai_responses.py"
      },
      "confidence": 0.86,
      "reason": "filename/path score 9.1 (rare/path tokens model; current SDK architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\open_ai\\openai-agents-python\\src\\agents\\sandbox\\memory\\interface.py",
        "source_layer": "cached_overlay",
        "logic_mode": "auto"
      },
      "confidence": 0.8054220000000001,
      "reason": "offline logic overlay; SWI selected; ProbLog p=0.90"
    }
  ]
}
```

## claude-code

Root: `C:\Users\Oleh\Documents\GitHub\Antropic\claude-code`

### Lane: baseline

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `README.md` | 0.60 | project baseline (README.md) |
| 2 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 3 | read | `plugins/commit-commands/README.md` | 0.80 | compound topical directory `commit-commands` surface |
| 4 | read | `plugins/hookify/README.md` | 0.80 | compound topical directory `hookify` surface |
| 5 | read | `plugins/plugin-dev/README.md` | 0.80 | plugin ecosystem `plugin-dev` surface |
| 6 | read | `plugins/code-review/README.md` | 0.80 | plugin ecosystem `code-review` surface |
| 7 | read | `plugins/security-guidance/hooks/hooks.json` | 0.80 | plugin ecosystem `security-guidance` surface |
| 8 | read | `plugins/security-guidance/hooks/security_reminder_hook.py` | 0.80 | plugin ecosystem `security-guidance` surface |
| 9 | read | `plugins/feature-dev/README.md` | 0.80 | plugin ecosystem `feature-dev` surface |
| 10 | read | `plugins/pr-review-toolkit/README.md` | 0.80 | plugin ecosystem `pr-review-toolkit` surface |
| 11 | read | `plugins/README.md` | 0.78 | compound topical directory `plugins` surface |
| 12 | read | `plugins/agent-sdk-dev/README.md` | 0.78 | compound topical directory `agent-sdk-dev` surface |
| 13 | read | `examples/hooks/bash_command_validator_example.py` | 0.68 | plugin ecosystem example surface |
| 14 | read | `examples/settings/README.md` | 0.68 | plugin ecosystem example surface |

Hits: `README.md`, `SECURITY.md`, `plugins/README.md`, `plugins/plugin-dev/README.md`, `plugins/pr-review-toolkit/README.md`, `plugins/security-guidance/hooks/hooks.json`, `plugins/hookify/README.md`, `plugins/feature-dev/README.md`, `plugins/code-review/README.md`, `plugins/commit-commands/README.md`, `examples/hooks/bash_command_validator_example.py`, `examples/settings/README.md`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.8,
  "notes": [
    "current repo structure scanned (fingerprint=38ab5ed4c77f)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\commit-commands\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `commit-commands` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\hookify\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `hookify` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\plugin-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `plugin-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\code-review\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `code-review` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\hooks.json"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\security_reminder_hook.py"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\feature-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `feature-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\pr-review-toolkit\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `pr-review-toolkit` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `plugins` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\agent-sdk-dev\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `agent-sdk-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\hooks\\bash_command_validator_example.py"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\settings\\README.md"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    }
  ]
}
```

### Lane: topic_prefer

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `README.md` | 0.60 | project baseline (README.md) |
| 2 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 3 | read | `plugins/commit-commands/README.md` | 0.80 | compound topical directory `commit-commands` surface |
| 4 | read | `plugins/hookify/README.md` | 0.80 | compound topical directory `hookify` surface |
| 5 | read | `plugins/plugin-dev/README.md` | 0.80 | plugin ecosystem `plugin-dev` surface |
| 6 | read | `plugins/code-review/README.md` | 0.80 | plugin ecosystem `code-review` surface |
| 7 | read | `plugins/security-guidance/hooks/hooks.json` | 0.80 | plugin ecosystem `security-guidance` surface |
| 8 | read | `plugins/security-guidance/hooks/security_reminder_hook.py` | 0.80 | plugin ecosystem `security-guidance` surface |
| 9 | read | `plugins/feature-dev/README.md` | 0.80 | plugin ecosystem `feature-dev` surface |
| 10 | read | `plugins/pr-review-toolkit/README.md` | 0.80 | plugin ecosystem `pr-review-toolkit` surface |
| 11 | read | `plugins/README.md` | 0.78 | compound topical directory `plugins` surface |
| 12 | read | `plugins/agent-sdk-dev/README.md` | 0.78 | compound topical directory `agent-sdk-dev` surface |
| 13 | read | `examples/hooks/bash_command_validator_example.py` | 0.68 | plugin ecosystem example surface |
| 14 | read | `examples/settings/README.md` | 0.68 | plugin ecosystem example surface |

Hits: `README.md`, `SECURITY.md`, `plugins/README.md`, `plugins/plugin-dev/README.md`, `plugins/pr-review-toolkit/README.md`, `plugins/security-guidance/hooks/hooks.json`, `plugins/hookify/README.md`, `plugins/feature-dev/README.md`, `plugins/code-review/README.md`, `plugins/commit-commands/README.md`, `examples/hooks/bash_command_validator_example.py`, `examples/settings/README.md`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.8,
  "notes": [
    "current repo structure cache-hit (fingerprint=38ab5ed4c77f)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\commit-commands\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `commit-commands` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\hookify\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `hookify` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\plugin-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `plugin-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\code-review\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `code-review` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\hooks.json"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\security_reminder_hook.py"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\feature-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `feature-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\pr-review-toolkit\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `pr-review-toolkit` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `plugins` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\agent-sdk-dev\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `agent-sdk-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\hooks\\bash_command_validator_example.py"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\settings\\README.md"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    }
  ]
}
```

### Lane: cached_overlay

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `README.md` | 0.60 | project baseline (README.md) |
| 2 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 3 | read | `plugins/commit-commands/README.md` | 0.80 | compound topical directory `commit-commands` surface |
| 4 | read | `plugins/hookify/README.md` | 0.80 | compound topical directory `hookify` surface |
| 5 | read | `plugins/plugin-dev/README.md` | 0.80 | plugin ecosystem `plugin-dev` surface |
| 6 | read | `plugins/code-review/README.md` | 0.80 | plugin ecosystem `code-review` surface |
| 7 | read | `plugins/security-guidance/hooks/hooks.json` | 0.80 | plugin ecosystem `security-guidance` surface |
| 8 | read | `plugins/security-guidance/hooks/security_reminder_hook.py` | 0.80 | plugin ecosystem `security-guidance` surface |
| 9 | read | `plugins/feature-dev/README.md` | 0.80 | plugin ecosystem `feature-dev` surface |
| 10 | read | `plugins/pr-review-toolkit/README.md` | 0.80 | plugin ecosystem `pr-review-toolkit` surface |
| 11 | read | `plugins/README.md` | 0.78 | compound topical directory `plugins` surface |
| 12 | read | `plugins/agent-sdk-dev/README.md` | 0.78 | compound topical directory `agent-sdk-dev` surface |
| 13 | read | `examples/hooks/bash_command_validator_example.py` | 0.68 | plugin ecosystem example surface |
| 14 | read | `examples/settings/README.md` | 0.68 | plugin ecosystem example surface |

Hits: `README.md`, `SECURITY.md`, `plugins/README.md`, `plugins/plugin-dev/README.md`, `plugins/pr-review-toolkit/README.md`, `plugins/security-guidance/hooks/hooks.json`, `plugins/hookify/README.md`, `plugins/feature-dev/README.md`, `plugins/code-review/README.md`, `plugins/commit-commands/README.md`, `examples/hooks/bash_command_validator_example.py`, `examples/settings/README.md`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.8,
  "notes": [
    "current repo structure cache-hit (fingerprint=38ab5ed4c77f)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\commit-commands\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `commit-commands` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\hookify\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `hookify` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\plugin-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `plugin-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\code-review\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `code-review` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\hooks.json"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\security_reminder_hook.py"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\feature-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `feature-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\pr-review-toolkit\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `pr-review-toolkit` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `plugins` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\agent-sdk-dev\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `agent-sdk-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\hooks\\bash_command_validator_example.py"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\settings\\README.md"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    }
  ]
}
```

### Lane: live_bounded

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `README.md` | 0.60 | project baseline (README.md) |
| 2 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 3 | read | `plugins/commit-commands/README.md` | 0.80 | compound topical directory `commit-commands` surface |
| 4 | read | `plugins/hookify/README.md` | 0.80 | compound topical directory `hookify` surface |
| 5 | read | `plugins/plugin-dev/README.md` | 0.80 | plugin ecosystem `plugin-dev` surface |
| 6 | read | `plugins/code-review/README.md` | 0.80 | plugin ecosystem `code-review` surface |
| 7 | read | `plugins/security-guidance/hooks/hooks.json` | 0.80 | plugin ecosystem `security-guidance` surface |
| 8 | read | `plugins/security-guidance/hooks/security_reminder_hook.py` | 0.80 | plugin ecosystem `security-guidance` surface |
| 9 | read | `plugins/feature-dev/README.md` | 0.80 | plugin ecosystem `feature-dev` surface |
| 10 | read | `plugins/pr-review-toolkit/README.md` | 0.80 | plugin ecosystem `pr-review-toolkit` surface |
| 11 | read | `plugins/README.md` | 0.78 | compound topical directory `plugins` surface |
| 12 | read | `plugins/agent-sdk-dev/README.md` | 0.78 | compound topical directory `agent-sdk-dev` surface |
| 13 | read | `examples/hooks/bash_command_validator_example.py` | 0.68 | plugin ecosystem example surface |
| 14 | read | `examples/settings/README.md` | 0.68 | plugin ecosystem example surface |

Hits: `README.md`, `SECURITY.md`, `plugins/README.md`, `plugins/plugin-dev/README.md`, `plugins/pr-review-toolkit/README.md`, `plugins/security-guidance/hooks/hooks.json`, `plugins/hookify/README.md`, `plugins/feature-dev/README.md`, `plugins/code-review/README.md`, `plugins/commit-commands/README.md`, `examples/hooks/bash_command_validator_example.py`, `examples/settings/README.md`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.8,
  "notes": [
    "current repo structure cache-hit (fingerprint=38ab5ed4c77f)",
    "logic live_bounded: live used (swi=ok, problog=skipped_budget)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\commit-commands\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `commit-commands` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\hookify\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `hookify` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\plugin-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `plugin-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\code-review\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `code-review` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\hooks.json"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\security_reminder_hook.py"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\feature-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `feature-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\pr-review-toolkit\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `pr-review-toolkit` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `plugins` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\agent-sdk-dev\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `agent-sdk-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\hooks\\bash_command_validator_example.py"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\settings\\README.md"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    }
  ]
}
```

### Lane: auto

Coverage: 12/12 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `README.md` | 0.60 | project baseline (README.md) |
| 2 | read | `SECURITY.md` | 0.60 | project baseline (SECURITY.md) |
| 3 | read | `plugins/commit-commands/README.md` | 0.80 | compound topical directory `commit-commands` surface |
| 4 | read | `plugins/hookify/README.md` | 0.80 | compound topical directory `hookify` surface |
| 5 | read | `plugins/plugin-dev/README.md` | 0.80 | plugin ecosystem `plugin-dev` surface |
| 6 | read | `plugins/code-review/README.md` | 0.80 | plugin ecosystem `code-review` surface |
| 7 | read | `plugins/security-guidance/hooks/hooks.json` | 0.80 | plugin ecosystem `security-guidance` surface |
| 8 | read | `plugins/security-guidance/hooks/security_reminder_hook.py` | 0.80 | plugin ecosystem `security-guidance` surface |
| 9 | read | `plugins/feature-dev/README.md` | 0.80 | plugin ecosystem `feature-dev` surface |
| 10 | read | `plugins/pr-review-toolkit/README.md` | 0.80 | plugin ecosystem `pr-review-toolkit` surface |
| 11 | read | `plugins/README.md` | 0.78 | compound topical directory `plugins` surface |
| 12 | read | `plugins/agent-sdk-dev/README.md` | 0.78 | compound topical directory `agent-sdk-dev` surface |
| 13 | read | `examples/hooks/bash_command_validator_example.py` | 0.68 | plugin ecosystem example surface |
| 14 | read | `examples/settings/README.md` | 0.68 | plugin ecosystem example surface |

Hits: `README.md`, `SECURITY.md`, `plugins/README.md`, `plugins/plugin-dev/README.md`, `plugins/pr-review-toolkit/README.md`, `plugins/security-guidance/hooks/hooks.json`, `plugins/hookify/README.md`, `plugins/feature-dev/README.md`, `plugins/code-review/README.md`, `plugins/commit-commands/README.md`, `examples/hooks/bash_command_validator_example.py`, `examples/settings/README.md`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.8,
  "notes": [
    "current repo structure cache-hit (fingerprint=38ab5ed4c77f)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\SECURITY.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (SECURITY.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\commit-commands\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `commit-commands` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\hookify\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `hookify` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\plugin-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `plugin-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\code-review\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `code-review` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\hooks.json"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\security-guidance\\hooks\\security_reminder_hook.py"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `security-guidance` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\feature-dev\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `feature-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\pr-review-toolkit\\README.md"
      },
      "confidence": 0.8,
      "reason": "plugin ecosystem `pr-review-toolkit` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `plugins` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\plugins\\agent-sdk-dev\\README.md"
      },
      "confidence": 0.78,
      "reason": "compound topical directory `agent-sdk-dev` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\hooks\\bash_command_validator_example.py"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-code\\examples\\settings\\README.md"
      },
      "confidence": 0.68,
      "reason": "plugin ecosystem example surface"
    }
  ]
}
```

## claude-cookbooks

Root: `C:\Users\Oleh\Documents\GitHub\Antropic\claude-cookbooks`

### Lane: baseline

Coverage: 10/10 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `managed_agents/README.md` | 0.80 | compound topical directory `managed_agents` surface |
| 5 | read | `managed_agents/utilities.py` | 0.80 | compound topical directory `managed_agents` surface |
| 6 | read | `patterns/agents/README.md` | 0.80 | compound topical directory `agents` surface |
| 7 | read | `patterns/agents/util.py` | 0.80 | compound topical directory `agents` surface |
| 8 | read | `skills/skill_utils.py` | 0.78 | subsystem `./skill` matches prompt; filename matches 4 prompt token(s) |
| 9 | read | `registry.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 10 | read | `authors.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 11 | read | `tool_use/__init__.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 12 | read | `tool_use/memory_tool.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 13 | read | `skills/README.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |
| 14 | read | `skills/CLAUDE.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |

Hits: `README.md`, `CLAUDE.md`, `pyproject.toml`, `managed_agents/README.md`, `managed_agents/utilities.py`, `patterns/agents/README.md`, `patterns/agents/util.py`, `skills/skill_utils.py`, `tool_use/__init__.py`, `tool_use/memory_tool.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure scanned (fingerprint=13ce8aa90406)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\utilities.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\util.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\skill_utils.py"
      },
      "confidence": 0.78,
      "reason": "subsystem `./skill` matches prompt; filename matches 4 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\registry.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\authors.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\__init__.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\memory_tool.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\README.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\CLAUDE.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    }
  ]
}
```

### Lane: topic_prefer

Coverage: 10/10 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `managed_agents/README.md` | 0.80 | compound topical directory `managed_agents` surface |
| 5 | read | `managed_agents/utilities.py` | 0.80 | compound topical directory `managed_agents` surface |
| 6 | read | `patterns/agents/README.md` | 0.80 | compound topical directory `agents` surface |
| 7 | read | `patterns/agents/util.py` | 0.80 | compound topical directory `agents` surface |
| 8 | read | `skills/skill_utils.py` | 0.78 | subsystem `./skill` matches prompt; filename matches 4 prompt token(s) |
| 9 | read | `registry.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 10 | read | `authors.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 11 | read | `tool_use/__init__.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 12 | read | `tool_use/memory_tool.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 13 | read | `skills/README.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |
| 14 | read | `skills/CLAUDE.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |

Hits: `README.md`, `CLAUDE.md`, `pyproject.toml`, `managed_agents/README.md`, `managed_agents/utilities.py`, `patterns/agents/README.md`, `patterns/agents/util.py`, `skills/skill_utils.py`, `tool_use/__init__.py`, `tool_use/memory_tool.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=13ce8aa90406)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\utilities.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\util.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\skill_utils.py"
      },
      "confidence": 0.78,
      "reason": "subsystem `./skill` matches prompt; filename matches 4 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\registry.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\authors.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\__init__.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\memory_tool.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\README.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\CLAUDE.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    }
  ]
}
```

### Lane: cached_overlay

Coverage: 10/10 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `managed_agents/README.md` | 0.80 | compound topical directory `managed_agents` surface |
| 5 | read | `managed_agents/utilities.py` | 0.80 | compound topical directory `managed_agents` surface |
| 6 | read | `patterns/agents/README.md` | 0.80 | compound topical directory `agents` surface |
| 7 | read | `patterns/agents/util.py` | 0.80 | compound topical directory `agents` surface |
| 8 | read | `skills/skill_utils.py` | 0.78 | subsystem `./skill` matches prompt; filename matches 4 prompt token(s) |
| 9 | read | `registry.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 10 | read | `authors.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 11 | read | `tool_use/__init__.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 12 | read | `tool_use/memory_tool.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 13 | read | `skills/README.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |
| 14 | read | `skills/CLAUDE.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |

Hits: `README.md`, `CLAUDE.md`, `pyproject.toml`, `managed_agents/README.md`, `managed_agents/utilities.py`, `patterns/agents/README.md`, `patterns/agents/util.py`, `skills/skill_utils.py`, `tool_use/__init__.py`, `tool_use/memory_tool.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=13ce8aa90406)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\utilities.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\util.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\skill_utils.py"
      },
      "confidence": 0.78,
      "reason": "subsystem `./skill` matches prompt; filename matches 4 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\registry.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\authors.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\__init__.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\memory_tool.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\README.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\CLAUDE.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    }
  ]
}
```

### Lane: live_bounded

Coverage: 10/10 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `tool_use/memory_demo/sample_code/cache_manager.py` | 0.84 | live logic facts; SWI-Prolog selected |
| 5 | read | `managed_agents/README.md` | 0.80 | compound topical directory `managed_agents` surface |
| 6 | read | `managed_agents/utilities.py` | 0.80 | compound topical directory `managed_agents` surface |
| 7 | read | `patterns/agents/README.md` | 0.80 | compound topical directory `agents` surface |
| 8 | read | `patterns/agents/util.py` | 0.80 | compound topical directory `agents` surface |
| 9 | read | `skills/skill_utils.py` | 0.78 | subsystem `./skill` matches prompt; filename matches 4 prompt token(s) |
| 10 | read | `registry.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 11 | read | `authors.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 12 | read | `tool_use/__init__.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 13 | read | `tool_use/memory_tool.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 14 | read | `skills/README.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |

Hits: `README.md`, `CLAUDE.md`, `pyproject.toml`, `managed_agents/README.md`, `managed_agents/utilities.py`, `patterns/agents/README.md`, `patterns/agents/util.py`, `skills/skill_utils.py`, `tool_use/__init__.py`, `tool_use/memory_tool.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=13ce8aa90406)",
    "logic live_bounded: 1 candidate(s)",
    "logic live_bounded: live used (swi=ok, problog=skipped_budget)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\memory_demo\\sample_code\\cache_manager.py",
        "source_layer": "live_swi",
        "logic_mode": "live_bounded"
      },
      "confidence": 0.84,
      "reason": "live logic facts; SWI-Prolog selected"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\utilities.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\util.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\skill_utils.py"
      },
      "confidence": 0.78,
      "reason": "subsystem `./skill` matches prompt; filename matches 4 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\registry.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\authors.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\__init__.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\memory_tool.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\README.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    }
  ]
}
```

### Lane: auto

Coverage: 10/10 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `README.md` | 0.60 | project baseline (README.md) |
| 3 | read | `pyproject.toml` | 0.60 | project baseline (pyproject.toml) |
| 4 | read | `managed_agents/README.md` | 0.80 | compound topical directory `managed_agents` surface |
| 5 | read | `managed_agents/utilities.py` | 0.80 | compound topical directory `managed_agents` surface |
| 6 | read | `patterns/agents/README.md` | 0.80 | compound topical directory `agents` surface |
| 7 | read | `patterns/agents/util.py` | 0.80 | compound topical directory `agents` surface |
| 8 | read | `skills/skill_utils.py` | 0.78 | subsystem `./skill` matches prompt; filename matches 4 prompt token(s) |
| 9 | read | `registry.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 10 | read | `authors.yaml` | 0.78 | mentioned in CLAUDE.md architecture notes |
| 11 | read | `tool_use/__init__.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 12 | read | `tool_use/memory_tool.py` | 0.69 | filename/path score 3.3 (rare/path tokens cookbook) |
| 13 | read | `skills/README.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |
| 14 | read | `skills/CLAUDE.md` | 0.55 | subsystem `./skill` matches prompt; filename matches 0 prompt token(s) |

Hits: `README.md`, `CLAUDE.md`, `pyproject.toml`, `managed_agents/README.md`, `managed_agents/utilities.py`, `patterns/agents/README.md`, `patterns/agents/util.py`, `skills/skill_utils.py`, `tool_use/__init__.py`, `tool_use/memory_tool.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=13ce8aa90406)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\pyproject.toml"
      },
      "confidence": 0.6,
      "reason": "project baseline (pyproject.toml)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\managed_agents\\utilities.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `managed_agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\README.md"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\patterns\\agents\\util.py"
      },
      "confidence": 0.8,
      "reason": "compound topical directory `agents` surface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\skill_utils.py"
      },
      "confidence": 0.78,
      "reason": "subsystem `./skill` matches prompt; filename matches 4 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\registry.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\authors.yaml"
      },
      "confidence": 0.78,
      "reason": "mentioned in CLAUDE.md architecture notes"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\__init__.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\tool_use\\memory_tool.py"
      },
      "confidence": 0.6939679941923704,
      "reason": "filename/path score 3.3 (rare/path tokens cookbook)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\README.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Antropic\\claude-cookbooks\\skills\\CLAUDE.md"
      },
      "confidence": 0.55,
      "reason": "subsystem `./skill` matches prompt; filename matches 0 prompt token(s)"
    }
  ]
}
```

## Cognos

Root: `C:\Users\Oleh\Documents\GitHub\Cognos`

### Lane: baseline

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `AGENTS.md` | 0.95 | project baseline (AGENTS.md) |
| 3 | read | `README.md` | 0.60 | project baseline (README.md) |
| 4 | read | `CMakeLists.txt` | 0.60 | project baseline (CMakeLists.txt) |
| 5 | read | `src/orchestration/team_orchestrator.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 6 | read | `src/orchestration/evidence_fusion.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 7 | read | `src/core/probability.h` | 0.86 | filename/path score 8.4 (source-kind boost; current logic/memory architecture) |
| 8 | read | `src/training/memory_consolidator.h` | 0.86 | filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 9 | read | `src/logic/problog_bridge.h` | 0.86 | filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost) |
| 10 | read | `src/logic/solver_bridge.h` | 0.86 | filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture) |
| 11 | read | `src/memory/knowledge_base.h` | 0.86 | filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 12 | read | `src/logic/problog_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |
| 13 | read | `tools/problog_bridge.py` | 0.84 | companion implementation/helper for selected interface |
| 14 | read | `src/logic/solver_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `CMakeLists.txt`, `src/memory/knowledge_base.h`, `src/logic/problog_bridge.h`, `src/logic/problog_bridge.cpp`, `src/logic/solver_bridge.h`, `src/core/probability.h`, `src/training/memory_consolidator.h`, `src/orchestration/team_orchestrator.h`, `src/orchestration/evidence_fusion.h`, `tools/problog_bridge.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=a58e163e56db)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (AGENTS.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CMakeLists.txt"
      },
      "confidence": 0.6,
      "reason": "project baseline (CMakeLists.txt)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\team_orchestrator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\evidence_fusion.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\core\\probability.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.4 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\training\\memory_consolidator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\memory\\knowledge_base.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\tools\\problog_bridge.py"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    }
  ]
}
```

### Lane: topic_prefer

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `AGENTS.md` | 0.95 | project baseline (AGENTS.md) |
| 3 | read | `README.md` | 0.60 | project baseline (README.md) |
| 4 | read | `CMakeLists.txt` | 0.60 | project baseline (CMakeLists.txt) |
| 5 | read | `src/orchestration/team_orchestrator.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 6 | read | `src/orchestration/evidence_fusion.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 7 | read | `src/core/probability.h` | 0.86 | filename/path score 8.4 (source-kind boost; current logic/memory architecture) |
| 8 | read | `src/training/memory_consolidator.h` | 0.86 | filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 9 | read | `src/logic/problog_bridge.h` | 0.86 | filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost) |
| 10 | read | `src/logic/solver_bridge.h` | 0.86 | filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture) |
| 11 | read | `src/memory/knowledge_base.h` | 0.86 | filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 12 | read | `src/logic/problog_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |
| 13 | read | `tools/problog_bridge.py` | 0.84 | companion implementation/helper for selected interface |
| 14 | read | `src/logic/solver_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `CMakeLists.txt`, `src/memory/knowledge_base.h`, `src/logic/problog_bridge.h`, `src/logic/problog_bridge.cpp`, `src/logic/solver_bridge.h`, `src/core/probability.h`, `src/training/memory_consolidator.h`, `src/orchestration/team_orchestrator.h`, `src/orchestration/evidence_fusion.h`, `tools/problog_bridge.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=a58e163e56db)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (AGENTS.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CMakeLists.txt"
      },
      "confidence": 0.6,
      "reason": "project baseline (CMakeLists.txt)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\team_orchestrator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\evidence_fusion.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\core\\probability.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.4 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\training\\memory_consolidator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\memory\\knowledge_base.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\tools\\problog_bridge.py"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    }
  ]
}
```

### Lane: cached_overlay

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `AGENTS.md` | 0.95 | project baseline (AGENTS.md) |
| 3 | read | `README.md` | 0.60 | project baseline (README.md) |
| 4 | read | `CMakeLists.txt` | 0.60 | project baseline (CMakeLists.txt) |
| 5 | read | `src/orchestration/team_orchestrator.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 6 | read | `src/orchestration/evidence_fusion.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 7 | read | `src/core/probability.h` | 0.86 | filename/path score 8.4 (source-kind boost; current logic/memory architecture) |
| 8 | read | `src/training/memory_consolidator.h` | 0.86 | filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 9 | read | `src/logic/problog_bridge.h` | 0.86 | filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost) |
| 10 | read | `src/logic/solver_bridge.h` | 0.86 | filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture) |
| 11 | read | `src/memory/knowledge_base.h` | 0.86 | filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 12 | read | `src/logic/problog_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |
| 13 | read | `tools/problog_bridge.py` | 0.84 | companion implementation/helper for selected interface |
| 14 | read | `src/logic/solver_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `CMakeLists.txt`, `src/memory/knowledge_base.h`, `src/logic/problog_bridge.h`, `src/logic/problog_bridge.cpp`, `src/logic/solver_bridge.h`, `src/core/probability.h`, `src/training/memory_consolidator.h`, `src/orchestration/team_orchestrator.h`, `src/orchestration/evidence_fusion.h`, `tools/problog_bridge.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=a58e163e56db)",
    "logic overlay: 1 candidate(s)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (AGENTS.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CMakeLists.txt"
      },
      "confidence": 0.6,
      "reason": "project baseline (CMakeLists.txt)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\team_orchestrator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\evidence_fusion.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\core\\probability.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.4 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\training\\memory_consolidator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\memory\\knowledge_base.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\tools\\problog_bridge.py"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    }
  ]
}
```

### Lane: live_bounded

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `AGENTS.md` | 0.95 | project baseline (AGENTS.md) |
| 3 | read | `README.md` | 0.60 | project baseline (README.md) |
| 4 | read | `CMakeLists.txt` | 0.60 | project baseline (CMakeLists.txt) |
| 5 | read | `src/orchestration/team_orchestrator.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 6 | read | `src/orchestration/evidence_fusion.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 7 | read | `src/core/probability.h` | 0.86 | filename/path score 8.4 (source-kind boost; current logic/memory architecture) |
| 8 | read | `src/training/memory_consolidator.h` | 0.86 | filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 9 | read | `src/logic/problog_bridge.h` | 0.86 | filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost) |
| 10 | read | `src/logic/solver_bridge.h` | 0.86 | filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture) |
| 11 | read | `src/memory/knowledge_base.h` | 0.86 | filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 12 | read | `src/logic/problog_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |
| 13 | read | `tools/problog_bridge.py` | 0.84 | companion implementation/helper for selected interface |
| 14 | read | `src/logic/solver_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `CMakeLists.txt`, `src/memory/knowledge_base.h`, `src/logic/problog_bridge.h`, `src/logic/problog_bridge.cpp`, `src/logic/solver_bridge.h`, `src/core/probability.h`, `src/training/memory_consolidator.h`, `src/orchestration/team_orchestrator.h`, `src/orchestration/evidence_fusion.h`, `tools/problog_bridge.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=a58e163e56db)",
    "logic live_bounded: 1 candidate(s)",
    "logic live_bounded: live used (swi=ok, problog=timeout)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (AGENTS.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CMakeLists.txt"
      },
      "confidence": 0.6,
      "reason": "project baseline (CMakeLists.txt)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\team_orchestrator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\evidence_fusion.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\core\\probability.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.4 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\training\\memory_consolidator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\memory\\knowledge_base.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\tools\\problog_bridge.py"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    }
  ]
}
```

### Lane: auto

Coverage: 13/13 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.95 | project baseline (CLAUDE.md) |
| 2 | read | `AGENTS.md` | 0.95 | project baseline (AGENTS.md) |
| 3 | read | `README.md` | 0.60 | project baseline (README.md) |
| 4 | read | `CMakeLists.txt` | 0.60 | project baseline (CMakeLists.txt) |
| 5 | read | `src/orchestration/team_orchestrator.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 6 | read | `src/orchestration/evidence_fusion.h` | 0.86 | filename/path score 7.9 (source-kind boost; current logic/memory architecture) |
| 7 | read | `src/core/probability.h` | 0.86 | filename/path score 8.4 (source-kind boost; current logic/memory architecture) |
| 8 | read | `src/training/memory_consolidator.h` | 0.86 | filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 9 | read | `src/logic/problog_bridge.h` | 0.86 | filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost) |
| 10 | read | `src/logic/solver_bridge.h` | 0.86 | filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture) |
| 11 | read | `src/memory/knowledge_base.h` | 0.86 | filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture) |
| 12 | read | `src/logic/problog_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |
| 13 | read | `tools/problog_bridge.py` | 0.84 | companion implementation/helper for selected interface |
| 14 | read | `src/logic/solver_bridge.cpp` | 0.84 | companion implementation/helper for selected interface |

Hits: `CLAUDE.md`, `AGENTS.md`, `README.md`, `CMakeLists.txt`, `src/memory/knowledge_base.h`, `src/logic/problog_bridge.h`, `src/logic/problog_bridge.cpp`, `src/logic/solver_bridge.h`, `src/core/probability.h`, `src/training/memory_consolidator.h`, `src/orchestration/team_orchestrator.h`, `src/orchestration/evidence_fusion.h`, `tools/problog_bridge.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.95,
  "notes": [
    "current repo structure cache-hit (fingerprint=a58e163e56db)",
    "logic auto: 1 candidate(s)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CLAUDE.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (CLAUDE.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\AGENTS.md"
      },
      "confidence": 0.95,
      "reason": "project baseline (AGENTS.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\README.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (README.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\CMakeLists.txt"
      },
      "confidence": 0.6,
      "reason": "project baseline (CMakeLists.txt)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\team_orchestrator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\orchestration\\evidence_fusion.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 7.9 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\core\\probability.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 8.4 (source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\training\\memory_consolidator.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 11.6 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 23.0 (rare/path tokens logic,problog,bridge; exact path phrase; source-kind boost)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 15.5 (rare/path tokens logic,bridge; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\memory\\knowledge_base.h"
      },
      "confidence": 0.86,
      "reason": "filename/path score 13.1 (rare/path tokens memory; source-kind boost; current logic/memory architecture)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\problog_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\tools\\problog_bridge.py"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Cognos\\src\\logic\\solver_bridge.cpp"
      },
      "confidence": 0.84,
      "reason": "companion implementation/helper for selected interface"
    }
  ]
}
```

## Wizard_Erasmus

Root: `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`

### Lane: baseline

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 0.85) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 0.85) |
| 3 | read | `README.md` | 0.64 | project baseline (README.md) (+local repo history weight 0.80) |
| 4 | read | `docs/repo_navigation_index.md` | 0.60 | project baseline (docs/repo_navigation_index.md) |
| 5 | read | `docs/mcp_navigation_index.md` | 0.60 | project baseline (docs/mcp_navigation_index.md) |
| 6 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 7 | read | `src/mcp/move_predictor.py` | 0.93 | current first_moves predictor core |
| 8 | read | `src/mcp/hooks/first_moves_hook.py` | 0.91 | current first_moves hook dispatcher |
| 9 | read | `src/mcp/codex_preflight.py` | 0.90 | current first_moves Codex preflight |
| 10 | read | `src/mcp/hooks/first_moves_hit_tracker_hook.py` | 0.90 | current first_moves feedback hook |
| 11 | read | `tests/test_first_moves.py` | 0.89 | current first_moves regression tests |
| 12 | read | `src/mcp/first_moves_db.py` | 0.89 | current first_moves feedback/cache store |
| 13 | read | `scripts/ab_test_first_moves.py` | 0.88 | related first_moves/preflight source neighbor |
| 14 | read | `src/mcp/session_start_hook.py` | 0.88 | current first_moves refresh hook |

Hits: `CLAUDE.md`, `AGENTS.md`, `docs/repo_navigation_index.md`, `docs/mcp_navigation_index.md`, `src/mcp/move_predictor.py`, `src/mcp/first_moves_db.py`, `src/mcp/hooks/first_moves_hook.py`, `src/mcp/hooks/first_moves_hit_tracker_hook.py`, `src/mcp/codex_preflight.py`, `tests/test_first_moves.py`, `scripts/ab_test_first_moves.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=8f2e3df975c9)",
    "topic shards: 1 candidate(s)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\README.md"
      },
      "confidence": 0.6400333863451708,
      "reason": "project baseline (README.md) (+local repo history weight 0.80)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\repo_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/repo_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\mcp_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/mcp_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\move_predictor.py"
      },
      "confidence": 0.93,
      "reason": "current first_moves predictor core"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hook.py"
      },
      "confidence": 0.91,
      "reason": "current first_moves hook dispatcher"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\codex_preflight.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves Codex preflight"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hit_tracker_hook.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves feedback hook"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\tests\\test_first_moves.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves regression tests"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\first_moves_db.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves feedback/cache store"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\scripts\\ab_test_first_moves.py"
      },
      "confidence": 0.88,
      "reason": "related first_moves/preflight source neighbor"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\session_start_hook.py"
      },
      "confidence": 0.88,
      "reason": "current first_moves refresh hook"
    }
  ]
}
```

### Lane: topic_prefer

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 0.85) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 0.85) |
| 3 | read | `README.md` | 0.64 | project baseline (README.md) (+local repo history weight 0.80) |
| 4 | read | `docs/repo_navigation_index.md` | 0.60 | project baseline (docs/repo_navigation_index.md) |
| 5 | read | `docs/mcp_navigation_index.md` | 0.60 | project baseline (docs/mcp_navigation_index.md) |
| 6 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 7 | read | `src/mcp/move_predictor.py` | 0.93 | current first_moves predictor core |
| 8 | read | `src/mcp/hooks/first_moves_hook.py` | 0.91 | current first_moves hook dispatcher |
| 9 | read | `src/mcp/codex_preflight.py` | 0.90 | current first_moves Codex preflight |
| 10 | read | `src/mcp/hooks/first_moves_hit_tracker_hook.py` | 0.90 | current first_moves feedback hook |
| 11 | read | `tests/test_first_moves.py` | 0.89 | current first_moves regression tests |
| 12 | read | `src/mcp/first_moves_db.py` | 0.89 | current first_moves feedback/cache store |
| 13 | read | `scripts/ab_test_first_moves.py` | 0.88 | related first_moves/preflight source neighbor |
| 14 | read | `src/mcp/session_start_hook.py` | 0.88 | current first_moves refresh hook |

Hits: `CLAUDE.md`, `AGENTS.md`, `docs/repo_navigation_index.md`, `docs/mcp_navigation_index.md`, `src/mcp/move_predictor.py`, `src/mcp/first_moves_db.py`, `src/mcp/hooks/first_moves_hook.py`, `src/mcp/hooks/first_moves_hit_tracker_hook.py`, `src/mcp/codex_preflight.py`, `tests/test_first_moves.py`, `scripts/ab_test_first_moves.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=8f2e3df975c9)",
    "topic shards: 1 candidate(s)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\README.md"
      },
      "confidence": 0.6400332487014151,
      "reason": "project baseline (README.md) (+local repo history weight 0.80)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\repo_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/repo_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\mcp_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/mcp_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\move_predictor.py"
      },
      "confidence": 0.93,
      "reason": "current first_moves predictor core"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hook.py"
      },
      "confidence": 0.91,
      "reason": "current first_moves hook dispatcher"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\codex_preflight.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves Codex preflight"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hit_tracker_hook.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves feedback hook"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\tests\\test_first_moves.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves regression tests"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\first_moves_db.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves feedback/cache store"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\scripts\\ab_test_first_moves.py"
      },
      "confidence": 0.88,
      "reason": "related first_moves/preflight source neighbor"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\session_start_hook.py"
      },
      "confidence": 0.88,
      "reason": "current first_moves refresh hook"
    }
  ]
}
```

### Lane: cached_overlay

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 0.85) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 0.85) |
| 3 | read | `README.md` | 0.64 | project baseline (README.md) (+local repo history weight 0.80) |
| 4 | read | `docs/repo_navigation_index.md` | 0.60 | project baseline (docs/repo_navigation_index.md) |
| 5 | read | `docs/mcp_navigation_index.md` | 0.60 | project baseline (docs/mcp_navigation_index.md) |
| 6 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 7 | read | `src/mcp/move_predictor.py` | 0.93 | current first_moves predictor core |
| 8 | read | `src/mcp/hooks/first_moves_hook.py` | 0.91 | current first_moves hook dispatcher |
| 9 | read | `src/mcp/codex_preflight.py` | 0.90 | current first_moves Codex preflight |
| 10 | read | `src/mcp/hooks/first_moves_hit_tracker_hook.py` | 0.90 | current first_moves feedback hook |
| 11 | read | `tests/test_first_moves.py` | 0.89 | current first_moves regression tests |
| 12 | read | `src/mcp/first_moves_db.py` | 0.89 | current first_moves feedback/cache store |
| 13 | read | `scripts/ab_test_first_moves.py` | 0.88 | related first_moves/preflight source neighbor |
| 14 | read | `src/mcp/session_start_hook.py` | 0.88 | current first_moves refresh hook |

Hits: `CLAUDE.md`, `AGENTS.md`, `docs/repo_navigation_index.md`, `docs/mcp_navigation_index.md`, `src/mcp/move_predictor.py`, `src/mcp/first_moves_db.py`, `src/mcp/hooks/first_moves_hook.py`, `src/mcp/hooks/first_moves_hit_tracker_hook.py`, `src/mcp/codex_preflight.py`, `tests/test_first_moves.py`, `scripts/ab_test_first_moves.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=8f2e3df975c9)",
    "topic shards: 1 candidate(s)",
    "logic overlay skipped: repo fingerprint mismatch"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\README.md"
      },
      "confidence": 0.6400331110581325,
      "reason": "project baseline (README.md) (+local repo history weight 0.80)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\repo_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/repo_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\mcp_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/mcp_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\move_predictor.py"
      },
      "confidence": 0.93,
      "reason": "current first_moves predictor core"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hook.py"
      },
      "confidence": 0.91,
      "reason": "current first_moves hook dispatcher"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\codex_preflight.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves Codex preflight"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hit_tracker_hook.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves feedback hook"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\tests\\test_first_moves.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves regression tests"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\first_moves_db.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves feedback/cache store"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\scripts\\ab_test_first_moves.py"
      },
      "confidence": 0.88,
      "reason": "related first_moves/preflight source neighbor"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\session_start_hook.py"
      },
      "confidence": 0.88,
      "reason": "current first_moves refresh hook"
    }
  ]
}
```

### Lane: live_bounded

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 0.85) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 0.85) |
| 3 | read | `README.md` | 0.64 | project baseline (README.md) (+local repo history weight 0.80) |
| 4 | read | `docs/repo_navigation_index.md` | 0.60 | project baseline (docs/repo_navigation_index.md) |
| 5 | read | `docs/mcp_navigation_index.md` | 0.60 | project baseline (docs/mcp_navigation_index.md) |
| 6 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 7 | read | `src/mcp/move_predictor.py` | 0.93 | current first_moves predictor core |
| 8 | read | `src/mcp/hooks/first_moves_hook.py` | 0.91 | current first_moves hook dispatcher |
| 9 | read | `src/mcp/codex_preflight.py` | 0.90 | current first_moves Codex preflight |
| 10 | read | `src/mcp/hooks/first_moves_hit_tracker_hook.py` | 0.90 | current first_moves feedback hook |
| 11 | read | `tests/test_first_moves.py` | 0.89 | current first_moves regression tests |
| 12 | read | `src/mcp/first_moves_db.py` | 0.89 | current first_moves feedback/cache store |
| 13 | read | `scripts/ab_test_first_moves.py` | 0.88 | related first_moves/preflight source neighbor |
| 14 | read | `src/mcp/session_start_hook.py` | 0.88 | current first_moves refresh hook |

Hits: `CLAUDE.md`, `AGENTS.md`, `docs/repo_navigation_index.md`, `docs/mcp_navigation_index.md`, `src/mcp/move_predictor.py`, `src/mcp/first_moves_db.py`, `src/mcp/hooks/first_moves_hook.py`, `src/mcp/hooks/first_moves_hit_tracker_hook.py`, `src/mcp/codex_preflight.py`, `tests/test_first_moves.py`, `scripts/ab_test_first_moves.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=8f2e3df975c9)",
    "topic shards: 1 candidate(s)",
    "logic overlay skipped: repo fingerprint mismatch",
    "logic live_bounded: 1 candidate(s)",
    "logic live_bounded: live used (swi=skipped_budget, problog=skipped_budget)"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\README.md"
      },
      "confidence": 0.6400329734153232,
      "reason": "project baseline (README.md) (+local repo history weight 0.80)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\repo_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/repo_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\mcp_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/mcp_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\move_predictor.py"
      },
      "confidence": 0.93,
      "reason": "current first_moves predictor core"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hook.py"
      },
      "confidence": 0.91,
      "reason": "current first_moves hook dispatcher"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\codex_preflight.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves Codex preflight"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hit_tracker_hook.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves feedback hook"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\tests\\test_first_moves.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves regression tests"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\first_moves_db.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves feedback/cache store"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\scripts\\ab_test_first_moves.py"
      },
      "confidence": 0.88,
      "reason": "related first_moves/preflight source neighbor"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\session_start_hook.py"
      },
      "confidence": 0.88,
      "reason": "current first_moves refresh hook"
    }
  ]
}
```

### Lane: auto

Coverage: 11/11 expected reads in top predictor reads.

| # | Kind | Path | Confidence | Reason |
|---:|---|---|---:|---|
| 1 | read | `CLAUDE.md` | 0.99 | project baseline (CLAUDE.md) (+local repo history weight 0.85) |
| 2 | read | `AGENTS.md` | 0.99 | project baseline (AGENTS.md) (+local repo history weight 0.85) |
| 3 | read | `README.md` | 0.64 | project baseline (README.md) (+local repo history weight 0.80) |
| 4 | read | `docs/repo_navigation_index.md` | 0.60 | project baseline (docs/repo_navigation_index.md) |
| 5 | read | `docs/mcp_navigation_index.md` | 0.60 | project baseline (docs/mcp_navigation_index.md) |
| 6 | read | `CMakeLists.txt` | 0.65 | project baseline (CMakeLists.txt) (+local repo history weight 1.00) |
| 7 | read | `src/mcp/move_predictor.py` | 0.93 | current first_moves predictor core |
| 8 | read | `src/mcp/hooks/first_moves_hook.py` | 0.91 | current first_moves hook dispatcher |
| 9 | read | `src/mcp/codex_preflight.py` | 0.90 | current first_moves Codex preflight |
| 10 | read | `src/mcp/hooks/first_moves_hit_tracker_hook.py` | 0.90 | current first_moves feedback hook |
| 11 | read | `tests/test_first_moves.py` | 0.89 | current first_moves regression tests |
| 12 | read | `src/mcp/first_moves_db.py` | 0.89 | current first_moves feedback/cache store |
| 13 | read | `scripts/ab_test_first_moves.py` | 0.88 | related first_moves/preflight source neighbor |
| 14 | read | `src/mcp/session_start_hook.py` | 0.88 | current first_moves refresh hook |

Hits: `CLAUDE.md`, `AGENTS.md`, `docs/repo_navigation_index.md`, `docs/mcp_navigation_index.md`, `src/mcp/move_predictor.py`, `src/mcp/first_moves_db.py`, `src/mcp/hooks/first_moves_hook.py`, `src/mcp/hooks/first_moves_hit_tracker_hook.py`, `src/mcp/codex_preflight.py`, `tests/test_first_moves.py`, `scripts/ab_test_first_moves.py`

Misses: none

Avoid hits: none

Miss categories: none

Raw JSON:

```json
{
  "intent": "explore",
  "confidence": 0.99,
  "notes": [
    "current repo structure cache-hit (fingerprint=8f2e3df975c9)",
    "topic shards: 1 candidate(s)",
    "logic overlay skipped: repo fingerprint mismatch"
  ],
  "moves": [
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CLAUDE.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (CLAUDE.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\AGENTS.md"
      },
      "confidence": 0.99,
      "reason": "project baseline (AGENTS.md) (+local repo history weight 0.85)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\README.md"
      },
      "confidence": 0.6400327669519966,
      "reason": "project baseline (README.md) (+local repo history weight 0.80)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\repo_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/repo_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\docs\\mcp_navigation_index.md"
      },
      "confidence": 0.6,
      "reason": "project baseline (docs/mcp_navigation_index.md)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\CMakeLists.txt"
      },
      "confidence": 0.65,
      "reason": "project baseline (CMakeLists.txt) (+local repo history weight 1.00)"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\move_predictor.py"
      },
      "confidence": 0.93,
      "reason": "current first_moves predictor core"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hook.py"
      },
      "confidence": 0.91,
      "reason": "current first_moves hook dispatcher"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\codex_preflight.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves Codex preflight"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\hooks\\first_moves_hit_tracker_hook.py"
      },
      "confidence": 0.9,
      "reason": "current first_moves feedback hook"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\tests\\test_first_moves.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves regression tests"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\first_moves_db.py"
      },
      "confidence": 0.89,
      "reason": "current first_moves feedback/cache store"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\scripts\\ab_test_first_moves.py"
      },
      "confidence": 0.88,
      "reason": "related first_moves/preflight source neighbor"
    },
    {
      "kind": "read",
      "payload": {
        "file_path": "C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\session_start_hook.py"
      },
      "confidence": 0.88,
      "reason": "current first_moves refresh hook"
    }
  ]
}
```
