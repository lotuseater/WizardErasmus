# Recent 120h Audit - 2026-04-23

Scope:
- reviewed the last 120 hours of committed changes with emphasis on Team App restore/runtime, console-wrapper parity, DAB proof reliability, and the new PowerShell fallback path
- used the commit history as the review surface, then verified the highest-risk issues against the repo state

## Findings

1. `scripts/team_app_ps.ps1` shipped without console-shell parity for launcher/runtime configuration.
The fallback exposed `prompt`, `followup`, and restore commands, but not the `launcher`, `fenrus`, and `set ...` controls that exist in `src/team_app/console_shell.cpp`. That meant the workaround could not actually drive the same launcher/profile flow from PowerShell once opened.
Status: fixed in this follow-up.

2. `scripts/team_app_ps.ps1` opened visible agent tabs as read-only mirrors.
`Run-AgentTerminal` only polled `get_terminal_text`. It never forwarded typed input through `send_terminal`, so the visible Erasmus/Fenrus/worker tabs could not act like real attached terminals even though the runtime contract supports it.
Status: fixed in this follow-up.

3. `scripts/team_app_ps.ps1` accepted `-ProjectPath` but did not use it, and session/options output was weaker than the console shell.
The runtime still launched from the repo root, so the parameter did not affect the actual Team App working directory. `sessions` was only a raw `snapshot` alias, which hid the recent restore list that matters for restore-heavy workflows.
Status: fixed in this follow-up.

4. `scripts/dab_proof_suite.py` depended on inherited PATH/App Execution Alias state for `wt.exe` and `powershell`.
That made the visible `team_app_powershell` proof fragile: the scenario could fail before any DAB step ran with a launcher `WinError 2`, even though the tools were installed on disk.
Status: fixed in this follow-up.

## Improvement Plan

1. Bring the PowerShell fallback command surface up to the practical console-shell minimum:
`launcher`, `fenrus`, `set mode|launcher|fenrus|dangerous|command|model|reasoning|project`, richer `sessions`, and readable `options`.

2. Make attached agent terminals genuinely interactive:
keep the transcript visible, accept typed lines, support `/exit`, `/help`, `/trace`, `/switch`, and forward user input with `send_terminal`.

3. Honor the requested project path when launching the console runtime and prove it in self-test output.

4. Harden the visual proof launcher so Windows Terminal and PowerShell are resolved explicitly before `Popen`.

## Implemented In This Follow-Up

- `scripts/team_app_ps.ps1`
  - added config-command parity for `launcher`, `fenrus`, and `set ...`
  - added interactive agent-terminal input forwarding
  - made `-ProjectPath` control the launched runtime working directory
  - upgraded `sessions` and `options` output
  - expanded self-test output for command-application verification

- `tests/test_team_app_ps_fallback.py`
  - added coverage for new command exposure
  - added self-test command-application checks
  - added working-directory coverage for `-ProjectPath`

- `scripts/dab_proof_suite.py`
  - added explicit launch-command resolution for `wt.exe`, `powershell`, and `pwsh`

- `tests/test_dab_proof_suite.py`
  - added launch-resolution regression coverage

## Verification

- `python -m pytest tests/test_team_app_ps_fallback.py tests/test_dab_proof_suite.py -q`
- `python scripts/dab_proof_suite.py --scenario team_app_powershell --report-dir artifacts/dab_proof/team_app_powershell_latest`

## Remaining Risk

- The PowerShell fallback now supports interactive terminal forwarding, but it still remains a console-runtime attachment layer, not a separate runtime host. That is intentional for safety and restore compatibility.
