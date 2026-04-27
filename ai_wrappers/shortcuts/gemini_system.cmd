@echo off
rem ai_wrappers/shortcuts/gemini_system.cmd
rem
rem System-wide PATH shim. Drop at C:\Users\Oleh\bin\gemini.cmd so it
rem shadows the real gemini.cmd on PATH for shells that put that dir
rem first (notably pwsh via the profile function, and cmd.exe if the
rem user reorders their PATH).
rem
rem The wrapper's resolve_real_gemini_executable() asks for gemini.cmd
rem explicitly via shutil.which and skips itself, so it still finds the real binary at
rem C:\Users\Oleh\AppData\Roaming\npm\gemini.cmd. No recursion.
rem
rem Full uninstall: delete this file.

setlocal
set "_WRAPPER=%WIZARD_GEMINI_WRAPPER_PATH%"
if "%_WRAPPER%"=="" set "_WRAPPER=C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\ai_wrappers\gemini_cli_wrapper.py"
if not exist "%_WRAPPER%" (
    if defined WIZARD_GEMINI_REAL_EXE (
        "%WIZARD_GEMINI_REAL_EXE%" %*
        exit /b %ERRORLEVEL%
    )
    echo [gemini.cmd] wrapper not found at %_WRAPPER% 1>&2
    echo [gemini.cmd] set WIZARD_GEMINI_REAL_EXE to fall back to the real binary 1>&2
    exit /b 1
)
python "%_WRAPPER%" %*
exit /b %ERRORLEVEL%