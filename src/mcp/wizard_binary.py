#!/usr/bin/env python3
"""
Shared Wizard binary discovery helpers.

This keeps Codex bridge/preflight utilities portable across Windows and macOS
without hard-coding a single build output path.
"""

from __future__ import annotations

import os
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


def _platform_candidates(repo_root: Path) -> list[Path]:
    if os.name == "nt":
        return [
            repo_root / "build" / "wizard_erasmus.exe",
            repo_root / "build-host" / "wizard_erasmus.exe",
            repo_root / "build-host" / "wizard_erasmus",
            repo_root / "build" / "wizard_erasmus",
        ]
    return [
        repo_root / "build-host" / "wizard_erasmus",
        repo_root / "build" / "wizard_erasmus",
        repo_root / "build-host" / "wizard_erasmus.exe",
        repo_root / "build" / "wizard_erasmus.exe",
    ]


def default_binary_candidates(repo_root: Path | None = None) -> list[Path]:
    root = repo_root or REPO_ROOT
    return _platform_candidates(root)


def default_config_path(repo_root: Path | None = None) -> Path:
    root = repo_root or REPO_ROOT
    return root / "config" / "default.yaml"


def resolve_binary_path(
    env_var: str = "WIZARD_CODEX_BINARY",
    repo_root: Path | None = None,
) -> Path:
    root = repo_root or REPO_ROOT
    override = os.environ.get(env_var)
    if override:
        return Path(override)

    for candidate in default_binary_candidates(root):
        if candidate.exists():
            return candidate

    return default_binary_candidates(root)[0]


def resolve_config_path(
    env_var: str = "WIZARD_CODEX_CONFIG",
    repo_root: Path | None = None,
) -> Path:
    root = repo_root or REPO_ROOT
    override = os.environ.get(env_var)
    if override:
        return Path(override)
    return default_config_path(root)
