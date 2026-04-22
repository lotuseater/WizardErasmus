---
name: visual-app-inspector
description: Use when inspecting live desktop GUI apps, restored sessions, screenshots, or crashy visual flows across WizardErasmus and app-specific harnesses. Detect and prefer inner app automation contracts when present, while using WizardErasmus or desktop tooling for outer window control, capture, and cross-app verification.
---

# Visual App Inspector

Use this skill when the user wants a real GUI app checked, not just source read.
Typical triggers:
- inspect the current window or session
- restore a real instance and verify it visually
- compare screenshots with live state
- reproduce a crash from clicks, tabs, tree selection, or terminal switches
- check whether text, screenshots, or terminals belong to the wrong app/session

## Core rule

Prefer the most specific live control surface available:
1. app-native harness or automation contract
2. WizardErasmus Team App wrapper or console automation
3. desktop automation or screenshots as fallback

Do not treat screenshots, saved snapshots, or logs as enough when a live instance
can be inspected directly.

## Detection order

Before driving a UI, identify which control surfaces exist.

### WizardErasmus / Team App

Check for:
- `%LOCALAPPDATA%\Temp\wizard_team_app\active_instances.json`
- wrapper or console `cmd.json` / `resp.jsonl` channels
- restore payloads under `%LOCALAPPDATA%\wizard_team_app\runs`

Use these first for:
- real session restore
- agent selection
- terminal selection
- live snapshot, chat, summary, and terminal inspection
- proving whether wrapper state matches hidden console state

### Serial_to_Google_Doc_topdown

Look for app-local GUI harnesses and artifacts such as:
- `test_gui_automation.py`
- snapshot and dialog snapshot support
- click and select helpers
- user-provided `.bmp`, `.png`, or crash dumps

Prefer the Serial harness for app-specific dialogs, tree views, and content panes.
Use Team App only when Serial is being driven inside Team App.

### SlavaTask

Look for app-local web or UI harnesses, screenshot artifacts, and result-view tests.
Use those for result-panel, chart, or professor-flow semantics. Use Team App only
for orchestration and restored agent or session inspection.

### AppleHedgehog and similar GUI apps

Look for app-local UI automation scripts, bridge helpers, or screenshot flows first.
If none exist, fall back to WizardErasmus desktop tooling or screenshots.

## Investigation workflow

1. Confirm the exact live target.
   - process id
   - window title
   - restore or session path when relevant
2. Inspect the live state before editing.
   - current tab
   - selected item, agent, or terminal
   - whether the app responds to a no-op inspect
3. Reproduce with the narrowest real action.
   - one tree click
   - one tab switch
   - one terminal selection
4. Capture evidence immediately after reproduction.
   - screenshot or bmp
   - harness snapshot
   - live automation snapshot
   - crash popup or dump path if present
5. Compare cross-surfaces.
   - visible UI
   - app-native snapshot
   - Team App wrapper snapshot
   - hidden console snapshot
6. Only then patch code.
7. Rebuild the minimum target set and retest on a fresh real restore if the user
   cares about live restore behavior.

## Cross-session contamination checks

When terminals, chats, or summaries look wrong, explicitly test for contamination:
- compare cwd or project path per agent or session
- compare selected terminal text against the session task and repo
- look for text from another project in the current session
- inspect saved restore sidecars and live runtime state separately

If contamination is possible, prefer restoring two different real sessions side by
side and compare both wrapper and hidden-console state.

## Crash triage rules

When the user reports a crash:
- try to find a fresh dump, WER event, or app-fault entry
- if the app is still live, verify whether the command channel is stale or the
  process really died
- preserve the exact click path that triggered the crash
- distinguish tree-click, terminal-header click, and automation-driven select

Do not claim a crash is fixed from unit tests alone. Reproduce or retest on a
fresh visible instance.

## Pairings

- Use `live-runtime-triage` for current-process, run-root, and active-session work.
- Use `debug-investigation` when the issue may be a real crash or stale-state bug.
- Use `verified-delivery` when the user wants the fix rebuilt, retested, and
  committed.
