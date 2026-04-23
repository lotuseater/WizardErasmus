from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any


PATCH_OLD_TEXT = b"Never update memories. You can only read them."
PATCH_NEW_TEXT = b"May update memories. You can also write them. "

if len(PATCH_OLD_TEXT) != len(PATCH_NEW_TEXT):
    raise RuntimeError("memory patch must stay same-length")


HOME = Path.home()
DEFAULT_PATCH_ROOT = HOME / ".codex" / "patched-bin"
DEFAULT_BACKUP_ROOT = HOME / ".codex" / "binary-backups"
DEFAULT_SHIM_PATH = HOME / ".dotnet" / "tools" / "codex.cmd"
DEFAULT_WRAPPER_ENV_PATH = HOME / ".codex" / "system-wrapper" / "system.codex-wrapper.env.json"


def _hash_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _count_occurrences(blob: bytes, needle: bytes) -> int:
    return blob.count(needle)


def _detect_source_binary() -> Path:
    try:
        import codex_cli_wrapper

        candidate = codex_cli_wrapper._search_editor_extension_binary()
        if candidate is not None:
            name = candidate.name.lower()
            normalized = str(candidate).replace("\\", "/").lower()
            if os.name == "nt" and (name != "codex.exe" or "windows-" not in normalized):
                extension_root = candidate.parent.parent.parent if candidate.parent.parent.parent.exists() else candidate.parent
                windows_candidates = sorted(
                    extension_root.rglob("codex.exe"),
                    key=lambda item: item.stat().st_mtime,
                    reverse=True,
                )
                for item in windows_candidates:
                    if "windows-" in str(item).replace("\\", "/").lower():
                        return item.resolve()
            return candidate.resolve()
    except Exception:
        pass
    raise FileNotFoundError(
        "could not auto-detect the stock Codex executable; pass --source-binary explicitly"
    )


def _default_patched_binary_path(source_binary: Path, patch_root: Path) -> Path:
    parts = list(source_binary.parts)
    if "extensions" in parts:
        idx = parts.index("extensions")
        relative = Path(*parts[idx + 1 :])
    else:
        relative = Path(source_binary.name)
    return patch_root / relative


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _write_patch_diff(
    *,
    path: Path,
    source: Path,
    patched: Path,
    old_offset: int,
    source_hash: str,
    patched_hash: str,
) -> None:
    body = "\n".join(
        [
            "# Codex memory-write binary patch",
            f"source_binary: {source}",
            f"patched_binary: {patched}",
            f"source_sha256: {source_hash}",
            f"patched_sha256: {patched_hash}",
            f"offset_decimal: {old_offset}",
            f"offset_hex: 0x{old_offset:x}",
            "",
            "--- old",
            PATCH_OLD_TEXT.decode("ascii"),
            "+++ new",
            PATCH_NEW_TEXT.decode("ascii"),
            "",
        ]
    )
    path.write_text(body, encoding="utf-8")


