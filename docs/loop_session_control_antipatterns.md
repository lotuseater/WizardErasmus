# Loop & Session-Control Anti-Patterns

> ## ⚠️ THIS IS A LIST OF THINGS *NOT* TO DO ⚠️
>
> Every item below is a **real failure mode** observed in the
> 2026-04-26 Codex loop-fix session (rollout
> `2026-04-26T19-40-13-019dcaa9-…jsonl`, 8.9 MB, 48 user turns).
>
> Reading this saves the user from re-experiencing them.
> Re-read it before starting **any** work that touches:
>
> - `ai_wrappers/idle_watch_loop.py`
> - `ai_wrappers/codex_cli_wrapper*.py` / `claude_cli_wrapper*.py`
> - `ai_wrappers/shortcuts/*.ps1`
> - `ai_wrappers/session_control.py` / `relaunch_managed_loops.py`
> - any code that opens, focuses, or closes Windows Terminal tabs
> - any hook that observes loop or session state
>
> Audience: future me, future Codex, future Claude, future Gemini.

---

## Conventions

Each anti-pattern uses four sub-headings:

- **❌ What was done** — the actual mistake, paraphrased from the rollout.
- **💥 What broke** — the user-visible consequence (with a verbatim user
  reaction where it adds force).
- **✅ Safe alternative** — the supported path.
- **🔬 How to verify you didn't regress** — a concrete test or check.

---

## 1. Coordinate-click fallback for closing Windows Terminal tabs

The canonical "very sad and angry" failure. It happened **twice** in the same
session.

**❌ What was done.** The agent tried a guarded close-tab keyboard shortcut.
When the shortcut "didn't seem to work," it fell back to raw pixel-coordinate
clicks (`dab_click x=… y=…`) on the X button of the active tab.

**💥 What broke.** The coordinates landed on the **window's** close button or
on the **wrong** tab. The agent closed:

- entire PowerShell windows containing the user's other tabs;
- once, **its own** tab — terminating itself mid-task.

User, verbatim: *"oh, mine goodness... (( you did it again - you closed entire
powershell windows, with many tabs including yours!!!"* and later *"You are
right. I used coordinate clicks after the guarded tab-close shortcut failed,
and that violated the safety rule I had just established: no raw close-button
clicks on Windows Terminal hosts."*

**✅ Safe alternative.**

1. **First choice.** Use `wt.exe` CLI to address tabs by id:
   `wt.exe --window <id> focus-tab --target <tab-id>` then `wt.exe …
   close-tab` — this requires the tab to be tracked when it was created.
2. **Second choice.** Use the Windows Terminal `closeTab` keybinding
   (Ctrl+W) **only after** focusing the *exact* tab by `wt focus-tab`.
3. **If both fail: STOP and surface the error to the user.** Never fall
   through to `dab_click` for closing.

When opening tabs, capture and persist `{wt_window_id, wt_tab_id, hwnd, pid}`
in the managed-terminal record so close paths can target the tab without
guessing.

**🔬 How to verify you didn't regress.**

```bash
pytest tests/test_safe_tab_close.py -v
```

This test asserts that any close path which resolves to a coordinate click
raises `UnsafeCloseError`. It is a structural guarantee, not advisory.

---

## 2. Bounding the loop with `--max-seconds 3600`

**❌ What was done.** The wrapper was launched with `--max-seconds 3600` as
a default, treating the loop as a bounded job.

**💥 What broke.** Loops silently died after one hour while the agent was
still expected to be progressing. User, verbatim: *"three sessions should be
run in windows - I want actually see them. and what does it mean,
'--max-seconds 3600'? I want them to progress indefinitely."*

**✅ Safe alternative.**

- The default is **indefinite** — no time cap.
- `--max-seconds N` is honored only when explicitly passed (e.g., from a CI
  test harness that needs a bounded run).
- The loop's documented contract: "this loop continues until you close the
  tab or send SIGINT."

**🔬 How to verify you didn't regress.**

