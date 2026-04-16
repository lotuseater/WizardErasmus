#!/usr/bin/env python3
"""
Validate a CMake build tree for the current repo before running rollout checks.

Pass/fail is strict: any mismatch that suggests a stale or incompatible build
directory returns non-zero with concrete repair guidance.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _resolve_repo(repo_arg: str) -> Path:
    repo = Path(repo_arg).expanduser().resolve()
    if not repo.exists() or not repo.is_dir():
        raise ValueError(f"repo path does not exist or is not a directory: {repo}")
    if not (repo / "CMakeLists.txt").exists():
        raise ValueError(f"repo does not look like a CMake root (missing CMakeLists.txt): {repo}")
    return repo


def _resolve_build_dir(repo: Path, build_arg: str) -> Path:
    build = Path(build_arg).expanduser()
    if not build.is_absolute():
        build = (repo / build).resolve()
    else:
        build = build.resolve()
    return build


def _read_cmake_cache(cache_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in cache_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if "=" not in line or ":" not in line:
            continue
        left, value = line.split("=", 1)
        key, _type = left.split(":", 1)
        values[key.strip()] = value.strip()
    return values


def verify_build_tree(repo: Path, build_dir: Path) -> tuple[bool, list[str], list[str]]:
    failures: list[str] = []
    warnings: list[str] = []

    if not build_dir.exists() or not build_dir.is_dir():
        failures.append(f"build directory missing: {build_dir}")
        return False, failures, warnings

    cache_path = build_dir / "CMakeCache.txt"
    if not cache_path.exists():
        failures.append(f"CMake cache missing: {cache_path}")
        return False, failures, warnings

    try:
        cache = _read_cmake_cache(cache_path)
    except Exception as exc:  # pragma: no cover - defensive
        failures.append(f"failed to parse CMake cache: {exc}")
        return False, failures, warnings

    home_dir = cache.get("CMAKE_HOME_DIRECTORY", "")
    if not home_dir:
        failures.append("CMAKE_HOME_DIRECTORY is missing in CMakeCache.txt")
    else:
        home_path = Path(home_dir).expanduser().resolve()
        if _path_key(home_path) != _path_key(repo):
            failures.append(
                "build tree was configured for a different source repo: "
                f"cache={home_path} current={repo}"
            )

    cache_build_dir = cache.get("CMAKE_CACHEFILE_DIR", "")
    if cache_build_dir:
        cache_build_path = Path(cache_build_dir).expanduser().resolve()
        if _path_key(cache_build_path) != _path_key(build_dir):
            failures.append(
                "CMAKE_CACHEFILE_DIR does not match requested build dir: "
                f"cache={cache_build_path} requested={build_dir}"
            )

    generator = cache.get("CMAKE_GENERATOR", "")
    if not generator:
        warnings.append("CMAKE_GENERATOR missing in cache; build metadata is incomplete")

    has_generator_artifact = any(
        [
            (build_dir / "CMakeFiles").exists(),
            (build_dir / "build.ninja").exists(),
            (build_dir / "Makefile").exists(),
            any(build_dir.glob("*.sln")),
        ]
    )
    if not has_generator_artifact:
        failures.append(
            "build tree has no generator artifacts (expected CMakeFiles/, build.ninja, Makefile, or *.sln)"
        )

    if not failures:
        cmakelists = repo / "CMakeLists.txt"
        try:
            if cmakelists.stat().st_mtime > cache_path.stat().st_mtime:
                warnings.append(
                    "CMakeLists.txt is newer than CMakeCache.txt; reconfigure may be needed before build"
                )
        except OSError:
            pass

    return len(failures) == 0, failures, warnings


def _print_actionable_guidance(repo: Path, build_dir: Path):
    rel_build = os.path.relpath(build_dir, repo)
    print("Suggested recovery:")
    print(f"  1) cmake -S . -B {rel_build}")
    print(f"  2) cmake --build {rel_build}")
    print("  3) rerun the rollout verifier command")
    print("")
    print("Windows preset alternative (if your repo uses presets):")
    print("  1) cmake --preset default")
    print(f"  2) cmake --build {rel_build}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify that a CMake build directory matches the current repo")
    parser.add_argument("--repo", default=".", help="Repository root (default: .)")
    parser.add_argument("--build-dir", default="build", help="Build directory path (default: build)")
    args = parser.parse_args(argv)

    try:
        repo = _resolve_repo(args.repo)
        build_dir = _resolve_build_dir(repo, args.build_dir)
    except ValueError as exc:
        print("BUILD_TREE_VERIFY: FAIL")
        print(f"- {exc}")
        return 2

    ok, failures, warnings = verify_build_tree(repo, build_dir)
    if ok:
        print("BUILD_TREE_VERIFY: PASS")
        print(f"- repo: {repo}")
        print(f"- build_dir: {build_dir}")
        if warnings:
            print("- warnings:")
            for warning in warnings:
                print(f"  - {warning}")
        return 0

    print("BUILD_TREE_VERIFY: FAIL")
    print(f"- repo: {repo}")
    print(f"- build_dir: {build_dir}")
    for failure in failures:
        print(f"- {failure}")
    if warnings:
        print("- warnings:")
        for warning in warnings:
            print(f"  - {warning}")
    _print_actionable_guidance(repo, build_dir)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
