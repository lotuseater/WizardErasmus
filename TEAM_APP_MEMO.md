==☀️Team App🔮==
Team of agents solves tasks
Participants:
1. Agents:
   + wizard Erasmus -- planning, supervising, synthesing, follow-ups.
   + magic rat Fenrus -- reviewing, follow-ups.
   + workers -- planning subtasks, implementing subtasks.

  2. User - prompts, follow-ups, supervising.

==The flow ==
🌈🍀
1. User gives selects params - launcher (AI on which agents are based), Fenrus launcher.
2. User gives a task in common chat.
3. Erasmus does initial planning. How to do the task, how to subdivide it, how many workers needed - from 1 to 7 workers, Erasmus may the number change on follow-ups or observations if needed.
4. Fenrus reviews the plan, make suggestions to Erasmus or tells to proceed with the plan.
5. Planning and reviewing may repeat 3 times. 4-th version of plan is accepted automatically.
6. Subtasks are given to workers.
7. Workers plan subtasks implementing.
8. Erasmus may comment the plans.
9. Fenrus reviews the plans.
10.  Planning and reviewing may repeat 3 times. 4-th version of plan is accepted automatically.
11. Workers implement the tasks.
12. Erasmus supervises - may give comments, suggest corrections or other approach. May stop, restart workers, change their params - model, level of effort, mode (planning, working), call any commands of agents.
13. Subtasks finished
14. Erasmus synthesises the result.
15. Fenrus reviews the result.
16. Fenrus or user may give a follow-up - in that case the whole flow starts again from point one. Worker coun t may change, their context cleared or compacted.
User may write a comment in common chart or in specific agent's terminal at any time. And also call a command in terminal, same way as Erasmus. So user also supervises planning and working as Erasmus does and may give follow-ups as Fenrus does. But such actions from user should be minimizes - actions, pro-activity from Erasmus and Fenrus are prefered. User shouldn't need to type "go on" or give permissions or point on obvios mistake or ignorance - that all Erasmus or Fenrus should do.

