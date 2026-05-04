# Helper for self_loop_attach — wraps the python invocation in a single
# script to avoid the semicolon-splitting that wt.exe / pwsh -Command
# does to inline command strings.
#
# Usage:
#     pwsh -File ai_wrappers/shortcuts/_self_loop_runner.ps1 `
#         -SessionId wiz-self-1 `
#         -WindowRegex 'Codex \(ai_wrappers loop\)' `
#         -TargetPid 12345 `
#         -Period 60 `
#         -MaxTicks 5

[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$SessionId,
    [int]$Hwnd = 0,
    [string]$WindowRegex = "",
    [int]$TargetPid = 0,
    [string]$TargetProvider = 'codex',
    # Claude defaults to a longer period than Codex: the 5-min prompt-cache
    # TTL and per-min rate limit make tighter loops counter-productive for
    # Claude even though Codex tolerates 300 s fine.
    [int]$Period = 0,
    [int]$MaxTicks = 0,
    [switch]$WithBootstrap,
    [switch]$KeepOpen
)

$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $repoRoot

if ($Hwnd -le 0 -and [string]::IsNullOrWhiteSpace($WindowRegex)) {
    throw "Pass either -Hwnd or -WindowRegex."
}

# Provider-aware default period. The Python loop driver also enforces a
# floor for Claude (CLAUDE_MIN_PERIOD, default 120 s) so even an explicit
# small -Period stays safe — but a sensible default avoids surprising the
# user with a long wait on a Codex loop that historically used 300 s.
if ($Period -le 0) {
    if ($TargetProvider -ieq 'claude') { $Period = 600 } else { $Period = 300 }
}

Write-Host ""
if ($Hwnd -gt 0) {
    Write-Host ("Self-loop attaching to hwnd {0}" -f $Hwnd) -ForegroundColor Yellow
} else {
    Write-Host ("Self-loop attaching to window regex {0}" -f $WindowRegex) -ForegroundColor Yellow
}
Write-Host ("session-id: {0}   period: {1}s   max-ticks: {2}" -f $SessionId, $Period, ($MaxTicks -gt 0 ? $MaxTicks : "(unbounded)")) -ForegroundColor Yellow
if ($TargetPid -gt 0) {
    Write-Host ("target-pid: {0}   provider: {1}" -f $TargetPid, $TargetProvider) -ForegroundColor Yellow
}
Write-Host "Press Ctrl+C to abort. Marker auto-removes on exit." -ForegroundColor Yellow
Write-Host ""

$forwarded = @("--period", $Period.ToString())
if (-not $WithBootstrap) { $forwarded += "--no-bootstrap" }
if ($MaxTicks -gt 0)     { $forwarded += @("--max-ticks", $MaxTicks.ToString()) }

$argv = @(
    "-m", "ai_wrappers.self_loop_attach",
    "--session-id", $SessionId
)
if ($Hwnd -gt 0) {
    $argv += @("--hwnd", $Hwnd.ToString())
} else {
    $argv += @("--window", $WindowRegex)
}
if ($TargetPid -gt 0) {
    $argv += @("--target-pid", $TargetPid.ToString(), "--target-provider", $TargetProvider)
}
$argv += "--"
$argv += $forwarded

& python @argv
$rc = $LASTEXITCODE

Write-Host ""
Write-Host ("Loop exited with code {0}." -f $rc) -ForegroundColor Green
if ($KeepOpen) {
    Read-Host "Press Enter to close"
}
exit $rc
