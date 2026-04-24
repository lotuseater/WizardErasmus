# ai_wrappers/shortcuts/claude_profile.ps1
#
# PowerShell `$PROFILE` function that intercepts bare-shell `claude`
# invocations and routes them through the Wizard wrapper so token-saving
# routing fires for every pwsh terminal (not just Team App sessions).
#
# Markers WIZARD_CLAUDE_ROUTE_V2_PROFILE_{BEGIN,END} let the installer
# find-and-replace the block idempotently.

# WIZARD_CLAUDE_ROUTE_V2_PROFILE_BEGIN
function claude {
    # Kill-switch: set WIZARD_CLAUDE_ROUTE_V2 to 0 or empty to disable all
    # V2 routing behavior (wrapper falls back to production classification
    # which is a no-op for most families). Remove the function entirely
    # via ai_wrappers/shortcuts/uninstall_claude_profile.ps1.
    $wrapper = "C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\src\mcp\claude_cli_wrapper.py"
    if (-not (Test-Path $wrapper)) {
        # Repo missing — fall through to the real binary so the user can
        # still use Claude even if the wrapper tree has been moved.
        & "claude.exe" @args
        return
    }
    & py -3.14 $wrapper @args
}
# WIZARD_CLAUDE_ROUTE_V2_PROFILE_END
