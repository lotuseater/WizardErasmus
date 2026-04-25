#Requires -Version 5
<#
.SYNOPSIS
    Register the weekly Claude transcript analyzer as a Windows Scheduled Task.

.DESCRIPTION
    Idempotent: re-registers if the task already exists. Runs every Monday at
    08:00 Europe/Kiev local time, executing
    ai_wrappers/shortcuts/run_weekly_analyzer.ps1.

    The task runs as the current interactive user, with normal priority, and
    only fires when the user is logged on (so transcript paths under the
    user profile are accessible).

.EXAMPLE
    pwsh -File ai_wrappers/shortcuts/install_weekly_analyzer_task.ps1
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'WizardClaudeWeeklyTokenAnalyzer',
    [string]$RepoRoot = 'C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus',
    [string]$RunAt = '08:00'
)

$runner = Join-Path $RepoRoot 'ai_wrappers\shortcuts\run_weekly_analyzer.ps1'
if (-not (Test-Path $runner)) {
    Write-Error "Runner script not found at $runner"
    exit 1
}

$pwshExe = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
if (-not $pwshExe) {
    $pwshExe = (Get-Command powershell -ErrorAction SilentlyContinue).Source
}
if (-not $pwshExe) {
    Write-Error "Neither pwsh nor powershell on PATH; cannot register task."
    exit 2
}

$action = New-ScheduledTaskAction -Execute $pwshExe -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$runner`""
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At $RunAt
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -RestartCount 0
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

# Re-register if the task already exists so this script is idempotent.
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "Task '$TaskName' already exists — re-registering with current config." -ForegroundColor Yellow
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description 'Wizard Erasmus weekly Claude transcript token-savings analyzer.' | Out-Null

Write-Host "Registered scheduled task '$TaskName'." -ForegroundColor Green
Write-Host "  Runs:    Mondays at $RunAt (local time)"
Write-Host "  Action:  $pwshExe -NoProfile -ExecutionPolicy Bypass -File $runner"
Write-Host "  As user: $env:USERNAME (Interactive, only when logged on)"
Write-Host ""
Write-Host "Verify:    Get-ScheduledTask -TaskName '$TaskName'"
Write-Host "Run now:   Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "Uninstall: pwsh -File ai_wrappers/shortcuts/uninstall_weekly_analyzer_task.ps1"
