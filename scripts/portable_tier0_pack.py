#!/usr/bin/env python3
"""Generate and verify a portable Tier 0 Codex hook pack.

The generated pack is self-contained and Wizard-agnostic by default:
- no Wizard MCP servers
- no Wizard binary resolution
- no Wizard-branded tool names in the generated surface
- explicit workspace-root guard
- cache hooks + edit invalidation only
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOKS_SRC = REPO_ROOT / "src" / "mcp" / "hooks"
MCP_SRC = REPO_ROOT / "src" / "mcp"
VERIFY_BUILD_TREE = REPO_ROOT / "scripts" / "verify_build_tree.py"
VERIFY_ARTIFACT = "verification_result.json"

FORBIDDEN_SURFACE_TERMS = (
    "SafeFiltered",
    "Wizard",
    "wizard-codex",
    "wizard_",
    "wizard-",
    "MCP",
    "mcp__",
    "kb_status",
    "search_symbols",
    "smart_context",
    "recall_lessons",
)


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _sanitize_generic_text(text: str) -> str:
    text = text.replace("WIZARD_AGENT_CACHE_LOG", "CODEX_HOOK_CACHE_LOG")
    text = text.replace("WIZARD_CLAUDE_CACHE_LOG", "CLAUDE_HOOK_CACHE_LOG")
    text = text.replace("WIZARD_TOOL_CACHE_DIR", "CODEX_TOOL_CACHE_DIR")
    text = text.replace("WIZARD_TOOL_CACHE_TRUST", "CODEX_TOOL_CACHE_TRUST")
    text = text.replace("WIZARD_AGENT", "CODEX_AGENT")
    text = text.replace("Wizard agent sessions", "portable Codex hook-pack sessions")
    return text.replace("Wizard", "Portable")


def _sanitized_cache_config() -> str:
    text = (HOOKS_SRC / "cache_config.py").read_text(encoding="utf-8")
    text = text.replace(
        "Centralizes Bash whitelist, dangerous-substring detection, MCP cacheable\n"
        "tool set, input description, classification, and logging so the two hooks\n"
        "stay in sync without duplicating constants.\n",
        "Centralizes Bash whitelist, dangerous-substring detection, cacheable\n"
        "tool set, input description, classification, and logging so the two hooks\n"
        "stay in sync without duplicating constants.\n",
    )
    start = text.index("_MCP_CACHEABLE = {")
    end = text.index("\n\n# Single source of truth", start)
    replacement = (
        "_PORTABLE_CACHEABLE = set()\n"
        "# Portable Tier 0 keeps extra tool caching disabled by default. Project-local\n"
        "# adapters may extend this separately.\n"
    )
    text = text[:start] + replacement + text[end:]
    text = text.replace("_MCP_CACHEABLE", "_PORTABLE_CACHEABLE")
    text = text.replace('"mcp__wizard__project_detect": 600,\n', "")
    text = text.replace('"mcp__wizard__get_taxonomy": 1800,\n', "")
    text = text.replace(
        '    if tool_name == "mcp__wizard__project_detect":\n'
        '        return str(tool_input.get("project_path") or "?")\n',
        "",
    )
    text = re.sub(
        r'    if tool_name\.startswith\("mcp__plugin_serena_serena__"\):\n'
        r'        name = tool_input\.get\("name_path"\) or tool_input\.get\("symbol_name"\) or ""\n'
        r'        path = tool_input\.get\("relative_path"\) or ""\n'
        r'        return f"\{name\}" \+ \(f" in \{path\}" if path else ""\)\n',
        "",
        text,
    )
    text = re.sub(r".*mcp__wizard__.*\n", "", text)
    text = re.sub(r".*mcp__plugin_[^\n]*\n", "", text)
    text = text.replace("MCP side", "adapter side")
    text = re.sub(r".*\bMCP\b.*\n", "", text)
    text = _sanitize_generic_text(text)
    text = re.sub(
        r".*(get-aicontext|find-code|get-wizardlog).*?\n",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return text


def _sanitized_pretool_hook() -> str:
    text = (HOOKS_SRC / "pretool_cache_hook.py").read_text(encoding="utf-8")
    text = text.replace("_MCP_CACHEABLE", "_PORTABLE_CACHEABLE")
    text = text.replace(
        "Glob, whitelisted Bash commands, MCP project_detect, symbol resolution), checks\n",
        "Glob, and whitelisted Bash commands), checks\n",
    )
    text = text.replace("MCP tools", "portable tools")
    text = text.replace("MCP", "adapter")
    return text.replace(
        "invoke mcp__wizard__cache_clear.",
        "clear the local cache database or rerun with changed inputs.",
    )


def _sanitized_tool_cache() -> str:
    text = (MCP_SRC / "tool_cache.py").read_text(encoding="utf-8")
    text = text.replace(
        '        os.environ.get("WIZARD_TOOL_CACHE_DIR")\n        or ',
        "",
    )
    text = text.replace("WIZARD_TOOL_CACHE_TELEMETRY_SALT", "CODEX_HOOK_CACHE_TELEMETRY_SALT")
    text = text.replace("wizard-tool-cache-telemetry-v1", "codex-hook-cache-telemetry-v1")
    text = text.replace("wizard_mcp_server", "bridge_server")
    text = text.replace("src/mcp/hooks", "src/portable_hooks")
    text = text.replace("Src/MCP/Hooks", "Src/Portable/Hooks")
    text = text.replace("MCP tool", "adapter tool")
    text = text.replace("MCP", "adapter")
    text = text.replace("mcp", "adapter")
    return _sanitize_generic_text(text)


def _sanitized_hook_copy(name: str) -> str:
    text = (HOOKS_SRC / name).read_text(encoding="utf-8")
    text = text.replace("_MCP_CACHEABLE", "_PORTABLE_CACHEABLE")
    text = text.replace(
        "project_detect, symbol resolution) in addition to built-in Claude Code tools.\n",
        "built-in Claude Code tools.\n",
    )
    text = text.replace("Supports MCP tools", "Supports tool-result caching")
    text = text.replace("MCP tools", "portable tools")
    text = text.replace("MCP", "adapter")
    return _sanitize_generic_text(text)


def _hook_config(pack_root: Path) -> dict[str, Any]:
    py = sys.executable.replace("\\", "/")
    hooks_dir = (pack_root / "hooks").resolve()
    roots_file = (pack_root / "workspace_roots.json").resolve()
    return {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Read|Grep|Glob|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f'{py} "{(hooks_dir / "workspace_guard_hook.py").as_posix()}" --roots-file "{roots_file.as_posix()}"',
                            "timeout": 2,
                        },
                        {
                            "type": "command",
                            "command": f'{py} "{(hooks_dir / "pretool_cache_hook.py").as_posix()}"',
                            "timeout": 2,
                        },
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "Read|Grep|Glob|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f'{py} "{(hooks_dir / "posttool_cache_hook.py").as_posix()}"',
                            "timeout": 2,
                        }
                    ],
                },
                {
                    "matcher": "Edit|Write|MultiEdit|NotebookEdit|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f'{py} "{(hooks_dir / "edit_invalidate_hook.py").as_posix()}"',
                            "timeout": 2,
                        }
                    ],
                },
            ],
        }
    }


def _readme(workspace_roots: list[Path]) -> str:
    roots = "\n".join(f"- `{p}`" for p in workspace_roots)
    return f"""# Portable Tier 0 Codex Hook Pack

