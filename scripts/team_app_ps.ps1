[CmdletBinding()]
param(
    [string]$Prompt = "",
    [string]$FollowUp = "",
    [string]$Restore = "",
    [ValidateSet("agent", "simple", "full")]
    [string]$Mode = "full",
    [ValidateSet("codex", "claude-code", "claude-legacy", "gemini", "custom-legacy")]
    [string]$Launcher = "codex",
    [string]$Fenrus = "",
    [switch]$Dangerous,
    [string]$Command = "",
    [string]$Model = "",
    [string]$ReasoningEffort = "",
    [string]$ProjectPath = "",
    [switch]$NoTabs,
    [switch]$DryRun,
    [string]$AttachPrefix = "",
    [string]$AgentTerminal = "",
    [string]$TranscriptRoot = "",
    [switch]$SelfTest
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

function Get-RepoRoot {
    return (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}

function New-TeamAutomationPrefix {
    $suffix = [guid]::NewGuid().ToString("N").Substring(0, 8)
    return "_ps_team_app_$PID`_$suffix"
}

function Get-TeamArtifactRoot {
    if ($TranscriptRoot) {
        $resolved = Resolve-Path -LiteralPath $TranscriptRoot -ErrorAction SilentlyContinue
        if ($resolved) { return $resolved.Path }
        return $TranscriptRoot
    }
    return (Join-Path ([System.IO.Path]::GetTempPath()) "wizard_team_app_tests")
}

function Get-TeamAutomationPaths {
    param([Parameter(Mandatory)][string]$Prefix)
    $root = Get-TeamArtifactRoot
    $base = Join-Path $root (Join-Path $Prefix "transient")
    [pscustomobject]@{
        Prefix = $Prefix
        Root = $root
        ArtifactDir = $base
        RunArtifactDir = Join-Path $root (Join-Path $Prefix "runs")
        Cmd = Join-Path $base "$($Prefix)_cmd.json"
        Resp = Join-Path $base "$($Prefix)_resp.jsonl"
        Events = Join-Path $base "$($Prefix)_events.jsonl"
    }
}

function Resolve-TeamConsoleExe {
    $root = Get-RepoRoot
    $candidates = @(
        (Join-Path $root "build\wizard_team_app_console.exe"),
        (Join-Path $root "build\src\team_app\wizard_team_app_console.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw "wizard_team_app_console.exe was not found. Build it with: cmake --build build --target wizard_team_app_console"
}

function ConvertTo-JsonLine {
    param([Parameter(Mandatory)]$Value)
    return ($Value | ConvertTo-Json -Depth 32 -Compress)
}

$script:TeamSeq = 0
function Send-TeamCommand {
    param(
        [Parameter(Mandatory)][pscustomobject]$Paths,
        [Parameter(Mandatory)][string]$CommandName,
        [hashtable]$Payload = @{},
        [double]$TimeoutSeconds = 10.0
    )
    $script:TeamSeq += 1
    New-Item -ItemType Directory -Force -Path $Paths.ArtifactDir | Out-Null
    $body = @{} + $Payload
    $body["seq"] = $script:TeamSeq
    $body["cmd"] = $CommandName
    $tmp = "$($Paths.Cmd).tmp"
    ConvertTo-JsonLine $body | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -Force -LiteralPath $tmp -Destination $Paths.Cmd

    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 200
        if (!(Test-Path -LiteralPath $Paths.Resp)) {
            continue
        }
        $lines = Get-Content -LiteralPath $Paths.Resp -ErrorAction SilentlyContinue
        for ($i = $lines.Count - 1; $i -ge 0; $i--) {
            if ([string]::IsNullOrWhiteSpace($lines[$i])) {
                continue
            }
            try {
                $row = $lines[$i] | ConvertFrom-Json
            } catch {
                continue
            }
            if ([int64]$row.seq -eq $script:TeamSeq) {
                return $row
            }
        }
    }
    throw "No Team App automation response for '$CommandName' seq=$script:TeamSeq"
}

function New-StartupProfilePayload {
    $payload = @{
        mode = $Mode
        launcher = $Launcher
        dangerous_mode = [bool]$Dangerous
    }
    if ($Fenrus) { $payload["fenrus"] = $Fenrus }
    if ($Command) { $payload["command"] = $Command }
    if ($Model) { $payload["model"] = $Model }
    if ($ReasoningEffort) { $payload["reasoning_effort"] = $ReasoningEffort }
    return $payload
}

function Start-TeamConsoleRuntime {
    param([Parameter(Mandatory)][pscustomobject]$Paths)
    $exe = Resolve-TeamConsoleExe
    New-Item -ItemType Directory -Force -Path $Paths.ArtifactDir, $Paths.RunArtifactDir | Out-Null

    if ($DryRun) {
        return [pscustomobject]@{
            dry_run = $true
            exe = $exe
            env = @{
                WIZARD_TEAM_APP_AUTOMATION_PREFIX = $Paths.Prefix
                WIZARD_TEAM_APP_ARTIFACT_DIR = $Paths.ArtifactDir
                WIZARD_TEAM_APP_RUN_ARTIFACT_DIR = $Paths.RunArtifactDir
            }
        }
    }

    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $exe
    $psi.WorkingDirectory = Get-RepoRoot
    $psi.UseShellExecute = $false
    $psi.Environment["WIZARD_TEAM_APP_AUTOMATION_PREFIX"] = $Paths.Prefix
    $psi.Environment["WIZARD_TEAM_APP_ARTIFACT_DIR"] = $Paths.ArtifactDir
    $psi.Environment["WIZARD_TEAM_APP_RUN_ARTIFACT_DIR"] = $Paths.RunArtifactDir
    $process = [System.Diagnostics.Process]::Start($psi)
    Start-Sleep -Milliseconds 800
    return $process
}

function New-AgentTabCommand {
    param(
        [Parameter(Mandatory)][string]$Prefix,
        [Parameter(Mandatory)][string]$AgentId
    )
    $pwshCommand = Get-Command pwsh -ErrorAction SilentlyContinue
    $psExe = if ($pwshCommand) { $pwshCommand.Source } else { "" }
    if (!$psExe) {
        $psExe = (Get-Command powershell -ErrorAction Stop).Source
    }
    return @($psExe, "-NoExit", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath, "-AttachPrefix", $Prefix, "-AgentTerminal", $AgentId, "-NoTabs")
}

function Open-AgentTab {
    param(
        [Parameter(Mandatory)][string]$Prefix,
        [Parameter(Mandatory)][string]$AgentId
    )
    $agentCommand = New-AgentTabCommand -Prefix $Prefix -AgentId $AgentId
    if ($DryRun) {
        return [pscustomobject]@{ agent_id = $AgentId; command = $agentCommand; terminal = "dry-run" }
    }
    $wt = Get-Command wt.exe -ErrorAction SilentlyContinue
    if ($wt) {
        $escaped = $agentCommand | ForEach-Object { '"' + ($_ -replace '"', '\"') + '"' }
        Start-Process -FilePath $wt.Source -ArgumentList (@("new-tab", "--title", "Team $AgentId") + $escaped) | Out-Null
        return [pscustomobject]@{ agent_id = $AgentId; terminal = "wt" }
    }
    Start-Process -FilePath $agentCommand[0] -ArgumentList $agentCommand[1..($agentCommand.Count - 1)] | Out-Null
    return [pscustomobject]@{ agent_id = $AgentId; terminal = "powershell" }
}

function Get-AgentIdsFromSnapshot {
    param($Snapshot)
    $ids = New-Object System.Collections.Generic.List[string]
    if ($Snapshot -and $Snapshot.tree_agents) {
        foreach ($agent in $Snapshot.tree_agents) {
            if ($agent.id) { $ids.Add([string]$agent.id) }
            if ($agent.children) {
                foreach ($child in $agent.children) {
                    if ($child.id) { $ids.Add([string]$child.id) }
                }
            }
        }
    }
    return @($ids | Select-Object -Unique)
}

function Write-DashboardDelta {
    param(
        [Parameter(Mandatory)]$Inspect,
        [hashtable]$State
    )
    if ($Inspect.snapshot) {
        $phase = [string]$Inspect.snapshot.phase
        if ($phase -and $State["phase"] -ne $phase) {
            Write-Host "[phase] $phase"
            $State["phase"] = $phase
        }
        $summary = $Inspect.snapshot.result_summary.short_text
        if ($summary -and $State["summary"] -ne $summary) {
            Write-Host "[summary] $summary"
            $State["summary"] = $summary
        }
    }
    if ($Inspect.chat) {
        $last = @($Inspect.chat | Select-Object -Last 3)
        foreach ($line in $last) {
            $text = [string]$line.text
            if ($text -and !$State.ContainsKey("chat:$text")) {
                Write-Host "[chat] $text"
                $State["chat:$text"] = $true
            }
        }
    }
}

function Invoke-TeamShellCommand {
    param(
        [Parameter(Mandatory)][pscustomobject]$Paths,
        [Parameter(Mandatory)][string]$Line
    )
    $trimmed = $Line.Trim()
    if (!$trimmed) { return $null }
    $parts = $trimmed -split "\s+", 2
    $verb = $parts[0].ToLowerInvariant()
    $rest = if ($parts.Count -gt 1) { $parts[1] } else { "" }
    switch ($verb) {
        "prompt" { return Send-TeamCommand $Paths "launch_instance" @{ startup_task = $rest } 30 }
        "followup" { return Send-TeamCommand $Paths "submit_follow_up" @{ prompt = $rest } 30 }
        "status" { return Send-TeamCommand $Paths "snapshot_light" @{} 10 }
        "tree" { return Send-TeamCommand $Paths "snapshot" @{} 10 }
        "agents" { return Send-TeamCommand $Paths "snapshot" @{} 10 }
        "chat" { return Send-TeamCommand $Paths "get_chat" @{} 10 }
        "summary" { return Send-TeamCommand $Paths "inspect" @{ include_chat = $false; include_summary = $true; include_terminals = $false } 10 }
        "terminal" { return Send-TeamCommand $Paths "get_terminal_text" @{ agent_id = $rest } 10 }
        "select" { return Send-TeamCommand $Paths "select_agent" @{ agent_id = $rest; switch_to_terminal = $true } 10 }
        "restore" {
            if ($rest -eq "latest") { return Send-TeamCommand $Paths "ui_invoke" @{ action = "restore_latest_session" } 20 }
            return Send-TeamCommand $Paths "restore_session" @{ path = $rest } 30
        }
        "sessions" { return Send-TeamCommand $Paths "snapshot" @{} 10 }
        "options" { return Send-TeamCommand $Paths "snapshot_light" @{} 10 }
        "exit" { return Send-TeamCommand $Paths "close_instance" @{} 10 }
        default { throw "Unknown team_app_ps command '$verb'. Type help for supported commands." }
    }
}

function Show-TeamHelp {
    @"
Team App PowerShell fallback commands:
  prompt <text>       Start a new Team App task.
  followup <text>     Send a follow-up to the active task.
  restore latest|PATH Restore a previous Team App session.
  status              Print lightweight runtime state.
  tree|agents         Print agent tree state.
  select <agent_id>   Select an agent terminal.
  terminal <agent_id> Print an agent transcript.
  chat                Print team chat lines.
  summary             Print current summary text.
  options             Print current runtime options.
  exit                Stop the runtime.
"@
}

function Run-AgentTerminal {
    param([Parameter(Mandatory)][string]$Prefix, [Parameter(Mandatory)][string]$AgentId)
    $paths = Get-TeamAutomationPaths -Prefix $Prefix
    $last = ""
    while ($true) {
        try {
            $resp = Send-TeamCommand $paths "get_terminal_text" @{ agent_id = $AgentId } 10
            $text = [string]$resp.text
            if ($text -ne $last) {
                Clear-Host
                Write-Host "Team App agent terminal: $AgentId"
                Write-Host "Automation prefix: $Prefix"
                Write-Host ""
                Write-Host $text
                $last = $text
            }
        } catch {
            Write-Host "[agent-terminal] $($_.Exception.Message)"
        }
        Start-Sleep -Seconds 1
    }
}

if ($SelfTest -or $DryRun) {
    $prefix = if ($AttachPrefix) { $AttachPrefix } else { New-TeamAutomationPrefix }
    $paths = Get-TeamAutomationPaths -Prefix $prefix
    $runtime = Start-TeamConsoleRuntime -Paths $paths
    $sampleTab = Open-AgentTab -Prefix $prefix -AgentId "erasmus"
    [pscustomobject]@{
        status = "ok"
        dry_run = [bool]$DryRun
        prefix = $prefix
        paths = $paths
        startup_profile = New-StartupProfilePayload
        runtime = $runtime
        sample_tab = $sampleTab
        commands = @("help", "options", "prompt", "followup", "restore", "sessions", "status", "tree", "agents", "select", "chat", "summary", "terminal", "exit")
    } | ConvertTo-Json -Depth 32
    exit 0
}

if ($AgentTerminal) {
    if (!$AttachPrefix) { throw "-AgentTerminal requires -AttachPrefix" }
    Run-AgentTerminal -Prefix $AttachPrefix -AgentId $AgentTerminal
    exit 0
}

$prefix = if ($AttachPrefix) { $AttachPrefix } else { New-TeamAutomationPrefix }
$paths = Get-TeamAutomationPaths -Prefix $prefix
$runtime = if ($AttachPrefix) { $null } else { Start-TeamConsoleRuntime -Paths $paths }
Write-Host "Team App PowerShell fallback"
Write-Host "prefix: $prefix"
Write-Host "mode=$Mode launcher=$Launcher fenrus=$Fenrus dangerous=$([bool]$Dangerous)"

Send-TeamCommand $paths "set_startup_profile" (New-StartupProfilePayload) 10 | Out-Null
if ($Restore) {
    if ($Restore -eq "latest") {
        Send-TeamCommand $paths "ui_invoke" @{ action = "restore_latest_session" } 30 | Out-Null
    } else {
        Send-TeamCommand $paths "restore_session" @{ path = $Restore } 30 | Out-Null
    }
}
if ($Prompt) {
    Send-TeamCommand $paths "launch_instance" @{ startup_task = $Prompt } 30 | Out-Null
}
if ($FollowUp) {
    Send-TeamCommand $paths "submit_follow_up" @{ prompt = $FollowUp } 30 | Out-Null
}

$opened = @{}
$dashboardState = @{}
while ($true) {
    $inspect = Send-TeamCommand $paths "inspect" @{ include_chat = $true; include_summary = $true; include_terminals = $true } 10
    Write-DashboardDelta -Inspect $inspect -State $dashboardState
    if (!$NoTabs -and $inspect.snapshot) {
        foreach ($agentId in (Get-AgentIdsFromSnapshot $inspect.snapshot)) {
            if (!$opened.ContainsKey($agentId)) {
                $opened[$agentId] = Open-AgentTab -Prefix $prefix -AgentId $agentId
                Write-Host "[tab] opened $agentId"
            }
        }
    }
    if (!$Prompt -and !$FollowUp -and !$Restore) {
        $line = Read-Host "team-app"
        if ($line.Trim().ToLowerInvariant() -eq "help") {
            Show-TeamHelp
            continue
        }
        $response = Invoke-TeamShellCommand -Paths $paths -Line $line
        if ($response) { $response | ConvertTo-Json -Depth 16 }
        if ($line.Trim().ToLowerInvariant() -eq "exit") { break }
    } else {
        Start-Sleep -Seconds 2
    }
}

if ($runtime -and !$runtime.HasExited) {
    try { Send-TeamCommand $paths "close_instance" @{} 5 | Out-Null } catch {}
}
