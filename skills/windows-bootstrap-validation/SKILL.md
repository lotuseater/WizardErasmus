---
name: windows-bootstrap-validation
description: Use when the user asks to run or fix a Windows installer, bootstrap, requirements, build, or one-click setup script and wants the exact user-facing path tested and improved.
---

# Windows Bootstrap Validation

Use this when the task is about the real Windows setup path, not just editing a script statically.

## Workflow

1. Run the exact user-facing command first.
2. Capture the real console output and classify the failure:
   - admin / elevation
   - disk space
   - winget or MSI repair/uninstall
   - PATH or tool detection
   - script control-flow bugs
3. Prefer short, user-facing output that distinguishes:
   - success
   - already installed / no upgrade needed
   - actionable failure
4. Re-run the same standard command path after the fix.

## Boundaries

- Do not switch to an artificial skip-flag path unless the user asked for it.
- PowerShell-safe examples and commands are the default on this machine.
- When cleanup or reinstall is required, prove it by a real uninstall/reinstall path if the user asked for that level of confidence.
