# ai_wrappers/shortcuts/claude_session.ps1
#
# Launches a Claude Code session in a new PowerShell window with a
# predictable title so the idle-watch loop can target it via dab_find_window.
#
# Usage (from any pwsh prompt):
#     pwsh -File ai_wrappers/shortcuts/claude_session.ps1
#
# Then in a second pwsh window, attach the loop. The loop is provider-aware
# and stays background-only (no focus stealing, no tab activation):
#     python -m ai_wrappers.claude_cli_wrapper_copy loop `
#         --mode dab `
#         --window 'Claude \(ai_wrappers loop\)'
#
# Pass --allow-focus-fallback only if you knowingly accept that the loop will
# steal focus from your active tab when background delivery fails.

[CmdletBinding()]
param(
    [string]$Title = 'Claude (ai_wrappers loop)',
    [string]$ClaudeCommand = 'claude'
)

$inner = "`$Host.UI.RawUI.WindowTitle = '$Title'; & $ClaudeCommand"
Start-Process pwsh -ArgumentList @(
    '-NoLogo',
    '-NoExit',
    '-Command',
    $inner
)

Write-Host "Launched Claude in a new pwsh window titled:" -ForegroundColor Green
Write-Host "    $Title"
Write-Host ""
Write-Host "Attach the loop from another pwsh (background-only by default):" -ForegroundColor Cyan
Write-Host "    python -m ai_wrappers.claude_cli_wrapper_copy loop ``"
Write-Host "        --mode dab ``"
Write-Host "        --window 'Claude \(ai_wrappers loop\)'"
