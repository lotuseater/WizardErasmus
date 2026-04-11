# Visual Harness

`scripts/visual_agent_harness.py` creates an isolated VS Code profile for visual
validation without touching the live user profile, live repo `.mcp.json`, or a
live Codex composer. For the `team-app` suite, it instead launches the
standalone Team App binary with isolated automation artifacts under the harness
run root.

This isolated harness replaces the old automation-panel DAB smoke path. Visual
validation for the modernized `wizard-erasmus` extension should go through the
`wizard` harness suite instead of the retired panel-era scripts.

## Goals

- Run Codex, Claude, the modernized `wizard-erasmus` extension, and standalone
  Team App inside a disposable VS Code profile.
- Stage pinned copies of the required extensions instead of reusing the live
  extensions directory.
- Use a separate dev-only companion extension,
  `extensions/vscode-wizard-harness-control`, for high-level UI actions such as
  opening sidebars and creating new Codex or Claude conversations.

## Prepare A Run

```bash
python scripts/visual_agent_harness.py prepare \
  --suite codex \
  --workspace-path /absolute/path/to/project
```

That creates a new run root under `.wizard_visual_harness/<run-id>/` with:

- `workspace/session.code-workspace`
- `user-data/`
- `extensions/`
- `captures/`
- `logs/`
- `control/`
- `state.json`

The staged extensions are suite-scoped:

- all suites stage the local `extensions/vscode-wizard-erasmus`
- all suites stage the local `extensions/vscode-wizard-harness-control`
- `codex` also stages the latest installed OpenAI VS Code extension, when present
- `claude` also stages the latest installed Anthropic VS Code extension, when present
- `wizard` and `team-app` stay lean and do not auto-stage Codex or Claude extensions

For the `wizard` suite, `prepare` also writes isolated Wizard-shell settings
into the disposable VS Code profile:

- `wizard-erasmus.teamApp.mode = extension`
- `wizard-erasmus.teamApp.harnessArtifactRoot = <run-root>/team-app`

That keeps the modernized Wizard extension on its extension-local in-editor
runtime by default, while still scoping its synthetic active-session artifacts
to the harness run root. If you intentionally want to exercise the shared Team
App console runtime instead, override `wizard-erasmus.teamApp.mode` to
`console` for that run.

## Launch

```bash
python scripts/visual_agent_harness.py launch \
  --run-root .wizard_visual_harness/<run-id>
```

The harness launch sets `WIZARD_HARNESS_RUN_ROOT` so the companion extension can
activate only inside that isolated run. On macOS, the harness launches through
the `code` CLI with the isolated `--user-data-dir` and `--extensions-dir`
rather than `open`, because that is the path that reliably preserves the
isolated profile. The `team-app` suite is different: it launches the standalone
Team App app/runtime directly and waits for the automation contract to answer
`snapshot`.

## Inspect

```bash
python scripts/visual_agent_harness.py inspect \
  --run-root .wizard_visual_harness/<run-id>
```

This prints:

- the staged harness state
- the companion extension control state, if the isolated window has activated
- the request/response file paths used by the companion extension
- tails of the harness launch stdout/stderr logs for quick failure diagnosis

## Send One Action

```bash
python scripts/visual_agent_harness.py request \
  --run-root .wizard_visual_harness/<run-id> \
  --action openWizardShell
```

Optional action arguments can be passed with `--args-json`, for example:

```bash
python scripts/visual_agent_harness.py request \
  --run-root .wizard_visual_harness/<run-id> \
  --action executeCommand \
  --args-json '{"command":"chatgpt.openSidebar"}'
```

For the `team-app` suite, `request` sends an automation-contract command name
instead of a companion-extension action, for example:

```bash
python scripts/visual_agent_harness.py request \
  --run-root .wizard_visual_harness/<run-id> \
  --action inspect
```

For the `wizard` suite, the companion exposes first-class Wizard actions and can
still proxy arbitrary VS Code commands when needed. That keeps the common shell
flows structured without scraping the webview DOM. Example:

```bash
python scripts/visual_agent_harness.py request \
  --run-root .wizard_visual_harness/<run-id> \
  --action startWizardSession \
  --args-json '{"prompt":"Summarize the repo structure without editing files."}'
```

## Companion Smoke Check

Once the isolated window is open and the companion extension has activated, run:

```bash
python scripts/visual_agent_harness.py smoke-control \
  --run-root .wizard_visual_harness/<run-id>
```

That performs:

- `ping`
- `getWindowState`

and prints both responses. It is the quickest way to prove that the isolated
window is actually listening on the harness control channel before you start
Codex, Claude, or Wizard-specific visual canaries.

## Run The Default Suite Smoke

Once a run is launched, you can execute the built-in suite-specific smoke flow:

