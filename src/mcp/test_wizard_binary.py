"""Tests for wizard_binary.py — binary and config path resolution."""

import os
import sys
import pytest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wizard_binary


class TestPlatformCandidates:
    def test_returns_list_of_paths(self, tmp_path):
        candidates = wizard_binary._platform_candidates(tmp_path)
        assert isinstance(candidates, list)
        assert all(isinstance(c, Path) for c in candidates)
        assert len(candidates) >= 2

    def test_contains_build_dirs(self, tmp_path):
        candidates = wizard_binary._platform_candidates(tmp_path)
        names = [str(c) for c in candidates]
        assert any("build-host" in n for n in names)
        assert any("build" in n for n in names)


class TestDefaultBinaryCandidates:
    def test_uses_repo_root_by_default(self):
        candidates = wizard_binary.default_binary_candidates()
        for c in candidates:
            assert "wizard_erasmus" in c.name

    def test_accepts_custom_root(self, tmp_path):
        candidates = wizard_binary.default_binary_candidates(tmp_path)
        for c in candidates:
            assert str(c).startswith(str(tmp_path))


class TestResolveBinaryPath:
    def test_env_override(self, monkeypatch, tmp_path):
        binary = tmp_path / "custom_wizard"
        binary.touch()
        monkeypatch.setenv("WIZARD_CODEX_BINARY", str(binary))
        result = wizard_binary.resolve_binary_path(repo_root=tmp_path)
        assert result == binary

    def test_finds_existing_binary(self, tmp_path):
        build_host = tmp_path / "build-host"
        build_host.mkdir()
        binary = build_host / "wizard_erasmus"
        binary.touch()
        result = wizard_binary.resolve_binary_path(
            env_var="WIZARD_TEST_NONEXISTENT_VAR", repo_root=tmp_path)
        assert result == binary

    def test_returns_first_candidate_when_none_exist(self, tmp_path, monkeypatch):
        monkeypatch.delenv("WIZARD_CODEX_BINARY", raising=False)
        result = wizard_binary.resolve_binary_path(
            env_var="WIZARD_TEST_NONEXISTENT_VAR", repo_root=tmp_path)
        assert "wizard_erasmus" in result.name


class TestResolveConfigPath:
    def test_env_override(self, monkeypatch, tmp_path):
        config = tmp_path / "custom.yaml"
        monkeypatch.setenv("WIZARD_CODEX_CONFIG", str(config))
        result = wizard_binary.resolve_config_path(repo_root=tmp_path)
        assert result == config

    def test_default_path(self, tmp_path, monkeypatch):
        monkeypatch.delenv("WIZARD_CODEX_CONFIG", raising=False)
        result = wizard_binary.resolve_config_path(
            env_var="WIZARD_TEST_NONEXISTENT_CFG", repo_root=tmp_path)
        assert result == tmp_path / "config" / "default.yaml"


class TestDefaultConfigPath:
    def test_returns_config_default_yaml(self, tmp_path):
        result = wizard_binary.default_config_path(tmp_path)
        assert result.name == "default.yaml"
        assert result.parent.name == "config"
