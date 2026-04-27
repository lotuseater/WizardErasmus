# ai_wrappers — idle nudge loop for the Codex wrapper

## What ships now

The installed `codex` command on this machine resolves through the Wizard
wrapper chain and supports `loop` as a wrapper-level modifier, not only as
an explicit attach subcommand.

Supported forms:

- `codex loop`
- `codex loop resume`
- `codex resume loop`
- explicit attach/help flows like `codex loop --window ...` or
  `codex loop --hwnd ...`

Claude uses the same modifier shape through the local Claude wrapper:

- `claude loop` starts a fresh Claude session under the loop.
- `claude resume loop` opens Claude's resume picker under the loop.
- `claude resume <session-id> loop` resumes one explicit Claude session under
  the loop.
- `claude resume <session-id> loop --period 60` is useful for short manual
  verification; omit `--period` for the production default.

The reusable handoff CLI can launch the same visible loop tab:

```powershell
python scripts\session_handoff.py resume-loop --provider claude --session-id <session-id> --visible-terminal
```

Bare `codex loop` launches a fresh PowerShell Codex session in a new console
window with a deterministic title, resolves that window through DAB, then
attaches the idle-watch loop to the real live Codex TUI.

Before launch, the wrapper now repairs the current repo's trusted-project
entry in `~/.codex/config.toml` so system-wide `codex loop` runs do not get
stuck on the startup directory-trust prompt for already-approved repos.

Before the normal loop starts, wrapper-launched sessions automatically send
`/permissions` and select `Full` if that menu is shown. This bootstrap runs
for launched sessions like `codex loop`, `codex loop resume`, and
`codex resume loop`; explicit attach mode stays non-invasive.

Wrapper-launched sessions are also recorded as managed terminal sessions
under the Wizard sidecar area. The current managed-session contract is:

- registry-backed session records with `session_id`, `provider`, `window_title`,
  `hwnd`, `transport`, and capability flags
- bridge helpers for `terminal_list_managed`, `terminal_resolve`,
  `terminal_read_text`, `terminal_write_input`, `terminal_send_keys`,
  and `terminal_status`
- UIA-first terminal reading and background-first input with focused fallback

This is the base for broader terminal control across Codex loop now and
Claude wrapper/hook workflows later. It is intentionally honest about write
delivery: reads are reliable without focus, writes are still best-effort
without focus unless a stronger session-owned channel is added later.

## Tick semantics

The loop uses a constant period. The committed production default is
`300 s` (5 minutes). Shorter periods like `60 s` or the manual test values
`2 / 5 / 10 / 30 s` are only for testing and visual validation.

```
tick:
  sleep(period)
  now = observer()
  if now != baseline:
      baseline = now
  else:
      injector("/plan")
      injector("go on")
      baseline = observer()
```

The default idle nudge is `"go on"`. Before each silence nudge the loop sends
`/plan` so the follow-up stays in plan mode rather than plunging directly into
code. This can be changed with `--plan-mode-prefix` or disabled with
`--no-plan-mode-switch`.

## Menu auto-answer behavior

If a detected menu remains unchanged for `60 s` (`--menu-timeout`), the loop
answers it instead of sending the plain idle nudge.

Two cases are implemented:

### "Implement this plan?" prompt

The loop uses a two-pass flow:

1. First encounter:
   - move from `Yes` to `No`
   - press Enter
   - type the improvement override asking Codex to strengthen the plan first
2. Second encounter on a revised plan:
   - accept the plan immediately

After the accept, the plan counter resets so the next plan prompt starts over
with the same two-pass behavior.

### Generic numbered prompt

If OCR sees contiguous numbered options starting at `1`, the loop:

- selects the highest-numbered option
- presses Enter
- types the generic override:
  `"think on your own what is best in longer perspective and do it"`

This is intended for visible multiple-choice prompts where the user wants the
loop to keep the session moving without manual input.

### Permission and allow prompts

Permission-style prompts are handled semantically instead of by raw option
number:

- choose `Always allow` when present
- else choose `Yes, and don't ask again` when present
- else choose `Allow for this session` when present
- else choose the plain positive allow/yes option

The `/permissions` bootstrap menu also selects `Full` by label rather than
assuming a fixed option number.

## Attach mode vs launch-and-attach mode

There are two wrapper-facing paths:

- Direct attach mode:
  - used when explicit targeting/help args are provided
  - examples: `--window`, `--hwnd`, `--mode`, `--help`
- Launch-and-attach mode:
  - default for plain wrapper-level forms like `codex loop`
  - starts a real new PowerShell console with Codex already running
  - then attaches to that window via DAB

Child commands like `resume` cannot be mixed with explicit attach/help flags.
For example, `codex resume loop` is supported, but `codex loop --window X resume`
is rejected as ambiguous.

## Team App watchdog coexistence

`src/team_app/team_workflow_controller.cpp` defines a `120 s` stalled-run
watchdog. The production `300 s` loop period is longer than that, so when the
wrapper runs under the Team App with `WIZARD_TEAM_APP_MANAGED=1`, the loop
silently clamps the effective period to `90 s`.

Standalone `codex loop` runs keep the full `300 s` default.

## Focus behavior

