# Visual Harness

`scripts/visual_agent_harness.py` creates an isolated VS Code profile for visual
validation without touching the live user profile, live repo `.mcp.json`, or a
live Codex composer.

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

The staged extensions include:

- the local `extensions/vscode-wizard-erasmus`
- the local `extensions/vscode-wizard-harness-control`
- the latest installed OpenAI VS Code extension, when present
- the latest installed Anthropic VS Code extension, when present

## Launch

```bash
python scripts/visual_agent_harness.py launch \
  --run-root .wizard_visual_harness/<run-id>
```

The harness launch sets `WIZARD_HARNESS_RUN_ROOT` so the companion extension can
activate only inside that isolated run.

## Inspect

```bash
python scripts/visual_agent_harness.py inspect \
  --run-root .wizard_visual_harness/<run-id>
```

This prints:

- the staged harness state
- the companion extension control state, if the isolated window has activated
- the request/response file paths used by the companion extension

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
- `getWindowState`
- `executeCommand`

## Safety Notes

- This harness is the preferred path for visual-plugin canaries.
- Do not test visual automation against the live VS Code profile when the goal
  is validating wrappers, hooks, or MCP packs.
- The companion extension is dev-only and stays inert unless
  `WIZARD_HARNESS_RUN_ROOT` is set.
