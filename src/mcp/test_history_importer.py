import json
from pathlib import Path

import history_importer


def _write_session(path: Path, entries: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for role, text in entries:
            json.dump({
                "message": {
                    "role": role,
                    "content": [{"type": "text", "text": text}],
                }
            }, handle)
            handle.write("\n")


def test_scan_history_reads_project_and_subagent_logs(tmp_path: Path):
    project_dir = tmp_path / "wizard-project"
    _write_session(
        project_dir / "root.jsonl",
        [("assistant", "Remember that CMake presets must be used for builds.")],
    )
    _write_session(
        project_dir / "subagent" / "worker.jsonl",
        [("assistant", "Lesson learned: define NOMINMAX before Windows.h on MSVC.")],
    )

    candidates, cache_hints = history_importer._scan_history([project_dir], limit=10)

    titles = [candidate["title"].lower() for candidate in candidates]
    session_files = {Path(candidate["session_file"]).name for candidate in candidates}

    assert len(candidates) == 2
    assert any("cmake presets must be used" in title for title in titles)
    assert any("define nominmax before windows.h" in title for title in titles)
    assert session_files == {"root.jsonl", "worker.jsonl"}


def test_scan_history_includes_codex_roots_for_default_projects_dir(tmp_path: Path):
    claude_dir = tmp_path / ".claude" / "projects"
    codex_sessions = tmp_path / ".codex" / "sessions"
    codex_archived = tmp_path / ".codex" / "archived_sessions"
    codex_history = tmp_path / ".codex" / "history.jsonl"

    _write_session(
        claude_dir / "claude.jsonl",
        [("assistant", "Remember that use cmake --preset dev for local builds.")],
    )
    _write_session(
        codex_sessions / "live.jsonl",
        [("assistant", "Lesson learned: run pytest -q before push.")],
    )
    _write_session(
        codex_archived / "arch.jsonl",
        [("assistant", "Note that src/mcp/history_importer.py is edited often.")],
    )
    _write_session(
        codex_history,
        [("assistant", "Remember that src/mcp/history_importer.py and src/mcp/history_importer.py are hot files.")],
    )

    history_importer.DEFAULT_CLAUDE_PROJECTS_DIR = claude_dir
    history_importer.DEFAULT_PROJECTS_DIR = claude_dir
    history_importer.DEFAULT_CODEX_SESSIONS_DIR = codex_sessions
    history_importer.DEFAULT_CODEX_ARCHIVED_SESSIONS_DIR = codex_archived
    history_importer.DEFAULT_CODEX_HISTORY_FILE = codex_history

    candidates, _ = history_importer._scan_history(claude_dir, limit=10)
    session_files = {Path(candidate["session_file"]).name for candidate in candidates}
    assert {"claude.jsonl", "live.jsonl", "arch.jsonl", "history.jsonl"} <= session_files

    result = history_importer.import_history(claude_dir, apply_changes=False, limit=10)
    warm = result.get("cache_warm_candidates", {})
    assert "files" in warm and "tools" in warm
    assert "src/mcp/history_importer.py" in warm["files"]
    assert "rg --files" in warm["tools"]
    assert "get-childitem" in warm["tools"]


def test_scan_history_reads_codex_response_item_and_history_jsonl(tmp_path: Path):
    codex_sessions = tmp_path / "sessions"
    codex_history = tmp_path / "history.jsonl"
    session_file = codex_sessions / "2026" / "04" / "16" / "rollout.jsonl"
    session_file.parent.mkdir(parents=True, exist_ok=True)

    # Codex session-style message event.
    with session_file.open("w", encoding="utf-8") as handle:
        json.dump({
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [
                    {
                        "type": "input_text",
                        "text": "Remember that C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus\\src\\mcp\\tool_cache.py is hot.",
                    }
                ],
            },
        }, handle)
        handle.write("\n")

    # Codex lightweight history entry.
    with codex_history.open("w", encoding="utf-8") as handle:
        json.dump({
            "session_id": "abc",
            "ts": 1,
            "text": "note that git status is useful before every turn",
        }, handle)
        handle.write("\n")

    candidates, cache_hints = history_importer._scan_history([codex_sessions, codex_history], limit=10)
    titles = [candidate["title"].lower() for candidate in candidates]

    assert any("tool_cache.py" in title for title in titles)
    assert any("git status is useful" in title for title in titles)
    assert any(item["path"].endswith("/src/mcp/tool_cache.py") for item in cache_hints["top_read_paths"])
    assert any(item["command"] == "git status" for item in cache_hints["top_bash_commands"])


def test_scan_history_normalizes_ctest_parallel_suffixes(tmp_path: Path):
    session_file = tmp_path / "rollout.jsonl"
    with session_file.open("w", encoding="utf-8") as handle:
        json.dump({
            "message": {
                "role": "assistant",
                "content": [{
                    "type": "text",
                    "text": "Use ctest --test-dir build --output-on-failure 16 then ctest --test-dir build --output-on-failure 24.",
                }],
            }
        }, handle)
        handle.write("\n")

    _, cache_hints = history_importer._scan_history([session_file], limit=5)
    commands = {item["command"]: item["hits"] for item in cache_hints["top_bash_commands"]}
    assert commands.get("ctest --test-dir build --output-on-failure") == 2


def test_scan_history_normalizes_codex_read_command_hints(tmp_path: Path):
    session_file = tmp_path / "codex_ops.jsonl"
    with session_file.open("w", encoding="utf-8") as handle:
        json.dump({
            "message": {
                "role": "assistant",
                "content": [{
                    "type": "text",
                    "text": (
                        "Run rg -n \"cache\" src/mcp/history_importer.py && "
                        "Get-Content -Path src/mcp/history_importer.py -TotalCount 50; "
                        "Get-ChildItem -Recurse -Filter *.py"
                    ),
                }],
            }
        }, handle)
        handle.write("\n")

    _, cache_hints = history_importer._scan_history([session_file], limit=5)
    commands = {item["command"]: item["hits"] for item in cache_hints["top_bash_commands"]}
    assert commands.get("rg -n") == 1
    assert commands.get("get-content -path") == 1
    assert commands.get("get-childitem") == 1


def test_scan_history_normalizes_bare_rg_to_rg_n(tmp_path: Path):
    session_file = tmp_path / "rg_only.jsonl"
    with session_file.open("w", encoding="utf-8") as handle:
        json.dump({
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "Use rg to find symbols quickly."}],
            }
        }, handle)
        handle.write("\n")

    _, cache_hints = history_importer._scan_history([session_file], limit=5)
    commands = {item["command"]: item["hits"] for item in cache_hints["top_bash_commands"]}
    assert commands.get("rg -n") == 1
