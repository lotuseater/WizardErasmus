# Wizard Harness Control Extension

`vscode-wizard-harness-control` is a dev-only companion extension for isolated
visual-harness runs.

It is not part of the normal product surface. It activates only when
`WIZARD_HARNESS_RUN_ROOT` is set and provides a controlled request/response
channel for high-level UI actions.

## What It Is For

- opening the Codex or Claude sidebars inside an isolated VS Code profile
- opening the Wizard in-editor shell
- starting a Wizard session and sending follow-ups
- toggling terminal trace and switching terminal lanes
- inspecting shell and session-tree state for automated checks

## What It Is Not For

- it should not be enabled in a normal user profile
- it should not be used as a general VS Code automation backdoor
- it should not replace the product extension or the standalone Wizard runtime window

## Main Reference

- [../../docs/visual_harness.md](../../docs/visual_harness.md)
