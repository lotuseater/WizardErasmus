@echo off
REM Wizard Erasmus Startup Script (batch wrapper)
REM Starts the C++ bridge service and the Wizard Claude Code instance.
REM
REM Usage:
REM   scripts\start_wizard.bat              -- VS Code mode (default)
REM   scripts\start_wizard.bat cli          -- CLI terminal mode
REM   scripts\start_wizard.bat bridge       -- Bridge only

setlocal
set WIZARD_ROOT=%~dp0..
set MODE=%1
if "%MODE%"=="" set MODE=vscode

echo === Wizard Erasmus Startup ===
echo Root: %WIZARD_ROOT%

REM 1. Start bridge service
if exist "%WIZARD_ROOT%\build\wizard_erasmus.exe" (
    echo Starting bridge service...
    start /B "" "%WIZARD_ROOT%\build\wizard_erasmus.exe" --server-only --config "%WIZARD_ROOT%\config\default.yaml"
    echo Bridge service started on port 19750
) else (
    echo Warning: Bridge binary not found. Build with: cmake --build build
)

timeout /t 2 /nobreak >nul

if "%MODE%"=="bridge" (
    echo Bridge-only mode. Done.
    goto :end
)

REM 2. Start Claude Code
if "%MODE%"=="cli" (
    echo Starting Claude Code in CLI mode...
    start "Wizard Erasmus" cmd /k "cd /d %WIZARD_ROOT% && claude --name wizard"
) else (
    echo Opening VS Code for Wizard project...
    code --new-window "%WIZARD_ROOT%"
    timeout /t 4 /nobreak >nul
    echo Launch Claude Code manually in VS Code terminal ^(Ctrl+`^)
)

:end
echo.
echo === Wizard Erasmus Ready ===
echo Bridge:  ws://localhost:19750
echo Mode:    %MODE%
endlocal
