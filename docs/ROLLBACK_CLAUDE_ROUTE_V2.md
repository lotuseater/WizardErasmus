# Rollback — WIZARD_CLAUDE_ROUTE_V2

_Last updated 2026-04-25._

This document tells you exactly how to back out the Claude token-saving routing changes, at any level of severity. All four rollout stages are independently reversible — you rarely need to do more than one step.

## TL;DR — one-command kill switch

```powershell
setx WIZARD_CLAUDE_ROUTE_V2 0
```

Open a new shell. Every V2 behavior in every wrapper now no-ops; production wrapper falls back to pre-2026-04-24 classification. The hooks, shims, and profile function stay in place but become pass-through.

To re-enable later:

```powershell
setx WIZARD_CLAUDE_ROUTE_V2 1
```

### Phase G kill-switches (added 2026-04-25)

Each Phase G item carries its own env-var gate, independent of `WIZARD_CLAUDE_ROUTE_V2`. Flip any one to `0` (or unset) to disable just that item without touching the routing layer:

```powershell
# Disable individual Phase G items:
setx WIZARD_TOKEN_G_ERROR_TRIAGE 0          # G1 — error pre-summarizer hook
setx WIZARD_TOKEN_G_COMMIT_SCRIPT 0         # G6 — commit-message script + hook
setx WIZARD_TOKEN_G_SUMMARIZE_DIFF_SKILL 0  # G2 — summarize-diff Skill
setx WIZARD_TOKEN_G_TEST_TRIAGE_SKILL 0     # G3 — test-failure-triage Skill
setx WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL 0 # G4 — verified-commit Skill
setx WIZARD_TEAM_APP_FENRUS_BYPASS 0        # G5 — Fenrus plan-review C++ bypass

# Disable EVERY Phase G item at once (one shell, then open a new shell):
@('WIZARD_TOKEN_G_ERROR_TRIAGE','WIZARD_TOKEN_G_COMMIT_SCRIPT',
  'WIZARD_TOKEN_G_SUMMARIZE_DIFF_SKILL','WIZARD_TOKEN_G_TEST_TRIAGE_SKILL',
  'WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL','WIZARD_TEAM_APP_FENRUS_BYPASS') |
  ForEach-Object { setx $_ 0 | Out-Null }
```

All Phase G items default to off — they're committed but dormant until each gate is set to `1`. So an inverse "stop everything" via `setx ... 0` is functionally equivalent to *un*setting the variable entirely.

To list current state across all gates:

```powershell
'WIZARD_CLAUDE_ROUTE_V2','WIZARD_TOKEN_G_ERROR_TRIAGE','WIZARD_TOKEN_G_COMMIT_SCRIPT',
'WIZARD_TOKEN_G_SUMMARIZE_DIFF_SKILL','WIZARD_TOKEN_G_TEST_TRIAGE_SKILL',
'WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL','WIZARD_TEAM_APP_FENRUS_BYPASS' |
  ForEach-Object { "$_ = $([Environment]::GetEnvironmentVariable($_, 'User'))" }
```

---

## Layers of what got installed

The rollout is six independent layers — pick the highest one that's causing pain and revert just that.

| Layer | What it is | Where it lives | Effect if you remove only this layer |
|---|---|---|---|
| L1 — routing env gate | `WIZARD_CLAUDE_ROUTE_V2=1` | Shell env var (or `setx`-persistent) | All V2 routing off; wrappers exist but behave like production did before 2026-04-24. |
| L1g — Phase G env gates | `WIZARD_TOKEN_G_*` and `WIZARD_TEAM_APP_FENRUS_BYPASS` | Shell env vars | Each item independently disabled. See "Phase G kill-switches" above. Hooks, scripts, Skills stay installed but go dormant. |
| L2 — PowerShell profile | `function claude { py -3.14 <wrapper>.py @args }` | `$PROFILE.CurrentUserAllHosts` (both pwsh 7+ and PS 5.1) | Bare `claude` in pwsh goes straight to `claude.exe`. No wrapper. Team-App sessions unaffected. |
| L3 — Stage 2 shim | `C:\Users\Oleh\bin\claude.cmd` | `~/bin` (now position 1 on Machine PATH) | Shim file gone. cmd.exe / git-bash / npm again invoke `claude.exe` directly. |
| L4 — Phase G hooks/Skills | settings.json hook entries + skills/ dir + .claude/commands/ | Repo + ~/.claude/settings.json | Hooks unwire (delete settings.json entries). Skill files stay or delete. Each is its own filesystem object. |
| L5 — code | `src/mcp/claude_cli_wrapper.py` V2 patterns + Phase G hooks/scripts | Committed to master | Wrapper + hook + script logic reverts. Full git revert per below. |

