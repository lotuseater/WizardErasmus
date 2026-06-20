import json,re,os
from pathlib import Path
DATA=Path(r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\data\graphify_improve_2026_06_19")
rows=[]
for line in (DATA/"03_evalset.jsonl").read_text(encoding="utf-8").splitlines():
    line=line.strip()
    if line:
        try: rows.append(json.loads(line))
        except: pass
def norm(p): return p.replace("\\","/").lower().rstrip("/")
def basename(p): return norm(p).split("/")[-1]
def match(pred,need):
    pn=norm(pred);nn=norm(need)
    return pn==nn or pn.endswith("/"+nn) or basename(pn)==basename(nn)

INTENT={
 "bld":   ["build","rebuild","compile","cmake","ctest","msbuild"],
 "deploy":["deploy","release","publish","ship","rollout","staging"],
 "test":  ["test","tests","ctest","pytest","verify","gate","parity"],
 "schema":["schema","migrat","migration","alembic","ddl","seed"],
 "lint":  ["lint","format","fmt","clippy","ruff","prettier"],
 "ver":   ["bump","version","tag","changelog","semver"],
 "run":   ["run","launch","execute","start","invoke"],
}
INTENT_HINT={
 "bld":["build","compile","ctest","cmake","make"],
 "deploy":["deploy","release","publish","ship"],
 "test":["test","verify","gate","parity","spec","check","ctest"],
 "schema":["schema","migrat","migrate","seed"],
 "lint":["lint","format","fmt","clippy"],
 "ver":["bump","version","tag","release"],
 "run":["run","launch","start","exec"],
}
TOOL_NAME_RE=re.compile(r"(^|/)(justfile|makefile|gnumakefile|dockerfile|taskfile\.ya?ml|noxfile\.py|tox\.ini)$",re.I)
TOOL_EXT_RE=re.compile(r"\.(ps1|bat|cmd|sh|mk)$",re.I)
MANIFEST_RE=re.compile(r"(^|/)(package\.json|cargo\.toml|pyproject\.toml|composer\.json|build\.gradle|pom\.xml)$",re.I)
# noise to EXCLUDE from tool routing
NOISE_RE=re.compile(r"(cmake-build|/cmakefiles/|\.cmake$|cmake_install|ctestscript|check_cache|/_deps/|/vendor/|node_modules|\.git/|/target/|/dist/|/out/|\.exec\.launch\.ps1$|bg-\d{8}-\d{6}\.ps1$)",re.I)
# directories that are canonical tool roots (higher priority)
def tier(rel):
    r=norm(rel); b=basename(r)
    if TOOL_NAME_RE.search("/"+b) or MANIFEST_RE.search("/"+b): return 0  # canonical manifest/recipe
    seg=r.split("/")
    topdirs={"scripts","tools","bin"}
    if seg[0] in topdirs or (len(seg)>=2 and seg[0] in {".codex",".github"} and any(s in topdirs for s in seg)): return 1
    if any(s in topdirs for s in seg[:-1]): return 2
    if r.count("/")==0: return 1  # root-level script
    return 3

def detect(prompt):
    pl=prompt.lower(); return [k for k,kws in INTENT.items() if any(re.search(r"\b"+re.escape(w)+r"\b",pl) for w in kws)]

def tool_surfaces(root):
    root=Path(root); out=[]
    if not root.is_dir(): return out
    for dp,dirs,files in os.walk(root):
        rel=os.path.relpath(dp,root).replace("\\","/")
        depth=0 if rel=="." else rel.count("/")+1
        dirs[:]=[d for d in dirs if d not in {".git","node_modules","target","build","dist","out","venv",".venv","coverage","_deps"} and not d.startswith("cmake-build") and d.lower()!="cmakefiles"]
        if depth>4: dirs[:]=[]
        for f in files:
            r=(rel+"/"+f) if rel!="." else f
            r=r.replace("\\","/")
            if NOISE_RE.search("/"+r): continue
            if TOOL_NAME_RE.search("/"+f) or TOOL_EXT_RE.search(f) or MANIFEST_RE.search("/"+f):
                try: mt=os.path.getmtime(os.path.join(dp,f))
                except OSError: mt=0
                out.append((r,mt))
        if len(out)>6000: break
    return out

cwd_cache={}; recovered=already=total=0; det=[]
for r in rows:
    prompt=r.get("prompt","");need=r.get("needed_files",[]);cwd=r.get("cwd","")
    intents=detect(prompt)
    if not intents: continue
    need_tool=[n for n in need if (TOOL_NAME_RE.search("/"+basename(n)) or TOOL_EXT_RE.search(basename(n)) or MANIFEST_RE.search("/"+basename(n))) and not NOISE_RE.search("/"+norm(n))]
    if not need_tool: continue
    total+=1
    if cwd not in cwd_cache: cwd_cache[cwd]=tool_surfaces(cwd)
    surf=cwd_cache[cwd]
    hints=set()
    for it in intents: hints.update(INTENT_HINT.get(it,[]))
    mts=[m for _,m in surf] or [0]; mx=max(mts) or 1
    def score(item):
        rel,mt=item; b=basename(rel); sc=0.0
        for h in hints:
            if h in b: sc+=3
            elif h in norm(rel): sc+=0.5
        sc -= tier(rel)*1.5            # prefer canonical roots
        sc += (mt/mx)*1.0 if mt else 0 # recency tiebreak
        return sc
    ranked=sorted(surf,key=lambda it:(-score(it),len(it[0])))
    routed=[rel for rel,_ in ranked][:8]
    cur=r.get("predicted_paths",[]) or []
    cur_hit=any(any(match(p,nt) for p in cur) for nt in need_tool)
    routed_hit=any(any(match(s,nt) for s in routed) for nt in need_tool)
    if cur_hit: already+=1
    elif routed_hit: recovered+=1
    det.append((cur_hit,routed_hit,need_tool,routed[:5],sorted(intents)))
print("Refined routing: routable=",total," already=",already," RECOVERED=",recovered," missed=",total-already-recovered)
print("="*70)
for cur,rt,nt,ro,its in det:
    flag="ALREADY" if cur else ("RECOVERED" if rt else "MISS")
    print("["+flag+"] "+",".join(its)+" need="+str([basename(x) for x in nt]))
    if not cur: print("          routed="+str([basename(x) for x in ro]))
