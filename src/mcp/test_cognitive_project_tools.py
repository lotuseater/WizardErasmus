"""
Cognitive project/build/test helper tool tests split out of test_cognitive_tools.py.
"""

import os
import tempfile

import pytest


TEST_DB = os.path.join(tempfile.gettempdir(), f"wizard_test_cognitive_project_tools_{os.getpid()}.db")
os.environ["WIZARD_DB"] = TEST_DB

import wizard_db as db
import wizard_mcp_server as mcp


db.DEFAULT_DB_PATH = TEST_DB
mcp._db = db


@pytest.fixture(autouse=True)
def clean_db():
    db.init_db()
    with db.get_db() as conn:
        conn.execute("DELETE FROM structured_memory")
        conn.execute("DELETE FROM memory_edges")
        conn.execute("DELETE FROM working_memory")
        conn.execute("DELETE FROM prolog_facts")
        conn.execute("DELETE FROM bayesian_hypotheses")
        conn.execute("DELETE FROM calibration_log")
        conn.execute("DELETE FROM production_patterns")
        conn.execute("DELETE FROM impasse_log")
        conn.execute("DELETE FROM defeaters")
        conn.execute("DELETE FROM belief_revision_log")
        conn.execute("DELETE FROM metacognitive_log")
        try:
            conn.execute("DELETE FROM tool_usage_log")
        except Exception:
            pass
        try:
            conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild')")
        except Exception:
            pass
        try:
            conn.execute("DELETE FROM vec_memory")
        except Exception:
            pass
    yield


