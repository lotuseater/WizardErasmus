[CmdletBinding()]
param(
    [switch]$Apply,
    [string]$SourceBinary = "",
    [string]$CanaryPrompt = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$patchScript = Join-Path $repoRoot 'scripts\patch_codex_memory_write.py'
$systemWrapper = Join-Path $HOME '.codex\system-wrapper\codex.cmd'
$dotnetShim = Join-Path $HOME '.dotnet\tools\codex.cmd'

if (-not (Test-Path -LiteralPath $patchScript)) {
    throw "Patch helper not found: $patchScript"
}

function Invoke-PatchJson {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments
    )

    $output = & python $patchScript @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Patch helper failed: python $patchScript $($Arguments -join ' ')"
    }

    return ($output -join "`n" | ConvertFrom-Json)
}

function Invoke-BinaryVersion {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        return [pscustomobject]@{
            path = $Path
            exists = $false
            stdout = ''
            stderr = ''
            returncode = 1
        }
    }

    $merged = & $Path --version 2>&1 | ForEach-Object { $_.ToString() }
    $returncode = $LASTEXITCODE

    return [pscustomobject]@{
        path = $Path
        exists = $true
        stdout = ($merged -join "`n").Trim()
        stderr = ''
        returncode = $returncode
    }
}

$inspectBefore = Invoke-PatchJson -Arguments @('inspect')
$prepareProbeArgs = @('prepare')
if ($SourceBinary) {
    $prepareProbeArgs += @('--source-binary', $SourceBinary)
}
$prepareProbe = Invoke-PatchJson -Arguments $prepareProbeArgs

$summary = [ordered]@{
    mode = if ($Apply) { 'apply' } else { 'check' }
    wrapper_before = $inspectBefore
    probe = $prepareProbe
    active_wrapper_version = Invoke-BinaryVersion -Path $systemWrapper
    active_dotnet_shim_version = Invoke-BinaryVersion -Path $dotnetShim
    update_needed = (($inspectBefore.wrapper_real_codex ?? '') -ne ($prepareProbe.patched_binary ?? ''))
}

if (-not $Apply) {
    [pscustomobject]$summary | ConvertTo-Json -Depth 8
    exit 0
}

$prepareApplyArgs = @('prepare', '--apply')
if ($SourceBinary) {
    $prepareApplyArgs += @('--source-binary', $SourceBinary)
}
$prepareApplied = Invoke-PatchJson -Arguments $prepareApplyArgs

$verifyArgs = @('verify', '--binary', [string]$prepareApplied.patched_binary)
if ($CanaryPrompt) {
    $verifyArgs += @('--prompt', $CanaryPrompt)
}
$verifyApplied = Invoke-PatchJson -Arguments $verifyArgs
if ([int]$verifyApplied.version_returncode -ne 0) {
    throw "Patched binary verification failed for $($prepareApplied.patched_binary)"
}

$activateApplied = Invoke-PatchJson -Arguments @(
    'activate',
    '--patched-binary', [string]$prepareApplied.patched_binary,
    '--apply'
)

$inspectAfter = Invoke-PatchJson -Arguments @(
    'inspect',
    '--patched-binary', [string]$prepareApplied.patched_binary
)

if (($inspectAfter.wrapper_real_codex ?? '') -ne ([string]$prepareApplied.patched_binary)) {
    throw 'System wrapper did not retarget to the patched binary.'
}

$result = [ordered]@{
    mode = 'apply'
    wrapper_before = $inspectBefore
    prepare = $prepareApplied
    verify = $verifyApplied
    activate = $activateApplied
    wrapper_after = $inspectAfter
    active_wrapper_version = Invoke-BinaryVersion -Path $systemWrapper
    active_dotnet_shim_version = Invoke-BinaryVersion -Path $dotnetShim
}

[pscustomobject]$result | ConvertTo-Json -Depth 8