---

## L1 — Disable V2 without removing anything (recommended first step)

Fastest, safest, fully reversible:

```powershell
# Per-session:
$env:WIZARD_CLAUDE_ROUTE_V2 = '0'

# Persistent:
setx WIZARD_CLAUDE_ROUTE_V2 0
```

Verify: in a new shell,

```powershell
py -3.14 C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\src\mcp\claude_cli_wrapper.py --help 2>&1 | Select-String 'route_class'
```

should show that the classifier is active but orchestration prompts no longer route to Sonnet.

To re-enable: `setx WIZARD_CLAUDE_ROUTE_V2 1`.

---

## L2 — Remove the PowerShell profile function

Run the uninstaller once for each profile you installed into (pwsh 7+ and PS 5.1 both got it during rollout):

```powershell
# pwsh 7+ profile
pwsh -File C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\uninstall_claude_profile.ps1

# PS 5.1 profile (explicit target)
pwsh -File C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\uninstall_claude_profile.ps1 -TargetProfile "C:\Users\Oleh\Documents\WindowsPowerShell\profile.ps1"
```

The uninstaller is idempotent — running it with the block already removed is a no-op.

Verify: open a new pwsh, run `Get-Command claude`. It should report `Application` (the `.exe`), not `Function`.

Manual alternative if the script is missing:
- Edit `$PROFILE.CurrentUserAllHosts` in each shell.
- Delete everything between `# WIZARD_CLAUDE_ROUTE_V2_PROFILE_BEGIN` and `# WIZARD_CLAUDE_ROUTE_V2_PROFILE_END` (inclusive).

---

## L3 — Remove the Stage 2 `.cmd` shim

```powershell
pwsh -File C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\uninstall_claude_system_shim.ps1
```

The uninstaller also restores a `.bak` if one exists (one generation). If you just want it gone:

```powershell
Remove-Item C:\Users\Oleh\bin\claude.cmd -Force
```

Verify: `where.exe claude` should list `C:\Users\Oleh\.local\bin\claude.exe` (and not `C:\Users\Oleh\bin\claude.cmd`).

---

## L4 — Remove Phase G hooks/Skills (file-level, no code revert)

If a specific Phase G hook misbehaves, you can excise it without a code revert:

**G1 (error_triage_hook)** — open `~/.claude/settings.json`, remove the entry that runs `error_triage_hook.py` from the PostToolUse `Bash|smart_build|smart_test` matcher block. The hook code stays in the repo but never fires.

**G6 (commit_msg_hook)** — same: remove the `commit_msg_hook.py` entry from the PreToolUse:Bash matcher block in `~/.claude/settings.json`. The script and hook code stay.

**G2/G3/G4 (Skills)** — `WIZARD_TOKEN_G_*_SKILL=0` is the soft-disable. To delete entirely:
```powershell
Remove-Item -Recurse 'C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\skills\summarize-diff'
Remove-Item -Recurse 'C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\skills\test-failure-triage'
Remove-Item -Recurse 'C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\skills\verified-commit'
```
The `/verified-commit` legacy slash command at `.claude/commands/verified-commit.md` still works after this.

**G5 (Fenrus bypass)** — `WIZARD_TEAM_APP_FENRUS_BYPASS=0` is the soft-disable; the C++ branch stays compiled in but never executes. To remove entirely, revert commit `e805821` (or the equivalent hash for `feat(team-app): G5 Fenrus plan-review C++ bypass`).

## L5 — Full git revert of the rollout commits

If layers L1–L4 aren't enough (unlikely), revert the code changes:

