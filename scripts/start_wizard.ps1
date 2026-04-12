# Wizard Erasmus Startup Script
# Starts the C++ bridge service and the Wizard Claude Code instance.
#
# Usage:
#   .\scripts\start_wizard.ps1                    # VS Code mode (default)
#   .\scripts\start_wizard.ps1 -Mode cli          # CLI terminal mode
#   .\scripts\start_wizard.ps1 -BridgeOnly        # Only start bridge service

param(
    [ValidateSet("vscode", "cli")]
    [string]$Mode = "vscode",
    [switch]$BridgeOnly
)

$WizardRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$BridgeBinary = Join-Path $WizardRoot "build\wizard_erasmus.exe"
$ConfigFile = Join-Path $WizardRoot "config\default.yaml"

function Test-WizardPortableExecutable {
    param([string]$Path)

    if (-not (Test-Path $Path -PathType Leaf)) {
        return @{ Ok = $false; Reason = "missing file" }
    }

    if ([System.IO.Path]::GetExtension($Path).ToLowerInvariant() -ne ".exe") {
        return @{ Ok = $true; Reason = "" }
    }

    try {
        $stream = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        try {
            if ($stream.Length -lt 64) {
                return @{ Ok = $false; Reason = "file too small to be a PE executable" }
            }

            $dos = New-Object byte[] 64
            [void]$stream.Read($dos, 0, $dos.Length)
            if ($dos[0] -ne 0x4D -or $dos[1] -ne 0x5A) {
                return @{ Ok = $false; Reason = "missing DOS header" }
            }

            $peOffset = [BitConverter]::ToInt32($dos, 0x3C)
            $stream.Position = $peOffset
            $pe = New-Object byte[] 4
            [void]$stream.Read($pe, 0, $pe.Length)
            if ($pe[0] -ne 0x50 -or $pe[1] -ne 0x45 -or $pe[2] -ne 0x00 -or $pe[3] -ne 0x00) {
                return @{ Ok = $false; Reason = "missing PE signature" }
            }

            return @{ Ok = $true; Reason = "" }
        }
        finally {
            $stream.Dispose()
        }
    }
    catch {
        return @{ Ok = $false; Reason = $_.Exception.Message }
    }
}

function Ensure-BridgeBinary {
    param(
        [string]$BridgePath,
        [string]$RepoRoot
    )

    $probe = Test-WizardPortableExecutable -Path $BridgePath
    if ($probe.Ok) {
        return $true
    }

    Write-Host "Bridge binary missing or invalid ($($probe.Reason)). Rebuilding wizard_erasmus..." -ForegroundColor Yellow
    Push-Location $RepoRoot
    try {
        & cmake --build build --target wizard_erasmus
    }
    finally {
        Pop-Location
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Bridge rebuild failed (exit $LASTEXITCODE)." -ForegroundColor Red
        return $false
    }

    $probe = Test-WizardPortableExecutable -Path $BridgePath
    if (-not $probe.Ok) {
        Write-Host "Bridge binary is still invalid after rebuild: $($probe.Reason)" -ForegroundColor Red
        return $false
    }

    Write-Host "Bridge binary rebuilt successfully." -ForegroundColor Green
    return $true
}

Write-Host "=== Wizard Erasmus Startup ===" -ForegroundColor Magenta
Write-Host "Root: $WizardRoot"

# 1. Start C++ bridge service
if (Ensure-BridgeBinary -BridgePath $BridgeBinary -RepoRoot $WizardRoot) {
    Write-Host "Starting bridge service..." -ForegroundColor Cyan
    $bridgeArgs = @("--server-only")
    if (Test-Path $ConfigFile) {
        $bridgeArgs += @("--config", $ConfigFile)
    }
    Start-Process -FilePath $BridgeBinary -ArgumentList $bridgeArgs -WorkingDirectory $WizardRoot -WindowStyle Hidden
    Write-Host "Bridge service started (port 19750)" -ForegroundColor Green
} else {
    Write-Host "Warning: could not start the Wizard bridge at $BridgeBinary" -ForegroundColor Yellow
    Write-Host "The Python MCP server will still work without the bridge." -ForegroundColor Yellow
    Write-Host "Build with: cmake --build build --target wizard_erasmus" -ForegroundColor Yellow
}

# Wait for bridge to initialize
Start-Sleep -Seconds 2

if ($BridgeOnly) {
    Write-Host "Bridge-only mode. Done." -ForegroundColor Green
    exit 0
}

# 2. Start Claude Code Wizard instance
if ($Mode -eq "vscode") {
    Write-Host "Opening VS Code for Wizard project..." -ForegroundColor Cyan
    code --new-window $WizardRoot

    # Wait for VS Code to open
    Start-Sleep -Seconds 4

    Write-Host "Launching Claude Code in VS Code terminal..." -ForegroundColor Cyan
    # Use dab_vscode to find the window and launch Claude
    $dabVscode = Join-Path $WizardRoot "src\automation\python\dab_vscode.py"
    if (Test-Path $dabVscode) {
        $findResult = python $dabVscode find_vscode "Wizard_Erasmus" 2>$null | ConvertFrom-Json
        if ($findResult.matches -and $findResult.matches.Count -gt 0) {
            $hwnd = $findResult.matches[0].hwnd
            python $dabVscode launch_claude $hwnd 2>$null
            Write-Host "Claude Code launched in VS Code (hwnd=$hwnd)" -ForegroundColor Green
        } else {
            Write-Host "Could not find VS Code window. Launch Claude Code manually." -ForegroundColor Yellow
        }
    }
} else {
    Write-Host "Starting Claude Code in CLI mode..." -ForegroundColor Cyan
    Start-Process -FilePath "claude" -ArgumentList @("--name", "wizard") -WorkingDirectory $WizardRoot
    Write-Host "Claude Code CLI started" -ForegroundColor Green
}

Write-Host ""
Write-Host "=== Wizard Erasmus Ready ===" -ForegroundColor Magenta
Write-Host "Bridge:  ws://localhost:19750" -ForegroundColor White
Write-Host "MCP:     .mcp.json configured in $WizardRoot" -ForegroundColor White
Write-Host "Mode:    $Mode" -ForegroundColor White
