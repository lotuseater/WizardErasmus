"""Tests for the Bash mutation parser inside edit_invalidate_hook.

The parser turns a Bash command string into:
    (paths: list[str], scope: "none" | "tree" | "all")

Exercises each mutator family (redirect / tee / sed -i / formatters /
mv|cp|rm|touch|chmod / git-state / package managers) plus edge cases
where we explicitly want "don't touch the cache" (reads, quoted '>'
inside python -c, etc.).
"""

from __future__ import annotations

import sys
from pathlib import Path

_HOOKS = Path(__file__).resolve().parent / "hooks"
sys.path.insert(0, str(_HOOKS))

import edit_invalidate_hook as H  # noqa: E402


# ---------- redirect ---------------------------------------------------------

def test_redirect_single_greater_than():
    paths, scope = H._bash_mutation_scope("echo hello > out.txt")
    assert "out.txt" in paths
    assert scope == "tree"


def test_redirect_append():
    paths, scope = H._bash_mutation_scope("echo x >> log.txt")
    assert "log.txt" in paths
    assert scope == "tree"


def test_redirect_ignores_stderr_merge():
    # `2>&1` must not be parsed as a path target (it's a dup-FD, not a file).
    paths, _ = H._bash_mutation_scope("run 2>&1")
    assert "&1" not in paths
    assert "1" not in paths


def test_redirect_ignores_dev_null():
    paths, scope = H._bash_mutation_scope("cmd > /dev/null")
    assert paths == []
    assert scope == "none"


def test_redirect_ignores_nul_windows():
    paths, scope = H._bash_mutation_scope("cmd > NUL")
    assert paths == []
    assert scope == "none"


def test_tee_capture():
    paths, scope = H._bash_mutation_scope("build | tee build.log")
    assert "build.log" in paths
    assert scope == "tree"


def test_tee_append_capture():
    paths, scope = H._bash_mutation_scope("build | tee -a build.log")
    assert "build.log" in paths


# ---------- sed -i ----------------------------------------------------------

def test_sed_inplace_single_file():
    paths, scope = H._bash_mutation_scope("sed -i 's/foo/bar/' config.json")
    assert "config.json" in paths
    assert scope == "tree"


def test_sed_inplace_multi_file():
    paths, _ = H._bash_mutation_scope("sed -i 's/a/b/' one.py two.py")
    assert "one.py" in paths and "two.py" in paths


def test_sed_inplace_with_suffix():
    paths, _ = H._bash_mutation_scope("sed -i.bak 's/a/b/' notes.md")
    assert "notes.md" in paths


def test_sed_without_inplace_is_readonly():
    paths, scope = H._bash_mutation_scope("sed 's/a/b/' notes.md")
    assert paths == []
    assert scope == "none"


# ---------- formatters ------------------------------------------------------

def test_black_formatter():
    paths, scope = H._bash_mutation_scope("black src/foo.py")
    assert "src/foo.py" in paths
    assert scope == "tree"


def test_ruff_fix():
    paths, _ = H._bash_mutation_scope("ruff check --fix src/x.py")
    assert "src/x.py" in paths


def test_prettier_write():
    paths, _ = H._bash_mutation_scope("prettier --write index.ts")
    assert "index.ts" in paths


def test_clang_format_inplace():
    paths, _ = H._bash_mutation_scope("clang-format -i src/a.cpp src/b.cpp")
    assert "src/a.cpp" in paths and "src/b.cpp" in paths


def test_rustfmt():
    paths, _ = H._bash_mutation_scope("rustfmt src/lib.rs")
    assert "src/lib.rs" in paths


# ---------- file-op commands ------------------------------------------------

def test_rm_single():
    paths, scope = H._bash_mutation_scope("rm stale.log")
    assert "stale.log" in paths
    assert scope == "tree"


