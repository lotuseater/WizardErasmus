# Wizard Erasmus VS Code Extension

The `wizard-erasmus` extension is the in-editor Wizard runtime shell.

It is no longer centered on the old docked automation panel or the legacy
"agent team" workflow. The default path now keeps Wizard chat, summary, agent
selection, and terminal transcripts inside VS Code.

## What It Does

- starts a fresh Wizard session from the sidebar shell
- keeps the live chat transcript in VS Code
- shows the active summary and recent result snippets
- adds an at-a-glance overview strip for lane counts, runtime health, access state, and latest evidence
- adds a live-progress view so completed lanes, blockers, and open risks are visible mid-run
- keeps a dedicated recovery queue visible so paused resumes, attention lanes, and runtime risks stay readable
- surfaces MCP and project-trust blockers directly in the shell guidance instead of hiding them in raw runtime tokens
- lets you switch between agent terminal lanes without leaving the editor
- exposes recovery and runtime controls such as `Force Oversight`,
  `Run Health Sweep`, `Resume Paused Work`, `Flush Snapshot`, and
  `Restore Latest`
- uses the **Sessions** tree as both a navigation surface and a compact progress summary
- persists embedded sessions so a VS Code reload can restore them
- starts new in-editor sessions Codex-first by default, while still falling back to another installed launcher when needed

## Runtime Modes

Use `wizard-erasmus.teamApp.mode` to choose the runtime path:

- `extension`
  Default. Runs the Wizard shell inside VS Code with an extension-local runtime.
- `console`
  Uses the shared Wizard console runtime, still inside VS Code.
- `standalone`
  Intentionally opens the standalone Wizard runtime window.
- `auto`
  Compatibility mode that resolves to the best available runtime.

## Important Commands

- `Wizard: Open In-Editor Runtime Shell`
- `Wizard: Start In-Editor Runtime`
- `Wizard: Start Session`
- `Wizard: Send Follow-Up`
- `Wizard: Show Agent Terminal`
- `Wizard: Set Selected Agent Model`
- `Wizard: Toggle Terminal Trace`
- `Wizard: Force Oversight`
- `Wizard: Run Runtime Health Sweep`
- `Wizard: Resume Paused Work`
- `Wizard: Restore Latest Session`

## Startup Defaults

- Fresh in-editor sessions now prefer `Codex` as the shared launcher.
- If the preferred launcher is unavailable, the extension tries another installed launcher before failing.
- The startup panel in the shell shows both the shared launcher settings and the runtime note explaining that fallback behavior.
- When MCP setup or project trust blocks a run, the shell guidance and health section explain the blocker in plain language.
- The shell now keeps its overview counts aligned with the Sessions tree through shared status helpers, which makes the UI easier to trust and easier to test.

## Compatibility Notes

- `Wizard: Open Automation Panel` is kept only as an alias that opens the modern
  in-editor shell.
- old worker-management commands stay retired on purpose; they warn and point
  back to the runtime shell instead of reviving the legacy panel-era flow

## Visual Validation

Use the isolated harness, not the live VS Code profile, for UI testing:

- [../../docs/visual_harness.md](../../docs/visual_harness.md)

That harness stages this extension plus the dev-only
`vscode-wizard-harness-control` companion inside a disposable VS Code profile.
