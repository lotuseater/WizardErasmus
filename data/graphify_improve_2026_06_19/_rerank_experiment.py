"""Decisive experiment: does graph-signal re-rank improve P@8/R@8/MRR/hit@8
on the 10 clean DonutGame design tasks (and the 40 real NL eval prompts)?
Compares: (A) pure term-overlap top-8  vs  (B) term-overlap + import-neighbourhood
+ co-change re-rank over an expanded candidate pool.
"""
import json, os, re, collections, itertools, subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
DG_ROOT = r'C:\Users\Oleh\Documents\GitHub\DonutGame'
PRUNE = {'.git','node_modules','.codex','.claude','.serena','.playwright-mcp','.gsd','test-results','playwright-report'}

def nrm(p): return p.replace('\\','/').lower()
def comps(p): return [t for t in re.split(r'[/._\-]+', p.lower()) if len(t) >= 3]

# ---- inventory ----
allfiles = []
for dp, dn, fn in os.walk(DG_ROOT):
    dn[:] = [d for d in dn if d not in PRUNE]
    for f in fn:
        rel = os.path.relpath(os.path.join(dp, f), DG_ROOT).replace('\\','/').lower()
        if os.path.splitext(f)[1].lower() in {'.js','.mjs','.ts','.css','.html','.json','.md'}:
            allfiles.append(rel)
print('files:', len(allfiles))
fileset = set(allfiles)
base2rel = collections.defaultdict(list)
for r in allfiles:
    base2rel[os.path.basename(r)].append(r)

# ---- import-neighbourhood (parse ES `import ... from '...'`) ----
IMP = re.compile(r"""import[^;]*?from\s*['"]([^'"]+)['"]""")
imp_nbr = collections.defaultdict(set)
for rel in allfiles:
    if not rel.endswith(('.js','.mjs','.ts')): continue
    try:
        txt = open(os.path.join(DG_ROOT, rel.replace('/','\\')), encoding='utf-8', errors='replace').read()
    except Exception:
        continue
    for m in IMP.findall(txt):
        if not (m.startswith('.') or m.startswith('/')): continue  # skip bare pkgs
        tgt = os.path.normpath(os.path.join(os.path.dirname(rel), m)).replace('\\','/').lower()
        cands = [tgt, tgt+'.js', tgt+'.mjs', tgt+'/index.js']
        for c in cands:
            if c in fileset:
                imp_nbr[rel].add(c); imp_nbr[c].add(rel)  # undirected neighbourhood
                break
print('files with import edges:', len(imp_nbr))

