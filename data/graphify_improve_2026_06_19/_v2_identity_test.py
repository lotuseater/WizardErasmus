"""Identity + smoke test for graphify_scout_hook_v2.py.

(1) IDENTITY  — with WIZARD_GRAPHIFY_SCOUT_V2=0 the v2 module must delegate to
    the live ranker: v2._select_paths(...) outputs and v2._render_pack(...) bytes
    must EXACTLY equal the live hook's, across a sample of real eval prompts.
(2) SMOKE     — with v2 ON, _select_paths_v2 must run without raising and return
    (list[str], EmitMeta) with a valid gate_mode for every prompt.
(3) RENDER    — advisory framing differs from enforce framing; enforce framing is
    byte-identical to the live header.
Run:  py -3.14 _v2_identity_test.py
"""
import importlib.util as ilu
import json
import os
import sys
import time
from pathlib import Path

HOOKS = Path(r"C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/src/mcp/hooks")
DATA = Path(r"C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/data/graphify_improve_2026_06_19")
DG = Path(r"C:/Users/Oleh/Documents/GitHub/DonutGame")
WE = Path(r"C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus")


def load(name, path):
    spec = ilu.spec_from_file_location(name, str(path))
    mod = ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# load both modules fresh
live = load("gs_live", HOOKS / "graphify_scout_hook.py")
v2 = load("gs_v2", HOOKS / "graphify_scout_hook_v2.py")

# sample prompts: a few from the evalset + a couple of hand-picked shapes
prompts = []
ev = DATA / "03_evalset.jsonl"
if ev.is_file():
    rows = [json.loads(l) for l in ev.read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in rows[:25]:
        p = r.get("prompt")
        cwd = r.get("cwd") or str(DG)
        if p:
            prompts.append((cwd, p))
# extra shapes
prompts += [
    (str(DG), "fix the enemy collision scoring and the nameplate rendering"),
    (str(DG), "where is the audio shop hud layout defined"),
    (str(WE), "improve the graphify scout hook configuration and authentication"),
    (str(DG), "rebuild the release and run the tests"),  # routing-intent
]

budget = 8
fails = []
n_identity = 0
n_smoke = 0

# Warm BOTH modules' per-module inventory caches for every unique root up
# front, with a generous deadline. In production each hook fires in a fresh
# process, so within one ranker run the cache state is consistent; the test
# loop reuses long-lived modules, so we must pre-warm or a later call's cold
# walk can get truncated by accumulated wall-clock and falsely diverge.
roots = {Path(c) for c, _ in prompts if Path(c).is_dir()}
for r in roots:
    far = time.monotonic() + 60.0
    live._project_inventory(r, far)
    v2._project_inventory(r, far)

for cwd, prompt in prompts:
    root = Path(cwd)
    if not root.is_dir():
        continue
    boosts = live._DEFAULT_OPERATIONAL_BOOSTS
    # ---- (1) IDENTITY: v2 OFF must equal live ----
    os.environ["WIZARD_GRAPHIFY_SCOUT_V2"] = "0"
    # generous per-call deadlines (caches already warm) so neither ranker's
    # content/mtime pass is truncated mid-loop
    dl1 = time.monotonic() + 30.0
    dl2 = time.monotonic() + 30.0
    live_paths = live._select_paths(root, prompt, budget, dl1, boosts)
    # v2 module, v2 OFF, called through ITS live _select_paths (same code)
    v2off_paths = v2._select_paths(root, prompt, budget, dl2, boosts)
    if live_paths != v2off_paths:
        fails.append(("IDENTITY_PATHS", cwd, prompt[:50], live_paths, v2off_paths))
    else:
        n_identity += 1
    # render identity (enforce default == live)
    if live_paths:
        live_block = live._render_pack(live_paths, cwd)
        v2_block = v2._render_pack(v2off_paths, cwd)  # default gate_mode=enforce
        if live_block != v2_block:
            fails.append(("IDENTITY_RENDER", cwd, prompt[:50], "differ", ""))

    # ---- (2) SMOKE: v2 ON must run + return (list, EmitMeta) ----
    os.environ["WIZARD_GRAPHIFY_SCOUT_V2"] = "1"
    dl3 = time.monotonic() + 30.0
    try:
        res = v2._select_paths_v2(root, prompt, budget, dl3, boosts)
    except Exception as e:
        fails.append(("SMOKE_RAISED", cwd, prompt[:50], repr(e), ""))
        continue
    if not (isinstance(res, tuple) and len(res) == 2):
        fails.append(("SMOKE_SHAPE", cwd, prompt[:50], type(res).__name__, ""))
        continue
    paths_v2, meta = res
    if not isinstance(paths_v2, list):
        fails.append(("SMOKE_PATHS_TYPE", cwd, prompt[:50], type(paths_v2).__name__, ""))
    if not hasattr(meta, "gate_mode") or meta.gate_mode not in ("enforce", "advisory"):
        fails.append(("SMOKE_META", cwd, prompt[:50], getattr(meta, "gate_mode", "?"), ""))
    else:
        n_smoke += 1

# ---- (3) RENDER framing: advisory != enforce, enforce == live ----
sample = ["a/b.js", "c/d.py"]
enforce_block = v2._render_pack(sample, str(DG), gate_mode="enforce")
advisory_block = v2._render_pack(sample, str(DG), gate_mode="advisory")
live_block = live._render_pack(sample, str(DG))
if enforce_block != live_block:
    fails.append(("RENDER_ENFORCE_NEQ_LIVE", "", "", "", ""))
if advisory_block == enforce_block:
    fails.append(("RENDER_ADVISORY_EQ_ENFORCE", "", "", "", ""))
# the per-path lines must be byte-identical between modes (only header differs)
e_lines = [l for l in enforce_block.splitlines() if l.startswith("- ")]
a_lines = [l for l in advisory_block.splitlines() if l.startswith("- ")]
if e_lines != a_lines or e_lines != ["- a/b.js", "- c/d.py"]:
    fails.append(("RENDER_PATHLINES_DIFFER", "", "", str(e_lines), str(a_lines)))

# ---- report ----
print(f"identity-pass prompts: {n_identity}")
print(f"smoke-pass prompts:    {n_smoke}")
print(f"total failures:        {len(fails)}")
for f in fails[:40]:
    print("  FAIL", f[0], "|", f[2], "|", repr(f[3])[:120], "|", repr(f[4])[:120])
print("RESULT:", "PASS" if not fails else "FAIL")
sys.exit(0 if not fails else 1)
