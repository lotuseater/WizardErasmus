#Requires -Version 5
<#
.SYNOPSIS
    Remove the Wizard claude profile function from
    $PROFILE.CurrentUserAllHosts.

.DESCRIPTION
    Idempotent: if the marker block is not present, this is a no-op.
    Leaves the rest of the profile intact.

.EXAMPLE
    pwsh -File ai_wrappers/shortcuts/uninstall_claude_profile.ps1
#>
[CmdletBinding()]
param(
    [string]$TargetProfile = $PROFILE.CurrentUserAllHosts
)

if (-not (Test-Path $TargetProfile)) {
    Write-Host "Profile not found at $TargetProfile — nothing to do." -ForegroundColor Yellow
    exit 0
}

$current = Get-Content -Raw -Path $TargetProfile
$beginMarker = '# WIZARD_CLAUDE_ROUTE_V2_PROFILE_BEGIN'
$endMarker = '# WIZARD_CLAUDE_ROUTE_V2_PROFILE_END'

if ($current -notmatch [regex]::Escape($beginMarker)) {
    Write-Host "No WIZARD_CLAUDE_ROUTE_V2 block found — already uninstalled." -ForegroundColor Yellow
    exit 0
}

# Strip the block plus the optional header comment line right before it.
$pattern = "(?s)(\r?\n# ---- Wizard V2 claude routing.*?----\r?\n)?" + [regex]::Escape($beginMarker) + ".*?" + [regex]::Escape($endMarker) + "\r?\n?"
$updated = [regex]::Replace($current, $pattern, '')
Set-Content -Path $TargetProfile -Value $updated -NoNewline

Write-Host "Removed WIZARD_CLAUDE_ROUTE_V2 block from $TargetProfile" -ForegroundColor Green
Write-Host "Open a NEW pwsh window. 'claude' will resolve to claude.exe on PATH again."