When the loop needs to type or press menu-navigation keys, the DAB bridge now
tries background-safe `post_text` / `post_keys` first and verifies that the
terminal surface changed.

For automatic loop/bootstrap actions, the wrapper now stays background-only:
if the background attempt does not change the terminal, it records the failed
no-focus delivery instead of grabbing foreground focus. Focused fallback is
not available to the loop; use managed-terminal console delivery by session id
or target PID for reliable Windows Terminal input.

Managed terminal status now records the last observed text source (`uia` or
`ocr`), the last delivery mode (`background_success`,
`background_failed_no_focus`, or `console_success`), and the latest checkpoint
metadata. Live canaries should be judged from that session state plus captured
screenshots, not from process exit alone.

## Visible validation recipe

For visual validation on the real installed wrapper, use the installed
`codex` command itself with a shorter test period, for example:

```powershell
codex loop --period 60 --max-seconds 180
codex resume loop --period 60 --max-seconds 180
```

Recommended visible lanes:

- a plan lane that produces the built-in `"Implement this plan?"` prompt
- a generic numbered-options lane that produces contiguous `1. 2. 3.` text

Capture screenshots before and after the auto-answer so the on-screen behavior
is easy to verify.

There is now an env-gated live pytest lane for this:

```powershell
$env:WIZARD_LOOP_LIVE='1'
$env:WIZARD_LOOP_LIVE_ARTIFACT_DIR=(Resolve-Path .\visual_loop_demo).Path
python -m pytest ai_wrappers/test_loop_no_focus_live.py -q
```

The test writes UIA text snapshots and window screenshots into a per-run
artifact directory and asserts against the inspected terminal content.

## Team App soft nudger

Team App now has a matching pre-watchdog soft nudger in its workflow
controller for stalled Codex exec turns.

- before the hard stall watchdog restarts an exec-backed agent, Team App can
  interrupt the active run and queue a high-priority `"go on"` prompt
- this preserves the session and acts like a soft supervised nudge when the
  transport cannot accept raw `sendInput`
- if no meaningful progress appears after the configured soft-nudge budget is
  exhausted, the existing hard watchdog path still fires

Relevant controls:

- `WIZARD_TEAM_APP_SOFT_NUDGE_IDLE_MS`
- `WIZARD_TEAM_APP_SOFT_NUDGE_RUNTIME_MS`
- `WIZARD_TEAM_APP_SOFT_NUDGE_COOLDOWN_MS`
- `WIZARD_TEAM_APP_MAX_SOFT_NUDGES_WITHOUT_PROGRESS`

## Claude V2 routing canary (2026-04-24)

`ai_wrappers/claude_cli_wrapper_v2.py` is a byte-identical copy of the
production Claude wrapper with three gated routing changes on top. Behavior
under `WIZARD_CLAUDE_ROUTE_V2=1`:

- Team-App orchestrator prompts (`^You are Wizard Erasmus…`, `WORKER_COUNT:`,
  `Peer supervision note…`) route to Sonnet by default. Override with
  `WIZARD_CLAUDE_ORCH_MODEL=haiku` (or any other model name the CLI accepts).
- `cheap-candidate` prompts (`please continue`, `go on`) additionally get
  `--model haiku` in addition to the existing `--effort low`. Production
  currently sets effort only. Override with `WIZARD_CLAUDE_CHEAP_CANDIDATE_MODEL`.
- `safe-cheap` (commit_message / summarize / diff) is unchanged from
  production — the pattern is already correct, it just needs to actually
  fire, which requires the wrapper to be on the invocation path.

With the gate OFF (default), v2 is parity-tested against production across
the prompt corpus in `ai_wrappers/test_claude_cli_wrapper_v2.py`.

### Activating v2 in a Team App session

The Team App resolves the Claude CLI via `discoverClaudeCliPathImpl` in
`src/team_app/agent_process.cpp`. That function honors the `WIZARD_CLAUDE_CLI`
env var as its first fallback, so activation is env-only, no C++ change:

```powershell
$env:WIZARD_CLAUDE_CLI = 'C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\claude_v2.cmd'
$env:WIZARD_CLAUDE_ROUTE_V2 = '1'
# launch the Team App from this shell so it inherits the env
```

The `.cmd` shim at `ai_wrappers/shortcuts/claude_v2.cmd` forwards to the v2
wrapper via `py -3.14`. The wrapper itself resolves the real Claude binary
through its existing `resolve_real_claude_executable()` chain
(`WIZARD_CLAUDE_REAL_EXE` → PATH → `~/.local/bin/claude.exe`).

Kill-switch: set `WIZARD_CLAUDE_ROUTE_V2=0` to keep the wrapper on the path
but disable all V2 routing (falls back to production behavior). The gate is
off by default so any shell that doesn't export the variable gets the
unchanged production wrapper.

### System-wide rollout (Phase E2 Stage 2 — NOT yet)

Phase E2 Stage 2 in the plan doc copies this shim to `C:\Users\Oleh\bin\`
as `claude.cmd` so it shadows the real `claude.exe` on PATH for every
terminal invocation. Do not ship this until Phase D burn-in (≥3 Team App
sessions with the env-gate on) is clean and Phase E2 Stage 1 (PowerShell
`$PROFILE` function) has soaked for ≥2 work days.