# ---- co-change (git, <=40 files/commit) ----
cc_nbr = collections.defaultdict(collections.Counter)
try:
    out = subprocess.run(['git','log','--name-only','--pretty=format:@@','-n','300'],
                         cwd=DG_ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace').stdout
    commits=[]; cur=None
    for line in out.splitlines():
        if line.startswith('@@'):
            if cur is not None: commits.append(cur)
            cur=[]
        elif line.strip() and cur is not None:
            cur.append(line.strip().replace('\\','/').lower())
    if cur: commits.append(cur)
    for c in commits:
        if len(c) > 40: continue
        u = sorted(set(x for x in c if x in fileset))
        for a,b in itertools.combinations(u,2):
            cc_nbr[a][b]+=1; cc_nbr[b][a]+=1
except Exception as e:
    print('git co-change failed:', e)
print('files with co-change edges:', len(cc_nbr))

# ---- mtime (recency) ----
def mtime(rel):
    try: return os.path.getmtime(os.path.join(DG_ROOT, rel.replace('/','\\')))
    except Exception: return 0
import time
NOW = time.time()

TOK = re.compile(r'[A-Za-z0-9_]{3,}')
STOP = set('the and for with that this from your you are was were has have not but all any can get got use used make made into out off only just need fix add new not how does where which file files when then them they will would should into your our its his her bug feature wire wired tune extend support'.split())
def terms(prompt):
    return set(t.lower() for t in TOK.findall(prompt) if t.lower() not in STOP)

# small synonym/stem map (the F3 fix the design pairs with rerank)
SYN = {'collisions':'collision','nameplate':'nameplate','spawning':'spawn','spawned':'spawn',
       'scaling':'scale','damage':'damage','accuracy':'accuracy','rendering':'render','renders':'render',
       'techs':'tech','duel':'duel','workshop':'workshop','enemies':'enemy','enemy':'enemy',
       'defenders':'defender','defender':'defender','grid':'grid','layout':'layout','portrait':'portrait',
       'audio':'audio','hud':'hud','shop':'shop','ranged':'ranged','sniper':'sniper','hero':'hero',
       'experience':'experience','badge':'badge','rank':'rank','balance':'balance'}
def expand(ts):
    out=set(ts)
    for t in ts: out.add(SYN.get(t,t))
    return out

def term_score(rel, ts):
    c = set(comps(rel))
    # exact component + stemmed
    base = len(ts & c)
    stem = len(set(SYN.get(t,t) for t in ts) & set(SYN.get(x,x) for x in c))
    return base*2 + stem  # weight exact higher

def rank_termonly(prompt, k=8):
    ts = terms(prompt)
    scored = [(term_score(r,ts), r) for r in allfiles]
    scored = [(s,r) for s,r in scored if s>0]
    scored.sort(key=lambda x:(-x[0], x[1]))
    return [r for _,r in scored[:k]]

def rank_graphrerank(prompt, k=8, pool=30):
    ts = terms(prompt)
    scored = [(term_score(r,ts), r) for r in allfiles]
    scored = [(s,r) for s,r in scored if s>0]
    scored.sort(key=lambda x:(-x[0], x[1]))
    cand = scored[:pool]
    if not cand: return []
    maxbase = max(s for s,_ in cand) or 1
    # graph signals: anchors = top term-matched files (strong lexical anchors)
    anchors = [r for s,r in cand if s >= max(2, maxbase*0.5)][:5]
    impset = collections.Counter()
    ccset = collections.Counter()
    for a in anchors:
        for n in imp_nbr.get(a,()): impset[n]+=1
        for n,w in cc_nbr.get(a,{}).items(): ccset[n]+=w
    # union pool: term cands + neighbours
    universe = set(r for _,r in cand) | set(impset) | set(ccset)
    base = {r:s for s,r in scored}
    feats=[]
    for r in universe:
        nb = base.get(r,0)/maxbase                       # normalized term score 0..1
        ni = min(impset.get(r,0),3)/3.0                  # import-neighbour of an anchor
        nc = min(ccset.get(r,0),5)/5.0                   # co-change with an anchor
        age = (NOW - mtime(r))/86400.0
        nr = 1.0 if age < 14 else (0.0 if age>180 else 0.3)
        # WEIGHTS (the design): term dominant, import strong, cochange medium, recency light
        score = 0.55*nb + 0.25*ni + 0.13*nc + 0.07*nr
        feats.append((score, r))
    feats.sort(key=lambda x:(-x[0], x[1]))
    return [r for _,r in feats[:k]]

def metrics(rank_fn, tasks):
    P=R=M=H=0.0; N=len(tasks)
    for r in tasks:
        need=set(nrm(p) for p in r['needed_files'])
        pred=[nrm(p) for p in rank_fn(r['prompt'])]
        ps=set(pred)
        if pred: P+=len(ps&need)/len(ps)
        R+=(len(ps&need)/len(need)) if need else 0
        if ps&need: H+=1
        rr=0.0
        for i,p in enumerate(pred):
            if p in need: rr=1.0/(i+1); break
        M+=rr
    return P/N,R/N,M/N,H/N

dt=[json.loads(l) for l in open(os.path.join(BASE,'04_donut_tasks.jsonl'),encoding='utf-8') if l.strip()]
print('\\n=== 10 DonutGame DESIGN tasks ===')
print('TERM-ONLY  : P@8=%.3f R@8=%.3f MRR=%.3f hit@8=%.3f'%metrics(rank_termonly,dt))
print('GRAPH-RERANK: P@8=%.3f R@8=%.3f MRR=%.3f hit@8=%.3f'%metrics(rank_graphrerank,dt))

# per-task hit detail for graph-rerank
print('\\nper-task (graph-rerank): hit / first-needed-rank')
for r in dt:
    need=set(nrm(p) for p in r['needed_files'])
    pred=[nrm(p) for p in rank_graphrerank(r['prompt'])]
    rank=next((i+1 for i,p in enumerate(pred) if p in need),0)
    found=len(set(pred)&need)
    print('  hit=%s found=%d/%d firstrank=%s :: %s'%(bool(set(pred)&need),found,len(need),rank,r['prompt'][:55]))