- `--help` output shows `--max-seconds` as optional, with default `0`
  (interpreted as "no cap").
- `tests/test_claude_loop_unit.py::test_default_max_seconds_is_unbounded`
  asserts the default is unbounded.

---

## 3. Loop not progressing immediately after `resume loop` attach

**❌ What was done.** After `codex resume loop` (or `claude resume loop`)
attached to a session, the loop waited a full idle period (e.g., 5 minutes)
before its first nudge.

**💥 What broke.** Sessions sat doing nothing right after resume. User,
verbatim: *"actually 'codex resume loop' after resuming a session should
make it progress at once."*

**✅ Safe alternative.** The first action of the loop after attach is:

```
1. snap()
2. if window is at agent prompt AND no in-progress turn:
       inject_nudge_now()
3. else:
       wait full_period as usual
```

Same logic on every re-attach (e.g., after a wrapper relaunch).

**🔬 How to verify you didn't regress.**

- `tests/test_claude_loop_unit.py::test_first_action_is_immediate_nudge_when_idle`
- Manual: `claude resume loop --session-id X` against a session sitting at
  the prompt → nudge fires within ~3 seconds.

---

## 4. Default flags `--first --dry-run --period 60 --json`

**❌ What was done.** The loop was launched with a CI/test-flavoured flag
set as the production default — including `--dry-run`, which emits "would
do" messages without typing.

**💥 What broke.** Production loops emitted dry-run logs and never typed
anything. User, verbatim: *"Something wrong with those loops. Proper
sessions not loaded. And these params? what are those? '--first --dry-run
--period 60 --json'?"*

**✅ Safe alternative.**

- Production defaults: silent, active, period = 5 min (or 90 s under
  Team-App-managed).
- `--first`, `--dry-run`, `--json` are **opt-in only**, surfaced in test
  fixtures and CI workflows, never on user-facing entry points.

**🔬 How to verify you didn't regress.**

- `grep -RIn "dry-run\|--first" ai_wrappers/shortcuts/*.ps1` returns
  **no** matches in `claude_session.ps1`, `codex_session.ps1`,
  `run_claude_loop.ps1`, `run_codex_loop.ps1`.
- `tests/test_claude_loop_unit.py::test_production_defaults_are_active` asserts
  the parsed args have `dry_run=False`, `first=False`, `json=False`.

---

## 5. Window pollution

**❌ What was done.** Each retry / loop variant / failed launch opened a
**new PowerShell window**.

**💥 What broke.** The user ended up with many windows, lost track of which
loop ran which session, and asked four separate times for cleanup. User,
verbatim:
- *"please close redundant windows with failed attempts. Don't forget to clean up during and after the work"*
- *"you've opened too many windows, tabs, sessions copies. They will conflict. Close older and prevent this from happening"*
- *"I would prefer you to open and close those loop sessions and loop windows not in new terminal windows - but in tabs - say 3 tabs with 3 sessions in 1 window - easier to manage, navigate, close all 3 at once when you improve implementation"*

**✅ Safe alternative.**

- Default to **tabs in the current Windows Terminal window** via:
  ```
  wt.exe nt -d "<cwd>" --title "<title>" pwsh -NoExit -Command "<inner>"
  ```
- `--new-window` is opt-in only.
- The launcher returns `{wt_window_id, wt_tab_id}` in the managed-terminal
  record so future close paths target the tab.
- Before opening a new tab, check the managed-terminal registry for an
  existing tab serving the same session and refuse to duplicate it (or
  switch focus to the existing one).

**🔬 How to verify you didn't regress.**

- `tests/test_run_loop_launchers.py::test_default_opens_tab_not_window`
  inspects the spawned `wt.exe` argv and asserts `nt` (new-tab) is the
  default verb.
- Manual: launching three loops in a row leaves one window with three tabs,
  not three windows.

---

## 6. Closing the wrong session