```bash
cd C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus

# Commits in rollout order (oldest → newest):
#   699f87d  docs(tokens): audit + plan
#   ddefb8e  feat(wrappers): v2 identity copy
#   d7fd1f3  feat(wrappers): v2 Fast-Lane routing
#   4d44eb7  feat(wrappers): claude_v2.cmd shim
#   84c1c44  test(wrappers): end-to-end integration
#   8e2e993  feat(wrappers): promote V2 to production
#   d8c15aa  feat(wrappers): system-wide V2 rollout (PS profile + claude.cmd shim + ROLLBACK doc)
#   4d6c3e1  feat(scheduling): G0 weekly Claude transcript analyzer task
#   d0a7282  feat(mcp): G6 deterministic commit-message generator + PreToolUse hook
#   0cca986  feat(mcp): G1 error_triage_hook structural pre-summarizer
#   5cc164e  feat(skills): G2/G3/G4 summarize-diff, test-failure-triage, verified-commit
#   e805821  feat(team-app): G5 Fenrus plan-review C++ bypass under env gate

# Safest: revert newest to oldest, one at a time.
git log --oneline master --since=2026-04-24 | head
git revert <hash-of-E1-commit>   # e.g. 8e2e993
git push origin master

# To revert EVERYTHING (Phase A–F + Phase G) back to just before the audit:
git revert --no-commit \
  e805821 5cc164e 0cca986 d0a7282 4d6c3e1 \
  d8c15aa 8e2e993 84c1c44 4d44eb7 d7fd1f3 ddefb8e 699f87d
git commit -m "revert: roll back Claude token routing V2 stack + Phase G"
git push origin master
```

After revert:
- The `claude_cli_wrapper.py` in `src/mcp/` no longer knows about orchestration / V2 classes.
- The V2 canary files in `ai_wrappers/` (if reverted) are gone.
- The shortcut installers (if reverted) are gone — manually delete `C:\Users\Oleh\bin\claude.cmd` and edit both PowerShell profiles since those files live outside the repo.

---

## L5 — "Option 3" full system-wide interception (NOT installed by default)

If you later tried the Option 3 rename trick (swap the real `claude.exe` with a `.cmd` shim), revert with:

```powershell
# Put the real binary back
Move-Item 'C:\Users\Oleh\.local\bin\claude_real.exe' 'C:\Users\Oleh\.local\bin\claude.exe' -Force

# Delete the shim next to it
Remove-Item 'C:\Users\Oleh\.local\bin\claude.cmd' -Force -ErrorAction SilentlyContinue

# Unset the WIZARD_CLAUDE_REAL_EXE override (only if you set it)
[Environment]::SetEnvironmentVariable('WIZARD_CLAUDE_REAL_EXE', $null, 'User')
```

Verify:

```powershell
where.exe claude     # should list C:\Users\Oleh\.local\bin\claude.exe
claude --version     # should run the real binary, no wrapper
```

---

## Quick sanity checklist after any rollback

1. `where.exe claude` — points where you expect
2. `Get-Command claude` in pwsh — `Application` (if L2 removed) or `Function` (if L2 still installed)
3. `$env:WIZARD_CLAUDE_ROUTE_V2` — `1`, `0`, or empty per your intent
4. Team-App Claude session launches and answers a simple prompt without errors

If all four look right, the system is back where you wanted it.

---

## Emergency "Claude is broken and I can't use it" nuclear reset

```powershell
# Disable every gate (routing + Phase G):
@('WIZARD_CLAUDE_ROUTE_V2','WIZARD_TOKEN_G_ERROR_TRIAGE','WIZARD_TOKEN_G_COMMIT_SCRIPT',
  'WIZARD_TOKEN_G_SUMMARIZE_DIFF_SKILL','WIZARD_TOKEN_G_TEST_TRIAGE_SKILL',
  'WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL','WIZARD_TEAM_APP_FENRUS_BYPASS') |
  ForEach-Object { setx $_ 0 | Out-Null }

# Remove the shim and PS profile function:
Remove-Item C:\Users\Oleh\bin\claude.cmd -Force -ErrorAction SilentlyContinue
pwsh -File C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\uninstall_claude_profile.ps1
pwsh -File C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\uninstall_claude_profile.ps1 -TargetProfile "C:\Users\Oleh\Documents\WindowsPowerShell\profile.ps1"

# Stop the weekly analyzer scheduled task:
pwsh -File C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\uninstall_weekly_analyzer_task.ps1

# Open a NEW pwsh:
claude --version
```

If `claude --version` still fails, the issue is not this rollout — check `C:\Users\Oleh\.local\bin\claude.exe` exists and is executable.
