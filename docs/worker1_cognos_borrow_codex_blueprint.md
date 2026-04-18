# Worker 1 Blueprint: Cognos Borrow Audit + Codex-Wide Standard

## Scope and evidence reviewed
- `../Cognos/IMPROVEMENT_REPORT.md`
- `../Cognos/README.md`
- `../Cognos/src/common/command_catalog.cpp`
- `../Cognos/src/common/command_catalog.h`
- `../Cognos/src/common/storage_paths.cpp`
- `../Cognos/src/common/storage_paths.h`
- `../Cognos/src/common/source_identity.cpp`
- `../Cognos/src/common/source_identity.h`
- `../Cognos/src/orchestration/evidence_fusion.cpp`
- `../Cognos/src/orchestration/evidence_fusion.h`
- `../Cognos/src/orchestration/team_orchestrator.cpp`
- `../Cognos/src/orchestration/team_orchestrator.h`
- `README.md`
- `TEAM_APP_IMPROVEMENTS.md`
- `memory/DECISIONS.md`
- `docs/tool_and_hook_rollout.md`
- `config/tool_rollout/ladder.json`
- `src/security/governor.cpp`
- `src/security/governor.h`
- `src/security/hard_blocks.cpp`
- `src/security/hard_blocks.h`
- `src/automation/dab_subprocess.cpp`
- `src/automation/dab_subprocess.h`
- `src/automation/python/dab.py`
- `src/mcp/codex_preflight.py`
- `src/mcp/codex_cli_wrapper.py`
- `src/mcp/codex_bridge_server.py`
- `src/mcp/tool_cache.py`
- `src/mcp/hooks/cache_config.py`
- `src/mcp/hooks/pretool_cache_hook.py`
- `src/mcp/hooks/posttool_cache_hook.py`
- `src/mcp/hooks/edit_invalidate_hook.py`
- `src/team_app/environment_service.cpp`

## Non-negotiable invariants (blocking)
1. Do not bypass `src/security/governor.h` / `src/security/governor.cpp`.
2. Do not weaken `src/security/hard_blocks.h` / `src/security/hard_blocks.cpp`.
3. Preserve C++/Python bridge contract: `src/automation/dab_subprocess.cpp` must only accept JSON from `src/automation/python/dab.py`, and must fail closed on malformed/ambiguous payloads.

## Track 1: `Wizard_Erasmus` <- `Cognos` borrow matrix

### Borrow Now (highest value)
| Item | Target path(s) in `Wizard_Erasmus` | Expected gain | Risk | Verification method |
|---|---|---|---|---|
| 1) Portable storage/layout resolver pattern from Cognos `storage_paths` | `src/mcp/wizard_binary.py`, `scripts/wizard_tool_rollout.py`, `src/team_app/environment_service.cpp` | Fewer path regressions across machines and fewer stale absolute-path assumptions | Medium: path resolution bugs can break rollout packs | `python scripts/wizard_tool_rollout.py verify-step --step kb_status`; targeted Team App launch-profile test run |
| 2) Confidence-trace/fusion-style reviewer output from Cognos `evidence_fusion` | `src/team_app/team_workflow_controller.cpp`, `src/team_app/review_attention_utils.h`, `src/team_app/docs/` | Makes Fenrus gating explicit and auditable (why approve/modify/stop) | Medium: over-scoring can create noisy blocks | Team App flow test + assert reviewer trace fields present in artifacts |
| 3) Command-catalog backed help intent from Cognos `command_catalog` | `src/mcp/wizard_mcp_server.py`, `docs/tool_and_hook_rollout.md`, optional `docs/command_catalog.jsonl` | More deterministic operational guidance and less prompt ambiguity in canaries/ops commands | Low: stale catalog entries if not maintained | Unit test for command/help lookup + `python scripts/wizard_tool_rollout.py print-canaries --step kb_status` |
| 4) Deterministic smoke test shape (Cognos-style broad integration checks) | `tests/` and/or `src/mcp/test_*.py`, plus one C++ smoke target under `tests/` | Earlier detection of cross-boundary failures (governor + DAB + wrapper + cache) | Medium: test runtime increase | `cmake --build build && ctest --test-dir build --output-on-failure`; `pytest -q src/mcp/test_dab_integration.py src/mcp/test_tool_cache.py` |