**❌ What was done.** The close path identified its target by partial title
match or by recent-window heuristic, then issued the close without
verification.

**💥 What broke.** Closed Codex's own tab; closed unrelated tabs that happened
to share a substring in their title. User, verbatim: *"you closed your own
tab... please be careful... 1. improve the skills, tools working with
terminals. It should be very easy and straightforward for you to navigate
power-shell sessions, see their content"*

**✅ Safe alternative.** Every close path performs a **fingerprint check**
before acting:

1. Read the target tab's last 200 chars of buffer (via OCR or
   `terminal_session_snapshot`).
2. Either (a) display them to the user and require confirmation, or (b)
   match against an `expected_fingerprint` substring stored in the
   managed-terminal record.
3. Refuse to close if the fingerprint does not match.
4. Refuse to close the tab whose `pid == os.getpid()` ancestry includes the
   current process.

**🔬 How to verify you didn't regress.**

- `tests/test_safe_tab_close.py::test_refuses_close_on_fingerprint_mismatch`
- `tests/test_safe_tab_close.py::test_refuses_close_of_self_ancestry`

---

## 7. Hooks silently closing or restarting live sessions

**❌ What was done.** A hook (or hook-adjacent automation) was contemplated
that would close stalled sessions or restart loops on its own.

**💥 What broke.** The user explicitly forbade this *before* it shipped — but
the temptation is recurring. User, verbatim: *"Keep hooks advisory only: no
hook should silently close or restart live sessions."*

**✅ Safe alternative.**

- Hooks may **observe** and **recommend** (write a recommendation file,
  surface a note in the next user-prompt-submit context).
- Hooks may **spawn peers** (the quota-handoff hook spawns a Codex session
  for Claude — it does **not** kill the Claude session).
- Hooks may **schedule** (the wait-and-resume hook writes a JSON record for
  the scheduler — it does **not** preempt the running session).
- The quota-handoff router rejects any decision whose dispatch implies
  closing the source.

**🔬 How to verify you didn't regress.**

- `tests/test_quota_handoff_router.py::test_rejects_decisions_that_close_source`
- `grep -RIn "close_tab\|terminate\|kill" src/mcp/*hook*.py` should match
  only inside guarded test-only branches, never in production hook paths.

---

## 8. Skipping the relaunch step after a loop-code change

**❌ What was done.** The agent edited the loop classifier (or bootstrap, or
menu detector) and **kept observing the same long-running loops** to see if
they "now worked." They didn't — because they were running the old code.

**💥 What broke.** Hours of confused observation. User, verbatim: *"'Since
that loop process was launched before the classifier fix' - oh, relaunch it
of course. You should relaunch all three after each fix."*

**✅ Safe alternative.** Add a single command and **call it after every
loop-code change**:

```bash
python -m ai_wrappers.relaunch_managed_loops
```