def test_mv_captures_both_endpoints():
    paths, _ = H._bash_mutation_scope("mv old.py new.py")
    assert "old.py" in paths and "new.py" in paths


def test_cp_captures_both_endpoints():
    paths, _ = H._bash_mutation_scope("cp template.json project.json")
    assert "template.json" in paths and "project.json" in paths


def test_touch_creates_or_stamps():
    paths, _ = H._bash_mutation_scope("touch marker.txt")
    assert "marker.txt" in paths


def test_chmod_keeps_only_files():
    # first positional is the mode spec; rest are files.
    paths, _ = H._bash_mutation_scope("chmod 755 script.sh run.py")
    assert "script.sh" in paths and "run.py" in paths
    assert "755" not in paths


# ---------- git state changers (scope = "all") ------------------------------

def test_git_checkout_is_full_purge():
    paths, scope = H._bash_mutation_scope("git checkout main")
    assert scope == "all"


def test_git_pull_is_full_purge():
    paths, scope = H._bash_mutation_scope("git pull origin main")
    assert scope == "all"


def test_git_reset_hard_is_full_purge():
    _, scope = H._bash_mutation_scope("git reset --hard HEAD~1")
    assert scope == "all"


def test_git_stash_pop_is_full_purge():
    _, scope = H._bash_mutation_scope("git stash pop")
    assert scope == "all"


def test_git_restore_is_full_purge():
    _, scope = H._bash_mutation_scope("git restore src/foo.py")
    assert scope == "all"


def test_git_status_is_readonly():
    paths, scope = H._bash_mutation_scope("git status")
    assert scope == "none"
    assert paths == []


def test_git_log_is_readonly():
    _, scope = H._bash_mutation_scope("git log --oneline -n 10")
    assert scope == "none"


def test_git_diff_is_readonly():
    _, scope = H._bash_mutation_scope("git diff HEAD")
    assert scope == "none"


# ---------- package managers (scope = "tree") -------------------------------

def test_pip_install_is_tree_purge():
    _, scope = H._bash_mutation_scope("pip install numpy")
    assert scope == "tree"


def test_npm_install_is_tree_purge():
    _, scope = H._bash_mutation_scope("npm install")
    assert scope == "tree"


def test_cargo_update_is_tree_purge():
    _, scope = H._bash_mutation_scope("cargo update")
    assert scope == "tree"


def test_cmake_build_is_tree_purge():
    _, scope = H._bash_mutation_scope("cmake --build build")
    assert scope == "tree"


# ---------- read-only commands (must stay scope="none") ---------------------

def test_ls_is_readonly():
    _, scope = H._bash_mutation_scope("ls -la")
    assert scope == "none"


def test_cat_is_readonly():
    _, scope = H._bash_mutation_scope("cat settings.json")
    assert scope == "none"


def test_pwd_is_readonly():
    _, scope = H._bash_mutation_scope("pwd")
    assert scope == "none"


def test_empty_command_is_none():
    _, scope = H._bash_mutation_scope("")
    assert scope == "none"


def test_whitespace_only_is_none():
    _, scope = H._bash_mutation_scope("   ")
    assert scope == "none"


# ---------- edge cases ------------------------------------------------------

def test_redirect_in_piped_sequence():
    # multi-stage: last stage writes a file.
    paths, scope = H._bash_mutation_scope("cat a | sort > sorted.txt")
    assert "sorted.txt" in paths
    assert scope == "tree"


def test_combined_sed_and_redirect():
    paths, _ = H._bash_mutation_scope(
        "sed -i 's/a/b/' conf.json && echo done > build.log"
    )
    assert "conf.json" in paths
    assert "build.log" in paths


def test_dedup_paths():
    paths, _ = H._bash_mutation_scope("touch x.txt && rm x.txt")
    assert paths.count("x.txt") == 1


def test_unparseable_command_does_not_crash():
    # Unbalanced quotes — must not raise.
    paths, scope = H._bash_mutation_scope("echo 'unterminated > file")
    # Either parse succeeds (scope=tree) or is none; must not raise.
    assert scope in ("none", "tree")


