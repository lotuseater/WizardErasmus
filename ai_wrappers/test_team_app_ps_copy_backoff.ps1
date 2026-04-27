# Unit test: exponential backoff in Send-TeamCommandWithRetry (staged copy)
# Verifies that delay sequence follows [RetryDelayMs, *2, *2, ..., capped at MaxDelayMs]
# and that default Attempts bumped to 6.
#
# Usage: pwsh -File ai_wrappers/test_team_app_ps_copy_backoff.ps1

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

$copyPath = Join-Path $PSScriptRoot "team_app_ps_copy.ps1"
if (!(Test-Path $copyPath)) { throw "staged copy missing at $copyPath" }

$src = Get-Content -Raw $copyPath

# Parse the function into an isolated module scope, replacing the body of
# Send-TeamCommand with a stub that always throws, and Write-TeamPsDebug with
# a capturing logger. Extract only Send-TeamCommandWithRetry via regex.
$match = [regex]::Match(
    $src,
    '(?ms)^function Send-TeamCommandWithRetry \{.*?^\}'
)
if (!$match.Success) { throw "could not extract Send-TeamCommandWithRetry" }

$captured = New-Object System.Collections.ArrayList
$stubSrc = @'
function Write-TeamPsDebug { param([string]$Message) $script:captured.Add($Message) | Out-Null }
function Send-TeamCommand {
    throw "forced failure for test"
}
'@
$combined = $stubSrc + "`n" + $match.Value
$sb = [ScriptBlock]::Create($combined)
. $sb

# Verify default Attempts is 6, not 4
$cmd = Get-Command Send-TeamCommandWithRetry
$attemptsDefault = $cmd.Parameters['Attempts'].Attributes |
    Where-Object { $_ -is [System.Management.Automation.ParameterAttribute] } |
    Select-Object -First 1
# PowerShell doesn't expose default via reflection; parse from source
$defaultMatch = [regex]::Match($match.Value, '\[int\]\$Attempts\s*=\s*(\d+)')
if (!$defaultMatch.Success) { throw "could not parse Attempts default" }
$parsedDefault = [int]$defaultMatch.Groups[1].Value
if ($parsedDefault -ne 6) { throw "Attempts default is $parsedDefault, expected 6" }
Write-Host ("PASS: Attempts default = {0}" -f $parsedDefault)

# Verify MaxDelayMs param exists
$maxMatch = [regex]::Match($match.Value, '\[int\]\$MaxDelayMs\s*=\s*(\d+)')
if (!$maxMatch.Success) { throw "MaxDelayMs param missing" }
$parsedMax = [int]$maxMatch.Groups[1].Value
if ($parsedMax -ne 30000) { throw "MaxDelayMs default is $parsedMax, expected 30000" }
Write-Host ("PASS: MaxDelayMs default = {0}" -f $parsedMax)

# Now actually run it with tiny delays to capture backoff log lines without
# sleeping forever. Override Start-Sleep to a no-op that records duration.
$sleepLog = New-Object System.Collections.ArrayList
function Start-Sleep { param([int]$Milliseconds) $script:sleepLog.Add($Milliseconds) | Out-Null }

$paths = [pscustomobject]@{ ArtifactDir = $env:TEMP; Cmd = "x"; Resp = "y" }
try {
    Send-TeamCommandWithRetry -Paths $paths -CommandName "ping" -Payload @{} `
        -TimeoutSeconds 1 -Attempts 6 -RetryDelayMs 1000 -MaxDelayMs 30000 | Out-Null
} catch {
    # expected - stub throws every time
}

$expected = @(1000, 2000, 4000, 8000, 16000)
if ($sleepLog.Count -ne $expected.Count) {
    throw ("expected {0} sleeps, got {1}: {2}" -f $expected.Count, $sleepLog.Count, ($sleepLog -join ','))
}
for ($i = 0; $i -lt $expected.Count; $i++) {
    if ($sleepLog[$i] -ne $expected[$i]) {
        throw ("sleep[{0}] = {1}, expected {2}" -f $i, $sleepLog[$i], $expected[$i])
    }
}
Write-Host ("PASS: backoff sequence = {0}" -f ($sleepLog -join ','))

# Verify cap: RetryDelayMs=10000, Attempts=6 should produce 10000,20000,30000,30000,30000
$sleepLog.Clear()
$captured.Clear()
try {
    Send-TeamCommandWithRetry -Paths $paths -CommandName "ping" -Payload @{} `
        -TimeoutSeconds 1 -Attempts 6 -RetryDelayMs 10000 -MaxDelayMs 30000 | Out-Null
} catch {}
$expectedCapped = @(10000, 20000, 30000, 30000, 30000)
for ($i = 0; $i -lt $expectedCapped.Count; $i++) {
    if ($sleepLog[$i] -ne $expectedCapped[$i]) {
        throw ("capped sleep[{0}] = {1}, expected {2}" -f $i, $sleepLog[$i], $expectedCapped[$i])
    }
}
Write-Host ("PASS: capped backoff = {0}" -f ($sleepLog -join ','))

# Verify debug log surfaces attempt + delayMs
$hasBackoffLog = $captured | Where-Object { $_ -match 'send backoff.*delayMs=\d+' }
if (!$hasBackoffLog) { throw "missing 'send backoff' debug line" }
Write-Host "PASS: debug log emits attempt + delayMs"

Write-Host ""
Write-Host "All staged-copy backoff tests green."