```bash
python scripts/visual_agent_harness.py run-suite \
  --run-root .wizard_visual_harness/<run-id>
```

Current suite flows are:

- `wizard`: `ping`, `openWizardShell`, `launchWizardRuntime`, `refreshWizardShell`, `startWizardSession`, `sendWizardFollowUp`, `setWizardTerminalTrace`, `selectWizardTerminalAgent`, `forceWizardOversight`, `runWizardHealthSweep`, `flushWizardSnapshot`, `closeWizardRuntime`, `restoreLatestWizardSession`, a restored-session `sendWizardFollowUp`, a restored-session `sendWizardTerminalText`, `inspectWizardState`, `inspectWizardShellPresentation`, `inspectWizardSessionTree`, `invokeWizardTreePrimaryAction` for an agent node, `invokeWizardTreePrimaryAction` for an active-instance node, `invokeWizardTreePrimaryAction` for a restore node, `getWindowState`
- `codex`: `ping`, `openCodexSidebar`, `newCodexChat`, `getWindowState`
- `claude`: `ping`, `openClaudeSidebar`, `newClaudeConversation`, `focusClaude`, `getWindowState`
- `team-app`: `snapshot`, `inspect`

The `wizard` suite is stricter than a pure UI smoke now. It returns non-zero if
the inspected shell state does not show a supported runtime (`extension` by
default, `console` or `standalone` when explicitly configured) with at least
one active session rooted under `<run-root>/team-app/`, or if the shell did not
accept the harness terminal-trace toggle. It also requires the shell to switch
the terminal lane to `erasmus`, successfully answer key Team App-style runtime
controls (`forceWizardOversight`, `runWizardHealthSweep`, `flushWizardSnapshot`,
`closeWizardRuntime`, and `restoreLatestWizardSession`), and keep working after
the restore by accepting both a follow-up prompt and terminal input.

It also requires a resolved shell view with rendered HTML, in-editor launch
labels when the runtime mode is `extension` or `console`, a visible
startup-defaults section, a visible terminal-lane selector, plus valid chat,
summary, and terminal sections, with at least one of those sections containing
live content instead of only placeholders.

The shell inspector now also returns a `renderedHtmlSummary` block derived from
stable render markers in the actual webview HTML. Harness validation uses that
to confirm the in-editor shell sections and content snippets are really present,
instead of trusting state-only flags.

The `wizard` suite also inspects the Sessions tree so the harness can verify
that the tree mirrors the live runtime shell summary instead of only checking
the main webview. It now also invokes primary actions from that tree, including
restore nodes, so the isolated lane verifies that the product extension can use
the Sessions tree as a real control surface rather than a passive status list.

## Control Channel

The companion extension watches `.wizard_visual_harness/<run-id>/control/` and
accepts high-level actions via `request.json`. Responses are appended to
`responses.jsonl`. Supported actions in this first pass:

- `ping`
- `openCodexSidebar`
- `newCodexChat`
- `openClaudeSidebar`
- `newClaudeConversation`
- `focusClaude`
- `openWizardShell`
- `launchWizardRuntime`
- `launchAdditionalWizardRuntime`
- `refreshWizardShell`
- `attachLatestWizardInstance`
- `closeWizardRuntime`
- `forceWizardOversight`
- `runWizardHealthSweep`
- `resumeWizardPendingAgents`
- `interruptWizardSelectedAgent`
- `useWizardSelectedAgentDefault`
- `forceWizardSelectedAgentCodex`
- `forceWizardSelectedAgentClaude`
- `forceWizardSelectedAgentClaudeCode`
- `restoreLatestWizardSession`
- `flushWizardSnapshot`
- `startWizardSession`
- `sendWizardFollowUp`
- `sendWizardTerminalText`
- `setWizardSelectedAgentModel`
- `setWizardStartupProfile`
- `selectWizardTerminalAgent`
- `setWizardTerminalTrace`
- `focusWizardAgent`
- `inspectWizardState`
- `inspectWizardShellPresentation`
- `inspectWizardSessionTree`
- `invokeWizardTreePrimaryAction`
- `restoreWizardSession`
- `getWindowState`
- `executeCommand`

The `team-app` suite does not use the companion extension control channel for
requests. It reuses the Team App automation contract files inside the run root:

- `<run-root>/team-app/transient/<prefix>_cmd.json`
- `<run-root>/team-app/transient/<prefix>_resp.jsonl`
- `<run-root>/team-app/transient/<prefix>_events.jsonl`

## Safety Notes

- This harness is the preferred path for visual-plugin canaries.
- Do not test visual automation against the live VS Code profile when the goal
  is validating wrappers, hooks, or MCP packs.
- The companion extension is dev-only and stays inert unless
  `WIZARD_HARNESS_RUN_ROOT` is set.