# ---------- pwsh / PowerShell mutators (Codex shell_command shape) -----------

def test_pwsh_set_content_extracts_path_not_value():
    # Set-Content: pos0=Path, pos1=Value (the content body) — must NOT leak.
    paths, scope = H._bash_mutation_scope(
        "Set-Content foo.txt 'hello world, do not cache me'"
    )
    assert "foo.txt" in paths
    assert "hello world, do not cache me" not in paths
    assert scope == "tree"


def test_pwsh_add_content_named_path():
    paths, scope = H._bash_mutation_scope(
        "Add-Content -Path notes.md -Value 'line'"
    )
    assert "notes.md" in paths
    assert "line" not in paths
    assert scope == "tree"


def test_pwsh_out_file_single_path():
    paths, scope = H._bash_mutation_scope("Out-File -FilePath build.log -Append")
    assert "build.log" in paths
    assert scope == "tree"


def test_pwsh_remove_item_force_recurse():
    paths, scope = H._bash_mutation_scope("Remove-Item -Path build -Recurse -Force")
    assert "build" in paths
    assert scope == "tree"


def test_pwsh_copy_item_captures_both_endpoints():
    paths, scope = H._bash_mutation_scope("Copy-Item a.txt b.txt -Force")
    assert "a.txt" in paths
    assert "b.txt" in paths
    assert scope == "tree"


def test_pwsh_move_item_named_destination():
    paths, scope = H._bash_mutation_scope(
        "Move-Item -Path old.py -Destination new.py"
    )
    assert "old.py" in paths
    assert "new.py" in paths
    assert scope == "tree"


def test_pwsh_wrapper_unwraps_inner():
    # `pwsh -Command "<inner>"` — outer wrapper isn't a mutator; inner is.
    paths, scope = H._bash_mutation_scope(
        "pwsh -Command \"Set-Content inner.txt 'body'\""
    )
    assert "inner.txt" in paths
    assert "body" not in paths
    assert scope == "tree"


def test_pwsh_windows_backslash_path_preserved():
    # Regression: shlex posix=True used to eat backslashes, collapsing
    # "C:\Users\Oleh\file.txt" into "C:UsersOlehfile.txt". The tokenizer
    # must now keep the path intact.
    win_path = r"C:\Users\Oleh\proj\src\main.cpp"
    paths, scope = H._bash_mutation_scope(f"Remove-Item -Path {win_path}")
    assert win_path in paths, f"expected {win_path}, got {paths}"
    assert scope == "tree"


def test_read_tool_not_a_mutation():
    # The parser is never called for Read, but guard against accidental call
    # with an empty command.
    paths, scope = H._bash_mutation_scope("")
    assert scope == "none"


# ---------- end-to-end: Edit/Write path still works --------------------------

def test_target_paths_edit():
    p = H._target_paths("Edit", {"file_path": "/a/b/c.py"})
    assert p == ["/a/b/c.py"]


def test_target_paths_multiedit_dedupes():
    p = H._target_paths("MultiEdit", {
        "file_path": "/a/b/c.py",
        "edits": [{"file_path": "/a/b/c.py"}, {"file_path": "/a/b/d.py"}],
    })
    assert p == ["/a/b/c.py", "/a/b/d.py"]


def test_target_paths_notebook():
    p = H._target_paths("NotebookEdit", {"notebook_path": "/nb.ipynb"})
    assert p == ["/nb.ipynb"]


# ---------- integration: hook purges cache on Bash mutation -----------------

