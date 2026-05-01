import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GEMINI_HEADLESS = ROOT / "src" / "team_app" / "gemini_headless.py"


def load_gemini_headless():
    spec = importlib.util.spec_from_file_location("gemini_headless", GEMINI_HEADLESS)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_resolve_cli_parts_prefers_npm_bundle_over_path_shim(tmp_path, monkeypatch):
    module = load_gemini_headless()

    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    shim = shim_dir / "gemini.cmd"
    shim.write_text("@echo off\npython wrapper.py %*\n", encoding="utf-8")

    appdata = tmp_path / "appdata"
    bundle = appdata / "npm" / "node_modules" / "@google" / "gemini-cli" / "bundle" / "gemini.js"
    bundle.parent.mkdir(parents=True)
    bundle.write_text("console.log('gemini')\n", encoding="utf-8")
    npm_cmd = appdata / "npm" / "gemini.cmd"
    npm_cmd.write_text("@echo off\nnode bundle.js %*\n", encoding="utf-8")

    monkeypatch.setenv("PATH", str(shim_dir))
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", "")
    monkeypatch.setattr(module.shutil, "which", lambda name: str(shim) if name == "gemini" else None)

    resolved = module.resolve_cli_parts(["gemini", "--extra"])

    assert str(bundle) in resolved
    assert str(shim) not in resolved
    assert resolved[-1] == "--extra"
