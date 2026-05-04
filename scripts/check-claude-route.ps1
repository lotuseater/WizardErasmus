<#
.SYNOPSIS
    Claude routing + cache wiring diagnostic — analog of
    `open_ai/codex/scripts/check-operation-cache.ps1`.

.DESCRIPTION
    Reports whether the Claude side of the Wizard pipeline is wired up
    correctly: route classifier env vars, hint files, hook registration,
    cache DB presence, and recent telemetry. One-shot, read-only.

    Catches the silent-failure modes the comparison doc identifies:
      - WIZARD_CLAUDE_ROUTE_V2=1 but classify_route never fires
      - Hook scripts missing from disk despite being registered in
        ~/.claude/settings.json or settings.local.json
      - tool_cache.sqlite missing → cache hooks fail-open silently
      - Per-agent stats showing 0 claude rows after sessions ran

.NOTES
    Companion to scripts/test-claude-cache-runtime.ps1 (runtime canary).
    Codex analog: open_ai/codex/scripts/check-operation-cache.ps1
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path,
    [string]$ClaudeHome = (Join-Path $HOME ".claude"),
    [string]$CacheDb = (Join-Path $HOME ".claude\cache\tool_cache.sqlite")
)

$ErrorActionPreference = "Stop"

$repoRootFull = (Resolve-Path -LiteralPath $RepoRoot).Path
Write-Output "Project root:        $repoRootFull"
Write-Output "Claude home:         $ClaudeHome"
Write-Output ""

# 1. Route classification env vars
Write-Output "=== Route env vars ==="
$envKeys = @(
    "WIZARD_CLAUDE_ROUTE_V2",
    "WIZARD_CLAUDE_PROFILE",
    "WIZARD_CLAUDE_REAL_EXE",
    "WIZARD_CLAUDE_SAFE_MODEL",
    "WIZARD_CLAUDE_CHEAP_CANDIDATE_MODEL",
    "WIZARD_CLAUDE_ORCH_MODEL",
    "WIZARD_TOKEN_G_ERROR_TRIAGE",
    "WIZARD_TOKEN_G_COMMIT_SCRIPT",
    "WIZARD_TOKEN_G_SUMMARIZE_DIFF_SKILL",
    "WIZARD_TOKEN_G_TEST_TRIAGE_SKILL",
    "WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL",
    "WIZARD_FIRST_MOVES",
    "WIZARD_FIRST_MOVES_EMBED",
    "WIZARD_TOOL_CACHE_DIR"
)
foreach ($key in $envKeys) {
    $val = [Environment]::GetEnvironmentVariable($key, "User")
    if (-not $val) { $val = [Environment]::GetEnvironmentVariable($key, "Process") }
    if ($val) {
        Write-Output ("  {0,-40} = {1}" -f $key, $val)
    } else {
        Write-Output ("  {0,-40} = (unset)" -f $key)
    }
}
Write-Output ""

# 2. Hook registration in Claude settings
Write-Output "=== Hooks registered in Claude settings ==="
$settingsCandidates = @(
    (Join-Path $ClaudeHome "settings.json"),
    (Join-Path $ClaudeHome "settings.local.json"),
    (Join-Path $repoRootFull ".claude\settings.json"),
    (Join-Path $repoRootFull ".claude\settings.local.json")
)
foreach ($path in $settingsCandidates) {
    if (-not (Test-Path -LiteralPath $path)) {
        Write-Output "  $path  (missing)"
        continue
    }
    try {
        $cfg = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        $hookSummary = @()
        if ($cfg.hooks) {
            foreach ($evt in $cfg.hooks.PSObject.Properties.Name) {
                $count = if ($cfg.hooks.$evt -is [array]) { $cfg.hooks.$evt.Count } else { 1 }
                $hookSummary += "$evt=$count"
            }
        }
        $hookStr = if ($hookSummary) { ($hookSummary -join ", ") } else { "(no hooks)" }
        Write-Output ("  {0}" -f $path)
        Write-Output ("    {0}" -f $hookStr)
    } catch {
        Write-Output ("  {0}  (parse error: {1})" -f $path, $_.Exception.Message)
    }
}
Write-Output ""

# 3. Hook scripts on disk — referenced hooks must actually exist
Write-Output "=== Hook scripts on disk ==="
$hookScripts = @(
    "src\mcp\cognitive_pulse_hook.py",
    "src\mcp\hooks\first_moves_hook.py",
    "src\mcp\hooks\first_moves_hit_tracker_hook.py",
    "src\mcp\hooks\pretool_cache_hook.py",
    "src\mcp\hooks\posttool_cache_hook.py",
    "src\mcp\claude_route_hint_hook.py"
)
foreach ($rel in $hookScripts) {
    $full = Join-Path $repoRootFull $rel
    if (Test-Path -LiteralPath $full) {
        $size = (Get-Item -LiteralPath $full).Length
        Write-Output ("  ok  {0,-58} {1,7} bytes" -f $rel, $size)
    } else {
        Write-Output ("  MISSING  {0}" -f $rel)
    }
}
Write-Output ""