def prepare_memory_write_patch(
    source_binary: str | None = None,
    patch_root: str | None = None,
    backup_root: str | None = None,
    patched_binary: str | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    source = Path(source_binary).expanduser().resolve() if source_binary else _detect_source_binary()
    patch_root_path = Path(patch_root).expanduser().resolve() if patch_root else DEFAULT_PATCH_ROOT
    backup_root_path = Path(backup_root).expanduser().resolve() if backup_root else DEFAULT_BACKUP_ROOT / f"{_timestamp()}-memory-write"
    patched_path = Path(patched_binary).expanduser().resolve() if patched_binary else _default_patched_binary_path(source, patch_root_path)

    blob = source.read_bytes()
    old_count = _count_occurrences(blob, PATCH_OLD_TEXT)
    new_count = _count_occurrences(blob, PATCH_NEW_TEXT)
    result: dict[str, Any] = {
        "source_binary": str(source),
        "patched_binary": str(patched_path),
        "backup_root": str(backup_root_path),
        "old_text_occurrences": old_count,
        "new_text_occurrences": new_count,
        "same_length": len(PATCH_OLD_TEXT) == len(PATCH_NEW_TEXT),
        "source_hash": _hash_file(source),
        "applied": False,
    }
    if not apply:
        return result
    if old_count != 1 or new_count != 0:
        raise RuntimeError(
            f"refusing to patch {source}: expected old_text_occurrences=1 and new_text_occurrences=0, "
            f"got {old_count} / {new_count}"
        )

    backup_root_path.mkdir(parents=True, exist_ok=True)
    source_backup = backup_root_path / source.name
    _copy_file(source, source_backup)
    _copy_file(source, patched_path)
    old_offset = blob.find(PATCH_OLD_TEXT)
    patched_blob = patched_path.read_bytes().replace(PATCH_OLD_TEXT, PATCH_NEW_TEXT, 1)
    patched_path.write_bytes(patched_blob)
    patched_hash = _hash_file(patched_path)
    diff_path = backup_root_path / "patch.diff.txt"
    _write_patch_diff(
        path=diff_path,
        source=source,
        patched=patched_path,
        old_offset=old_offset,
        source_hash=result["source_hash"],
        patched_hash=patched_hash,
    )

    manifest_path = backup_root_path / "patch_manifest.json"
    manifest = {
        **result,
        "patched_hash": patched_hash,
        "source_backup": str(source_backup),
        "patch_diff": str(diff_path),
        "patch_offset_decimal": old_offset,
        "patch_offset_hex": f"0x{old_offset:x}",
        "applied_at": datetime.now().isoformat(),
        "patch_old_text": PATCH_OLD_TEXT.decode("ascii"),
        "patch_new_text": PATCH_NEW_TEXT.decode("ascii"),
        "applied": True,
    }
    _write_json(manifest_path, manifest)
    return manifest


def verify_patched_binary(binary_path: str, prompt: str = "") -> dict[str, Any]:
    binary = Path(binary_path).expanduser().resolve()
    version = subprocess.run(
        [str(binary), "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    result: dict[str, Any] = {
        "binary_path": str(binary),
        "version_returncode": version.returncode,
        "version_stdout": version.stdout.strip(),
        "version_stderr": version.stderr.strip(),
    }
    if prompt:
        prompt_run = subprocess.run(
            [str(binary), "exec", "-"],
            input=prompt,
            capture_output=True,
            text=True,
            check=False,
        )
        result.update({
            "prompt_returncode": prompt_run.returncode,
            "prompt_stdout": prompt_run.stdout.strip(),
            "prompt_stderr": prompt_run.stderr.strip(),
        })
    return result


def _replace_cmd_assignment(content: str, variable: str, new_value: str) -> tuple[str, str]:
    pattern = re.compile(
        rf'(?im)^(?P<prefix>\s*set\s+"?{re.escape(variable)}"?=)(?P<value>[^"\r\n]+|[^\r\n]*?)("?)\s*$'
    )
    match = pattern.search(content)
    if not match:
        raise RuntimeError(f"could not find {variable} assignment in shim")
    old_value = match.group("value").strip().strip('"')
    replacement = lambda matched: f'{matched.group("prefix")}{new_value}"'
    updated = pattern.sub(replacement, content, count=1)
    return updated, old_value


def activate_memory_write_patch(
    patched_binary: str,
    shim_path: str | None = None,
    wrapper_env_path: str | None = None,
    backup_root: str | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    patched = Path(patched_binary).expanduser().resolve()
    shim = Path(shim_path).expanduser().resolve() if shim_path else DEFAULT_SHIM_PATH
    wrapper_env = Path(wrapper_env_path).expanduser().resolve() if wrapper_env_path else DEFAULT_WRAPPER_ENV_PATH
    backup_root_path = Path(backup_root).expanduser().resolve() if backup_root else DEFAULT_BACKUP_ROOT / f"{_timestamp()}-memory-write-activate"

    result: dict[str, Any] = {
        "patched_binary": str(patched),
        "shim_path": str(shim),
        "wrapper_env_path": str(wrapper_env),
        "backup_root": str(backup_root_path),
    }
    if not apply:
        return result

    backup_root_path.mkdir(parents=True, exist_ok=True)
    if shim.exists():
        shim_backup = backup_root_path / "codex.cmd.bak"
        _copy_file(shim, shim_backup)
        shim_text = shim.read_text(encoding="utf-8")
        updated_shim, old_real_codex = _replace_cmd_assignment(shim_text, "REAL_CODEX", str(patched))
        shim.write_text(updated_shim, encoding="utf-8")
        result["old_real_codex"] = old_real_codex
        result["shim_backup"] = str(shim_backup)

    if wrapper_env.exists():
        wrapper_backup = backup_root_path / "system.codex-wrapper.env.json.bak"
        _copy_file(wrapper_env, wrapper_backup)
        payload = _load_json(wrapper_env)
        old_wrapper_real = str(payload.get("WIZARD_CODEX_REAL_EXE", ""))
        payload["WIZARD_CODEX_REAL_EXE"] = str(patched)
        _write_json(wrapper_env, payload)
        result["old_wrapper_real_exe"] = old_wrapper_real
        result["wrapper_backup"] = str(wrapper_backup)

    manifest_path = backup_root_path / "activation_manifest.json"
    manifest = {
        **result,
        "applied_at": datetime.now().isoformat(),
    }
    _write_json(manifest_path, manifest)
    return manifest


def inspect_memory_write_patch(
    patched_binary: str | None = None,
    shim_path: str | None = None,
    wrapper_env_path: str | None = None,
) -> dict[str, Any]:
    shim = Path(shim_path).expanduser().resolve() if shim_path else DEFAULT_SHIM_PATH
    wrapper_env = Path(wrapper_env_path).expanduser().resolve() if wrapper_env_path else DEFAULT_WRAPPER_ENV_PATH
    patched = Path(patched_binary).expanduser().resolve() if patched_binary else None

    report: dict[str, Any] = {
        "shim_path": str(shim),
        "shim_exists": shim.exists(),
        "wrapper_env_path": str(wrapper_env),
        "wrapper_env_exists": wrapper_env.exists(),
    }
    if shim.exists():
        text = shim.read_text(encoding="utf-8")
        match = re.search(r'(?im)^\s*set\s+"?REAL_CODEX"?=(?P<value>[^\r\n]+)\s*$', text)
        if match:
            report["shim_real_codex"] = match.group("value").strip().strip('"')
    if wrapper_env.exists():
        payload = _load_json(wrapper_env)
        report["wrapper_real_codex"] = payload.get("WIZARD_CODEX_REAL_EXE", "")
    if patched and patched.exists():
        blob = patched.read_bytes()
        report["patched_binary"] = str(patched)
        report["patched_hash"] = _hash_file(patched)
        report["patched_old_text_occurrences"] = _count_occurrences(blob, PATCH_OLD_TEXT)
        report["patched_new_text_occurrences"] = _count_occurrences(blob, PATCH_NEW_TEXT)
    return report


def rollback_memory_write_patch(manifest_path: str) -> dict[str, Any]:
    manifest = _load_json(Path(manifest_path).expanduser().resolve())
    result = {"manifest_path": manifest_path}
    shim_backup = manifest.get("shim_backup")
    if shim_backup:
        backup = Path(str(shim_backup)).expanduser().resolve()
        shim = Path(str(manifest["shim_path"])).expanduser().resolve()
        _copy_file(backup, shim)
        result["shim_restored"] = str(shim)
    wrapper_backup = manifest.get("wrapper_backup")
    if wrapper_backup:
        backup = Path(str(wrapper_backup)).expanduser().resolve()
        wrapper = Path(str(manifest["wrapper_env_path"])).expanduser().resolve()
        _copy_file(backup, wrapper)
        result["wrapper_env_restored"] = str(wrapper)
    return result
