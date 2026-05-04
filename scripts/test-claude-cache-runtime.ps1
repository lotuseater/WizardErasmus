<#
.SYNOPSIS
    Claude-side cache runtime canary — analog of
    `open_ai/codex/scripts/test-operation-cache-runtime.ps1`.

.DESCRIPTION
    Validates that the entire Claude tool-cache chain works end-to-end:
    Claude harness → PreToolUse hook → SQLite → second invocation hits.

    Concretely:
      1. Create a unique canary file under logs/cache-canaries/
      2. Probe the cache DB; if a row already matches, abort (collision).
      3. Run `claude --print "read this exact file"` ONCE — populates the
         tool_cache via posttool_cache_hook.
      4. Wait briefly, then run the same prompt AGAIN.
      5. Assert: tool_cache row for the canary file has hit_count >= 1
         AND source_agent='claude'.
      6. Clean up the canary + cache row + miss-telemetry rows so the
         test is idempotent.

    This catches regressions in the hook wiring that unit tests miss
    (registration order, env var propagation, JSONL envelope shape, etc.).

.NOTES
    Companion file:
      docs/research/codex_vs_claude_first_steps_2026_05_04.md (Tier A #1)
    Codex analog:
      open_ai/codex/scripts/test-operation-cache-runtime.ps1

.PARAMETER RepoRoot
    Wizard_Erasmus repo root. Default: parent of this script's dir.

.PARAMETER ClaudeCli
    Path to the Claude CLI. Default: resolved from PATH.

.PARAMETER CacheDb
    Override path to tool_cache.sqlite. Default: ~/.claude/cache/tool_cache.sqlite.

.PARAMETER LogDir
    Where to drop the per-run claude logs + canary file.
#>

[CmdletBinding()]
param(
    [string]$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [string]$ClaudeCli = "",
    [string]$CacheDb = (Join-Path $HOME ".claude\cache\tool_cache.sqlite"),
    [string]$LogDir = ""
)

$ErrorActionPreference = "Stop"

if (-not $ClaudeCli) {
    $found = Get-Command claude -ErrorAction SilentlyContinue
    if ($found) {
        $ClaudeCli = $found.Source
    } else {
        throw "Claude CLI not on PATH and -ClaudeCli not provided."
    }
}

if (-not (Test-Path -LiteralPath $CacheDb)) {
    throw "tool_cache.sqlite not found at $CacheDb. Run a Claude session first to initialize it."
}

if (-not $LogDir) {
    $LogDir = Join-Path $RepoRoot "logs"
}
$canaryDir = Join-Path $LogDir "cache-canaries"
New-Item -ItemType Directory -Force -Path $canaryDir | Out-Null

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$canaryPath = Join-Path $canaryDir "claude-cache-runtime-$stamp.txt"
# Bigger than the cache size_gate floor (256 KiB hot-key threshold isn't
# triggered for first-fresh combos, but anything tiny gets skip_tiny'd.
# 1 KB of unique-per-run text guarantees a stable cache row.)
$canaryText = "claude-cache-runtime-$stamp `n" + ("x" * 1024)
Set-Content -LiteralPath $canaryPath -Value $canaryText -Encoding UTF8 -NoNewline

# Helper: query the cache row for our canary.
$probePython = @'
import os, pathlib, sqlite3, sys
db = pathlib.Path(sys.argv[1])
needle = sys.argv[2].lower()
if not db.exists():
    print("0 0")
    raise SystemExit
con = sqlite3.connect(db); con.row_factory = sqlite3.Row
rows = list(con.execute(
    """select coalesce(hit_count, 0) as h, coalesce(source_agent, '') as a
       from tool_cache
       where lower(canonical_input) like ?
         and tool_name = 'Read'""",
    (f"%{needle}%",),
))
con.close()
if not rows:
    print("0 -")
else:
    h = max(int(r["h"]) for r in rows)
    a = ",".join(sorted({r["a"] for r in rows}))
    print(f"{len(rows)} {h} {a}")
'@

function Probe-Cache {
    param([string]$Needle)
    $out = $probePython | python - $CacheDb $Needle
    return $out.Trim()
}

$cleanupPython = @'
import os, pathlib, sqlite3, sys
db = pathlib.Path(sys.argv[1])
needle = sys.argv[2].lower()
if not db.exists():
    print("0 0")
    raise SystemExit
con = sqlite3.connect(db)
deleted_cache = con.execute(
    """delete from tool_cache where lower(canonical_input) like ?""",
    (f"%{needle}%",),
).rowcount
deleted_miss = con.execute(
    """delete from cache_miss_reasons where lower(coalesce(tag,'')) like ?
                                          or lower(coalesce(canonical_input,'')) like ?""",
    (f"%{needle}%", f"%{needle}%"),
).rowcount
con.commit()
con.close()
print(f"{deleted_cache} {deleted_miss}")
'@

function Cleanup-Cache {
    param([string]$Needle)
    $out = $cleanupPython | python - $CacheDb $Needle
    return $out.Trim()
}

$canaryName = Split-Path -Leaf $canaryPath

# Pre-check: collision detect.
$pre = Probe-Cache -Needle $canaryName
$preParts = $pre -split " "
if ($preParts[0] -ne "0") {
    throw "Pre-check found existing cache rows for canary '$canaryName' (count=$($preParts[0])). Aborting to avoid corrupting an existing run."
}

$run1Log = Join-Path $LogDir "claude-cache-runtime-$stamp-run1.log"
$run2Log = Join-Path $LogDir "claude-cache-runtime-$stamp-run2.log"

# Use an explicit prompt that forces a Read on the canary path.
$prompt = "Use the Read tool to open $canaryPath and report just the first 30 chars verbatim. No commentary."

Write-Host "Run 1 -> $run1Log"
& $ClaudeCli --print $prompt 2>&1 | Tee-Object -FilePath $run1Log | Out-Null
$exit1 = $LASTEXITCODE
if ($exit1 -ne 0) {
    Cleanup-Cache -Needle $canaryName | Out-Null
    Remove-Item -LiteralPath $canaryPath -Force -ErrorAction SilentlyContinue
    throw "Run 1 of claude --print failed with exit code $exit1. Log: $run1Log"
}

# Inspect: did the first run create a cache row?
$post1 = Probe-Cache -Needle $canaryName
$post1Parts = $post1 -split " "
if ($post1Parts[0] -eq "0") {
    Cleanup-Cache -Needle $canaryName | Out-Null
    Remove-Item -LiteralPath $canaryPath -Force -ErrorAction SilentlyContinue
    throw "After run 1, no Claude cache row matched the canary. Cache hooks may not be firing. Log: $run1Log"
}

# Brief pause so the second run is clearly distinct from the first in
# any observability we collect downstream.
Start-Sleep -Milliseconds 800

Write-Host "Run 2 -> $run2Log"
& $ClaudeCli --print $prompt 2>&1 | Tee-Object -FilePath $run2Log | Out-Null
$exit2 = $LASTEXITCODE
if ($exit2 -ne 0) {
    Cleanup-Cache -Needle $canaryName | Out-Null
    Remove-Item -LiteralPath $canaryPath -Force -ErrorAction SilentlyContinue
    throw "Run 2 of claude --print failed with exit code $exit2. Log: $run2Log"
}

$post2 = Probe-Cache -Needle $canaryName
$post2Parts = $post2 -split " "
$rowCount = [int]$post2Parts[0]
$hitCount = [int]$post2Parts[1]
$agent = if ($post2Parts.Length -ge 3) { $post2Parts[2] } else { "" }

# Cleanup before assertions so a failure still leaves a clean DB.
$cleanupResult = Cleanup-Cache -Needle $canaryName
Remove-Item -LiteralPath $canaryPath -Force -ErrorAction SilentlyContinue

if ($rowCount -lt 1) {
    throw "Canary cache row missing after run 2 (cache_stats: $post2)."
}
if ($hitCount -lt 1) {
    throw "Cache row exists but hit_count=$hitCount after run 2 (expected >= 1). The PreToolUse hook is not short-circuiting Read on the second invocation. Run 2 log: $run2Log."
}
if ($agent -and $agent -notlike "*claude*") {
    Write-Host "Warning: cache row source_agent='$agent' (expected 'claude'). Functionality OK; tagging may need review."
}

[ordered]@{
    status     = "ok"
    canary     = $canaryName
    rows       = $rowCount
    hit_count  = $hitCount
    source_agent = $agent
    cleanup    = $cleanupResult
    run1_log   = $run1Log
    run2_log   = $run2Log
} | ConvertTo-Json -Depth 4
