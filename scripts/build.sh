#!/bin/bash
# Wizard Erasmus build script for bash
# Wraps PowerShell DevShell to get MSVC environment

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"

CONFIG="${1:-Debug}"
CLEAN="${2:-}"

cd "$ROOT_DIR"

powershell -NoProfile -ExecutionPolicy Bypass -File "$SCRIPT_DIR/build.ps1" -Config "$CONFIG" ${CLEAN:+-Clean}
