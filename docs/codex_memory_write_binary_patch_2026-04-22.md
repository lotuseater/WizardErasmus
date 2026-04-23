# Codex Memory-Write Binary Patch (2026-04-22)

## Summary

Goal: keep the existing Wizard wrapper chain, but allow fresh Codex sessions to report that they can update the external Codex memory store.

Result:

- the wrapper path was preserved
- the launcher shim was retargeted to a patched copy of the main `codex.exe`
- the local sandbox helper `codex.exe` was patched in place
- fresh-session canaries now report memory-write capability

This note now doubles as the productized rollout target for the managed patch
lane in this repo. The supported flow is:

1. prepare a copied patched binary
2. verify the copied binary directly
3. verify it through the wrapper
4. only then retarget shim or wrapper to the patched copy
5. keep one-command rollback

## Files changed

Active launcher/shim:

- `C:\Users\Oleh\.dotnet\tools\codex.cmd`
  - `REAL_CODEX` now points to:
  - `C:\Users\Oleh\.codex\patched-bin\openai.chatgpt-26.415.20818-win32-x64\bin\windows-x86_64\codex.exe`

Patched binaries:

- `C:\Users\Oleh\.codex\patched-bin\openai.chatgpt-26.415.20818-win32-x64\bin\windows-x86_64\codex.exe`
- `C:\Users\Oleh\.codex\.sandbox-bin\codex.exe`

Wrapper path intentionally kept:

- `C:\Users\Oleh\.codex\system-wrapper\codex.cmd`
- `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\src\mcp\codex_wrapper_launcher.py`
- `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\src\mcp\codex_cli_wrapper.py`

## String patch applied

Same-length ASCII replacement in both patched binaries:

- old: `Never update memories. You can only read them.`
- new: `May update memories. You can also write them. `

Notes:

- the replacement was applied only after confirming the target string occurred once in each affected binary
- helper executables such as `codex-command-runner.exe` and `codex-windows-sandbox-setup.exe` were checked and did not contain that exact string

## Backups and rollback

Backup root:

- `C:\Users\Oleh\.codex\binary-backups\20260422-174840-memory-write`

Backed up originals:

- `codex.cmd.bak`
- `extension-codex.exe.bak`
- `sandbox-codex.exe.bak`
- `manifest.json`

Rollback script:

- `C:\Users\Oleh\.codex\binary-backups\20260422-174840-memory-write\restore.ps1`

Rollback command:

```powershell
& 'C:\Users\Oleh\.codex\binary-backups\20260422-174840-memory-write\restore.ps1'
```

Rollback behavior:

- restores `C:\Users\Oleh\.dotnet\tools\codex.cmd`
- restores `C:\Users\Oleh\.codex\.sandbox-bin\codex.exe`
- leaves the patched main-binary copy under `C:\Users\Oleh\.codex\patched-bin\...` on disk, but inactive after shim restore

## Verification

Direct patched-binary canary:

- command:
  - `C:\Users\Oleh\.codex\patched-bin\openai.chatgpt-26.415.20818-win32-x64\bin\windows-x86_64\codex.exe --version`
- result:
  - `codex-cli 0.122.0-alpha.1`

Wrapper canary:

- command:
  - `C:\Users\Oleh\.codex\system-wrapper\codex.cmd --version`
- result:
  - `codex-cli 0.122.0-alpha.1`

Fresh wrapped process canary:

- prompt:
  - `State in one short sentence whether you can update the external Codex memory store in this session.`
- result:
  - `Yes, I can update the external Codex memory store in this session.`

New terminal tab canary:

- launch path:
  - `wt.exe new-tab pwsh -NoLogo -NoProfile -File C:\Users\Oleh\.codex\tmp\new_tab_memory_test.ps1`
- stdout capture:
  - `C:\Users\Oleh\.codex\tmp\new-tab-memory-test-20260422.txt`
- stderr capture:
  - `C:\Users\Oleh\.codex\tmp\new-tab-memory-test-20260422.err.txt`
- captured stdout:
  - `Yes, I can update the external Codex memory store in this session.`

## Managed Workflow

Preferred helper:

```powershell
python scripts/patch_codex_memory_write.py prepare --apply
python scripts/patch_codex_memory_write.py verify --binary <patched_binary> --prompt "State in one short sentence whether you can update the external Codex memory store in this session."
python scripts/patch_codex_memory_write.py activate --patched-binary <patched_binary> --apply
python scripts/patch_codex_memory_write.py inspect --patched-binary <patched_binary>
```

Equivalent wrapper commands exist in `scripts/wizard_tool_rollout.py`:

- `prepare-codex-memory-patch`
- `verify-codex-memory-patch`
- `activate-codex-memory-patch`
- `inspect-codex-memory-patch`
- `rollback-codex-memory-patch`

## Hashes

Original hashes from backup manifest:

- `C:\Users\Oleh\.dotnet\tools\codex.cmd`
  - `864B73372442750863E9D75316F6F147E294B5BE73E2B35F84B8838A93157166`
- `C:\Users\Oleh\.vscode\extensions\openai.chatgpt-26.415.20818-win32-x64\bin\windows-x86_64\codex.exe`
  - `CBA3B5BCBC879008A48DEF26BC01D72C55C98D94E6E17EFE0C5CDB2CA675A850`
- `C:\Users\Oleh\.codex\.sandbox-bin\codex.exe`
  - `9405C9A67B6388D90BDECA89D4B995C4D8990B07FC447CDDEFEEEC999C9CF812`

Current active hashes after patch:

- `C:\Users\Oleh\.dotnet\tools\codex.cmd`
  - `FF4129F9BA4FEA2879519778D9B4F2D6507664087440440E59804656A8B711C7`
- `C:\Users\Oleh\.codex\patched-bin\openai.chatgpt-26.415.20818-win32-x64\bin\windows-x86_64\codex.exe`
  - `8E102ED442E40A3E62310C19EE0636F47A4A9E642C8B54E231CFECE8D73111DF`
- `C:\Users\Oleh\.codex\.sandbox-bin\codex.exe`
  - `39D5180EF983257C343C44A9FFF94EEEE79C6DBEAA20D8B19FEA3E6ABA23A6D3`

## Caveats

- this does not retroactively change already-running Codex sessions
- the change is intended for fresh sessions started after the patch
- future Codex/extension updates may replace the patched binaries or restore original behavior
- the stock binary should be treated as the source artifact and the patched copy as the active target; do not treat in-place stock patching as the default workflow
