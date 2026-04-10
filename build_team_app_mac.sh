#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$SCRIPT_DIR"
BUILD_ROOT="$ROOT_DIR/build-mac"
APP_NAME="wizard_team_app.app"
TARGET_NAME="wizard_team_app"
MAC_SOURCE_ROOT="$ROOT_DIR/src/team_app_mac"
MAC_REQUIRED_FILES=(
    "$MAC_SOURCE_ROOT/AppDelegate.h"
    "$MAC_SOURCE_ROOT/AppDelegate.mm"
    "$MAC_SOURCE_ROOT/MacShellLabels.h"
    "$MAC_SOURCE_ROOT/MacShellLabels.mm"
    "$MAC_SOURCE_ROOT/PlaceholderRegionView.h"
    "$MAC_SOURCE_ROOT/PlaceholderRegionView.mm"
    "$MAC_SOURCE_ROOT/main.mm"
    "$MAC_SOURCE_ROOT/app_window_mac.mm"
    "$MAC_SOURCE_ROOT/app_window_mac.h"
    "$MAC_SOURCE_ROOT/terminal_view_mac.mm"
    "$MAC_SOURCE_ROOT/terminal_view_mac.h"
    "$MAC_SOURCE_ROOT/agent_process_mac.cpp"
    "$MAC_SOURCE_ROOT/agent_process_mac.h"
    "$MAC_SOURCE_ROOT/Info.plist.in"
)

usage() {
    echo "Usage: $0 [Debug|Release] [Clean]" >&2
}

resolve_build_dir() {
    local config_key="$1"
    local config_name="$2"
    local candidate=""

    for candidate in \
        "$BUILD_ROOT/$config_key" \
        "$BUILD_ROOT/$config_name" \
        "$BUILD_ROOT"; do
        if [[ -f "$candidate/CMakeCache.txt" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done

    candidate="$(find "$BUILD_ROOT" -maxdepth 4 -type f -path "*/$config_key/CMakeCache.txt" -print -quit 2>/dev/null || true)"
    if [[ -n "$candidate" ]]; then
        dirname "$candidate"
        return 0
    fi

    candidate="$(find "$BUILD_ROOT" -maxdepth 4 -type f -name CMakeCache.txt -print -quit 2>/dev/null || true)"
    if [[ -n "$candidate" ]]; then
        dirname "$candidate"
        return 0
    fi

    return 1
}

verify_mac_sources() {
    local path=""
    for path in "${MAC_REQUIRED_FILES[@]}"; do
        if [[ ! -e "$path" ]]; then
            echo "Missing required macOS Team App file: $path" >&2
            exit 1
        fi
    done
}

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "build_team_app_mac.sh is only supported on macOS." >&2
    exit 1
fi

CONFIG_RAW="${1:-Debug}"
CLEAN_RAW="${2:-}"

config_key="$(printf '%s' "$CONFIG_RAW" | tr '[:upper:]' '[:lower:]')"
case "$config_key" in
    debug)
        CONFIG="Debug"
        PRESET="mac-debug"
        ;;
    release)
        CONFIG="Release"
        PRESET="mac-release"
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

if [[ "$clean_key" == "clean" ]]; then
    echo "Cleaning $BUILD_ROOT..."
    rm -rf "$BUILD_ROOT"
fi

verify_mac_sources

echo "Configuring $PRESET..."
cmake --preset "$PRESET"

BUILD_DIR="$(resolve_build_dir "$config_key" "$CONFIG")" || {
    echo "Configured $PRESET, but could not resolve the macOS build directory under $BUILD_ROOT." >&2
    exit 1
}

echo "Building $TARGET_NAME ($CONFIG)..."
cmake --build --preset "$PRESET" --target "$TARGET_NAME"

APP_BUNDLE="$BUILD_DIR/src/team_app/$APP_NAME"
if [[ ! -d "$APP_BUNDLE" ]]; then
    APP_BUNDLE="$(find "$BUILD_DIR" -maxdepth 6 -type d -name "$APP_NAME" -print -quit 2>/dev/null || true)"
fi

if [[ -z "$APP_BUNDLE" || ! -d "$APP_BUNDLE" ]]; then
    APP_BUNDLE="$(find "$BUILD_ROOT" -maxdepth 6 -type d -name "$APP_NAME" -print -quit 2>/dev/null || true)"
fi

if [[ -z "$APP_BUNDLE" || ! -d "$APP_BUNDLE" ]]; then
    echo "Built $TARGET_NAME, but could not find $APP_NAME under $BUILD_ROOT." >&2
    exit 1
fi

APP_EXECUTABLE="$APP_BUNDLE/Contents/MacOS/$TARGET_NAME"
if [[ ! -x "$APP_EXECUTABLE" ]]; then
    echo "Built $TARGET_NAME, but the app bundle is missing its launchable binary at $APP_EXECUTABLE." >&2
    exit 1
fi

echo "Launching $APP_BUNDLE..."
open "$APP_BUNDLE"
