# ai_wrappers/shortcuts/claude_to_codex_handoff.ps1
#
# Spawned by src/mcp/claude_quota_handoff_hook.py when the Claude Code session
# crosses the 5-hour token-quota threshold. Opens a fresh pwsh window in the
# project working directory and pipes the handoff prompt into `codex` so the
# agent picks up the in-flight work without manual re-typing.
#
# Window title is fixed to "Codex (Claude handoff)" so DAB / wizard_db can
# find the spawned terminal later.
#
# Usage:
#     pwsh -NoLogo -NoProfile -File ai_wrappers/shortcuts/claude_to_codex_handoff.ps1 `
#         -PromptPath C:\path\to\handoff_prompt.md `
#         -WorkingDirectory C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus

[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [string]$PromptPath,

    [string]$WorkingDirectory = (Get-Location).Path,

    [string]$Title = 'Codex (Claude handoff)',

    [string]$CodexCommand = 'codex'
)

$ErrorActionPreference = 'Continue'

if (-not (Test-Path -LiteralPath $PromptPath)) {
    Write-Host "claude_to_codex_handoff: prompt file not found: $PromptPath" -ForegroundColor Yellow
    exit 1
}

$codex = Get-Command $CodexCommand -ErrorAction SilentlyContinue
if (-not $codex) {
    Write-Host "claude_to_codex_handoff: '$CodexCommand' not on PATH; prompt was written to" -ForegroundColor Yellow
    Write-Host "    $PromptPath" -ForegroundColor Yellow
    Write-Host "Install Codex CLI or run it manually with the prompt above." -ForegroundColor Yellow
    exit 2
}

# Build a single-quoted inner command so $TitleVar / Codex env vars are NOT
# expanded by the outer parser. We embed the literal paths directly because
# they are produced by trusted code (the hook).
$promptForInner = $PromptPath.Replace("'", "''")
$workingForInner = $WorkingDirectory.Replace("'", "''")
$titleForInner = $Title.Replace("'", "''")

$inner = @"
`$Host.UI.RawUI.WindowTitle = '$titleForInner'
Set-Location -LiteralPath '$workingForInner'
Write-Host '=== Claude → Codex handoff ===' -ForegroundColor Cyan
Write-Host 'Prompt file:' -ForegroundColor Cyan
Write-Host '    $promptForInner'
Write-Host ''
Get-Content -LiteralPath '$promptForInner' -Raw | & '$CodexCommand'
"@

Start-Process pwsh -ArgumentList @(
    '-NoLogo',
    '-NoExit',
    '-NoProfile',
    '-Command',
    $inner
) -WorkingDirectory $WorkingDirectory | Out-Null

Write-Host "claude_to_codex_handoff: launched Codex window titled '$Title'" -ForegroundColor Green
Write-Host "    cwd:    $WorkingDirectory"
Write-Host "    prompt: $PromptPath"
exit 0
