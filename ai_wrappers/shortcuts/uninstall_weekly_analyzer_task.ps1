#Requires -Version 5
<#
.SYNOPSIS
    Remove the WizardClaudeWeeklyTokenAnalyzer scheduled task.

.DESCRIPTION
    Idempotent: if the task is not registered, this is a no-op. Does not
    delete the trendline doc or any stats files already produced — those
    stay as historical record.
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'WizardClaudeWeeklyTokenAnalyzer'
)

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $existing) {
    Write-Host "Task '$TaskName' is not registered — nothing to do." -ForegroundColor Yellow
    exit 0
}

Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
Write-Host "Removed scheduled task '$TaskName'." -ForegroundColor Green
Write-Host "Existing stats docs and the trendline are preserved as historical record."