What it does:
1. Reads the managed-terminal registry.
2. Snapshots each loop's last prompt + last 200 chars of buffer.
3. Restarts the loop attached to the same session id.
4. Verifies a nudge fires within `2 × period` (or whatever first-action
   contract from anti-pattern #3 specifies).
5. Reports a per-loop pass/fail summary.

This is also the *unified workflow* the user asked for in user-message #19
of the same session.

**🔬 How to verify you didn't regress.**

- `tests/test_relaunch_managed_loops.py` — table-driven over the registry.
- Phase-1/2/3 verify steps in the implementation plan invoke this CLI.

---

## 9. Not comparing against older working loop commits

**❌ What was done.** Started fixing the loop in-place without checking whether
an earlier version had worked correctly.

**💥 What broke.** Re-discovered fixes that already existed in the git history;
introduced regressions that the older code had already avoided. User,
verbatim: *"compare current implementation of loop with older commits for
loop - earlier it worked fine. You should remember to compare versions,
research feature history when you work on a task."*

**✅ Safe alternative.** Mandatory ~30-min preflight before any non-trivial
loop change:

```bash
git log -p --follow ai_wrappers/idle_watch_loop.py | less
git log -p --follow src/team_app/idle_loop_*.cpp 2>/dev/null | less
```

Find the last commit where the user (in commit message, PR, or memory entry)
confirmed the loop "worked fine." Diff that commit's loop against current.
Write a 5-bullet summary of what changed, into the per-task implementation
memo. Treat the older working version as the **starting point**, not as
unrelated history.

**🔬 How to verify you didn't regress.**

- The implementation memo for the change includes a `## Diff vs last
  known-working commit (<sha>)` section.
- The PR description references that older sha.

---

## 10. Treating subtasks as one monolith

**❌ What was done.** Built session find / restart / restart-in-loop / verify /
safe-close as one big flow that you could only invoke as a unit.

**💥 What broke.** When one stage failed, the whole flow had to be re-run; the
agent could not compose smaller flows for unusual cases. User, verbatim:
*"each subtask from that may be valuable separately from others and be
available."*

**✅ Safe alternative.** Each subtask is its own **subcommand**, its own
**MCP tool**, and its own **section** in the skill:

```
python -m ai_wrappers.session_control find        --query …
python -m ai_wrappers.session_control restart     --session-id …
python -m ai_wrappers.session_control restart-loop --session-id …
python -m ai_wrappers.session_control verify      --session-id …
python -m ai_wrappers.session_control safe-close  --session-id …
```

Each subcommand:
- Is independently testable.
- Returns structured JSON on stdout.
- Does NOT call the next stage automatically — composition is explicit.

The corresponding MCP tools are `mcp__wizard__session_control_find`,
`…_restart`, `…_restart_loop`, `…_verify`, `…_safe_close`.

**🔬 How to verify you didn't regress.**

- `python -m ai_wrappers.session_control find …` works without
  side-effecting any session.
- `tests/test_session_control_subcommands.py` exercises each subcommand in
  isolation with mocked dependencies.

---

# Pre-flight checklist

Before touching any of the files listed at the top of this document,
re-read this list and tick each item:

- [ ] I have run `git log -p --follow` over the relevant loop file(s) and
      identified the last "worked fine" commit (anti-pattern #9).
- [ ] My change does not introduce or rely on any coordinate-click close
      path (anti-pattern #1).
- [ ] My change does not add or default `--max-seconds`, `--dry-run`,
      `--first`, or `--json` to a user-facing entry point
      (anti-patterns #2, #4).
- [ ] My change does not delay the first nudge after `resume loop`
      (anti-pattern #3).
- [ ] My change opens new sessions as **tabs**, not **windows**, by default,
      and stores `{wt_window_id, wt_tab_id}` in the managed-terminal record
      (anti-pattern #5).
- [ ] Every close path in my change verifies the target via fingerprint
      before acting (anti-pattern #6).
- [ ] No hook in my change closes or restarts a live session
      (anti-pattern #7).
- [ ] I will run `python -m ai_wrappers.relaunch_managed_loops` after my
      change before declaring it verified (anti-pattern #8).
- [ ] If my change adds a multi-stage workflow, each stage is a separate
      subcommand and tool (anti-pattern #10).

If any box is unchecked: **stop and revisit before merging.**

---

# Source

- Rollout: `~/.codex/sessions/2026/04/26/rollout-2026-04-26T19-40-13-019dcaa9-b5dc-7031-932d-bacb8c446635.jsonl`
- Spec referenced in that session: `Fix Loop Memo.txt` (repo root)
- Plan that consumes this doc: `~/.claude/plans/please-see-recent-changes-idempotent-turing.md`
- Skill that wraps the workflow: `.claude/skills/session-control.md` (created in Phase 2)

# Updates

When a new failure mode is discovered:

1. Add it as a numbered section using the four-heading template.
2. Add a corresponding bullet to the pre-flight checklist.
3. Add a regression test under `tests/test_*.py` and reference it from the
   `🔬` block.
4. Bump nothing else — this doc is append-only by design.
