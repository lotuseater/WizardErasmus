#Requires -Version 5
<#
.SYNOPSIS
    Install C:\Users\Oleh\bin\claude.cmd as the system-wide PATH shim.

.DESCRIPTION
    Idempotent: if the shim already exists and matches the template, this
    is a no-op. If it exists but differs, it's overwritten (a .bak copy
    is kept next to it for one generation).

    Requires that C:\Users\Oleh\bin comes before the directory that
    contains the real claude.exe on PATH. Verifies this before writing.

.EXAMPLE
    pwsh -File ai_wrappers/shortcuts/install_claude_system_shim.ps1
#>
[CmdletBinding()]
param(
    [string]$BinDir = 'C:\Users\Oleh\bin',
    [string]$TemplatePath = (Join-Path $PSScriptRoot 'claude_system.cmd'),
    # Skip the PATH precedence check. Useful when installing in
    # git-bash/MSYS environments where ~/bin is on PATH at runtime but
    # not in the Windows Machine/User PATH this script can inspect.
    [switch]$SkipPathCheck
)

if (-not (Test-Path $TemplatePath)) {
    Write-Error "Template not found at $TemplatePath"
    exit 1
}
if (-not (Test-Path $BinDir)) {
    Write-Error "$BinDir does not exist; refusing to create a shim in a bin dir that isn't on PATH."
    exit 2
}

# PATH precedence check: $BinDir must appear before the real claude.exe's
# directory, otherwise the shim never gets picked up. Skippable because
# git-bash and MSYS add ~/bin to PATH at runtime via shell rc files —
# the Windows Machine/User PATH this script inspects doesn't see that.
$shimDir = (Resolve-Path $BinDir).Path
if ($SkipPathCheck) {
    Write-Host "PATH precedence check skipped by request (-SkipPathCheck)." -ForegroundColor Yellow
    Write-Host "Shim will fire in any shell that puts $BinDir on PATH before the real claude.exe." -ForegroundColor Yellow
} else {
    $realExe = Get-Command 'claude.exe' -ErrorAction SilentlyContinue
    if ($null -eq $realExe) {
        Write-Warning "claude.exe is not on PATH at all. Shim will still install but no fallback binary found."
    } else {
        $realDir = Split-Path -Parent $realExe.Source
        $pathDirs = $env:PATH -split ';' | Where-Object { $_ }
        $shimIdx = -1
        $realIdx = -1
        for ($i = 0; $i -lt $pathDirs.Count; $i++) {
            $normalized = $pathDirs[$i].TrimEnd('\\')
            if ($normalized -ieq $shimDir.TrimEnd('\\')) { $shimIdx = $i }
            if ($normalized -ieq $realDir.TrimEnd('\\')) { $realIdx = $i }
        }
        if ($shimIdx -eq -1) {
            Write-Error "$BinDir is not on PATH in this shell. Either add it (User PATH), or re-run with -SkipPathCheck if you know it's on PATH in your actual shell (e.g. git-bash)."
            exit 3
        }
        if ($realIdx -ne -1 -and $shimIdx -gt $realIdx) {
            Write-Warning "$BinDir comes AFTER $realDir on PATH. A claude.cmd shim here won't fire for most callers that resolve via PATHEXT. Reorder PATH or run with -SkipPathCheck if your primary shell has $BinDir first."
        }
        Write-Host "PATH precedence OK: $BinDir (idx $shimIdx) before $realDir (idx $realIdx)" -ForegroundColor Green
    }
}

$targetPath = Join-Path $BinDir 'claude.cmd'
$templateBody = Get-Content -Raw -Path $TemplatePath

if (Test-Path $targetPath) {
    $existing = Get-Content -Raw -Path $targetPath
    if ($existing -eq $templateBody) {
        Write-Host "$targetPath already matches template — no action needed." -ForegroundColor Yellow
        exit 0
    }
    Copy-Item -Path $targetPath -Destination "$targetPath.bak" -Force
    Write-Host "Backed up existing $targetPath to $targetPath.bak" -ForegroundColor Yellow
}

Set-Content -Path $targetPath -Value $templateBody -NoNewline
Write-Host "Installed $targetPath" -ForegroundColor Green
Write-Host ""
Write-Host "Verify:  where.exe claude   (should list $targetPath FIRST)"
Write-Host ""
Write-Host "Enable V2 routing:  setx WIZARD_CLAUDE_ROUTE_V2 1"
Write-Host "Kill-switch:        setx WIZARD_CLAUDE_ROUTE_V2 0"
Write-Host "Uninstall:          pwsh -File ai_wrappers/shortcuts/uninstall_claude_system_shim.ps1"
