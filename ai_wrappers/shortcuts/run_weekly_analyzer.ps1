#Requires -Version 5
<#
.SYNOPSIS
    Run the Claude transcript analyzer and append a trendline row.

.DESCRIPTION
    Invoked by the weekly Windows Scheduled Task created via
    install_weekly_analyzer_task.ps1. Pure observation — does not modify
    transcripts, settings, or routing behavior.

    Writes:
      docs/research/claude_repetitive_tasks_stats_<yyyy_MM_dd>.md
      docs/research/claude_token_savings_trendline.md  (appended one row)

    Output paths and the analyzer location are configurable via params for
    test invocation; defaults match the production layout on this machine.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = 'C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus',
    [string]$Analyzer = '',
    [string]$OutputDir = ''
)

if (-not $Analyzer) { $Analyzer = Join-Path $RepoRoot 'scripts\analyze_claude_transcripts.py' }
if (-not $OutputDir) { $OutputDir = Join-Path $RepoRoot 'docs\research' }

if (-not (Test-Path $Analyzer)) {
    Write-Error "analyzer not found at $Analyzer"
    exit 1
}
if (-not (Test-Path $OutputDir)) {
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
}

$dateStamp = Get-Date -Format 'yyyy_MM_dd'
$statsPath = Join-Path $OutputDir "claude_repetitive_tasks_stats_$dateStamp.md"
$trendPath = Join-Path $OutputDir 'claude_token_savings_trendline.md'

Write-Host "Running analyzer -> $statsPath"
& py -3.14 $Analyzer --output $statsPath
if ($LASTEXITCODE -ne 0) {
    Write-Error "analyzer failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

# Parse the freshly-written stats file for headline numbers.
$body = Get-Content -Raw -Path $statsPath
$observedMatch = [regex]::Match($body, '(?m)^- Grand total observed[^*]*\*\*([\d,]+)\*\*')
$observedTokens = if ($observedMatch.Success) { $observedMatch.Groups[1].Value } else { 'n/a' }
$inputMatch = [regex]::Match($body, '(?m)^- Total input tokens:\s*\*\*([\d,]+)\*\*')
$inputTokens = if ($inputMatch.Success) { $inputMatch.Groups[1].Value } else { 'n/a' }
$outputMatch = [regex]::Match($body, '(?m)^- Total output tokens:\s*\*\*([\d,]+)\*\*')
$outputTokens = if ($outputMatch.Success) { $outputMatch.Groups[1].Value } else { 'n/a' }

# Top three families from the ranked table.
$rankMatches = [regex]::Matches($body, '(?m)^\|\s*(\d+)\s*\|\s*`([^`]+)`')
$top3 = @()
foreach ($m in $rankMatches) {
    if ([int]$m.Groups[1].Value -le 3) { $top3 += $m.Groups[2].Value }
}
$top3Str = if ($top3.Count -gt 0) { ($top3 -join ', ') } else { 'n/a' }

# Trendline file: ensure header exists, then append a row.
$header = @"
# Claude token-savings trendline

_Auto-appended by ``ai_wrappers/shortcuts/run_weekly_analyzer.ps1`` (Windows scheduled task, every Monday 08:00 Europe/Kiev). Each row is one weekly snapshot of the local transcript archive aggregate; compare across rows to see whether ``WIZARD_CLAUDE_ROUTE_V2`` and the Phase G gates are actually saving tokens._

| Date (local) | Stats doc | Total observed | Total input | Total output | Top 3 families |
|---|---|---:|---:|---:|---|
"@

if (-not (Test-Path $trendPath)) {
    Set-Content -Path $trendPath -Value $header -Encoding utf8
}

$relStats = "claude_repetitive_tasks_stats_$dateStamp.md"
$row = "| $(Get-Date -Format 'yyyy-MM-dd HH:mm') | [$relStats]($relStats) | $observedTokens | $inputTokens | $outputTokens | $top3Str |"
Add-Content -Path $trendPath -Value $row -Encoding utf8

Write-Host "Appended trendline row: $row"
Write-Host "Stats: $statsPath"
Write-Host "Trendline: $trendPath"
