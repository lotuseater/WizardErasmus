[CmdletBinding()]
param(
    [Alias("Prompt")]
    [string]$StartupTask = "",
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
    [switch]$SelfTest,
    [string[]]$SelfTestCommand = @()
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

$script:FallbackSettings = @{
    Mode = $Mode
    Launcher = $Launcher
    Fenrus = $Fenrus
    Dangerous = [bool]$Dangerous
    Command = $Command
    Model = $Model
    ReasoningEffort = $ReasoningEffort
    ProjectPath = $ProjectPath
}

function Write-TeamPsDebug {
    param([string]$Message)
    $debugPath = $env:WIZARD_TEAM_APP_PS_DEBUG_PATH
    if (!$debugPath) {
        return
    }
    $line = ("[{0}] {1}" -f ([DateTime]::UtcNow.ToString("o")), $Message)
    Add-Content -LiteralPath $debugPath -Value $line -Encoding UTF8
}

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

function Get-TeamWorkingDirectory {
    $requested = [string]$script:FallbackSettings.ProjectPath
    if ($requested) {
        $resolved = Resolve-Path -LiteralPath $requested -ErrorAction SilentlyContinue
        if ($resolved) {
            return $resolved.Path
        }
        return $requested
    }
    return Get-RepoRoot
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

function Send-TeamCommandWithRetry {
    param(
        [Parameter(Mandatory)][pscustomobject]$Paths,
        [Parameter(Mandatory)][string]$CommandName,
        [hashtable]$Payload = @{},
        [double]$TimeoutSeconds = 10.0,
        [int]$Attempts = 6,
        [int]$RetryDelayMs = 1000,
        [int]$MaxDelayMs = 30000
    )
    $lastError = $null
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        try {
            Write-TeamPsDebug ("send attempt {0}/{1} cmd={2}" -f $attempt, $Attempts, $CommandName)
            return Send-TeamCommand -Paths $Paths -CommandName $CommandName -Payload $Payload -TimeoutSeconds $TimeoutSeconds
        } catch {
            $lastError = $_
            Write-TeamPsDebug ("send retry needed cmd={0} error={1}" -f $CommandName, $_.Exception.Message)
            if ($attempt -lt $Attempts) {
                $scale = [Math]::Pow(2, $attempt - 1)
                $delay = [int]([Math]::Min($RetryDelayMs * $scale, $MaxDelayMs))
                Write-TeamPsDebug ("send backoff cmd={0} attempt={1} delayMs={2}" -f $CommandName, $attempt, $delay)
                Start-Sleep -Milliseconds $delay
            }
        }
    }
    if ($lastError) {
        throw $lastError
    }
    throw "No Team App automation response for '$CommandName'"
}

function New-StartupProfilePayload {
    $payload = @{
        mode = $script:FallbackSettings.Mode
        launcher = $script:FallbackSettings.Launcher
        dangerous_mode = [bool]$script:FallbackSettings.Dangerous
    }
    if ($script:FallbackSettings.Fenrus) { $payload["fenrus"] = $script:FallbackSettings.Fenrus }
    if ($script:FallbackSettings.Command) { $payload["command"] = $script:FallbackSettings.Command }
    if ($script:FallbackSettings.Model) { $payload["model"] = $script:FallbackSettings.Model }
    if ($script:FallbackSettings.ReasoningEffort) { $payload["reasoning_effort"] = $script:FallbackSettings.ReasoningEffort }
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
    $psi.WorkingDirectory = Get-TeamWorkingDirectory
    $psi.UseShellExecute = $false
    $psi.Environment["WIZARD_TEAM_APP_AUTOMATION_PREFIX"] = $Paths.Prefix
    $psi.Environment["WIZARD_TEAM_APP_ARTIFACT_DIR"] = $Paths.ArtifactDir
    $psi.Environment["WIZARD_TEAM_APP_RUN_ARTIFACT_DIR"] = $Paths.RunArtifactDir
    $process = [System.Diagnostics.Process]::Start($psi)
    Start-Sleep -Milliseconds 800
    return $process
}

function Format-StartupProfileText {
    $profile = New-StartupProfilePayload
    $fenrus = if ($profile.ContainsKey("fenrus") -and $profile.fenrus) { $profile.fenrus } else { "default" }
    $command = if ($profile.ContainsKey("command") -and $profile.command) { $profile.command } else { "(default)" }
    $model = if ($profile.ContainsKey("model") -and $profile.model) { $profile.model } else { "(default)" }
    $reasoning = if ($profile.ContainsKey("reasoning_effort") -and $profile.reasoning_effort) { $profile.reasoning_effort } else { "(default)" }
    $project = if ($script:FallbackSettings.ProjectPath) { Get-TeamWorkingDirectory } else { "(repo root)" }
    return @(
        "Mode:      $($profile.mode)"
        "Launcher:  $($profile.launcher)"
        "Fenrus:    $fenrus"
        "Dangerous: $(if ($profile.dangerous_mode) { 'on' } else { 'off' })"
        "Command:   $command"
        "Model:     $model"
        "Reasoning: $reasoning"
        "Project:   $project"
    ) -join [Environment]::NewLine
}

function Update-TeamFallbackSetting {
    param(
        [Parameter(Mandatory)][string]$Key,
        [Parameter(Mandatory)][string]$Value
    )
    $lower = $Key.ToLowerInvariant()
    $trimmed = $Value.Trim()
    switch ($lower) {
        "mode" {
            if ($trimmed -notin @("agent", "simple", "full")) {
                throw "Usage: set mode agent|simple|full"
            }
            $script:FallbackSettings.Mode = $trimmed
            return "Mode set to $trimmed."
        }
        "launcher" {
            if ($trimmed -notin @("codex", "claude-code", "claude-legacy", "gemini", "custom-legacy")) {
                throw "Usage: set launcher codex|claude-code|claude-legacy|gemini|custom-legacy"
            }
            $script:FallbackSettings.Launcher = $trimmed
            return "Launcher set to $trimmed."
        }
        "fenrus" {
            if ($trimmed.ToLowerInvariant() -in @("default", "shared", "inherit")) {
                $script:FallbackSettings.Fenrus = ""
                return "Fenrus launcher reset to default."
            }
            if ($trimmed -notin @("codex", "claude-code", "claude-legacy", "gemini", "custom-legacy")) {
                throw "Usage: set fenrus codex|claude-code|claude-legacy|gemini|custom-legacy|default"
            }
            $script:FallbackSettings.Fenrus = $trimmed
            return "Fenrus launcher set to $trimmed."
        }
        "dangerous" {
            $lowerValue = $trimmed.ToLowerInvariant()
            if ($lowerValue -in @("on", "true", "yes", "1")) {
                $script:FallbackSettings.Dangerous = $true
            } elseif ($lowerValue -in @("off", "false", "no", "0")) {
                $script:FallbackSettings.Dangerous = $false
            } else {
                throw "Usage: set dangerous on|off"
            }
            return "Dangerous mode $(if ($script:FallbackSettings.Dangerous) { 'on' } else { 'off' })."
        }
        "command" {
            $script:FallbackSettings.Command = $trimmed
            return "Command override set to: $(if ($trimmed) { $trimmed } else { '(cleared)' })"
        }
        "model" {
            $script:FallbackSettings.Model = $trimmed
            return "Model set to: $(if ($trimmed) { $trimmed } else { '(default)' })"
        }
        "reasoning" {
            $script:FallbackSettings.ReasoningEffort = $trimmed
            return "Reasoning effort set to: $(if ($trimmed) { $trimmed } else { '(default)' })"
        }
        "project" {
            $script:FallbackSettings.ProjectPath = $trimmed
            return "Project path set to: $(if ($trimmed) { (Get-TeamWorkingDirectory) } else { '(repo root)' })"
        }
        default {
            throw "Unknown setting: $Key. Try: mode, launcher, fenrus, dangerous, command, model, reasoning, project"
        }
    }
}

function Invoke-TeamConfigCommand {
    param(
        [string]$Verb,
        [string]$Rest,
        [pscustomobject]$Paths
    )
    $key = $Verb
    $value = $Rest
    if ($Verb -eq "set") {
        $parts = $Rest -split "\s+", 2
        if ($parts.Count -lt 1 -or [string]::IsNullOrWhiteSpace($parts[0])) {
            throw "Usage: set <mode|launcher|fenrus|dangerous|command|model|reasoning|project> <value>"
        }
        $key = $parts[0]
        $value = if ($parts.Count -gt 1) { $parts[1] } else { "" }
    }
    $message = Update-TeamFallbackSetting -Key $key -Value $value
    $payload = New-StartupProfilePayload
    if ($Paths) {
        $response = Send-TeamCommandWithRetry $Paths "set_startup_profile" $payload 10
        return [pscustomobject]@{
            message = $message
            startup_profile = $payload
            response = $response
        }
    }
    return [pscustomobject]@{
        message = $message
        startup_profile = $payload
    }
}

function Build-SessionsSnapshot {
    param([Parameter(Mandatory)]$Snapshot)
    return [pscustomobject]@{
        project_path = $Snapshot.project_path
        session_title = $Snapshot.session_title
        session_id = $Snapshot.session_id
        recent_restore_sessions = @($Snapshot.recent_restore_sessions)
    }
}

function Render-AgentTerminal {
    param(
        [Parameter(Mandatory)][string]$AgentId,
        [Parameter(Mandatory)][string]$Prefix,
        [string]$Transcript,
        [string]$InputBuffer,
        [string]$StatusLine
    )
    Clear-Host
    Write-Host "Team App agent terminal: $AgentId"
    Write-Host "Automation prefix: $Prefix"
    Write-Host "Commands: /exit, /help, /trace on|off, /switch <agent_id>"
    Write-Host ""
    if ($Transcript) {
        Write-Host $Transcript
    } else {
        Write-Host "No terminal output available for $AgentId yet."
    }
    if ($StatusLine) {
        Write-Host ""
        Write-Host "[status] $StatusLine"
    }
    Write-Host ""
    Write-Host -NoNewline "input> $InputBuffer"
}

function Invoke-AgentTerminalLine {
    param(
        [Parameter(Mandatory)][pscustomobject]$Paths,
        [ref]$AgentId,
        [Parameter(Mandatory)][string]$Line
    )
    $trimmed = $Line.Trim()
    if (!$trimmed) {
        return [pscustomobject]@{ continue = $true; message = "" }
    }
    $parts = $trimmed -split "\s+", 2
    $command = $parts[0].ToLowerInvariant()
    $rest = if ($parts.Count -gt 1) { $parts[1] } else { "" }
    switch ($command) {
        "/exit" {
            return [pscustomobject]@{ continue = $false; message = "Exited terminal mode." }
        }
        "/help" {
            return [pscustomobject]@{ continue = $true; message = "Terminal mode commands: /exit, /help, /trace on|off, /switch <agent_id>" }
        }
        "/trace" {
            $enabled = switch ($rest.Trim().ToLowerInvariant()) {
                "on" { $true }
                "off" { $false }
                default { $null }
            }
            if ($null -eq $enabled) {
                return [pscustomobject]@{ continue = $true; message = "Usage: /trace on|off" }
            }
            Send-TeamCommand $Paths "set_terminal_low_signal" @{ enabled = $enabled } 10 | Out-Null
            return [pscustomobject]@{ continue = $true; message = "Terminal trace $(if ($enabled) { 'enabled' } else { 'disabled' })." }
        }
        "/switch" {
            $nextAgent = $rest.Trim()
            if (!$nextAgent) {
                return [pscustomobject]@{ continue = $true; message = "Usage: /switch <agent_id>" }
            }
            Send-TeamCommand $Paths "select_agent" @{ agent_id = $nextAgent; switch_to_terminal = $true } 10 | Out-Null
            $AgentId.Value = $nextAgent
            return [pscustomobject]@{ continue = $true; message = "Switched terminal to $nextAgent." }
        }
        default {
            Send-TeamCommand $Paths "send_terminal" @{ agent_id = $AgentId.Value; text = $trimmed } 10 | Out-Null
            return [pscustomobject]@{ continue = $true; message = "Sent input to $($AgentId.Value)." }
        }
    }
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
    $windowId = "wizard-team-app-$Prefix"
    if ($DryRun) {
        return [pscustomobject]@{ agent_id = $AgentId; command = $agentCommand; terminal = "dry-run"; window = $windowId }
    }
    $wt = Get-Command wt.exe -ErrorAction SilentlyContinue
    if ($wt) {
        $escaped = $agentCommand | ForEach-Object { '"' + ($_ -replace '"', '\"') + '"' }
        Start-Process -FilePath $wt.Source -ArgumentList (@("-w", $windowId, "new-tab", "--title", "Team $AgentId") + $escaped) | Out-Null
        return [pscustomobject]@{ agent_id = $AgentId; terminal = "wt"; window = $windowId }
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

function Get-TerminalExcerpt {
    param([string]$Transcript)
    if (!$Transcript) {
        return ""
    }
    $lines = @($Transcript -split "(`r`n|`n|`r)") | Where-Object {
        $trimmed = $_.Trim()
        if (!$trimmed) { return $false }
        if ($trimmed -match '^(PS [^>]+>|input>)') { return $false }
        if ($trimmed -match '^Commands: /exit, /help, /trace on\|off, /switch <agent_id>$') { return $false }
        return $true
    }
    if (!$lines -or $lines.Count -eq 0) {
        return ""
    }
    $excerpt = [string]$lines[-1]
    if ($excerpt.Length -gt 220) {
        return $excerpt.Substring(0, 220) + "..."
    }
    return $excerpt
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
    if ($Inspect.terminals) {
        $terminalMap = @{}
        if ($Inspect.terminals -is [System.Collections.IDictionary]) {
            foreach ($key in $Inspect.terminals.Keys) {
                $terminalMap[[string]$key] = [string]$Inspect.terminals[$key]
            }
        } else {
            foreach ($prop in $Inspect.terminals.PSObject.Properties) {
                $terminalMap[[string]$prop.Name] = [string]$prop.Value
            }
        }
        foreach ($agentId in ($terminalMap.Keys | Sort-Object)) {
            $excerpt = Get-TerminalExcerpt -Transcript $terminalMap[$agentId]
            if ($excerpt) {
                $stateKey = "terminal:$agentId"
                if ($State[$stateKey] -ne $excerpt) {
                    Write-Host "[$agentId] $excerpt"
                    $State[$stateKey] = $excerpt
                }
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
        "set" { return Invoke-TeamConfigCommand -Verb "set" -Rest $rest -Paths $Paths }
        "launcher" { return Invoke-TeamConfigCommand -Verb "launcher" -Rest $rest -Paths $Paths }
        "fenrus" { return Invoke-TeamConfigCommand -Verb "fenrus" -Rest $rest -Paths $Paths }
        "restore" {
            if ($rest -eq "latest") { return Send-TeamCommand $Paths "ui_invoke" @{ action = "restore_latest_session" } 20 }
            return Send-TeamCommand $Paths "restore_session" @{ path = $rest } 30
        }
        "sessions" {
            $inspect = Send-TeamCommand $Paths "inspect" @{ include_chat = $false; include_summary = $false; include_terminals = $false } 10
            return Build-SessionsSnapshot -Snapshot $inspect.snapshot
        }
        "options" { return [pscustomobject]@{ startup_profile = New-StartupProfilePayload; display = Format-StartupProfileText } }
        "exit" { return Send-TeamCommand $Paths "close_instance" @{} 10 }
        default { throw "Unknown team_app_ps command '$verb'. Type help for supported commands." }
    }
}

function Show-TeamHelp {
    @"
Team App PowerShell fallback commands:
  launcher <preset>   Shortcut for `set launcher <preset>`.
  fenrus <preset>     Shortcut for `set fenrus <preset|default>`.
  set <k> <value>     Update mode, launcher, fenrus, dangerous, command, model, reasoning, or project.
  prompt <text>       Start a new Team App task.
  followup <text>     Send a follow-up to the active task.
  restore latest|PATH Restore a previous Team App session.
  sessions            Print recent restorable sessions from the runtime snapshot.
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
    $buffer = ""
    $statusLine = ""
    $lastRenderKey = ""
    $lastRefresh = [DateTime]::MinValue
    while ($true) {
        try {
            if ([DateTime]::UtcNow -ge $lastRefresh.AddMilliseconds(500)) {
                $resp = Send-TeamCommand $paths "get_terminal_text" @{ agent_id = $AgentId } 10
                $text = [string]$resp.text
                $lastRefresh = [DateTime]::UtcNow
            } else {
                $text = $last
            }
            $renderKey = "$AgentId`n$statusLine`n$buffer`n$text"
            if ($renderKey -ne $lastRenderKey) {
                Render-AgentTerminal -AgentId $AgentId -Prefix $Prefix -Transcript $text -InputBuffer $buffer -StatusLine $statusLine
                $lastRenderKey = $renderKey
            }
            $last = $text
            while ([Console]::KeyAvailable) {
                $key = [Console]::ReadKey($true)
                if ($key.Key -eq [ConsoleKey]::Enter) {
                    $result = Invoke-AgentTerminalLine -Paths $paths -AgentId ([ref]$AgentId) -Line $buffer
                    $buffer = ""
                    $statusLine = $result.message
                    if (!$result.continue) {
                        Write-Host ""
                        Write-Host $statusLine
                        return
                    }
                    $last = ""
                    $lastRenderKey = ""
                    break
                }
                if ($key.Key -eq [ConsoleKey]::Backspace) {
                    if ($buffer.Length -gt 0) {
                        $buffer = $buffer.Substring(0, $buffer.Length - 1)
                    }
                    continue
                }
                if ($key.Key -eq [ConsoleKey]::Escape) {
                    $buffer = ""
                    continue
                }
                if (![char]::IsControl($key.KeyChar)) {
                    $buffer += $key.KeyChar
                }
            }
        } catch {
            $statusLine = $_.Exception.Message
            $lastRenderKey = ""
        }
        Start-Sleep -Milliseconds 100
    }
}

if ($SelfTest -or $DryRun) {
    $prefix = if ($AttachPrefix) { $AttachPrefix } else { New-TeamAutomationPrefix }
    $paths = Get-TeamAutomationPaths -Prefix $prefix
    $runtime = Start-TeamConsoleRuntime -Paths $paths
    $sampleTab = Open-AgentTab -Prefix $prefix -AgentId "erasmus"
    $commandResults = @()
    foreach ($batch in $SelfTestCommand) {
        foreach ($line in ($batch -split "(`r`n|`n|`r)")) {
            if ([string]::IsNullOrWhiteSpace($line)) {
                continue
            }
            $parts = $line.Trim() -split "\s+", 2
            $verb = if ($parts.Count -gt 0) { $parts[0].ToLowerInvariant() } else { "" }
            $rest = if ($parts.Count -gt 1) { $parts[1] } else { "" }
            $result = if ($verb -in @("set", "launcher", "fenrus")) {
                Invoke-TeamConfigCommand -Verb $verb -Rest $rest -Paths $null
            } elseif ($verb -eq "options") {
                [pscustomobject]@{ startup_profile = New-StartupProfilePayload; display = Format-StartupProfileText }
            } else {
                [pscustomobject]@{ message = "unsupported self-test command"; command = $line }
            }
            $commandResults += [pscustomobject]@{
                command = $line
                result = $result
            }
        }
    }
    [pscustomobject]@{
        status = "ok"
        dry_run = [bool]$DryRun
        prefix = $prefix
        paths = $paths
        startup_profile = New-StartupProfilePayload
        working_directory = Get-TeamWorkingDirectory
        runtime = $runtime
        sample_tab = $sampleTab
        commands = @("help", "options", "launcher", "fenrus", "set", "prompt", "followup", "restore", "sessions", "status", "tree", "agents", "select", "chat", "summary", "terminal", "exit")
        command_results = $commandResults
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
Write-Host "mode=$($script:FallbackSettings.Mode) launcher=$($script:FallbackSettings.Launcher) fenrus=$($script:FallbackSettings.Fenrus) dangerous=$([bool]$script:FallbackSettings.Dangerous)"
Write-Host "project=$(Get-TeamWorkingDirectory)"

Write-TeamPsDebug "before set_startup_profile"
Send-TeamCommandWithRetry $paths "set_startup_profile" (New-StartupProfilePayload) 10 | Out-Null
Write-TeamPsDebug "after set_startup_profile"
if ($Restore) {
    if ($Restore -eq "latest") {
        Write-TeamPsDebug "before restore_latest_session"
        Send-TeamCommandWithRetry $paths "ui_invoke" @{ action = "restore_latest_session" } 30 | Out-Null
        Write-TeamPsDebug "after restore_latest_session"
    } else {
        Write-TeamPsDebug "before restore_session"
        Send-TeamCommandWithRetry $paths "restore_session" @{ path = $Restore } 30 | Out-Null
        Write-TeamPsDebug "after restore_session"
    }
}
if ($StartupTask) {
    Write-TeamPsDebug ("before launch_instance chars=" + $StartupTask.Length)
    Send-TeamCommandWithRetry $paths "launch_instance" @{ startup_task = $StartupTask } 30 5 1500 | Out-Null
    Write-TeamPsDebug "after launch_instance"
}
if ($FollowUp) {
    Write-TeamPsDebug ("before submit_follow_up chars=" + $FollowUp.Length)
    Send-TeamCommandWithRetry $paths "submit_follow_up" @{ prompt = $FollowUp } 30 | Out-Null
    Write-TeamPsDebug "after submit_follow_up"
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
    if (!$StartupTask -and !$FollowUp -and !$Restore) {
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
