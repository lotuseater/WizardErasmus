# Project Memory

## Project Identity
- Wizard Erasmus: secure AI desktop automation assistant for coding tasks
- MagicHat: companion cross-platform messenger (separate repo)
- Inspired by OpenClaw but narrower scope, stronger security
- C++23 core, Python DAB subprocess for Win32 automation

## Teamwork Defaults
- In Wizard Erasmus agent teams, Wizard Erasmus and Fenrus are the two directors when the Fenrus CLI is available.
- Wizard Erasmus has the lead voice, about 60%, and is responsible for distributing subtasks across the team.
- Fenrus should be auto-attached on team creation by default, but teams must continue working if the Fenrus launcher is unavailable.
- Fenrus first challenges Wizard's draft plan in a short bounded exchange; the final plan is treated as jointly approved by Wizard and Fenrus.
- Wizard and Fenrus should sometimes review each other's decisions directly and call out weak assumptions, bad sequencing, or wrong execution.
- During execution, Fenrus oversees worker quality, may redirect or stop a weak approach, and may fix a problem directly before telling the worker what was wrong and what changed.

## Recent Team App Additions
- Team App now repairs visible status mismatches through the runtime state audit and logs rule-coded findings to per-run `state_audit_issues.md`.
- Completion is approval-gated: subworkers and workers move through explicit review before they become `done`.
- Supervision is driven primarily by transition-triggered dirty markers with a slower periodic safety pass.
- Erana warm-up/advisory context is forwarded into later prompts, and the fake backends now cover adopt/defer behavior in tests.
- Team App test artifacts now live under the per-test temp root instead of writing `_ui_e2e_result.txt` or fake state files into the repo root.
- The Team App left bar now includes lightweight built-in pixel-art Erasmus/Fenrus scenes rather than relying on external image assets.

## Remaining Follow-Up
- Repo-wide disk cleanup is still a manual review task for untracked user files that are not clearly Team App-generated scratch.
