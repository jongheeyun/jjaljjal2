"""Audit existing screening engine over the requested period; no threshold changes."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from collections import Counter
import gzip,hashlib,json,sqlite3,time
import pandas as pd
from quant.qullamaggie import evaluate_stock,rank_results,serialise,STRICT_CONFIG as CONFIG,STRICT_PROFILE,digest,RULES,TECH_RULES
CONFIG_HASH=digest(CONFIG)
from quant.qullamaggie_report import _error_row
OUT=Path(__file__).resolve().parent
START,END=pd.Timestamp('2026-01-02'),pd.Timestamp('2026-06-30')

def dump(path,obj):
    path.write_text(json.dumps(serialise(obj),ensure_ascii=False,indent=2,allow_nan=False))


def timeline_entry(row):
    """보고서의 S-Oil 조건 변화 표를 같은 실행의 판정값에서 만든다."""
    setup = row['watch_setup']
    return {
        'date': row['evaluation_date'],
        'close': setup['features']['close'],
        'watch': row['watch_status'],
        'breakout': row['signal_status'],
        'fail': [
            [rule, c['value'], c['threshold']]
            for rule, c in setup['conditions'].items()
            if rule in TECH_RULES and c['status'] != 'PASS'
        ],
        'breakout_conditions': [
            [c['rule_id'], c['value'], c['reason_codes']]
            for c in row['conditions']
            if c['rule_id'].startswith('S') and c['status'] != 'PASS'
        ],
    }


def main():
    names_frame=pd.read_csv(ROOT/'screener/kospi200_2025.csv',dtype={'ticker':str})
    names=dict(sorted(zip(names_frame.ticker.str.zfill(6),names_frame.name)))
    pointer=next((ROOT/'data/qullamaggie/2026-09-23').rglob('latest.json'))
    ref=json.loads(pointer.read_text())
    source_path=pointer.parent/ref['file']
    cache=json.loads(source_path.read_text())
    assert cache['errors']==[],cache['errors']
    benchmark=pd.Series({pd.Timestamp(d):float(v) if v is not None else float('nan')
                         for d,v in cache['_snapshot']['benchmark']}).sort_index()
    benchmark=benchmark.loc[benchmark.index<=END]
    with sqlite3.connect((ROOT/'db/stock.db').as_uri()+'?mode=ro',uri=True) as conn:
        args=(*names,'20230717','20260630')
        data=pd.read_sql_query(f"SELECT ticker,date,open,high,low,close,volume,value FROM stock_price WHERE ticker IN ({','.join('?' for _ in names)}) AND date BETWEEN ? AND ? ORDER BY ticker,date",conn,params=args)
        cal=conn.execute('SELECT DISTINCT date FROM stock_price WHERE date BETWEEN 20230717 AND 20260630 ORDER BY date').fetchall()
    data['date']=pd.to_datetime(data.date.astype(str),format='%Y%m%d')
    data['turnover_krw']=pd.to_numeric(data.pop('value'),errors='coerce')*1000000
    calendar=pd.DatetimeIndex(pd.to_datetime([str(d[0]) for d in cal],format='%Y%m%d'))
    calendar=calendar.union(benchmark.dropna().index).unique().sort_values()
    dates=calendar[(calendar>=START)&(calendar<=END)]
    first_window=calendar[calendar<=dates[0]][-401:]
    data=data[data.date>=first_window[0]].copy()
    calendar=calendar[calendar>=first_window[0]]
    benchmark=benchmark.reindex(calendar)
    assert len(first_window)==401
    assert benchmark.loc[(benchmark.index>=first_window[-61])].notna().all(), 'benchmark missing in RS period'
    data.to_csv(OUT/'input_bars.csv.gz',index=False,compression='gzip')
    benchmark.rename('close').to_csv(OUT/'input_benchmark.csv',index_label='date')
    names_frame.to_csv(OUT/'input_universe.csv',index=False)
    pd.Series(calendar,name='date').to_csv(OUT/'input_calendar.csv',index=False)
    groups={str(t):f.set_index('date') for t,f in data.groupby('ticker')}
    daily=[]; candidates=[]; near=[]; reasons=Counter(); stages=Counter(); issuecounts=Counter();total=0
    timeline = []
    start=time.perf_counter()
    with gzip.open(OUT/'all_diagnostics.jsonl.gz','wt',encoding='utf-8') as archive:
        for di,date in enumerate(dates):
            sessions=calendar[calendar<=date][-401:]
            bench=benchmark.loc[benchmark.index<=date]
            rows=[]
            for ticker,name in names.items():
                frame=groups.get(ticker)
                if frame is None or date not in frame.index:
                    row=_error_row(ticker,name,str(date.date()),'MISSING_EVALUATION_DATE')
                else:
                    frame=frame.loc[sessions[0]:date]
                    row=evaluate_stock(ticker,name,frame,bench,sessions,profile=STRICT_PROFILE)
                rows.append(row)
                ws=row.get('watch_setup')
                if ws:
                    if ticker == '010950' and date <= pd.Timestamp('2026-01-16'):
                        timeline.append(timeline_entry(row))
                    technical=[ws['conditions'][code] for code in TECH_RULES]
                    bad=[c['rule_id'] for c in technical if c['status']!='PASS']
                    for c in technical:
                        if c['status']!='PASS': reasons[c['rule_id']+':'+c['status']]+=1
                    for c in technical:
                        if c['status']=='UNKNOWN': issuecounts.update(c['reason_codes'])
                    if len(bad)==1:
                        near.append({'date':str(date.date()),'ticker':ticker,'name':name,'missing_rules':bad,
                                     'features':ws['features'],'condition':ws['conditions'][bad[0]]})
                    running=True
                    for c in technical:
                        running &= c['status']=='PASS'
                        if running:stages[c['rule_id']]+=1
                total+=1
            watch=rank_results(rows,'WATCH');br=rank_results(rows,'BREAKOUT_OBSERVED')
            for kind,ranked in [('WATCH',watch),('BREAKOUT_OBSERVED',br)]:
                for row in ranked:
                    copy=dict(row,kind=kind,in_top10=row['rank']<=10)
                    candidates.append(copy)
            counts=dict(Counter(r['candidate_status'] for r in rows))
            daily.append({'date':str(date.date()),'watch_count':len(watch),'breakout_count':len(br),
                          'candidate_count':sum(r['candidate_status']=='PASS' for r in rows),
                          'unknown_count':counts.get('UNKNOWN',0),'missing_date_count':sum('MISSING_EVALUATION_DATE' in r['reasons'] for r in rows)})
            archive.write(json.dumps(serialise({'date':str(date.date()),'rows':rows}),ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n')
            if watch or br or (di+1)%10==0:
                print(f'{di+1}/{len(dates)} {date.date()} WATCH={len(watch)} BREAKOUT={len(br)} cumulative={len(candidates)} elapsed={time.perf_counter()-start:.1f}s',flush=True)
    dump(OUT/'s_oil_timeline.json', timeline)
    dump(OUT/'candidates.json',candidates)
    dump(OUT/'near_misses.json',near)
    dump(OUT/'daily_counts.json',daily)
    summary={'period':['2026-01-02','2026-06-30'],'sessions':len(dates),'universe_count':len(names),
             'evaluations':total,'watch_events':sum(x['kind']=='WATCH' for x in candidates),
             'breakout_events':sum(x['kind']=='BREAKOUT_OBSERVED' for x in candidates),
             'unique_stocks':len({x['ticker'] for x in candidates}),
             'unique_setups':len({x['setup_id'] for x in candidates}),
             'candidate_days':sum(x['candidate_count']>0 for x in daily),
             'elapsed_seconds':time.perf_counter()-start,'reasons':dict(sorted(reasons.items())),
             'sequential_pass_counts':dict(stages),'unknown_reasons':dict(issuecounts),
             'missing_date_evaluations':sum(x['missing_date_count'] for x in daily),
             'one_condition_near_misses':len(near),'config_hash':CONFIG_HASH,'config':CONFIG,
             'replay_mode':'RESEARCH_REVISED_DATA','benchmark_cache':str(source_path),
             'engine_sha256':hashlib.sha256((ROOT/'quant/qullamaggie.py').read_bytes()).hexdigest(),
             'input_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.glob('input_*')}}
    dump(OUT/'summary.json',summary)
    print(json.dumps({k:summary[k] for k in ['sessions','universe_count','watch_events','breakout_events','unique_stocks','unique_setups','candidate_days','missing_date_evaluations','one_condition_near_misses']},ensure_ascii=False),flush=True)

if __name__=='__main__':main()
