import json,re,os
from pathlib import Path
DATA=Path(r"C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus\data\graphify_improve_2026_06_19")
rows=[json.loads(l) for l in (DATA/"03_evalset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
def norm(p): return p.replace("\\","/").lower().rstrip("/")
def basename(p): return norm(p).split("/")[-1]
def match(pred,need):
    pn=norm(pred);nn=norm(need)
    return pn==nn or pn.endswith("/"+nn) or basename(pn)==basename(nn)
INTENT_STRONG=re.compile(r"\b(rebuild|redeploy|justfile|makefile|cargo\s+(build|test|run)|npm\s+run|cmake|ctest|msbuild|bump\s+the\s+version|run\s+the\s+(build|tests?|migration|schema|lint)|build\s+(the\s+)?(release|binary|target|crate|firmware)|deploy\s+to|migrat\w*\s+(the\s+)?(schema|db|database))\b",re.I)
INTENT_VERB=re.compile(r"\b(build|rebuild|deploy|compile|publish|release|lint|format|bump|migrat\w*|recompile)\b",re.I)
INTENT_OBJ =re.compile(r"\b(release|build|binary|target|crate|package|version|schema|migration|image|bundle|recipe|pipeline|firmware|suite|tests?)\b",re.I)
ENVELOPE=re.compile(r"<task-notification>|<task-id>",re.I)
def gate_fires(prompt):
    p=prompt.strip()
    if INTENT_STRONG.search(p): return True
    if ENVELOPE.search(p): return False
    if INTENT_VERB.search(p) and INTENT_OBJ.search(p): return True
    head=" ".join(p.split()[:3]).lower()
    if re.match(r"^(build|rebuild|deploy|compile|publish|release|lint|format|bump|run)\b",head): return True
    return False
INTENT_HINT={"build":["build","compile","ctest","cmake","make","release"],"deploy":["deploy","release","publish","ship"],"schema":["schema","migrat","migrate","seed"],"lint":["lint","format","fmt","clippy"],"version":["bump","version","tag","release"]}
def intents_of(p):
    pl=p.lower();out=set()
    for k,kws in {"build":["build","rebuild","compile","cmake","ctest"],"deploy":["deploy","release","publish","ship","staging"],"schema":["schema","migrat"],"lint":["lint","format","clippy","fmt"],"version":["bump","version","tag"]}.items():
        if any(w in pl for w in kws): out.add(k)
    return out
TOOL_NAME_RE=re.compile(r"(^|/)(justfile|makefile|gnumakefile|dockerfile|taskfile\.ya?ml|noxfile\.py|tox\.ini)$",re.I)
TOOL_EXT_RE=re.compile(r"\.(ps1|bat|cmd|sh|mk)$",re.I)
MANIFEST_RE=re.compile(r"(^|/)(package\.json|cargo\.toml|pyproject\.toml)$",re.I)
NOISE_RE=re.compile(r"(cmake-build|/cmakefiles/|\.cmake$|cmake_install|ctestscript|check_cache|/_deps/|/vendor/|node_modules|\.git/|/target/|/dist/|/out/|\.exec\.launch\.ps1$|bg-\d{8}-\d{6}\.ps1$)",re.I)
CANON=re.compile(r"(build-local|build_local|build-all|^build\.|^deploy\.|^release\.|make\.)",re.I)
def tier(rel):
    r=norm(rel);b=basename(r);seg=r.split("/");top={"scripts","tools","bin"}
    if TOOL_NAME_RE.search("/"+b) or MANIFEST_RE.search("/"+b): return 0
    if seg[0] in top or r.count("/")==0: return 1
    if any(s in top for s in seg[:-1]): return 2
    return 3
def surfaces(root):
    root=Path(root);out=[]
    if not root.is_dir(): return out
    for dp,dirs,files in os.walk(root):
        rel=os.path.relpath(dp,root).replace("\\","/");depth=0 if rel=="." else rel.count("/")+1
        dirs[:]=[d for d in dirs if d not in {".git","node_modules","target","build","dist","out","venv",".venv","coverage","_deps"} and not d.startswith("cmake-build") and d.lower()!="cmakefiles"]
        if depth>4: dirs[:]=[]
        for f in files:
            r=((rel+"/"+f) if rel!="." else f).replace("\\","/")
            if NOISE_RE.search("/"+r): continue
            if TOOL_NAME_RE.search("/"+f) or TOOL_EXT_RE.search(f) or MANIFEST_RE.search("/"+f):
                try: mt=os.path.getmtime(os.path.join(dp,f))
                except OSError: mt=0
                out.append((r,mt))
        if len(out)>6000: break
    return out
def route(cwd,prompt,surf,k):
    if not gate_fires(prompt): return []
    its=intents_of(prompt);hints=set()
    for it in its: hints.update(INTENT_HINT.get(it,[]))
    if not hints: hints={"build","run","release"}
    mx=max([m for _,m in surf] or [1]) or 1
    def sc(item):
        rel,mt=item;b=basename(rel);s=0.0
        for h in hints:
            if h in b: s+=3
            elif h in norm(rel): s+=0.5
        if CANON.search(b): s+=4
        s-=tier(rel)*1.5;s+=(mt/mx) if mt else 0
        return s
    ranked=sorted([(sc(it),it[0]) for it in surf],key=lambda x:(-x[0],len(x[1])))
    return [rel for s,rel in ranked if s>0][:k]
cwd_cache={}
def score_rows(rs,getpred):
    P=R=M=H=0.0;n=0
    for r in rs:
        need=[x for x in r.get("needed_files",[]) if x]
        if not need: continue
        n+=1;pred=getpred(r)
        ip=[p for p in pred if any(match(p,nf) for nf in need)];cov=[nf for nf in need if any(match(p,nf) for p in pred)]
        P+=len(ip)/len(pred) if pred else 0;R+=len(cov)/len(need)
        mrr=0
        for i,p in enumerate(pred):
            if any(match(p,nf) for nf in need): mrr=1/(i+1);break
        M+=mrr;H+=1 if ip else 0
    return dict(n=n,prec=round(P/n,4),rec=round(R/n,4),mrr=round(M/n,4),hit=round(H/n,4))

BUDGET=8
def make(strategy):
    fired=[0]
    def f(r):
        cwd=r.get("cwd","")
        if cwd not in cwd_cache: cwd_cache[cwd]=surfaces(cwd)
        cur=list(r.get("predicted_paths",[]) or [])
        routed=route(cwd,r.get("prompt",""),cwd_cache[cwd],3)
        if not routed: return cur
        # Strategy WEAK-APPEND: only fill if current is short OR weak; APPEND at tail (never displace)
        if strategy=="append":
            out=list(cur);seen={norm(p) for p in out}
            for p in routed:
                if len(out)>=BUDGET: break
                if norm(p) in seen: continue
                out.append(p);seen.add(norm(p));fired[0]+=1
            return out
        if strategy=="weak_only":
            # fire only when current top-k is WEAK: <3 preds, OR no canonical tool surface already present
            cur_has_tool=any(TOOL_NAME_RE.search("/"+basename(p)) or TOOL_EXT_RE.search(basename(p)) or MANIFEST_RE.search("/"+basename(p)) for p in cur)
            if len(cur)>=5 and cur_has_tool: return cur
            out=list(cur);seen={norm(p) for p in out}
            for p in routed:
                if len(out)>=BUDGET: break
                if norm(p) in seen: continue
                out.append(p);seen.add(norm(p));fired[0]+=1
            return out
    return f,fired
base=score_rows(rows,lambda r:r.get("predicted_paths",[]) or [])
print("BASELINE       ",base)
for strat in ["append","weak_only"]:
    f,fired=make(strat)
    s=score_rows(rows,f)
    print(f"{strat:12s}   ",s,"| d_prec",round(s['prec']-base['prec'],4),"d_rec",round(s['rec']-base['rec'],4),"d_mrr",round(s['mrr']-base['mrr'],4),"d_hit",round(s['hit']-base['hit'],4),"| injections",fired[0])
