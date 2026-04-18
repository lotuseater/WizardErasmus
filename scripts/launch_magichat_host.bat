@echo off
REM Launch MagicHat host pointed at this repository's Team App binary.
REM Usage:
REM   launch_magichat_host.bat              (uses build\wizard_team_app.exe)
REM   launch_magichat_host.bat <exe_path>   (override Team App binary)
REM
REM Environment overrides honored (see MagicHat host/src/config.js):
REM   MAGICHAT_PORT             default 18765
REM   MAGICHAT_HOST_DIR         default ..\..\MagicHat\host (sibling checkout)
REM   MAGICHAT_TEAM_APP_CMD     default %TEAM_APP_EXE%

setlocal enableextensions enabledelayedexpansion

set "REPO_ROOT=%~dp0.."
pushd "%REPO_ROOT%" >nul

if "%~1"=="" (
    set "TEAM_APP_EXE=%REPO_ROOT%\build\wizard_team_app.exe"
) else (
    set "TEAM_APP_EXE=%~1"
)

if not exist "%TEAM_APP_EXE%" (
    echo [launcher] ERROR: Team App binary not found at %TEAM_APP_EXE%
    echo [launcher] Build it first: cmake --build build --target wizard_team_app
    popd >nul
    exit /b 1
)

if "%MAGICHAT_HOST_DIR%"=="" (
    set "MAGICHAT_HOST_DIR=%REPO_ROOT%\..\MagicHat\host"
)

if not exist "%MAGICHAT_HOST_DIR%\src\index.js" (
    echo [launcher] ERROR: MagicHat host not found at %MAGICHAT_HOST_DIR%
    echo [launcher] Clone https://github.com/YourOrg/MagicHat next to Wizard_Erasmus, or set MAGICHAT_HOST_DIR.
    popd >nul
    exit /b 1
)

if "%MAGICHAT_PORT%"=="" set "MAGICHAT_PORT=18765"
if "%MAGICHAT_TEAM_APP_CMD%"=="" set "MAGICHAT_TEAM_APP_CMD=%TEAM_APP_EXE%"
if "%MAGICHAT_TEAM_APP_CWD%"=="" set "MAGICHAT_TEAM_APP_CWD=%REPO_ROOT%\build"

echo [launcher] MAGICHAT_PORT          = %MAGICHAT_PORT%
echo [launcher] MAGICHAT_TEAM_APP_CMD  = %MAGICHAT_TEAM_APP_CMD%
echo [launcher] MAGICHAT_TEAM_APP_CWD  = %MAGICHAT_TEAM_APP_CWD%
echo [launcher] Host dir               = %MAGICHAT_HOST_DIR%
echo.
echo [launcher] Starting MagicHat host (Ctrl+C to stop)...
echo.

pushd "%MAGICHAT_HOST_DIR%" >nul

REM Ensure node_modules exist; install if missing.
if not exist node_modules (
    echo [launcher] node_modules missing, running npm install...
    call npm install
    if errorlevel 1 (
        echo [launcher] ERROR: npm install failed.
        popd >nul
        popd >nul
        exit /b 1
    )
)

node src\index.js
set "EXITCODE=%ERRORLEVEL%"

popd >nul
popd >nul
exit /b %EXITCODE%
