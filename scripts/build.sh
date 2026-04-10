#!/usr/bin/env bash
# Wizard Erasmus build script for bash
# Uses the Windows PowerShell builder on Windows and native CMake on macOS.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"
MAC_BUILD_ROOT="$ROOT_DIR/build-mac"

usage() {
    echo "Usage: $0 [Debug|Release] [Clean]" >&2
}

resolve_mac_build_dir() {
    local config_key="$1"
    local config_name="$2"
    local candidate=""

    for candidate in \
        "$MAC_BUILD_ROOT/$config_key" \
        "$MAC_BUILD_ROOT/$config_name" \
        "$MAC_BUILD_ROOT"; do
        if [[ -f "$candidate/CMakeCache.txt" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done

    candidate="$(find "$MAC_BUILD_ROOT" -maxdepth 4 -type f -path "*/$config_key/CMakeCache.txt" -print -quit 2>/dev/null || true)"
    if [[ -n "$candidate" ]]; then
        dirname "$candidate"
        return 0
    fi

    candidate="$(find "$MAC_BUILD_ROOT" -maxdepth 4 -type f -name CMakeCache.txt -print -quit 2>/dev/null || true)"
    if [[ -n "$candidate" ]]; then
        dirname "$candidate"
        return 0
    fi

    return 1
}

CONFIG_RAW="${1:-Debug}"
CLEAN_RAW="${2:-}"

config_key="$(printf '%s' "$CONFIG_RAW" | tr '[:upper:]' '[:lower:]')"
case "$config_key" in
    debug)
        CONFIG="Debug"
        MAC_PRESET="mac-debug"
        ;;
    release)
        CONFIG="Release"
        MAC_PRESET="mac-release"
        ;;
    *)
        usage
        exit 64
        ;;
esac

clean_key="$(printf '%s' "$CLEAN_RAW" | tr '[:upper:]' '[:lower:]')"
if [[ -n "$clean_key" && "$clean_key" != "clean" ]]; then
    usage
    exit 64
fi

cd "$ROOT_DIR"

if [[ "$(uname -s)" == "Darwin" ]]; then
    if [[ "$clean_key" == "clean" ]]; then
        echo "Cleaning macOS build directory..." >&2
        rm -rf "$MAC_BUILD_ROOT"
    fi

    cmake --preset "$MAC_PRESET"
    MAC_BUILD_DIR="$(resolve_mac_build_dir "$config_key" "$CONFIG")" || {
        echo "Configured $MAC_PRESET, but could not resolve the macOS build directory under $MAC_BUILD_ROOT." >&2
        exit 1
    }
    cmake --build --preset "$MAC_PRESET"
    ctest --test-dir "$MAC_BUILD_DIR" --output-on-failure -C "$CONFIG"
else
    powershell -NoProfile -ExecutionPolicy Bypass -File "$SCRIPT_DIR/build.ps1" -Config "$CONFIG" ${CLEAN_RAW:+-Clean}
fi