def test_bash_invalidates_path_in_real_cache(tmp_path, monkeypatch):
    """Smoke: driving main() via a PostToolUse Bash event purges the cached
    Read entry for a file the Bash command redirected to."""
    import json
    import io
    import importlib

    monkeypatch.setenv("WIZARD_TOOL_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    # Re-import tool_cache with the fresh env.
    import tool_cache as tc
    importlib.reload(tc)
    importlib.reload(H)

    target = tmp_path / "file.txt"
    target.write_text("original")

    key = tc.canonical_key("Read", {"file_path": str(target)})
    tc.put(
        key=key,
        tool_name="Read",
        canonical_input=json.dumps({"file_path": str(target)}, sort_keys=True),
        output_text="original",
        file_deps=[str(target)],
        project_dir=str(tmp_path),
    )
    assert tc.get(key) is not None, "cache should hold the entry"

    evt = {
        "tool_name": "Bash",
        "tool_input": {"command": f"echo overwrite > {target}"},
        "tool_response": {"output": ""},
    }
    # Feed event on stdin and call main()
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(evt)))
    H.main()

    # Path-specific invalidation should have removed the entry.
    assert tc.get(key) is None, "cache should be purged after Bash redirect"


def test_git_checkout_purges_read_entries(tmp_path, monkeypatch):
    """git checkout (scope=all) purges Read entries even when we didn't
    parse any path out of the command."""
    import json
    import io
    import importlib

    monkeypatch.setenv("WIZARD_TOOL_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    import tool_cache as tc
    importlib.reload(tc)
    importlib.reload(H)

    target = tmp_path / "file.txt"
    target.write_text("v1")

    key = tc.canonical_key("Read", {"file_path": str(target)})
    tc.put(
        key=key,
        tool_name="Read",
        canonical_input=json.dumps({"file_path": str(target)}, sort_keys=True),
        output_text="v1",
        file_deps=[str(target)],
        project_dir=str(tmp_path),
    )

    evt = {
        "tool_name": "Bash",
        "tool_input": {"command": "git checkout main"},
        "tool_response": {"output": ""},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(evt)))
    H.main()

    assert tc.get(key) is None, "git checkout should purge Read entries"


def test_read_bash_does_not_invalidate(tmp_path, monkeypatch):
    """A cat/ls/pwd must not purge the cache."""
    import json
    import io
    import importlib

    monkeypatch.setenv("WIZARD_TOOL_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    import tool_cache as tc
    importlib.reload(tc)
    importlib.reload(H)

    target = tmp_path / "file.txt"
    target.write_text("content")
    key = tc.canonical_key("Read", {"file_path": str(target)})
    tc.put(
        key=key,
        tool_name="Read",
        canonical_input=json.dumps({"file_path": str(target)}, sort_keys=True),
        output_text="content",
        file_deps=[str(target)],
        project_dir=str(tmp_path),
    )

    evt = {
        "tool_name": "Bash",
        "tool_input": {"command": "ls -la"},
        "tool_response": {"output": ""},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(evt)))
    H.main()

    assert tc.get(key) is not None, "read-only Bash must not purge cache"


def test_codex_event_schema_invalidates(tmp_path, monkeypatch):
    """Codex-style event field names should still trigger invalidation."""
    import json
    import io
    import importlib

    monkeypatch.setenv("WIZARD_TOOL_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CODEX_PROJECT_DIR", str(tmp_path))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    import tool_cache as tc
    importlib.reload(tc)
    importlib.reload(H)

    target = tmp_path / "file.txt"
    target.write_text("content")
    key = tc.canonical_key("Read", {"file_path": str(target)})
    tc.put(
        key=key,
        tool_name="Read",
        canonical_input=json.dumps({"file_path": str(target)}, sort_keys=True),
        output_text="content",
        file_deps=[str(target)],
        project_dir=str(tmp_path),
    )
    assert tc.get(key) is not None

    evt = {
        "toolName": "Bash",
        "toolInput": {"command": f"echo x > {target}"},
        "toolResponse": {"output": ""},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(evt)))
    H.main()

    assert tc.get(key) is None, "Codex event schema should invalidate like Claude schema"
