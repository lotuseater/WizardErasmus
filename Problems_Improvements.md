# Problems And Improvements

Generated from `CodexTasks.txt` on 2026-04-28 before launching delegated Codex loop sessions.

## Observed Problem Areas

- Loop orchestration: loop sessions need `--prompt` seed text and must respect terminal layout preferences. Current wrapper has `--prompt` and `--new-window`; use `--new-window` for these launches because the user requested separate terminals.
- Token usage reduction: recent Codex/Claude sessions and the first-moves tooling point at a need for a compact initial repo study tool. The delegated agent should compare direct human-style repo study output against tool output for WizardErasmus and improve the tool from measured gaps.
- PowerShell integration: `C:\Users\Oleh\Documents\GitHub\PowerShell\docs\wizard\Not_Finished.md` lists deferred items. The useful scope is probably loop/window/tab navigation, DAB terminal control, and managed terminal ergonomics, not broad PowerShell rewrites.
- Serial-to-Google-Doc C++ migration: this is a separate repo-sized implementation task and should run in its own loop from `C:\Users\Oleh\Documents\GitHub\Serial_to_Google_Doc_topdown`.
- Team App reliability: the app reportedly still crashes on a simple `Hi` prompt and must be aligned with `TEAM_APP_MEMO.md`. Recent local edits already touched `src/team_app/automation_controller_internal.cpp` and `src/team_app/console_shell.cpp`; the delegated loop must inspect the live crash path and verify a minimal `Hi` flow.
- Logs database manager UI: `C:\Users\Oleh\Documents\GitHub\Logs\screenshots` contains `Screen_Problem_1.jpeg` through `Screen_Problem_3.jpeg`, and the user specifically mentioned Ukrainian translation/interface problems. This belongs in a separate loop in the Logs repo.

## Loop Prompts To Launch

### 1. Token Usage And Initial Repo Study

Working directory: `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`

Prompt:

```text
Read CodexTasks.txt and focus only on the token-usage / initial repo studying tool part. Inspect recent Codex and Claude conversations updated in the last 44 hours only as needed. Compare a direct compact study of WizardErasmus against the existing first_moves / preflight tooling output, save the direct study and tool output as separate repo-visible files, analyze differences, then improve the tool if the gap is clear. Prefer focused edits and tests. Do not launch more loops.
```

### 2. PowerShell Loop And Terminal Navigation

Working directory: `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`

Prompt:

```text
Read CodexTasks.txt and focus only on PowerShell loop/window/tab improvements. Also read C:\Users\Oleh\Documents\GitHub\PowerShell\docs\wizard\Not_Finished.md. Verify the current codex/claude loop behavior around --prompt, --new-window, --wt-window, and DAB managed terminal navigation. Improve the highest-value repo-controlled issue with tests. Do not launch more loops.
```

### 3. Serial To Google Doc C++ Migration

Working directory: `C:\Users\Oleh\Documents\GitHub\Serial_to_Google_Doc_topdown`

Prompt:

```text
Read the repository and continue the migration of Serial_to_Google_Doc_topdown code to C++. Identify the smallest coherent remaining migration slice, implement it with verification, and leave concise notes on remaining slices. Do not launch more loops.
```

### 4. Team App Hi Crash

Working directory: `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`

Prompt:

```text
Read CodexTasks.txt and TEAM_APP_MEMO.md, then focus only on making the Team App actually handle a simple "Hi" prompt without crashing or looping. Inspect the live crash path if available, including C:\Users\Oleh\AppData\Local\Temp\wizard_team_app_crash.dmp if useful. Work with existing local changes; do not revert unrelated edits. Fix the smallest repo-controlled cause and verify with the narrowest Team App test or live harness. Do not launch more loops.
```

### 5. Logs Ukrainian UI Problems

Working directory: `C:\Users\Oleh\Documents\GitHub\Logs`

Prompt:

```text
Inspect this Logs repository, ignoring plain txt log data unless needed. Focus on the database manager code and screenshots in C:\Users\Oleh\Documents\GitHub\Logs\screenshots, especially Ukrainian translation/interface problems. Identify and fix the most concrete UI/translation issues visible from Screen_Problem_1.jpeg through Screen_Problem_3.jpeg, then run the narrowest available verification. Do not launch more loops.
```

## Additional Candidate Tasks

- Add a loop launch smoke test that proves `codex loop --prompt ... --new-window` preserves the initial prompt and does not route through the shared tab window.
- Add a compact session-forensics report command that lists recent Codex/Claude task families without reading huge transcript bodies by default.
- Add a Team App crash triage note or test fixture for the simple `Hi` prompt path, so this regression has a stable narrow verification lane.
