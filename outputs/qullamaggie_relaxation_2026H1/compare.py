"""Compare a small, declared set of filters using saved as-of diagnostics, no returns."""
import gzip,json
from pathlib import Path
from collections import Counter
SRC=Path(__file__).resolve().parents[1]/'qullamaggie_review_20260102_20260630'
OUT=Path(__file__).resolve().parent
VARIANTS={
 'original':{},
 'contraction_only':{'C01':.8,'C02':10},
 'volume_only':{'V01':.85,'V02':.9},
 'proximity_only':{'B02':28,'X01':10},
 'moderate':{'C01':.8,'C02':10,'V01':.85,'V02':.9,'B02':28,'X01':10},
 'wider':{'C01':.85,'C02':12,'V01':.9,'V02':.9,'B02':30,'X01':12},
}
counts={k:Counter() for k in VARIANTS};events={k:[] for k in VARIANTS}
def passed(setup,changes):
 if not setup:return False
 for rule,c in setup['conditions'].items():
  if rule=='U02':continue
  if rule in changes:
   if c['value'] is None or c['status']=='UNKNOWN':return False
   lo=3 if rule=='B02' else 0 if rule=='X01' else float('-inf')
   if not lo<=c['value']<=changes[rule]:return False
  elif c['status']!='PASS':return False
 return True
with gzip.open(SRC/'all_diagnostics.jsonl.gz','rt') as f:
 for line in f:
  day=json.loads(line)
  for name,changes in VARIANTS.items():
   n=0
   for r in day['rows']:
    watch=passed(r.get('watch_setup'),changes)
    breakout=passed(r.get('prebreakout_setup'),changes) and all(c['status']=='PASS' for c in r['conditions'] if c['rule_id'].startswith('S') and c['rule_id']!='S00')
    for kind,ok in [('watch',watch),('breakout',breakout)]:
     if ok:
      n+=1;counts[name][kind]+=1
      s=r['watch_setup' if kind=='watch' else 'prebreakout_setup']
      events[name].append({'date':day['date'],'ticker':r['ticker'],'name':r['name'],'kind':kind,'a_date':s['a_date'],'p_date':s['p_date']})
   counts[name]['candidate_days']+=n>0
   counts[name]['max_per_day']=max(counts[name]['max_per_day'],n)
for name,ev in events.items():
 counts[name]['unique_stocks']=len({e['ticker'] for e in ev})
 counts[name]['unique_setups']=len({(e['ticker'],e['a_date'],e['p_date']) for e in ev})
 counts[name]['jan_mar']=sum(e['date']<'2026-04-01' for e in ev)
 counts[name]['apr_jun']=sum(e['date']>='2026-04-01' for e in ev)
 print(name,dict(counts[name]))
print('moderate events',json.dumps(events['moderate'],ensure_ascii=False))
(OUT/'comparison.json').write_text(json.dumps({'variants':VARIANTS,'counts':counts,'events':events},ensure_ascii=False,indent=2))
