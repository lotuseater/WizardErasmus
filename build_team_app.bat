@echo off
setlocal
set "REPO_ROOT=%~dp0"
pushd "%REPO_ROOT%" >nul

set "PYTHON_BIN="
where py >nul 2>nul
if not errorlevel 1 (
    set "PYTHON_BIN=py -3"
) else (
    where python >nul 2>nul
    if not errorlevel 1 set "PYTHON_BIN=python"
)

if "%PYTHON_BIN%"=="" (
    echo === BUILD FAILED ===
    echo Python 3 was not found on PATH.
    popd >nul
    pause
    exit /b 1
)

echo === Rebuilding Wizard Team App and restoring closed sessions ===
call %PYTHON_BIN% scripts\rebuild_team_app.py %*
set "EXIT_CODE=%ERRORLEVEL%"
popd >nul

if not "%EXIT_CODE%"=="0" (
    echo === BUILD FAILED ===
    echo Check build\rebuild_team_app.log for details.
    pause
)
exit /b %EXIT_CODE%
