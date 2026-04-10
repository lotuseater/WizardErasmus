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
    echo "Usage: $0 [Release|Debug] [Clean]" >&2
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

CONFIG_RAW="${1:-Release}"
CLEAN_RAW="${2:-}"

config_key="$(printf '%s' "$CONFIG_RAW" | tr '[:upper:]' '[:lower:]')"
case "$config_key" in
    debug)
        CONFIG="Debug"
        PRESET="mac-debug"
        BUILD_DIR="$BUILD_ROOT/debug"
        ;;
    release)
        CONFIG="Release"
        PRESET="mac-release"
        BUILD_DIR="$BUILD_ROOT/release"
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

echo "Building $TARGET_NAME ($CONFIG)..."
cmake --build --preset "$PRESET" --target "$TARGET_NAME"

APP_BUNDLE="$BUILD_DIR/$APP_NAME"
if [[ ! -d "$APP_BUNDLE" ]]; then
    echo "Built $TARGET_NAME, but could not find the app bundle at $APP_BUNDLE." >&2
    exit 1
fi

APP_EXECUTABLE="$APP_BUNDLE/Contents/MacOS/$TARGET_NAME"
if [[ ! -x "$APP_EXECUTABLE" ]]; then
    echo "Built $TARGET_NAME, but the app bundle is missing its launchable binary at $APP_EXECUTABLE." >&2
    exit 1
fi

echo "Launching $APP_BUNDLE..."
open "$APP_BUNDLE"
