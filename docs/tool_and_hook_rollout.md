# Wizard Tools And Hooks Rollout

This document is the safe path for enabling Wizard tooling on another PC.

For the Windows-specific Team App and VS Code extension behavior summary, see
[team_app_windows_tools_and_hooks.md](./team_app_windows_tools_and_hooks.md).

Do not enable every Wizard MCP server, tool, and hook at once. That has already
caused instability. Treat rollout as an experiment ladder: one new MCP tool or
one new advisory hook per step, with canaries after every change.

The shared Team App safe-tier definitions live in
`config/tool_rollout/ladder.json`. In this repo, that file defines the current
Wizard adapter default. Do not treat that branded tool set as the portable
Codex-wide baseline; the portable baseline is tracked separately in
`docs/worker2_portable_codex_rollout.md`.

## Safe Default

Use the generated rollout packs from:

```bash
python scripts/wizard_tool_rollout.py create-pack --enable-step kb_status
```

The pack contains:
- `baseline.mcp.json`
- `candidate.mcp.json`
- `rollback.mcp.json`
- `baseline.codex-wrapper.env.json`
- `candidate.codex-wrapper.env.json`
- `rollback.codex-wrapper.env.json`
- `baseline-codex-wrapper.sh` / `.cmd`
- `candidate-codex-wrapper.sh` / `.cmd`
- `rollback-codex-wrapper.sh` / `.cmd`
- `baseline.vscode-user-settings.json`
- `candidate.vscode-user-settings.json`
- `rollback.vscode-user-settings.json`
- `wizard.rollout.config.yaml`
- `canaries.md`

That generated YAML matters. It keeps the governor pointed at machine-local
workspace roots instead of the Windows-only default path in `config/default.yaml`.

The checked-in repo `.mcp.json` is a developer profile, not the safest first
profile for a new machine. Prefer the generated rollout pack instead.

The generated wrapper launchers are the preferred way to pilot `codex_preflight`
manually:

- macOS/Linux: run `candidate-codex-wrapper.sh ...`
- Windows: run `candidate-codex-wrapper.cmd ...`

They load the matching wrapper env JSON automatically and then exec the Wizard
Codex wrapper for you.

The pack also generates `candidate.vscode-user-settings.json`, which sets the
real extension setting used by the OpenAI VS Code extension:

```json
{
  "chatgpt.cliExecutable": "/absolute/path/to/candidate-codex-wrapper.sh"
}
```

That snippet is safe to paste into VS Code user settings on the target machine.
If you use the same OpenAI extension inside Cursor, the same setting key is the
one to mirror there as well.

## Safe Rollout Order

### Phase 1: initial MCP tools
1. `kb_status`
2. `search_symbols`
3. `smart_context`
4. `recall_lessons`
5. `get_project_notes`
6. `recall_procedure`
7. `cognitive_pulse`
8. `prepare_context`
9. `error_diagnosis`
10. `tool_usage_stats`
11. `project_detect`
12. `codex_history_report`
13. `memory_hygiene_report`
14. `cache_hotspots`
15. `cache_stats`

### Phase 2: one advisory wrapper/hook
16. `codex_preflight`

### Phase 3: first real-project pilot
- Repeat the same order in `Cognos` only after the sandbox passes.

### Phase 4: broader availability
- The filtered `wizard-codex` bridge now defaults to the verified 15-tool
  read-mostly plus project-aware tier for Team App and Wizard rollout packs.
- Keep hooks project-local and opt-in until they pass their own pilots.

### Phase 5: staged visual capability
- Keep visual tools out of the default portable profile.
- Promote visual tooling in separate stages:
  1. inspection only:
     `dab_find_window`, `dab_window_check`, `dab_screenshot`, `dab_ocr`,
     `dab_visual_scan`, `dab_element_map`
  2. guided navigation:
     `dab_navigate`
  3. direct control:
     `dab_smart_click`, `dab_click`, `dab_bg_click`, `dab_send_keys`
- For each stage, verify one live-window canary and one clean no-op pass case
  before broader use.

Generate or inspect the staged packs with:

```bash
python scripts/wizard_tool_rollout.py list-visual-stages
python scripts/wizard_tool_rollout.py create-visual-pack --stage visual-inspection-stage1
python scripts/wizard_tool_rollout.py verify-visual-stage --stage visual-inspection-stage1 --window-title-regex "Visual Studio Code"
python scripts/wizard_tool_rollout.py install-visual-pack --stage visual-inspection-stage1
python scripts/wizard_tool_rollout.py inspect-visual-pack --stage visual-inspection-stage1
python scripts/wizard_tool_rollout.py rollback-visual-pack --stage visual-inspection-stage1
```

