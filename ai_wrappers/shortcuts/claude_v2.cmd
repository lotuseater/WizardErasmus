@echo off
rem ai_wrappers/shortcuts/claude_v2.cmd
rem
rem Thin shim that forwards to claude_cli_wrapper_v2.py. Lets the Team App
rem (or any other tool that honors WIZARD_CLAUDE_CLI / PATH) activate the
rem V2 routing behaviors gated by WIZARD_CLAUDE_ROUTE_V2=1.
rem
rem Activation patterns (pick one):
rem
rem   1. Per-session in Team App:
rem        set WIZARD_CLAUDE_CLI=C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\shortcuts\claude_v2.cmd
rem        set WIZARD_CLAUDE_ROUTE_V2=1
rem
rem   2. System-wide PATH shim (Phase E2 Stage 2, after burn-in):
rem        copy this file to C:\Users\Oleh\bin\claude.cmd so it shadows the
rem        real claude.exe on PATH. Requires WIZARD_CLAUDE_REAL_EXE pointing
rem        at the original binary (the wrapper resolves this).
rem
rem Kill-switch: set WIZARD_CLAUDE_ROUTE_V2=0 to keep this shim in the path
rem but disable all V2 routing (wrapper falls back to production behavior).

setlocal
set "_V2_WRAPPER=%~dp0..\claude_cli_wrapper_v2.py"
py -3.14 "%_V2_WRAPPER%" %*
exit /b %ERRORLEVEL%
