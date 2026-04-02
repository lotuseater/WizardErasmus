@echo off
echo === Building Wizard Team App ===
taskkill /f /im wizard_team_app.exe 2>nul
cmake --preset default
cmake --build build --target wizard_team_app
if %errorlevel% equ 0 (
    echo === Build OK. Starting app... ===
    start "" "build\src\team_app\wizard_team_app.exe"
) else (
    echo === BUILD FAILED ===
    pause
)