==Typical problems==
1. Wrong states of agents: a) waiting or paused while should be  working, reviewing, planning, supervising, synthesing; b) working while should be reviewing, planning or supervising or synthesing.
2. Stuck - a) doing nothing although  state indicates activity b) asking question or permission - should be answered by system automatically or by supervisor (Fenrus and Erasmus also supervise each other.
    3.  UI unresponsive. UI should be always responsive to the user. It is just the shell around real team app core.
    4. Agents forget about their roles or known tools, information, permissions.
Agents have the whole access to inner processes of each as in powershell terminals of Claude or Codex sessions and can fully control each other states and actions.
Also agents have access to DAB, visual automation utility and gui app harness and can click buttons and take screen captures, call and fully control apps on their own.

Problems often happen on session  restore, but in usual flow too.
It is preferred 1. to avoid such situations at all by correct app logic, 2. still in case they happen the app should resolve them automatically. 3. In case system can't resolve it, supervisors should note and resolve.
 A note in run log with problem description should be saved.

==Implementation note 2026-04-30==
Managed terminal launch through the custom PowerShell cmdlet is the expected
default for team app workers. `WIZARD_USE_MANAGED_TERMINAL_CMDLET=1` or an
unset value uses the cmdlet path; `0` is only a kill switch for debugging the
legacy spawn path.

Recent verification used two real Codex tasks:
1. Simple byte-exact file creation through the real launcher.
2. Five-worker story/dialog line writing through the real launcher.

Both pass with auto-selected custom Release PowerShell. Managed Windows
Terminal tabs now receive stable hash-derived automatic colors with a large
color space, and spawned shells get an isolated `PSModuleAnalysisCachePath`
unless the caller provides one.

The real tests also hardened the harness for short-lived phase and terminal
checkpoint capture timeouts: task output and run-log phase proof are accepted
when a GUI screenshot attempt misses an already-completed transient state.

==Verification note 2026-04-30==
After the managed-terminal and test-slicing changes, focused verification
passed again:

1. `ai_wrappers/test_idle_watch_loop.py` - 235 passed.
2. C++ managed-terminal/profile contract lane - 18 passed, 1 expected platform skip.
3. PowerShell `Start-WizardManagedTerminal` and `status.extended` Pester lane - 16 passed.
4. Real Codex simple file canary - passed.
5. Real Codex five-worker story/dialog canary - passed.

The idle loop now treats an empty visible Codex prompt as a stronger signal
than recent PowerShell control-pipe activity, so controller-side status reads
do not suppress a needed `go on` nudge.

Additional focused verification after the automatic-color change passed:
PowerShell `Start-WizardManagedTerminal` + `status.extended` Pester lane - 17
passed; Python `ai_wrappers/test_idle_watch_loop.py` - 235 passed; real Codex
simple file canary - passed again after publishing the updated Wizard module
to Debug and Release `PSHOME` module directories. A Release-module self-check
returned a non-palette automatic tab color (`#1F1FDB`), confirming normal
launches now use the hash-derived color path.

The automation harness also gained per-request command temp files and accepts
the normal `status: ok` trust-approval response when no trust prompt remains.
Focused follow-up verification passed: `TestAutomationClientResponseCache` - 2
passed; isolated `TestSimpleModePipeline.test_simple_mode_uses_two_leaders` -
passed; C++ managed-terminal/profile contract lane - 18 passed, 1 expected
platform skip.

The split-test compatibility aggregator also passed for
`test_team_app.TestAutomationClientResponseCache` plus
`test_team_app.TestSimpleModePipeline.test_simple_mode_uses_two_leaders` after
capturing the simple-mode two-leader snapshot while the pipeline is still
active, instead of asking the completed headless runtime for one more snapshot.
All split test modules import through the compatibility aggregator, compile,
and have no trailing whitespace.
An AST preservation check against `HEAD:src/team_app/test_team_app.py` found
the same 59 test classes after splitting. Test methods increased from 145 to
150; the only removed old method name is the intentional simple-mode behavior
rename from `test_simple_mode_uses_two_leaders_plus_erana` to
`test_simple_mode_uses_two_leaders`.
A compatibility export check confirmed all 59 split `Test*` classes are
reachable through `test_team_app.py` with no missing or shadowed class exports.
Cheap real-launcher helper tests also passed for compact visual prompt shape,
explicit five-worker dialog prompt shape, explicit `WIZARD_PWSH_EXE` honoring,
and stale Release publish skipping.
The same four helper tests also pass through the compatibility aggregator
paths under `test_team_app.TestRealLaunchers`.
Discovery-only unittest loading found 150 tests through `test_team_app.py`,
matching the split-module total: automation 30, restore 21, workflows 68,
console 18, real launchers 13.
The published Debug and Release `$PSHOME` copies of
`Start-WizardManagedTerminal.ps1` match the PowerShell source file by SHA-256,
contain the HSL color implementation, and no longer contain the old fixed
palette. Those published copies are ignored build artifacts under
`src/powershell-win-core/bin/`; the tracked commit surface remains the module
source and tests.
Post-run cleanup audit found no live `wizard_team_app.exe` processes, no
remaining `wizard_team_app_tests` temp root, and no Python processes matching
the Team App fake/test runtime patterns.
The user-facing Codex launcher also starts cleanly again:
`codex --version` returns `codex-cli 0.125.0`, so the earlier
`invalid transport` startup failure is not reproducing.
Operational environment check: `WIZARD_USE_MANAGED_TERMINAL_CMDLET` is `1` at
user and current process scope, no user/process `WIZARD_PWSH_EXE` override is
set, and Release Wizard PowerShell loads both `Start-WizardManagedTerminal`
and `Invoke-Bounded`.
PowerShell `StatusExtended.Tests.ps1` uses an ASCII `gamma2` test label, and
the focused `StartWizardManagedTerminal` + `StatusExtended` Pester pair still
passes: 17 passed.
The new split Team App test files are ASCII-only, have no trailing whitespace,
compile cleanly, and the fast split/helper lane passes: 14 passed.
Restore launcher-switch recovery was hardened so the trust prompt helper does
not wait a full pipeline timeout when the restored session has no pending trust
prompt. Focused restore verification passes:
`test_restored_paused_claude_work_relaunches_on_codex_after_launcher_switch`
and `test_restored_launcher_switch_fixture_exports_visible_status_parity` - 2
passed.
The same two restore tests also pass through the compatibility aggregator
under `test_team_app.TestRestoreLauncherSwitchRecovery`.
Pytest collection was hardened after the split: explicit
`src/team_app/test_team_app.py` collection still exposes 150 compatibility
tests, while directory-wide `src/team_app` collection ignores the aggregator to
avoid duplicate split tests and now collects cleanly. Mac-only Team App tests
skip at import when no mac app bundle is present instead of failing collection
on Windows.
The compatibility aggregator imports `unittest` explicitly, so direct script
usage no longer depends on names leaked through split-module star imports.
Unittest discovery was also hardened: direct `test_team_app` module loading
still exposes 150 compatibility tests, while broad `test_team_app*.py`
discovery skips the aggregator shim and avoids double-counting the split files.
`docs/_generated_test_team_app_slicing.md` now records the actual split map,
entry points, expected discovery counts, and narrow verification commands.
Legacy script-style invocation remains valid after the discovery guard:
`python src\team_app\test_team_app.py
TestAutomationClientResponseCache.test_find_response_recovers_after_in_place_log_compaction`
ran one compatibility test successfully.
After the `load_tests` guard, the fast split/helper lane still passes: 14
passed, and directory-wide `python -m pytest --collect-only -q src/team_app`
still reports 156 collected tests.
Compatibility import surface was checked against the old monolithic
`test_team_app.py`: all 90 public top-level helper/class definitions remain
available through the aggregator.
Legacy public top-level assignment names were checked too: 6 old public
assignment names, 0 missing from the aggregator.
Known external import consumers of `test_team_app` also import cleanly after
the split, including the Gemini integration scripts and
`src/team_app/test_team_app_erana.py`; Erana collection still finds 6 tests.
The pytest hook also handles mixed explicit commands that name both
`test_team_app.py` and split files: the aggregator items are deselected, leaving
150 split-file node IDs instead of running duplicates.
Runtime pytest de-duplication was checked with
`pytest -q src/team_app/test_team_app.py src/team_app/test_team_app_automation.py
-k TestAutomationClientResponseCache`: 2 passed, not 4 duplicate executions.
`test_team_app_workflows.py` was further split into workflow subtopics while
remaining a compatibility aggregator. Direct workflow aggregator collection
still exposes 68 tests; directory-wide Team App pytest collection still reports
156 tests. Mixed workflow aggregator plus `test_team_app_workflows_models.py`
emits 17 model node IDs and deselects 68 workflow aggregator items.
The workflow aggregator also has a `load_tests` guard: direct root/workflow
unittest loads report 150 and 68 tests, while broad `test_team_app*.py`
discovery is back to 157 without workflow duplicates.
`test_team_app_restore.py` was further split into restore subtopics while
remaining a compatibility aggregator. Direct restore loading reports 21 tests,
root loading remains 150, broad `test_team_app*.py` discovery remains 157, and
directory-wide Team App pytest collection remains 156. The restored Codex
launcher-switch test now waits for hidden-console controls to be idle before
setting the fake Codex command; the focused restore launcher-switch lane passes:
2 passed.
`test_team_app_real_launchers.py` is now a compatibility aggregator over
`test_team_app_real_launchers_impl.py`. Direct real-launcher loading still
reports 13 tests, mixed explicit pytest collection deselects the 13 aggregator
items, and the four cheap real-launcher helper tests pass through both entry
points.