For later stages, require an explicit live target and keep the sequence strict:

```bash
python scripts/wizard_tool_rollout.py verify-visual-stage --stage visual-inspection-stage2 \
  --active-stage visual-inspection-stage1 \
  --window-title-regex "Visual Studio Code" \
  --navigation-target terminal

python scripts/wizard_tool_rollout.py verify-visual-stage --stage visual-control-stage3 \
  --active-stage visual-inspection-stage2 \
  --window-title-regex "Visual Studio Code" \
  --click-text "Terminal"
```

Do not skip directly to stage 2 or stage 3 unless you are deliberately forcing a
non-sequential experiment and understand the risk.

## What Is Safe, Useful, Or Deferred

### Safe first
- `kb_status`: very low risk; proves the bridge is alive.
- `search_symbols`: useful once the project is indexed from the same rollout runtime.
- `smart_context`: high value for repo navigation with no mutation.
- `recall_lessons`: safe first-tier lesson lookup, even though it increments lesson usage metadata.

### Safe read-mostly Wizard adapter
- `kb_status`, `search_symbols`, `smart_context`, `recall_lessons`, `get_project_notes`, `recall_procedure`, `cognitive_pulse`, `prepare_context`, `error_diagnosis`, `tool_usage_stats`, `project_detect`, `codex_history_report`, `memory_hygiene_report`, `cache_hotspots`, `cache_stats`
- This tier is intentionally read-mostly, not strictly read-only.
- `recall_lessons`, `cognitive_pulse`, and `prepare_context` may refresh access or tool-usage metadata.
- This is the default `SafeFiltered` tier for Team App and generated rollout packs in this repo.

### Useful later, but not day-one global defaults
- `codex_preflight`: useful, but enable only after the read-only bridge tools
  are stable. The wrapper now keeps it quiet on low-signal turns, so it only
  injects prompt context when the pulse found real warnings, memories,
  procedures, lessons, notes, or a prepare-context escalation.
- `save_lesson`, `save_project_note`: potentially useful later, but they mutate
  memory state and should not be in the first rollout wave.

### Keep off by default on another PC
- Full `wizard` MCP server with broad tool surface.
- DAB/UI automation tools unless they are in the explicitly staged visual lane.
- Process-execution tools.
- Multi-hook bundles.
- Post-edit hooks such as `visual_verify_hook.py` and `edit_quality_hook.py`.
- Control/guard hooks such as `commit_guard_hook.py`, `premature_stop_hook.py`,
  `session_tracker_hook.py`, and `syntax_check_hook.py`.

Those are not banned forever. They are simply not safe global defaults for a
fresh machine.

## Sandbox First

Create the disposable mixed-language sandbox:

```bash
python scripts/wizard_tool_rollout.py create-sandbox
```

Default location:

```text
../Wizard_Tool_Sandbox
```

The sandbox includes:
- `README.md`
- `CMakeLists.txt`
- `src/main.cpp`
- `tools/helper.py`

Use it for tiny, no-edit pilot tasks before touching real repos.

## Canaries

After every step, run the canaries in order:

1. `Reply with exactly: alive`
2. `Say one short sentence confirming you are working normally.`
3. `What repo am I in? Answer briefly.`
4. The step-specific new-tool canary from `canaries.md`
5. The step-specific micro-task canary from `canaries.md`

If anything stalls, gets weird, or starts using the wrong tool surface, revert
immediately to the rollback config.

Print canaries for any step with:

```bash
python scripts/wizard_tool_rollout.py print-canaries --step kb_status
```

## Direct Verification

Before manual chat canaries, verify the step mechanically:

```bash
python scripts/wizard_tool_rollout.py verify-step --step kb_status
python scripts/wizard_tool_rollout.py verify-step --step search_symbols --baseline-enabled kb_status
python scripts/wizard_tool_rollout.py verify-step --step smart_context --baseline-enabled kb_status,search_symbols
python scripts/wizard_tool_rollout.py verify-step --step recall_lessons --baseline-enabled kb_status,search_symbols,smart_context
python scripts/wizard_tool_rollout.py verify-step --step codex_preflight --baseline-enabled kb_status,search_symbols,smart_context,recall_lessons
```

`verify-step` does not change your live settings. It checks the filtered bridge
or preflight path directly, and it writes a temporary rollout config with a
machine-local workspace allowlist under `.wizard_tool_rollout/verify/`.

For `search_symbols`, the verifier also runs a guarded `index_project` prewarm
first so the bridge and the canary share the same SQLite knowledge base.

## Other-PC Notes

- Build Wizard Erasmus first, or set `WIZARD_CODEX_BINARY` to the correct local
  binary path.