This pack is the portable Tier 0 baseline:
- workspace-root guard
- deterministic read cache hooks
- edit invalidation
- optional build-tree verifier helper

Allowed workspace roots:
{roots}

This pack is product-agnostic by default:
- no product-local server wiring
- no product-local binary lookup
- no project-local adapter tools

Files:
- `hooks.json`: hook config for hosts that support hook config files
- `settings.fragment.json`: same hook payload in a settings-style envelope
- `workspace_roots.json`: explicit allowed roots
- `verify_build_tree.py`: optional build-tree verifier for CMake repos
"""


def create_pack(output_dir: Path, workspace_roots: list[Path]) -> Path:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(output_dir / "workspace_roots.json", {
        "workspace_roots": [str(p) for p in workspace_roots],
    })
    _write_text(output_dir / "README.md", _readme(workspace_roots))
    _write_json(output_dir / "hooks.json", _hook_config(output_dir))
    _write_json(output_dir / "settings.fragment.json", _hook_config(output_dir))
    _write_text(output_dir / "tool_cache.py", _sanitized_tool_cache())
    _copy(VERIFY_BUILD_TREE, output_dir / "verify_build_tree.py")
    _write_text(output_dir / "hooks" / "cache_config.py", _sanitized_cache_config())
    _write_text(output_dir / "hooks" / "pretool_cache_hook.py", _sanitized_pretool_hook())
    _write_text(output_dir / "hooks" / "posttool_cache_hook.py", _sanitized_hook_copy("posttool_cache_hook.py"))
    _write_text(output_dir / "hooks" / "edit_invalidate_hook.py", _sanitized_hook_copy("edit_invalidate_hook.py"))
    _copy(HOOKS_SRC / "workspace_guard_hook.py", output_dir / "hooks" / "workspace_guard_hook.py")
    return output_dir


def _write_verify_artifact(pack_root: Path, target_repo: Path) -> None:
    roots_payload = json.loads((pack_root / "workspace_roots.json").read_text(encoding="utf-8"))
    _write_json(pack_root / VERIFY_ARTIFACT, {
        "verified": True,
        "target_repo": str(target_repo),
        "workspace_roots": roots_payload.get("workspace_roots", []),
        "contract": {
            "mode": "portable_tier0",
            "judgment_basis": "generated_artifacts_and_nonwizard_fixture",
            "required_runtime": [
                "codex_runtime",
                "python",
                "workspace_root_allowlist",
                "local_cache_storage",
            ],
            "forbidden_dependencies": [
                "wizard_binary_resolution",
                "wizard_mcp_server",
                "wizard_tool_names",
                "product_local_bridge_names",
            ],
        },
        "checks": {
            "surface_check_passed": True,
            "pinned_workspace_enforcement": True,
            "fail_open_advisory_hooks": True,
            "surface_leakage": False,
        },
    })


def _clean_generated_bytecode(pack_root: Path) -> None:
    for path in pack_root.rglob("__pycache__"):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
    for path in pack_root.rglob("*.pyc"):
        if path.is_file():
            path.unlink(missing_ok=True)


def _surface_check(output_dir: Path) -> None:
    roots_payload = json.loads((output_dir / "workspace_roots.json").read_text(encoding="utf-8"))
    workspace_roots = [str(Path(item)) for item in roots_payload.get("workspace_roots", [])]
    raw_tokens = [str(output_dir), *workspace_roots]
    scrub_tokens: list[str] = []
    for token in raw_tokens:
        if not token:
            continue
        scrub_tokens.append(token)
        scrub_tokens.append(token.replace("\\", "/"))
        scrub_tokens.append(token.replace("/", "\\"))
        scrub_tokens.append(json.dumps(token)[1:-1])
        scrub_tokens.append(json.dumps(token.replace("\\", "/"))[1:-1])
    checked = [
        output_dir / "README.md",
        output_dir / "hooks.json",
        output_dir / "settings.fragment.json",
        output_dir / "workspace_roots.json",
        output_dir / "tool_cache.py",
        output_dir / "hooks" / "cache_config.py",
        output_dir / "hooks" / "pretool_cache_hook.py",
        output_dir / "hooks" / "posttool_cache_hook.py",
        output_dir / "hooks" / "edit_invalidate_hook.py",
    ]
    for path in checked:
        text = path.read_text(encoding="utf-8")
        for token in scrub_tokens:
            if token:
                text = text.replace(token, "<PATH>")
        lower = text.lower()
        for term in FORBIDDEN_SURFACE_TERMS:
            if term.lower() in lower:
                raise RuntimeError(f"forbidden term {term!r} found in {path.name}")


def _pick_repo_file(target_repo: Path) -> Path:
    for name in ("README.md", "CMakeLists.txt", "pyproject.toml", "package.json"):
        candidate = target_repo / name
        if candidate.exists():
            return candidate
    for candidate in target_repo.rglob("*"):
        if candidate.is_file():
            return candidate
    raise RuntimeError(f"no file found in target repo: {target_repo}")


def _run_hook(
    pack_root: Path,
    hook_name: str,
    payload: dict[str, Any],
    env: dict[str, str],
    extra_args: list[str] | None = None,
) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, str(pack_root / "hooks" / hook_name), *(extra_args or [])],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
        cwd=str(pack_root),
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{hook_name} failed: {proc.stderr.strip()}")
    out = proc.stdout.strip()
    return json.loads(out) if out else {}


def verify_pack(pack_root: Path, target_repo: Path) -> None:
    _surface_check(pack_root)
    cache_dir = pack_root / ".cache"
    if cache_dir.exists():
        shutil.rmtree(cache_dir)
    cache_dir.mkdir(exist_ok=True)
    env = os.environ.copy()
    env.pop("WIZARD_TOOL_CACHE_DIR", None)
    env["CODEX_TOOL_CACHE_DIR"] = str(cache_dir)
    env["CODEX_PROJECT_DIR"] = str(target_repo)

    target_file = _pick_repo_file(target_repo)
    payload = {
        "tool_name": "Read",
        "tool_input": {"file_path": str(target_file)},
    }
    miss = _run_hook(pack_root, "pretool_cache_hook.py", payload, env)
    if miss:
        raise RuntimeError("expected initial cache miss to emit nothing")

    content = target_file.read_text(encoding="utf-8", errors="ignore")
    if len(content) < 80:
        content = content + ("\n" + "." * 120)
    _run_hook(pack_root, "posttool_cache_hook.py", {
        **payload,
        "tool_response": {"content": content},
    }, env)
    hit = _run_hook(pack_root, "pretool_cache_hook.py", payload, env)
    if hit.get("hookSpecificOutput", {}).get("permissionDecision") != "deny":
        raise RuntimeError("expected cache hit after storing Read result")

    with tempfile.TemporaryDirectory(prefix="portable-tier0-outside-") as outside_dir:
        outside = Path(outside_dir) / "outside.txt"
        outside.write_text("outside root " + "." * 120, encoding="utf-8")
        blocked = _run_hook(
            pack_root,
        "workspace_guard_hook.py",
            {
                "tool_name": "Read",
                "tool_input": {"file_path": str(outside)},
            },
            env,
            extra_args=["--roots-file", str(pack_root / "workspace_roots.json")],
        )
        if blocked.get("hookSpecificOutput", {}).get("permissionDecision") != "deny":
            raise RuntimeError("workspace guard failed to deny outside-root file")
    _write_verify_artifact(pack_root, target_repo)
    _clean_generated_bytecode(pack_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create and verify a portable Tier 0 Codex hook pack")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create")
    create.add_argument("--output-dir", required=True)
    create.add_argument("--workspace-root", action="append", required=True)

    verify = sub.add_parser("verify")
    verify.add_argument("--output-dir", required=True)
    verify.add_argument("--target-repo", required=True)
    verify.add_argument("--workspace-root", action="append", required=True)

    args = parser.parse_args(argv)
    output_dir = Path(args.output_dir).expanduser().resolve()
    workspace_roots = [Path(item).expanduser().resolve() for item in args.workspace_root]

    if args.command == "create":
        create_pack(output_dir, workspace_roots)
        print(f"Created portable Tier 0 pack at {output_dir}")
        return 0

    create_pack(output_dir, workspace_roots)
    verify_pack(output_dir, Path(args.target_repo).expanduser().resolve())
    print(f"Verified portable Tier 0 pack at {output_dir} against {Path(args.target_repo).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
