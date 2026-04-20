---
name: visual-e2e-operator
description: Use when running visible browser flows, auditing screenshots or videos, or iterating on UI after visual E2E so the workflow stays stable, observable, and low-noise.
---

# Visual E2E Operator

## Workflow

1. Prefer one persistent visible browser session over many recreated windows.
2. Keep viewport and browser size fixed unless the task explicitly tests
   responsiveness.
3. Capture artifacts that explain what happened:
   - screenshots
   - video
   - trace only when needed
4. Review visual output before changing UI:
   - layout defects
   - interaction defects
   - empty, trivial, or misleading states
5. Rerun the visible flow after changes and compare artifacts.

## Token rules

- Use artifact review instead of repeated prose descriptions of the same UI.
- Keep step logs short and tied to visible actions.

## Pairings

- Use `repo-triage` to locate the runner and affected UI surface.
- Use `debug-investigation` when the visible defect is backed by a runtime error.
