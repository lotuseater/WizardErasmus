#Requires -Version 5
<#
.SYNOPSIS
    Idempotently install the Wizard claude profile function into
    $PROFILE.CurrentUserAllHosts.

.DESCRIPTION
    Appends the function block from claude_profile.ps1 to the target
    profile, replacing any previous WIZARD_CLAUDE_ROUTE_V2 block if
    present. Re-running is safe — the block is identified by markers
    and replaced in place.

    After running this, open a NEW pwsh window; the `claude` command
    will forward through the Wizard wrapper. Set
    $env:WIZARD_CLAUDE_ROUTE_V2 = '1' to enable V2 routing.

.EXAMPLE
    pwsh -File ai_wrappers/shortcuts/install_claude_profile.ps1
#>
[CmdletBinding()]
param(
    [string]$TargetProfile = $PROFILE.CurrentUserAllHosts
)

$snippetPath = Join-Path $PSScriptRoot 'claude_profile.ps1'
if (-not (Test-Path $snippetPath)) {
    Write-Error "Snippet not found at $snippetPath"
    exit 1
}

$snippet = Get-Content -Raw -Path $snippetPath
$beginMarker = '# WIZARD_CLAUDE_ROUTE_V2_PROFILE_BEGIN'
$endMarker = '# WIZARD_CLAUDE_ROUTE_V2_PROFILE_END'

# Ensure the profile file (and its parent) exist.
$profileDir = Split-Path -Parent $TargetProfile
if (-not (Test-Path $profileDir)) {
    New-Item -ItemType Directory -Path $profileDir -Force | Out-Null
}
if (-not (Test-Path $TargetProfile)) {
    New-Item -ItemType File -Path $TargetProfile -Force | Out-Null
}

$current = Get-Content -Raw -Path $TargetProfile
if ($null -eq $current) { $current = '' }

if ($current -match [regex]::Escape($beginMarker)) {
    # Replace existing block.
    $pattern = "(?s)" + [regex]::Escape($beginMarker) + ".*?" + [regex]::Escape($endMarker)
    # Extract only the marker-bounded block from the snippet for the
    # replacement payload.
    $snippetBlock = [regex]::Match($snippet, $pattern).Value
    if (-not $snippetBlock) {
        Write-Error "Snippet missing required markers"
        exit 2
    }
    $updated = [regex]::Replace($current, $pattern, $snippetBlock)
    Set-Content -Path $TargetProfile -Value $updated -NoNewline
    Write-Host "Replaced existing WIZARD_CLAUDE_ROUTE_V2 block in $TargetProfile" -ForegroundColor Green
} else {
    # Append the whole snippet with a separating newline.
    $append = "`r`n# ---- Wizard V2 claude routing (installed $(Get-Date -Format 'yyyy-MM-dd')) ----`r`n" + $snippet
    Add-Content -Path $TargetProfile -Value $append
    Write-Host "Appended claude function to $TargetProfile" -ForegroundColor Green
}

Write-Host ""
Write-Host "Next steps:" -ForegroundColor Cyan
Write-Host "  1. Open a NEW pwsh window."
Write-Host "  2. Run:  Get-Command claude  - should return 'Function' type."
Write-Host "  3. Enable V2 routing:  `$env:WIZARD_CLAUDE_ROUTE_V2 = '1'"
Write-Host "  4. Or persistently:  setx WIZARD_CLAUDE_ROUTE_V2 1"
Write-Host ""
Write-Host "Uninstall: pwsh -File ai_wrappers/shortcuts/uninstall_claude_profile.ps1"
