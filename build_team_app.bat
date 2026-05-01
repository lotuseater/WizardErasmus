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
echo The rebuild helper will auto-clean and retry once if it detects a broken build tree.
echo === Stopping Wizard bridge server before build ===
call %PYTHON_BIN% scripts\wizard_server_lifecycle.py stop --quiet
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    popd >nul
    echo === BUILD FAILED ===
    echo Could not stop wizard_erasmus.exe before rebuilding.
    pause
    exit /b %EXIT_CODE%
)

call %PYTHON_BIN% scripts\rebuild_team_app.py %*
set "EXIT_CODE=%ERRORLEVEL%"

if "%EXIT_CODE%"=="0" (
    echo === Building Wizard bridge binary: wizard_erasmus.exe ===
    call %PYTHON_BIN% scripts\safe_cmake_build.py --target wizard_erasmus
    set "EXIT_CODE=%ERRORLEVEL%"
)

if "%EXIT_CODE%"=="0" (
    echo === Starting Wizard bridge server after successful build ===
    call %PYTHON_BIN% scripts\wizard_server_lifecycle.py start --quiet
    set "EXIT_CODE=%ERRORLEVEL%"
)

popd >nul

if not "%EXIT_CODE%"=="0" (
    echo === BUILD FAILED ===
    echo Check build\rebuild_team_app.log for Team App rebuild details.
    pause
)
exit /b %EXIT_CODE%
