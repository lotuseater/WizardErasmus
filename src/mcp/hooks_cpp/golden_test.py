#!/usr/bin/env python3
"""Golden parity tests: native wizard_hooks.exe vs the original Python hooks.

Compares PARSED JSON output (separator/ascii differences are irrelevant once
Claude parses the object). For hooks that emit nothing and write a file
(wizard_loop_idle), compares the written payload minus volatile keys.

Usage:
    py -3.14 golden_test.py [path\\to\\wizard_hooks.exe]

If the exe path is omitted, searches <repo>\\build for wizard_hooks.exe.
Exit 0 = all parity checks pass.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent          # ...\Wizard_Erasmus
MCP = REPO / "src" / "mcp"


def find_exe(argv: list[str]) -> Path | None:
    if argv:
        p = Path(argv[0])
        return p if p.exists() else None
    cands = list((REPO / "build").rglob("wizard_hooks.exe"))
    return cands[0] if cands else None


def run_py(script: Path, stdin: str, args: list[str]) -> tuple[str, int]:
    p = subprocess.run([sys.executable, str(script), *args],
                       input=stdin.encode("utf-8"),
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return p.stdout.decode("utf-8", "replace"), p.returncode


def run_exe(exe: Path, name: str, stdin: str, args: list[str]) -> tuple[str, int]:
    p = subprocess.run([str(exe), name, *args],
                       input=stdin.encode("utf-8"),
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return p.stdout.decode("utf-8", "replace"), p.returncode


def jeq(a: str, b: str) -> bool:
    """True if both are empty/blank, or parse to equal JSON."""
    a, b = a.strip(), b.strip()
    if not a and not b:
        return True
    try:
        return json.loads(a) == json.loads(b)
    except Exception:
        return a == b


def main() -> int:
    exe = find_exe(sys.argv[1:])
    if not exe:
        print("FAIL: wizard_hooks.exe not found (build it first)")
        return 1
    print(f"exe: {exe}")
    fails = 0

    # --- repomix_route_hint: parsed-JSON stdout parity ---
    cases = [
        ("trigger", json.dumps({"prompt": "please pack the repo and give an overview"})),
        ("silent",  json.dumps({"prompt": "fix the bug in foo.py line 12"})),
        ("slash",   json.dumps({"prompt": "/explore the codebase"})),
        ("empty",   json.dumps({"prompt": ""})),
    ]
    pyf = MCP / "repomix_route_hint_hook.py"
    for label, stdin in cases:
        po, prc = run_py(pyf, stdin, [])
        eo, erc = run_exe(exe, "repomix_route_hint", stdin, [])
        ok = jeq(po, eo)
        print(f"  repomix/{label:8} : {'OK ' if ok else 'DIFF'}  py={po.strip()[:50]!r} exe={eo.strip()[:50]!r}")
        if not ok:
            fails += 1

    # --- wizard_loop_idle: file payload parity (minus timestamp) ---
    pyf = MCP / "wizard_loop_idle_hook.py"
    for event in ("busy", "idle"):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            env_common = {"WIZARD_LOOP_SESSION_ID": "goldensid"}
            # python into d1
            e1 = {**os.environ, **env_common, "WIZARD_LOOP_SIGNAL_DIR": d1}
            subprocess.run([sys.executable, str(pyf), event], env=e1,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            # exe into d2
            e2 = {**os.environ, **env_common, "WIZARD_LOOP_SIGNAL_DIR": d2}
            subprocess.run([str(exe), "wizard_loop_idle", event], env=e2,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            f1, f2 = Path(d1) / f"{event}.json", Path(d2) / f"{event}.json"
            try:
                j1 = json.loads(f1.read_text()); j2 = json.loads(f2.read_text())
                j1.pop("timestamp", None); j2.pop("timestamp", None)
                ok = (j1 == j2)
            except Exception as exc:
                ok = False
                j1 = j2 = f"err:{exc}"
            print(f"  loop_idle/{event:5} : {'OK ' if ok else 'DIFF'}  py={j1} exe={j2}")
            if not ok:
                fails += 1

    print(f"\n{'ALL PASS' if fails == 0 else str(fails) + ' FAILURES'}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
