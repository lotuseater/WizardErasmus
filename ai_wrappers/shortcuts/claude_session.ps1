# ai_wrappers/shortcuts/claude_session.ps1
#
# Launches a Claude Code session in a new PowerShell window with a
# predictable title so the idle-watch loop can target it via dab_find_window.
#
# Usage (from any pwsh prompt):
#     pwsh -File ai_wrappers/shortcuts/claude_session.ps1
#
# Then in a second pwsh window, attach the loop using the printed PID:
#     pwsh -File ai_wrappers/shortcuts/_self_loop_runner.ps1 `
#         -SessionId claude-self-1 `
#         -WindowRegex 'Claude \(ai_wrappers loop\)' `
#         -TargetPid <printed-pid> `
#         -TargetProvider claude

[CmdletBinding()]
param(
    [string]$Title = 'Claude (ai_wrappers loop)',
    [string]$ClaudeCommand = 'claude'
)

$inner = "`$Host.UI.RawUI.WindowTitle = '$Title'; & $ClaudeCommand"
$proc = Start-Process pwsh -PassThru -ArgumentList @(
    '-NoLogo',
    '-NoExit',
    '-Command',
    $inner
)

Write-Host "Launched Claude in a new pwsh window titled:" -ForegroundColor Green
Write-Host "    $Title"
Write-Host ("PowerShell host PID: {0}" -f $proc.Id) -ForegroundColor Green
Write-Host ""
Write-Host "Attach the loop from another pwsh:" -ForegroundColor Cyan
Write-Host "    pwsh -File ai_wrappers/shortcuts/_self_loop_runner.ps1 ``"
Write-Host "        -SessionId claude-self-1 ``"
Write-Host "        -WindowRegex 'Claude \(ai_wrappers loop\)' ``"
Write-Host ("        -TargetPid {0} ``" -f $proc.Id)
Write-Host "        -TargetProvider claude"
