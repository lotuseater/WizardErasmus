#Requires -Version 5
<#
.SYNOPSIS
    Remove the system-wide C:\Users\Oleh\bin\claude.cmd shim.

.DESCRIPTION
    Also restores the .bak copy if one exists (one generation only).
    After uninstall, a bare `claude` in any shell resolves to the real
    claude.exe on PATH again.

.EXAMPLE
    pwsh -File ai_wrappers/shortcuts/uninstall_claude_system_shim.ps1
#>
[CmdletBinding()]
param(
    [string]$BinDir = 'C:\Users\Oleh\bin'
)

$targetPath = Join-Path $BinDir 'claude.cmd'
$backupPath = "$targetPath.bak"

if (-not (Test-Path $targetPath)) {
    Write-Host "$targetPath not found — nothing to do." -ForegroundColor Yellow
    exit 0
}

Remove-Item -Path $targetPath -Force
Write-Host "Removed $targetPath" -ForegroundColor Green

if (Test-Path $backupPath) {
    Move-Item -Path $backupPath -Destination $targetPath -Force
    Write-Host "Restored previous .cmd from $backupPath" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Verify:  where.exe claude   (should now list the real claude.exe)"
