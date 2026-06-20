import json, collections, os, re

BASE = os.path.dirname(os.path.abspath(__file__))
rows = [json.loads(l) for l in open(os.path.join(BASE,'03_evalset.jsonl'), encoding='utf-8') if l.strip()]
print('TOTAL', len(rows))

def nrm(p):
    return p.replace('\\','/').lower()

nc = collections.Counter(len(r['needed_files']) for r in rows)
print('needed_files count dist:', dict(sorted(nc.items())))

prec_sum=rec_sum=mrr_sum=0.0; hit=0; empty_pred=0
N=len(rows)
for r in rows:
    pred=[nrm(p) for p in r.get('predicted_paths',[])]
    need=set(nrm(p) for p in r['needed_files'])
    if not pred: empty_pred+=1
    ps=set(pred)
    if pred:
        prec_sum+=len(ps&need)/len(ps)
    rec_sum+=(len(ps&need)/len(need)) if need else 0
    if ps&need: hit+=1
    rr=0.0
    for i,p in enumerate(pred):
        if p in need:
            rr=1.0/(i+1); break
    mrr_sum+=rr
print('OLD (predicted_paths embedded) macro: P@8=%.3f R@8=%.3f MRR=%.3f hit@8=%.3f (%d/%d)'%(prec_sum/N,rec_sum/N,mrr_sum/N,hit/N,hit,N))
print('rows with empty predicted_paths:', empty_pred)

sufx=set('.rs .ps1 .psm1 .psd1 .c .cc .cpp .cxx .h .hpp .hh .hxx .py .ts .tsx .js .bat .cmd .toml .md .json'.split())
need_total=need_suffix_ok=0
ext_miss=collections.Counter()
for r in rows:
    for f in r['needed_files']:
        need_total+=1
        ext=os.path.splitext(f)[1].lower()
        if ext in sufx: need_suffix_ok+=1
        else: ext_miss[ext]+=1
print('needed files of candidate-suffix: %d/%d = %.2f%%'%(need_suffix_ok,need_total,100*need_suffix_ok/need_total))
print('missing-suffix needed-file exts:', dict(ext_miss.most_common(12)))

byproj=collections.defaultdict(lambda:[0,0])
for r in rows:
    pred=set(nrm(p) for p in r.get('predicted_paths',[])); need=set(nrm(p) for p in r['needed_files'])
    key=r['cwd'].split('\\')[-1]
    byproj[key][1]+=1
    if pred&need: byproj[key][0]+=1
print('per-project hit@8 (old):')
for k,(h,t) in sorted(byproj.items(), key=lambda x:-x[1][1]):
    print('  %-30s %d/%d = %.1f%%'%(k,h,t,100*h/t))

# How many items are "task-notification" style (machine prompts) vs real dev tasks?
notif=sum(1 for r in rows if '<task-notification>' in r['prompt'] or '<task-id>' in r['prompt'])
print('task-notification (machine) prompts:', notif, '/', N)

# Of rows where old hit FAILED, how many needed files share a DIRECTORY with a predicted path?
# (proxy for "neighbourhood/co-location could have helped")
same_dir_recoverable=0; fail_rows=0
for r in rows:
    pred=set(nrm(p) for p in r.get('predicted_paths',[])); need=set(nrm(p) for p in r['needed_files'])
    if pred&need: continue
    fail_rows+=1
    pred_dirs=set(os.path.dirname(p) for p in pred)
    if any(os.path.dirname(nf) in pred_dirs for nf in need):
        same_dir_recoverable+=1
print('FAIL rows where a needed file shares a dir with a predicted path: %d/%d = %.1f%%'%(same_dir_recoverable,fail_rows,100*same_dir_recoverable/max(1,fail_rows)))
