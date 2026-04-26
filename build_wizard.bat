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

%PYTHON_BIN% scripts\safe_cmake_build.py %*
set "EXIT_CODE=%ERRORLEVEL%"

popd >nul
exit /b %EXIT_CODE%
