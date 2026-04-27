from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

import _pytest.pathlib as pytest_pathlib
import _pytest.tmpdir as pytest_tmpdir
import pytest


_ORIGINAL_MKDTEMP = tempfile.mkdtemp
_ORIGINAL_TEMPORARY_DIRECTORY = tempfile.TemporaryDirectory
_ORIGINAL_CLEANUP_DEAD_SYMLINKS = pytest_pathlib.cleanup_dead_symlinks
_ORIGINAL_TMPDIR_CLEANUP_DEAD_SYMLINKS = pytest_tmpdir.cleanup_dead_symlinks
_ORIGINAL_MAKE_NUMBERED_DIR = pytest_pathlib.make_numbered_dir
_ORIGINAL_TMPDIR_MAKE_NUMBERED_DIR = pytest_tmpdir.make_numbered_dir
_BASE_TEMP_ROOT = Path(__file__).resolve().parent / ".codex-test-temp" / "pytest-tempfiles"
_RUN_BASETEMP = _BASE_TEMP_ROOT / f"basetemp-{uuid.uuid4().hex}"


def _shell_mkdir(path: Path) -> None:
    if path.exists():
        return
    subprocess.run(
        ["cmd", "/d", "/c", "mkdir", str(path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _safe_mkdtemp(suffix: str | None = None, prefix: str | None = None, dir: str | None = None) -> str:
    base = Path(dir) if dir else _BASE_TEMP_ROOT
    _shell_mkdir(base)
    safe_prefix = prefix or "tmp"
    safe_suffix = suffix or ""
    while True:
        candidate = base / f"{safe_prefix}{uuid.uuid4().hex}{safe_suffix}"
        try:
            _shell_mkdir(candidate)
            return str(candidate)
        except subprocess.CalledProcessError:
            continue


class _SafeTemporaryDirectory:
    def __init__(self, suffix: str | None = None, prefix: str | None = None, dir: str | None = None, **_: object) -> None:
        self.name = _safe_mkdtemp(suffix=suffix, prefix=prefix, dir=dir)

    def cleanup(self) -> None:
        shutil.rmtree(self.name, ignore_errors=True)

    def __enter__(self) -> str:
        return self.name

    def __exit__(self, exc_type, exc, tb) -> None:
        self.cleanup()


def _safe_make_numbered_dir(root: Path, prefix: str, mode: int = 0o700) -> Path:
    _shell_mkdir(root)
    while True:
        candidate = root / f"{prefix}{uuid.uuid4().hex}"
        try:
            _shell_mkdir(candidate)
            return candidate
        except subprocess.CalledProcessError:
            continue


def pytest_configure(config) -> None:
    _shell_mkdir(_BASE_TEMP_ROOT)
    _shell_mkdir(_RUN_BASETEMP)
    config.option.basetemp = str(_RUN_BASETEMP)
    os.environ.setdefault("TEMP", str(_BASE_TEMP_ROOT))
    os.environ.setdefault("TMP", str(_BASE_TEMP_ROOT))
    os.environ.setdefault("TMPDIR", str(_BASE_TEMP_ROOT))
    os.environ.setdefault("WIZARD_TOOL_CACHE_DIR", str(_BASE_TEMP_ROOT / "tool-cache"))
    tempfile.tempdir = str(_BASE_TEMP_ROOT)
    tempfile.mkdtemp = _safe_mkdtemp
    tempfile.TemporaryDirectory = _SafeTemporaryDirectory
    pytest_pathlib.cleanup_dead_symlinks = lambda root: None
    pytest_tmpdir.cleanup_dead_symlinks = lambda root: None
    pytest_pathlib.make_numbered_dir = _safe_make_numbered_dir
    pytest_tmpdir.make_numbered_dir = _safe_make_numbered_dir


def pytest_unconfigure() -> None:
    tempfile.mkdtemp = _ORIGINAL_MKDTEMP
    tempfile.TemporaryDirectory = _ORIGINAL_TEMPORARY_DIRECTORY
    tempfile.tempdir = None
    pytest_pathlib.cleanup_dead_symlinks = _ORIGINAL_CLEANUP_DEAD_SYMLINKS
    pytest_tmpdir.cleanup_dead_symlinks = _ORIGINAL_TMPDIR_CLEANUP_DEAD_SYMLINKS
    pytest_pathlib.make_numbered_dir = _ORIGINAL_MAKE_NUMBERED_DIR
    pytest_tmpdir.make_numbered_dir = _ORIGINAL_TMPDIR_MAKE_NUMBERED_DIR


@pytest.fixture
def tmp_path() -> Path:
    path = Path(_safe_mkdtemp(prefix="pytest_tmp_path_"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