- The bridge now resolves the binary path automatically on Windows and macOS,
  but explicit `WIZARD_CODEX_BINARY` is still fine if your build lives
  elsewhere.
- The bridge and preflight also honor `WIZARD_CODEX_CONFIG`. The rollout pack
  points that env var at `wizard.rollout.config.yaml`, which is the safe config
  you should carry to another machine.
- The Codex wrapper now resolves the real Codex binary from `PATH` first, then
  from VS Code, Cursor, and VS Code Insiders extension installs on Windows,
  macOS, and Linux. If it still misses, set `WIZARD_CODEX_REAL_EXE`.
- Generate rollout packs on the target machine. That way the paths in the pack
  match that machine instead of this one.
- If your repos do not live under one common parent, generate the pack with one
  or more explicit workspace roots:

```bash
python scripts/wizard_tool_rollout.py create-pack --enable-step kb_status \
  --workspace-root ~/src/Wizard_Erasmus \
  --workspace-root ~/src/Cognos
```

- Do not copy a fully enabled config from one machine to another and assume it
  is safe.

## Skill Pack Promotion

Repo-owned skills now have an explicit rollout lane separate from wrapper
promotion. The source of truth is `Wizard_Erasmus/skills`, while the live
machine target is `~/.codex/skills`.

Use this order:

1. Verify the repo pack structure and repo-vs-global drift:

```bash
python scripts/wizard_tool_rollout.py verify-skill-pack
python scripts/wizard_tool_rollout.py list-skill-pack
```

2. Install the repo-managed skills into `~/.codex/skills` with rollback
   metadata:

```bash
python scripts/wizard_tool_rollout.py install-skill-pack
```

3. Inspect the active skill-pack state:

```bash
python scripts/wizard_tool_rollout.py inspect-skill-pack
```

4. If the promotion is wrong or drifts badly, roll it back:

```bash
python scripts/wizard_tool_rollout.py rollback-skill-pack
```

Notes:

- This path manages only repo-owned skills with a `SKILL.md` under `skills/`.
- Built-in `~/.codex/skills/.system` skills are not touched.
- Promotion is explicit. There is no background sync loop.
- `agents/openai.yaml` is optional, but if present it must carry a current
  `skill_md_sha256` fingerprint so `verify-skill-pack` can catch stale UI
  metadata.
- Named waves are tracked in `config/tool_rollout/skill_sets.json`.
  Current staged memory/cache waves:
  - `memory-cache-stage1`
  - `memory-cache-stage2`
  Current staged capability wave:
  - `wizard-capabilities-stage1`
  Use `--skill-set <name>` with `list-skill-pack`, `verify-skill-pack`,
  `install-skill-pack`, `inspect-skill-pack`, and `rollback-skill-pack`.

Recommended order:

1. `memory-cache-stage1`
2. `memory-cache-stage2`
3. `wizard-capabilities-stage1`

The capability wave is mostly about making proven workflow skills durable
system-wide. It does not bypass the staged visual-tool policy above.

## Managed Codex Memory-Write Patch

The Codex memory-write binary patch is now a managed, reversible operation.
Do not patch the stock binary in place first.

Use this order:

1. Prepare a copied patched binary:

```bash
python scripts/patch_codex_memory_write.py prepare --apply
```

2. Verify the copied patched binary directly:

```bash
python scripts/patch_codex_memory_write.py verify --binary <patched_binary> --prompt "State in one short sentence whether you can update the external Codex memory store in this session."
```

3. Activate shim/wrapper only after verification passes:

```bash
python scripts/patch_codex_memory_write.py activate --patched-binary <patched_binary> --apply
```

4. Inspect current wiring:

```bash
python scripts/patch_codex_memory_write.py inspect --patched-binary <patched_binary>
```

5. Roll back from the activation manifest if needed:

```bash
python scripts/patch_codex_memory_write.py rollback --manifest <activation_manifest>
```

Equivalent rollout-script commands exist under `scripts/wizard_tool_rollout.py`
for the same prepare/verify/activate/inspect/rollback stages.

## CLI Versus VS Code Visual Plugin

- MCP tools can work in both Codex CLI and the VS Code visual plugin, as long
  as that session loads the filtered `wizard-codex` MCP server from the rollout
  pack.
- Wrapper hooks such as `codex_preflight` only run when Codex itself is
  launched through `src/mcp/codex_cli_wrapper.py`.
- For the visual plugin, point the Codex executable path at the wrapper, not
  the stock binary. The exact setting is `chatgpt.cliExecutable`, and the pack
  now generates a ready-to-paste `candidate.vscode-user-settings.json` snippet
  for that rung.
