# Wizard Erasmus build script
# Enters VS Developer Shell and runs CMake configure + build

param(
    [ValidateSet("Debug", "Release")]
    [string]$Config = "Debug",
    [switch]$Clean,
    [switch]$TestOnly,
    [switch]$ConfigureOnly,
    [switch]$All
)

# Enter VS Developer Shell
Import-Module "C:\Program Files\Microsoft Visual Studio\18\Community\Common7\Tools\Microsoft.VisualStudio.DevShell.dll"
Enter-VsDevShell -VsInstallPath "C:\Program Files\Microsoft Visual Studio\18\Community" -Arch amd64 -SkipAutomaticLocation | Out-Null

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

if ($Clean) {
    Write-Host "Cleaning build directory..." -ForegroundColor Yellow
    Remove-Item -Recurse -Force build -ErrorAction SilentlyContinue
}

if (-not $TestOnly) {
    # Configure
    if (-not (Test-Path "build\build.ninja") -or $Clean) {
        Write-Host "Configuring ($Config)..." -ForegroundColor Cyan
        cmake -B build -S . -G Ninja `
            -DCMAKE_BUILD_TYPE=$Config `
            -DCMAKE_TOOLCHAIN_FILE="C:/Users/Oleh/Documents/GitHub/vcpkg/scripts/buildsystems/vcpkg.cmake" `
            -DVCPKG_TARGET_TRIPLET=x64-windows
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }

    if (-not $ConfigureOnly) {
        # Build
        Write-Host "Building..." -ForegroundColor Cyan
        $buildArgs = @("scripts\safe_cmake_build.py")
        if ($All) {
            $buildArgs += "--all"
        }
        if (Get-Command py -ErrorAction SilentlyContinue) {
            py -3 @buildArgs
        } elseif (Get-Command python -ErrorAction SilentlyContinue) {
            python @buildArgs
        } else {
            Write-Host "Python 3 was not found on PATH." -ForegroundColor Red
            exit 1
        }
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}

# Test
Write-Host "Running tests..." -ForegroundColor Cyan
ctest --test-dir build --output-on-failure
exit $LASTEXITCODE