### Adapt Later
| Item | Target path(s) in `Wizard_Erasmus` | Expected gain | Risk | Verification method |
|---|---|---|---|---|
| 5) Source-identity normalization from Cognos `source_identity` | `src/mcp/codex_memory_importer.py`, `src/mcp/history_importer.py`, `src/mcp/wizard_db.py` | Cleaner dedupe for imported memory/provenance from mixed logs | Medium: accidental over-normalization merges distinct records | Focused importer regression tests + memory recall sanity checks |
| 6) Structured mission trace writeback pattern | `src/mcp/cognitive_pulse_hook.py`, `src/mcp/wizard_db.py`, `data/` schema notes | Better postmortem quality for worker stalls and stale states | Medium: DB migration churn | DB migration tests + replay tests for existing sessions |

### Skip (for this repo now)
| Item | Target path(s) in `Wizard_Erasmus` | Expected gain | Risk | Verification method |
|---|---|---|---|---|
| Cognos native training/adapter pipeline (`native-memory-train`, LoRA, GGUF workflow) | `src/team_app/`, `src/mcp/`, `docs/tool_and_hook_rollout.md` | Gain from non-adoption: maintain focus on orchestration/security/tool-governance scope | Risk if accidentally adopted: major complexity increase and scope drift away from Team App/runtime controls | Non-adoption guard: architecture/release checklist must state “no native model-training pipeline introduced in this wave” and CI diff review confirms no new training command surface |
| Cognos visual-runtime stack (`vision/*`, perception replay) | `src/automation/python/dab.py`, `src/automation/dab_subprocess.cpp`, `src/tools/ui_interaction_tool.cpp` | Gain from non-adoption: concentrate effort on hardening existing DAB path instead of parallel subsystem | Risk if accidentally adopted: duplicate automation paths and unclear safety boundary ownership | Non-adoption guard: security design review confirms single automation boundary remains DAB (`dab.py` JSON -> `dab_subprocess.cpp`) and no secondary visual runtime entrypoint added |
| Cognos KB-specific retrieval weighting internals | `src/mcp/wizard_db.py`, `src/mcp/cognitive_pulse_hook.py`, `src/mcp/wizard_mcp_server.py` | Gain from non-adoption: avoid high-churn refactor with low direct payoff to current Codex hooks/tool rollout | Risk if accidentally adopted: destabilized ranking behavior and harder incident diagnosis | Non-adoption guard: rollout PR template requires explicit “operational pattern only, no KB scoring-port” checkbox and reviewer signoff before merge |

## Track 2: Codex-wide standard (all projects)

### Default-everywhere profile (minimal)
1. Tool tier: read-mostly baseline (`kb_status`, `search_symbols`, `smart_context`, `recall_lessons`).
2. Hook tier: cache hooks on (`pretool_cache_hook`, `posttool_cache_hook`, `edit_invalidate_hook`), preflight off by default.
3. Cache/memory hygiene: shared user-level cache with per-agent tagging and TTL policy (`src/mcp/tool_cache.py`, `src/mcp/hooks/cache_config.py`).
4. Build hygiene: mandatory stale-build guard before any build/test command.
5. Verification gate: no promotion without direct verifier + canaries.

### Optional escalation tiers
1. Tier A (`safe_filtered`): current 10-tool read-mostly set from `config/tool_rollout/ladder.json`.
2. Tier B (advisory): enable quiet `codex_preflight` wrapper only after Tier A stability.
3. Tier C (mutation/process): explicit reviewer gate, project-specific opt-in.
4. Tier D (UI automation/DAB): opt-in only, plus extra contract tests and security review.

### Reusable artifacts to add (cross-project)
1. `docs/codex_global_baseline.md` (policy + tier definitions + invariants).
2. `docs/codex_rollout_checklist.md` (step gates, canaries, rollback triggers).
3. `config/tool_rollout/global_baseline.json` (portable default + escalation metadata).
4. `scripts/verify_build_tree.py` (stale build-tree detection and recommended rebuild action).

## Ranked implementation order
1. Define and land global baseline/checklist docs + JSON config schema.
2. Add stale-build detection and wire it into rollout verification.
3. Add governor + DAB contract tests (cross-boundary fail-closed cases).
4. Add reviewer confidence trace output for Team App/Fenrus decisions.
5. Add command-catalog help routing improvements.
6. Add source-identity normalization for imported memory artifacts.
