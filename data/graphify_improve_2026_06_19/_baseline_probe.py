import json,re,os,sys,collections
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

# match a predicted path to a needed path: needed is repo-relative; predicted (from eval 'predicted_paths') may be absolute.
def match(pred, need):
    pn=norm(pred); nn=norm(need)
    return pn==nn or pn.endswith("/"+nn) or basename(pn)==basename(nn) and ("/"+nn in pn or pn==nn or len(nn.split("/"))==1)

def score_set(rows, predkey):
    P=R=M=H=0.0; n=0
    for r in rows:
        need=[x for x in r.get("needed_files",[]) if x]
        pred=r.get(predkey,[]) or []
        if not need: continue
        n+=1
        # only count file-like needed (skip pure dirs for precision fairness? keep all)
        inter_pred=[p for p in pred if any(match(p,nf) for nf in need)]
        # recall: how many needed are covered
        covered=[nf for nf in need if any(match(p,nf) for p in pred)]
        prec=len(inter_pred)/len(pred) if pred else 0.0
        rec=len(covered)/len(need) if need else 0.0
        # MRR: rank of first predicted that matches any need
        mrr=0.0
        for i,p in enumerate(pred):
            if any(match(p,nf) for nf in need): mrr=1.0/(i+1); break
        hit=1.0 if inter_pred else 0.0
        P+=prec;R+=rec;M+=mrr;H+=hit
    return dict(items=n, precision=round(P/n,4), recall=round(R/n,4), mrr=round(M/n,4), hit=round(H/n,4))

# The eval set already stores the CURRENT hook's predicted_paths -> that's the live baseline.
overall=score_set(rows,"predicted_paths")
print("BASELINE (current hook predicted_paths, all 204):",overall)

# per cwd
by=collections.defaultdict(list)
for r in rows: by[r.get("cwd","")].append(r)
for cwd,rs in sorted(by.items(), key=lambda kv:-len(kv[1])):
    s=score_set(rs,"predicted_paths")
    print(f"  {len(rs):>3} {Path(cwd).name:35s} P={s['precision']} R={s['recall']} MRR={s['mrr']} hit={s['hit']}")

# How many rows have EMPTY predictions currently?
empty=sum(1 for r in rows if not r.get("predicted_paths"))
print("Rows with EMPTY current predictions:",empty)
# avg pred length
lens=[len(r.get("predicted_paths") or []) for r in rows]
print("avg pred len:",round(sum(lens)/len(lens),2),"max",max(lens))
