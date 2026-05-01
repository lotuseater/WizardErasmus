import importlib
import json
import os
import sqlite3
import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))


def _drop_tool_cache_module():
    tc = sys.modules.get("tool_cache")
    try:
        getattr(getattr(tc, "_LOCAL", None), "conn").close()
    except Exception:
        pass
    sys.modules.pop("tool_cache", None)


def _fresh_tool_cache(monkeypatch, cache_dir: Path):
    _drop_tool_cache_module()
    monkeypatch.setenv("WIZARD_TOOL_CACHE_DIR", str(cache_dir))
    module = importlib.import_module("tool_cache")
    return module


def test_default_cache_dir_reuses_existing_claude_db_for_codex(monkeypatch, tmp_path):
    _drop_tool_cache_module()
    home = tmp_path / "home"
    codex_cache = home / ".codex" / "cache"
    claude_cache = home / ".claude" / "cache"
    codex_cache.mkdir(parents=True)
    claude_cache.mkdir(parents=True)
    with sqlite3.connect(claude_cache / "tool_cache.sqlite") as conn:
        conn.execute("CREATE TABLE project_cache_state(project_dir TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO project_cache_state(project_dir) VALUES ('repo')")

    for name in (
        "WIZARD_TOOL_CACHE_DIR",
        "CODEX_TOOL_CACHE_DIR",
        "CLAUDE_TOOL_CACHE_DIR",
        "CLAUDE_PROJECT_DIR",
        "CLAUDE_SESSION_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CODEX_PROJECT_DIR", str(tmp_path / "GitHub" / "Repo"))

    tool_cache = importlib.import_module("tool_cache")

    assert tool_cache.CACHE_DIR == claude_cache
    assert tool_cache.DB_PATH == claude_cache / "tool_cache.sqlite"


def test_default_cache_dir_ignores_empty_codex_db_when_claude_has_rows(monkeypatch, tmp_path):
    _drop_tool_cache_module()
    home = tmp_path / "home"
    codex_cache = home / ".codex" / "cache"
    claude_cache = home / ".claude" / "cache"
    codex_cache.mkdir(parents=True)
    claude_cache.mkdir(parents=True)

    with sqlite3.connect(codex_cache / "tool_cache.sqlite") as conn:
        conn.execute("CREATE TABLE tool_cache(key TEXT PRIMARY KEY)")
    with sqlite3.connect(claude_cache / "tool_cache.sqlite") as conn:
        conn.execute("CREATE TABLE project_cache_state(project_dir TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO project_cache_state(project_dir) VALUES ('repo')")

    for name in (
        "WIZARD_TOOL_CACHE_DIR",
        "CODEX_TOOL_CACHE_DIR",
        "CLAUDE_TOOL_CACHE_DIR",
        "CLAUDE_PROJECT_DIR",
        "CLAUDE_SESSION_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CODEX_PROJECT_DIR", str(tmp_path / "GitHub" / "Repo"))

    tool_cache = importlib.import_module("tool_cache")

    assert tool_cache.CACHE_DIR == claude_cache


def test_warm_project_context_persists_baseline_and_project_state(monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    tool_cache = _fresh_tool_cache(monkeypatch, cache_dir)
    project = tmp_path / "GitHub" / "ExampleRepo"
    project.mkdir(parents=True)
    (project / ".git").mkdir()
    (project / ".git" / "config").write_text(
        "[remote \"origin\"]\n\turl = https://github.com/example/example.git\n",
        encoding="utf-8",
    )
    (project / "AGENTS.md").write_text("agent rules", encoding="utf-8")
    (project / "README.md").write_text("readme", encoding="utf-8")
    docs = project / "docs"
    docs.mkdir()
    (docs / "repo_navigation_index.md").write_text("navigation", encoding="utf-8")
    src = project / "src"
    src.mkdir()
    (src / "hot.cpp").write_text("hot source", encoding="utf-8")
    data = project / "data"
    data.mkdir()
    (data / "codex_cache_hints.json").write_text(
        json.dumps({
            "warm_files": [
                "src/hot.cpp",
                str(tmp_path / "outside.txt"),
                "missing.cpp",
            ],
        }),
        encoding="utf-8",
    )
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    outside_key = tool_cache.canonical_key("Read", {"file_path": str(outside)})
    tool_cache.put(
        key=outside_key,
        tool_name="Read",
        canonical_input=json.dumps({"file_path": str(outside)}, sort_keys=True),
        output_text="outside",
        project_dir=str(project),
        source_agent="codex",
    )

    first = tool_cache.warm_project_context(
        str(project),
        prompt="study the project",
        source_agent="codex",
    )
    second = tool_cache.warm_project_context(
        str(project),
        prompt="study the project again",
        source_agent="claude",
    )

    assert first["status"] == "ok"
    assert first["first_warm"] is True
    assert first["stored"] >= 4
    for item in first["paths"]:
        Path(item["path"]).resolve().relative_to(project.resolve())
    assert second["status"] == "ok"
    assert second["first_warm"] is False
    assert second["existing"] >= 3

    key = tool_cache.canonical_key("Read", {"file_path": str(project / "AGENTS.md")})
    assert tool_cache.probe(key, tool_name_hint="Read") is not None
    hot_key = tool_cache.canonical_key("Read", {"file_path": str(project / "src" / "hot.cpp")})
    assert tool_cache.probe(hot_key, tool_name_hint="Read") is not None

    projects = tool_cache.project_cache_projects()
    assert projects[0]["display_name"] == "ExampleRepo"
    assert projects[0]["baseline_count"] >= 3
    assert projects[0]["warm_count"] == 2
    assert projects[0]["last_agent"] == "claude"
    assert tool_cache.stats()["project_cache"][0]["display_name"] == "ExampleRepo"


def teardown_module(_module):
    _drop_tool_cache_module()
    os.environ.pop("WIZARD_TOOL_CACHE_DIR", None)