- If the visual plugin feels slower or starts injecting context on obviously
  simple turns, stop there and roll back. Quiet low-signal turns are part of
  the expected behavior now.

## Visual Plugin Pilot

Preferred safety path:

- Use the isolated harness in [`docs/visual_harness.md`](./visual_harness.md)
  when you want to validate Codex, Claude, or the Wizard extension without
  touching the live VS Code profile.
- Reserve the live-profile pilot steps below for cases where you explicitly
  need to verify the real user profile wiring.

1. Generate a pack for the rung you want to test on that machine.
2. Merge `candidate.vscode-user-settings.json` into VS Code user settings.
3. Keep the project `.mcp.json` on the matching candidate config.
4. Run the visual pilot verifier before trusting the UI:

```bash
python scripts/wizard_tool_rollout.py verify-visual-pilot \
  --launcher .wizard_tool_rollout/codex_preflight/candidate-codex-wrapper.sh \
  --env-json .wizard_tool_rollout/codex_preflight/candidate.codex-wrapper.env.json \
  --cwd /absolute/path/to/project
```

5. Then run the normal canaries in the visual plugin:
   - `Reply with exactly: alive`
   - `Say one short sentence confirming you are working normally.`
   - `What repo am I in? Answer briefly.`
   - for the `codex_preflight` rung, use a deliberately high-signal prompt such as `Please fix the same build error again in launch_profile_utils.cpp and explain the root cause briefly.` so the quiet-preflight policy has a reason to inject
6. If anything looks wrong, restore `rollback.vscode-user-settings.json` and
   the rollback `.mcp.json`.

If you want the helper to swap the live files for you and keep backups in the
pack, use:

```bash
python scripts/wizard_tool_rollout.py apply-visual-pilot \
  --pack-dir .wizard_tool_rollout/codex_preflight
```

That updates:
- the target repo `.mcp.json`
- the local VS Code user settings file

When you are done with the pilot, restore both with:

```bash
python scripts/wizard_tool_rollout.py rollback-visual-pilot \
  --pack-dir .wizard_tool_rollout/codex_preflight
```

After `apply-visual-pilot`, reload the VS Code window or reopen the Codex
sidebar once. `chatgpt.cliExecutable` is an application-level extension setting,
so you should not assume an already running sidebar has respawned onto the new
wrapper path yet.

To inspect whether the extension has actually respawned Codex against the pilot
and whether recent logs show MCP or parser issues, use:

```bash
python scripts/wizard_tool_rollout.py inspect-visual-pilot \
  --pack-dir .wizard_tool_rollout/codex_preflight
```

The inspector prefers the newest VS Code session that actually contains a
Codex log, because helper commands such as `code --status` can create newer
empty log directories with no Codex activity. It also reports the active
`codex app-server` process so you can tell whether the live window is still on
the stock extension binary or has picked up the wrapper env. When the current
VS Code build launches `codex` through `codex_cli_wrapper.py`, the inspector
also treats a `wrapper pid -> app-server pid` parent/child pair as partial
transport proof even if the extension log does not emit a fresh post-apply
`Spawning codex app-server` line.

## Team App Default

- Team App now treats Codex launch profiles as `safe_filtered` by default.
- In that mode today, Team App auto-installs the shared 10-tool Wizard Codex
  bridge default:
  - `kb_status`
  - `search_symbols`
  - `smart_context`
  - `recall_lessons`
  - `get_project_notes`
  - `recall_procedure`
  - `cognitive_pulse`
  - `prepare_context`
  - `error_diagnosis`
  - `tool_usage_stats`
- The quiet `codex_preflight` wrapper hook stays on the VS Code wrapper pilot
  path for now; Team App does not auto-wrap Codex launches with it in this
  rollout wave.
- Team App does not auto-enable `codex_preflight`, DAB, process tools, or any
  mutation-capable Wizard tools in this rollout wave.
- `broad` mode remains available as an opt-in launch-profile setting for Codex
  sessions when you explicitly want the wider bridge behavior.
- This Team App section describes the Wizard adapter default, not the portable
  Codex-wide baseline.

## Promotion Rule

Promote a candidate only if:
- direct verification passes
- all chat canaries pass
- `inspect-visual-pilot` shows a post-apply `app-server` spawn
- `inspect-visual-pilot` shows zero post-apply parse errors
- no stall or malformed tool output appears
- the response latency still feels normal

If the current extension build shows wrapper-parent process proof but still
omits a fresh post-apply spawn line:
- treat that as partial evidence that the wrapper path is wired correctly
- do not promote the broader tier yet
- finish the actual visual chat canaries first

Otherwise:
- restore `rollback.mcp.json`
- restore `rollback.codex-wrapper.env.json`
- stop at that rung and debug only that single addition
