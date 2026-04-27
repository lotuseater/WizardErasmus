#Requires -Version 5
<#
.SYNOPSIS
    Installs the Gemini CLI wrapper as a system-wide PATH shim.

.DESCRIPTION
    Copies gemini_system.cmd into C:\Users\Oleh\bin\gemini.cmd so that
    it intercepts `gemini` calls in any shell where that directory is
    early on the PATH.
#>
[CmdletBinding()]
param()

$targetDir = "C:\Users\Oleh\bin"
$targetPath = Join-Path $targetDir 'gemini.cmd'
$sourcePath = Join-Path $PSScriptRoot 'gemini_system.cmd'

if (-not (Test-Path $targetDir)) {
    New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
}

Copy-Item -Path $sourcePath -Destination $targetPath -Force
Write-Host "Installed gemini wrapper to $targetPath" -ForegroundColor Green
