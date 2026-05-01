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
    exit /b 1
)

set "DRY_RUN=0"
for %%A in (%*) do (
    if /I "%%~A"=="--dry-run" set "DRY_RUN=1"
)

if "%DRY_RUN%"=="0" (
    echo === Stopping Wizard bridge server before build ===
    %PYTHON_BIN% scripts\wizard_server_lifecycle.py stop --quiet
    if errorlevel 1 (
        set "EXIT_CODE=%ERRORLEVEL%"
        popd >nul
        exit /b %EXIT_CODE%
    )
)

%PYTHON_BIN% scripts\safe_cmake_build.py %*
set "EXIT_CODE=%ERRORLEVEL%"

if "%EXIT_CODE%"=="0" if "%DRY_RUN%"=="0" (
    echo === Starting Wizard bridge server after successful build ===
    %PYTHON_BIN% scripts\wizard_server_lifecycle.py start --quiet
    set "EXIT_CODE=%ERRORLEVEL%"
)

popd >nul
exit /b %EXIT_CODE%
