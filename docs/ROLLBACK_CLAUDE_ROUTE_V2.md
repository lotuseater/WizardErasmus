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

---

## Layers of what got installed

The rollout is four independent layers — pick the highest one that's causing pain and revert just that.

| Layer | What it is | Where it lives | Effect if you remove only this layer |
|---|---|---|---|
| L1 — env gate | `WIZARD_CLAUDE_ROUTE_V2=1` | Shell env var (or `setx`-persistent) | All V2 routing off; wrappers exist but behave like production did before 2026-04-24. |
| L2 — PowerShell profile | `function claude { py -3.14 <wrapper>.py @args }` | `$PROFILE.CurrentUserAllHosts` (both pwsh 7+ and PS 5.1) | Bare `claude` in pwsh goes straight to `claude.exe`. No wrapper. Team-App sessions unaffected. |
| L3 — Stage 2 shim | `C:\Users\Oleh\bin\claude.cmd` | `~/bin` | Shim file gone. (Currently this shim rarely fires because Machine-PATH `claude.exe` takes precedence — removing it is near-cosmetic.) |
| L4 — code | `src/mcp/claude_cli_wrapper.py` V2 patterns + helper | Committed to master | Wrapper logic reverts. All downstream consumers (Team App, shim, profile) go back to pre-change behavior. |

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

## L4 — Full git revert of the rollout commits

If layers L1–L3 aren't enough (unlikely), revert the code changes:

```bash
cd C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus

# Commits in rollout order (oldest → newest):
#   699f87d  docs(tokens): audit + plan
#   ddefb8e  feat(wrappers): v2 identity copy
#   d7fd1f3  feat(wrappers): v2 Fast-Lane routing
#   4d44eb7  feat(wrappers): claude_v2.cmd shim
#   84c1c44  test(wrappers): end-to-end integration
#   8e2e993  feat(wrappers): promote V2 to production
#   <plus commits added for Stage 1/Stage 2 PS scripts and rollback doc>

# Safest: revert newest to oldest, one at a time.
git log --oneline master --since=2026-04-24 | head
git revert <hash-of-E1-commit>   # e.g. 8e2e993
git push origin master

# To revert EVERYTHING back to just before the audit:
git revert --no-commit 8e2e993 84c1c44 4d44eb7 d7fd1f3 ddefb8e 699f87d
git commit -m "revert: roll back Claude token routing V2 stack"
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
setx WIZARD_CLAUDE_ROUTE_V2 0
Remove-Item C:\Users\Oleh\bin\claude.cmd -Force -ErrorAction SilentlyContinue
pwsh -File C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\uninstall_claude_profile.ps1
pwsh -File C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\uninstall_claude_profile.ps1 -TargetProfile "C:\Users\Oleh\Documents\WindowsPowerShell\profile.ps1"
# Open a NEW pwsh:
claude --version
```

If `claude --version` still fails, the issue is not this rollout — check `C:\Users\Oleh\.local\bin\claude.exe` exists and is executable.
