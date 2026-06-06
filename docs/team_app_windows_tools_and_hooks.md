# Team App And VS Code Extension: Windows Tool And Hook Enablement

This is the short practical guide for another Windows PC.

## Short Answer

- Team App can enable the checked safe Wizard Codex tools automatically on Windows.
- Team App does not currently auto-enable wrapper hooks.
- The VS Code product extension also does not auto-enable wrapper hooks.
- `codex_preflight` still needs the wrapper path and should stay manual/project-local.

## What Team App Enables Automatically

When all of these are true:

- the launch preset is `Codex`
- `wizard_bridge_mode` is `SafeFiltered`
- Codex CLI is installed and resolvable
- Python is installed and resolvable
- Team App can find the Wizard bridge binary and `src/mcp/codex_bridge_server.py`

Team App automatically provisions the filtered `wizard-codex` MCP bridge for that machine.

That means Team App writes a machine-local rollout config and installs the MCP server with:

- `WIZARD_CODEX_BINARY=<resolved bridge binary>`
- `WIZARD_CODEX_ALLOWED_TOOLS=<safe filtered tool csv>`
- `WIZARD_CODEX_CONFIG=<machine-local rollout yaml>`

No separate manual `codex mcp add wizard-codex ...` step should be required in the normal Team App path on Windows.

## SafeFiltered Tools

These are the current auto-enabled `SafeFiltered` tools:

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
- `project_detect`
- `codex_history_report`
- `memory_hygiene_report`
- `cache_hotspots`
- `cache_stats`
- `first_moves_predict`
- `first_moves_logic_advice`
- `first_moves_stats`

This is the verified read-mostly plus project-aware tier.

## Verification Canary

After provisioning or repairing the Codex MCP bridge, run:

```powershell
python scripts/verify_codex_first_moves_mcp.py --project-root "C:\Users\Oleh\Documents\GitHub\DonutGame" --prompt "fix workshop panel consistency"
```

The canary checks `codex mcp get wizard-codex --json`, starts the bridge with
the configured environment, verifies `tools/list` contains the `first_moves_*`
tools, and calls `first_moves_predict` against the target project.

## Broad Mode

If `wizard_bridge_mode` is `Broad`, Team App still provisions the `wizard-codex` MCP bridge, but without the filtered allowlist.

Use that only when you deliberately want the broader Wizard bridge surface and accept more risk.

## What Is Not Automatic

These are not auto-enabled by Team App on Windows:

- `codex_preflight`
- `commit_guard_hook.py`
- `premature_stop_hook.py`
- `session_tracker_hook.py`
- `syntax_check_hook.py`
- `visual_verify_hook.py`
- `edit_quality_hook.py`
- DAB/UI automation tools unless they are being piloted explicitly in the staged
  visual-inspection lane
- process-execution tools
- multi-hook bundles
- mutation-heavy memory tools such as `save_lesson` and `save_project_note`

That is intentional. The safe default is tools first, hooks later.

If you do need the staged DAB lane, use the explicit rollout commands instead of
editing `.mcp.json` by hand:

```bash
python scripts/wizard_tool_rollout.py create-visual-pack --stage visual-inspection-stage1
python scripts/wizard_tool_rollout.py verify-visual-stage --stage visual-inspection-stage1 --window-title-regex "Visual Studio Code"
python scripts/wizard_tool_rollout.py install-visual-pack --stage visual-inspection-stage1
```

Keep stage 2 (`dab_navigate`) and stage 3 (`dab_smart_click`, `dab_click`,
`dab_bg_click`, `dab_send_keys`) opt-in and sequential. Stage 3 should only be
verified with a caller-supplied benign target such as a tab or panel label, not
by guessing a destructive control.

## What The VS Code Extension Does

The `wizard-erasmus` VS Code extension is now console-first / in-editor-first, but it is not the same as the Team App MCP provisioning path.

Current state:

- it works as an in-editor Wizard runtime shell
- it does not auto-enable wrapper hooks
- it should not be treated as implicitly enabling `codex_preflight`
- if you want wrapper-hook behavior in a VS Code Codex session, you still need the wrapper pilot path described in [tool_and_hook_rollout.md](./tool_and_hook_rollout.md)

So the safe mental model is:

- Team App `SafeFiltered`: automatic checked tool tier for Codex
- VS Code wrapper pilot: manual hook path
- `codex_preflight`: still manual

## One-Time Windows Prerequisites

On another Windows PC, the automatic Team App path still depends on a few things existing first:

1. Build Wizard Erasmus so the bridge binary exists.
2. Make sure Codex CLI is installed and on `PATH`.
3. Make sure Python is installed and on `PATH`.
4. Start Team App with a Codex launch profile using `SafeFiltered`.

If the bridge binary is not in the usual place, set:

```text
WIZARD_TEAM_APP_BRIDGE_BINARY=C:\path\to\wizard_erasmus.exe
```

That is the main override Team App honors when resolving the bridge binary.

## Where Team App Writes The Safe Rollout Config

Team App writes a machine-local rollout yaml next to the Codex config directory:

- file name: `wizard-team-app-rollout.yaml`

That file contains the safe workspace allowlist and DAB script location used by the filtered bridge.

## How To Tell If It Worked

In the good path, Team App should report that the MCP bridge is ready or installed.

If automatic provisioning fails, the usual causes are:

- Codex CLI not found
- Python not found
- bridge binary not found
- bridge script not found
- Team App could not write the rollout config

In that case, fix the missing prerequisite first instead of manually enabling every tool or hook.

## Recommended Default

For Windows:

- Team App: use `Codex` + `SafeFiltered`
- VS Code Codex wrapper: use only when you are deliberately piloting `codex_preflight`
- Hooks: keep manual until individually proven

That is the safest setup that still gives useful Wizard assistance immediately.