# 4. Cache DB + recent stats
Write-Output "=== tool_cache.sqlite ==="
if (-not (Test-Path -LiteralPath $CacheDb)) {
    Write-Output "  MISSING ($CacheDb)"
    Write-Output "  Cache hooks will fail-open silently. Run a session to initialize."
} else {
    $item = Get-Item -LiteralPath $CacheDb
    Write-Output ("  path:        {0}" -f $item.FullName)
    Write-Output ("  size:        {0:N0} bytes" -f $item.Length)
    Write-Output ("  modified:    {0}" -f $item.LastWriteTime)

    $py = @'
import os, sqlite3, sys
con = sqlite3.connect(sys.argv[1]); con.row_factory = sqlite3.Row
cols = [r[1] for r in con.execute("pragma table_info(tool_cache)")]
print("  per-agent (lifetime):")
for r in con.execute("select coalesce(source_agent, 'unknown') as a, count(*) as rows, sum(coalesce(hit_count, 0)) as hits, sum(coalesce(bytes_out, 0)) as bytes from tool_cache group by 1 order by 2 desc"):
    print(f"    {r['a']:8} rows={r['rows']:5} hits={r['hits']:5} bytes={r['bytes']:>12,}")
if "created_at" in cols:
    print("  per-agent (last 7d, by created_at):")
    for r in con.execute("select coalesce(source_agent, 'unknown') as a, count(*) as rows, sum(coalesce(hit_count, 0)) as hits from tool_cache where created_at >= strftime('%s','now') - 7*86400 group by 1 order by 2 desc"):
        print(f"    {r['a']:8} rows={r['rows']:5} hits={r['hits']:5}")
miss_cols = [r[1] for r in con.execute("pragma table_info(cache_miss_reasons)")]
miss_ts = "ts" if "ts" in miss_cols else ("created_at" if "created_at" in miss_cols else None)
if miss_ts:
    print("  miss reasons (last 7d, top 10):")
    cutoff_clause = f"where {miss_ts} >= strftime('%s','now') - 7*86400"
    for r in con.execute(f"select tool_name, reason, count(*) as c from cache_miss_reasons {cutoff_clause} group by tool_name, reason order by c desc limit 10"):
        print(f"    {r['tool_name']:20} {r['reason']:20} {r['c']:>6}")
else:
    print("  miss reasons (lifetime, top 10):")
    for r in con.execute("select tool_name, reason, count(*) as c from cache_miss_reasons group by tool_name, reason order by c desc limit 10"):
        print(f"    {r['tool_name']:20} {r['reason']:20} {r['c']:>6}")
con.close()
'@
    $py | python - $CacheDb 2>&1
}
Write-Output ""

# 5. first_moves_db + prefetch hit rate
Write-Output "=== .first_moves.db (per-repo) ==="
$firstMovesDb = Join-Path $repoRootFull ".first_moves.db"
if (Test-Path -LiteralPath $firstMovesDb) {
    $item = Get-Item -LiteralPath $firstMovesDb
    Write-Output ("  path:    {0}" -f $item.FullName)
    Write-Output ("  size:    {0:N0} bytes" -f $item.Length)
    $py2 = @'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1]); con.row_factory = sqlite3.Row
try:
    fires = con.execute("select count(*) as c from prefetch_log").fetchone()["c"]
    print(f"  prefetch fires: {fires}")
except sqlite3.OperationalError:
    print("  prefetch_log table missing (db schema older than the hook)")
try:
    # path_freq schema: path, observed, last_seen, hit_count, last_hit_at
    # `observed` = total times the path was seen (read or prefetched);
    # `hit_count` = times a re-read happened after a prefetch (closed loop).
    rows = list(con.execute("select count(*) as paths, sum(coalesce(hit_count,0)) as hits, sum(coalesce(observed,0)) as observed from path_freq"))
    if rows:
        r = rows[0]
        rate = (r["hits"] / r["observed"]) if r["observed"] else 0
        print(f"  path_freq paths: {r['paths']}, observed: {r['observed']}, prefetch-hits: {r['hits']}, hit-rate: {rate:.1%}")
except sqlite3.OperationalError as exc:
    print(f"  path_freq: {exc}")
con.close()
'@
    $py2 | python - $firstMovesDb 2>&1
} else {
    Write-Output "  (none — first_moves_hook hasn't fired in this repo)"
}
Write-Output ""

# 6. Recent route hints
Write-Output "=== Recent route hints (~/.claude/wizard_route_hints) ==="
$hintsDir = Join-Path $ClaudeHome "wizard_route_hints"
if (Test-Path -LiteralPath $hintsDir) {
    $hints = Get-ChildItem -LiteralPath $hintsDir -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 5
    foreach ($h in $hints) {
        Write-Output ("  {0}  ({1:N0}B, {2})" -f $h.Name, $h.Length, $h.LastWriteTime)
    }
    if (-not $hints) {
        Write-Output "  (no hint files yet — claude_route_hint_hook may not be firing)"
    }
} else {
    Write-Output "  (dir missing — claude_route_hint_hook hasn't fired yet)"
}
Write-Output ""

Write-Output "Done. To validate the cache chain end-to-end, run:"
Write-Output "  pwsh -File scripts\test-claude-cache-runtime.ps1"
