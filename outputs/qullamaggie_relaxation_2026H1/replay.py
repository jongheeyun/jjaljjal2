"""Re-evaluate the saved read-only input snapshot with the production default profile."""
import sys,json,gzip,time,hashlib
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
import pandas as pd
from quant.qullamaggie import evaluate_stock,rank_results,serialise,CONFIG,CONFIG_HASH,STRICT_CONFIG,digest
OUT=Path(__file__).resolve().parent
SRC=OUT.parent/'qullamaggie_review_20260102_20260630'
def dump(name,value):
 (OUT/name).write_text(json.dumps(serialise(value),ensure_ascii=False,indent=2,allow_nan=False))
def main():
 original=json.loads((SRC/'summary.json').read_text())
 assert digest(STRICT_CONFIG)==original['config_hash'], 'Original config must remain reproducible'
 data=pd.read_csv(SRC/'input_bars.csv.gz',dtype={'ticker':str},parse_dates=['date'])
 universe=pd.read_csv(SRC/'input_universe.csv',dtype={'ticker':str})
 names=dict(zip(universe.ticker,universe.name))
 cal=pd.DatetimeIndex(pd.read_csv(SRC/'input_calendar.csv',parse_dates=['date']).date)
 bench=pd.read_csv(SRC/'input_benchmark.csv',index_col='date',parse_dates=True)['close']
 groups={t:f.set_index('date') for t,f in data.groupby('ticker')}
 dates=cal[(cal>='2026-01-02')&(cal<='2026-06-30')]
 daily=[];candidates=[];started=time.perf_counter()
 with gzip.open(OUT/'all_diagnostics.jsonl.gz','wt',encoding='utf-8') as archive:
  for di,date in enumerate(dates):
   sessions=cal[cal<=date][-401:]
   rows=[evaluate_stock(t,n,groups[t].loc[sessions[0]:date],bench.loc[:date],sessions) for t,n in names.items()]
   watch=rank_results(rows,'WATCH');br=rank_results(rows,'BREAKOUT_OBSERVED')
   candidates.extend(dict(r,kind=kind,in_top10=r['rank']<=10) for kind,items in [('WATCH',watch),('BREAKOUT_OBSERVED',br)] for r in items)
   daily.append({'date':str(date.date()),'watch_count':len(watch),'breakout_count':len(br),'candidate_count':sum(r['candidate_status']=='PASS' for r in rows)})
   archive.write(json.dumps(serialise({'date':str(date.date()),'rows':rows}),ensure_ascii=False,separators=(',',':'))+'\n')
   if (di+1)%10==0:print(f'{di+1}/{len(dates)} days; candidates={len(candidates)}; elapsed={time.perf_counter()-started:.1f}s',flush=True)
 expected=json.loads((OUT/'comparison.json').read_text())['events']['moderate']
 assert {(r['evaluation_date'],r['ticker'],r['kind'].lower()) for r in candidates}=={(r['date'],r['ticker'],r['kind']) for r in expected}
 summary={'period':['2026-01-02','2026-06-30'],'sessions':len(dates),'universe_count':len(names),'evaluations':len(dates)*len(names),
  'watch_events':sum(r['kind']=='WATCH' for r in candidates),'breakout_events':sum(r['kind']=='BREAKOUT_OBSERVED' for r in candidates),
  'unique_stocks':len({r['ticker'] for r in candidates}),'candidate_days':sum(d['candidate_count']>0 for d in daily),
  'config':CONFIG,'config_hash':CONFIG_HASH,'original_config_hash':original['config_hash'],
  'input_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in SRC.glob('input_*')},
  'engine_sha256':hashlib.sha256((ROOT/'quant/qullamaggie.py').read_bytes()).hexdigest(),
  'replay_mode':'RESEARCH_REVISED_DATA','archived_metrics_comparison':'PASS','elapsed_seconds':time.perf_counter()-started}
 dump('summary.json',summary);dump('candidates.json',candidates);dump('daily_counts.json',daily)
 pd.DataFrame(daily).to_csv(OUT/'daily_counts.csv',index=False)
 print(json.dumps({k:v for k,v in summary.items() if k not in ['config','input_hashes']},ensure_ascii=False),flush=True)
if __name__=='__main__':main()
