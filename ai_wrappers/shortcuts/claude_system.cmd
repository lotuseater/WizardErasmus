@echo off
rem ai_wrappers/shortcuts/claude_system.cmd
rem
rem System-wide PATH shim. Drop at C:\Users\Oleh\bin\claude.cmd so it
rem shadows the real claude.exe on PATH for shells that put that dir
rem first (notably pwsh via the profile function, and cmd.exe if the
rem user reorders their PATH).
rem
rem The wrapper's resolve_real_claude_executable() asks for claude.exe
rem explicitly via shutil.which, so it still finds the real binary at
rem C:\Users\Oleh\.local\bin\claude.exe. No recursion.
rem
rem Kill-switch: set WIZARD_CLAUDE_ROUTE_V2=0 to keep this shim in
rem place but disable all V2 routing. Full uninstall: delete this file
rem (or run ai_wrappers/shortcuts/uninstall_claude_system_shim.ps1).

setlocal
set "_WRAPPER=%WIZARD_CLAUDE_WRAPPER_PATH%"
if "%_WRAPPER%"=="" set "_WRAPPER=C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\src\mcp\claude_cli_wrapper.py"
if not exist "%_WRAPPER%" (
    if defined WIZARD_CLAUDE_REAL_EXE (
        "%WIZARD_CLAUDE_REAL_EXE%" %*
        exit /b %ERRORLEVEL%
    )
    echo [claude.cmd] wrapper not found at %_WRAPPER% 1>&2
    echo [claude.cmd] set WIZARD_CLAUDE_REAL_EXE to fall back to the real binary 1>&2
    exit /b 1
)
py -3.14 "%_WRAPPER%" %*
exit /b %ERRORLEVEL%