class TestProjectDetect:
    """Test project type detection."""

    def test_detect_cmake_project(self, tmp_path):
        (tmp_path / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)")
        (tmp_path / "build").mkdir()
        result = mcp.tool_project_detect({"project_path": str(tmp_path)})
        assert result["status"] == "ok"
        assert "cmake" in result["types"]
        assert result["build_cmd"] is not None

    def test_detect_python_project(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text("[project]\nname='test'")
        result = mcp.tool_project_detect({"project_path": str(tmp_path)})
        assert result["status"] == "ok"
        assert "python" in result["types"]

    def test_detect_node_project(self, tmp_path):
        (tmp_path / "package.json").write_text('{"name": "test"}')
        result = mcp.tool_project_detect({"project_path": str(tmp_path)})
        assert result["status"] == "ok"
        assert "node" in result["types"]

    def test_detect_rust_project(self, tmp_path):
        (tmp_path / "Cargo.toml").write_text("[package]\nname = 'test'")
        result = mcp.tool_project_detect({"project_path": str(tmp_path)})
        assert result["status"] == "ok"
        assert "rust" in result["types"]
        assert "cargo build" in result["build_cmd"]
        assert "cargo test" in result["test_cmd"]

    def test_detect_empty_directory(self, tmp_path):
        result = mcp.tool_project_detect({"project_path": str(tmp_path)})
        assert result["status"] == "ok"
        assert result["types"] == []

    def test_detect_config_files(self, tmp_path):
        (tmp_path / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)")
        (tmp_path / ".clang-format").write_text("BasedOnStyle: Google")
        (tmp_path / "vcpkg.json").write_text("{}")
        result = mcp.tool_project_detect({"project_path": str(tmp_path)})
        assert "C++ formatting" in result["config_files"]
        assert "C++ package manager" in result["config_files"]


class TestParseBuildErrors:
    """Test build/test output parsing."""

    def test_parse_msvc_errors(self):
        output = r"main.cpp(42): error C2065: 'foo': undeclared identifier"
        result = mcp.tool_parse_build_errors({"output": output})
        assert result["error_count"] == 1
        assert result["errors"][0]["file"] == "main.cpp"
        assert result["errors"][0]["line"] == 42
        assert result["errors"][0]["code"] == "C2065"

    def test_parse_gcc_errors(self):
        output = "src/main.cpp:10:5: error: use of undeclared identifier 'x'"
        result = mcp.tool_parse_build_errors({"output": output})
        assert result["error_count"] == 1
        assert result["errors"][0]["line"] == 10
        assert result["errors"][0]["col"] == 5

    def test_parse_python_traceback(self):
        output = 'Traceback:\n  File "test_foo.py", line 25, in test_bar\n    assert False'
        result = mcp.tool_parse_build_errors({"output": output})
        assert len(result["errors"]) >= 1
        assert result["errors"][0]["file"] == "test_foo.py"
        assert result["errors"][0]["line"] == 25

    def test_parse_pytest_failures(self):
        output = "FAILED tests/test_auth.py::test_login_required - AssertionError"
        result = mcp.tool_parse_build_errors({"output": output})
        assert result["error_count"] == 1
        assert "test_login_required" in result["errors"][0]["message"]

    def test_parse_linker_errors(self):
        output = "undefined reference to `calculate_checksum'"
        result = mcp.tool_parse_build_errors({"output": output})
        assert result["error_count"] == 1
        assert "LINK" in result["errors"][0]["code"]

    def test_parse_cmake_errors(self):
        output = "CMake Error at src/CMakeLists.txt:15 (find_package):\n  Could not find package"
        result = mcp.tool_parse_build_errors({"output": output})
        assert result["error_count"] == 1
        assert result["errors"][0]["line"] == 15

    def test_parse_rust_errors(self):
        output = "error[E0433]: failed to resolve: use of undeclared crate"
        result = mcp.tool_parse_build_errors({"output": output})
        assert result["error_count"] == 1
        assert result["errors"][0]["code"] == "E0433"

    def test_parse_warnings(self):
        output = ("main.cpp(10): warning C4244: conversion may lose data\n"
                  "main.cpp(20): error C2065: 'x' undeclared")
        result = mcp.tool_parse_build_errors({"output": output})
        assert result["error_count"] == 1
        assert result["warning_count"] == 1

    def test_parse_mixed_output(self):
        output = ("src/a.cpp:1:1: error: missing semicolon\n"
                  "src/a.cpp:1:1: error: missing semicolon\n"
                  "src/b.cpp:5:3: warning: unused variable")
        result = mcp.tool_parse_build_errors({"output": output})
        assert result["error_count"] == 1
        assert result["warning_count"] == 1

    def test_parse_empty_output(self):
        result = mcp.tool_parse_build_errors({"output": "Build succeeded. 0 errors."})
        assert result["error_count"] == 0
        assert result["warning_count"] == 0


class TestAnalyzeGitDiff:
    """Test git diff analysis."""

    def test_analyze_current_repo(self):
        result = mcp.tool_analyze_git_diff({})
        assert result["status"] == "ok"
        assert "files_changed" in result
        assert "security_issues" in result

    def test_analyze_nonexistent_repo(self, tmp_path):
        result = mcp.tool_analyze_git_diff({"project_path": str(tmp_path)})
        assert "status" in result


class TestGenerateCommitMsg:
    """Test commit message generation."""

    def test_generate_on_clean_repo(self):
        result = mcp.tool_generate_commit_msg({"staged_only": True})
        assert "status" in result

    def test_generate_detects_type(self):
        result = mcp.tool_generate_commit_msg({"staged_only": False})
        if result["status"] == "ok":
            assert result["suggested_type"] in [
                "feat", "fix", "refactor", "test", "docs", "chore"
            ]


class TestErrorDiagnosis:
    """Test error diagnosis combining multiple tools."""

    def test_diagnose_unknown_error(self):
        result = mcp.tool_error_diagnosis({
            "error_text": "XYZZY_UNKNOWN_ERROR_12345",
            "context": "testing error diagnosis",
            "domain": "test",
        })
        assert result["status"] == "ok"
        assert "recommendation" in result
        assert "hypotheses" in result

    def test_diagnose_with_memory(self):
        db.save_memory("episodic", "Build error: missing vcpkg dependency",
                       "vcpkg install was needed before cmake build",
                       keywords="vcpkg,dependency,build")
        result = mcp.tool_error_diagnosis({
            "error_text": "Could not find vcpkg dependency",
            "domain": "build",
        })
        assert result["status"] == "ok"
        assert len(result["past_occurrences"]) > 0

    def test_diagnose_with_procedure(self):
        db.record_pattern_step(
            "fix_linker_error",
            ["check_undefined_symbols", "add_target_link_libraries", "rebuild"],
        )
        result = mcp.tool_error_diagnosis({
            "error_text": "undefined reference to symbol in CMake linker",
            "domain": "build",
        })
        assert result["status"] == "ok"
        if result["known_fixes"]:
            assert "fix_linker_error" in result["known_fixes"][0]["pattern"]

    def test_diagnose_generates_hypotheses(self):
        result = mcp.tool_error_diagnosis({
            "error_text": "ImportError: cannot import name 'foo' from 'bar'",
            "domain": "runtime",
        })
        assert result["status"] == "ok"
        assert isinstance(result["hypotheses"], list)


class TestSmartBuild:
    """Test smart build detection and execution."""

    def test_build_unknown_project(self, tmp_path):
        result = mcp.tool_smart_build({"project_path": str(tmp_path)})
        assert result["status"] == "error"
        assert "Cannot detect" in result["message"]

    def test_build_with_explicit_cmd(self, tmp_path):
        result = mcp.tool_smart_build({
            "project_path": str(tmp_path),
            "build_cmd": "echo BUILD_OK",
        })
        assert result["status"] == "ok"
        assert result["error_count"] == 0

    def test_build_captures_errors(self, tmp_path):
        result = mcp.tool_smart_build({
            "project_path": str(tmp_path),
            "build_cmd": "echo 'main.cpp(10): error C2065: missing' && exit 1",
        })
        assert result["status"] == "build_failed"
        assert result["error_count"] >= 1


class TestSmartTest:
    """Test smart test detection and execution."""

    def test_test_unknown_project(self, tmp_path):
        result = mcp.tool_smart_test({"project_path": str(tmp_path)})
        assert result["status"] == "error"

    def test_test_with_explicit_cmd(self, tmp_path):
        result = mcp.tool_smart_test({
            "project_path": str(tmp_path),
            "test_cmd": "echo '5 passed, 1 failed'",
        })
        assert result["passed"] == 5
        assert result["failed"] == 1

    def test_test_parses_pytest_output(self, tmp_path):
        result = mcp.tool_smart_test({
            "project_path": str(tmp_path),
            "test_cmd": "echo '42 passed, 3 skipped in 5.2s'",
        })
        assert result["passed"] == 42
        assert result["skipped"] == 3
