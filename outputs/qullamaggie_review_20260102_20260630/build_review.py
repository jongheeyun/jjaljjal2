"""Independent arithmetic checks, as-of charts, and a self-contained review file."""
from pathlib import Path
import sys,json,hashlib,base64,io,html
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from quant.qullamaggie import RULES
OUT=Path(__file__).resolve().parent
plt.rcParams.update({'font.family':'AppleGothic','axes.unicode_minus':False,'font.size':10})


def check_setup(row, data, benchmark, calendar):
    """Recalculate feature formulas with pandas/numpy, independent of screening helpers."""
    setup=row['prebreakout_setup'] if row['kind']=='BREAKOUT_OBSERVED' else row['watch_setup']
    date=pd.Timestamp(setup['asof'])
    sessions=calendar[calendar<=pd.Timestamp(row['evaluation_date'])][-401:]
    sessions=sessions[sessions<=date]
    f=data.reindex(sessions)
    c,h,l,v=f.close,f.high,f.low,f.volume
    p=len(f)-63+int(np.flatnonzero(h.iloc[-63:].to_numpy()==h.iloc[-63:].max())[-1])
    ac=c.iloc[p-63:p-4]
    a=p-63+int(np.flatnonzero(ac.to_numpy()==ac.min())[-1])
    assert str(sessions[p].date())==setup['p_date']
    assert str(sessions[a].date())==setup['a_date']
    assert len(f)-1-p==setup['features']['base_sessions']
    peak=h.iloc[a:p].cummax()
    dd=(c.iloc[a:p]<=peak*.92).iloc[1:]
    groups=(~dd).cumsum()
    prior=sum(int(group.sum()>=5) for _,group in dd.groupby(groups))
    sma20=c.rolling(20).mean();sma60=c.rolling(60).mean()
    period=sessions.to_period('W-FRI')
    week=pd.DataFrame({'date':sessions,'close':c.to_numpy(),'period':period}).groupby('period',sort=True).tail(1)
    week=week[(week.date.dt.dayofweek==4)|(week.period<period[-1])]
    weekly=week.close.tail(60)
    assert len(weekly)==60 and weekly.notna().all()
    tr=pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1)
    ntr=100*tr/c.shift()
    early=f.iloc[p+1:p+6];late=f.iloc[-5:]
    idx=benchmark.reindex(sessions)
    metrics={'close':c.iloc[-1],'sma20':sma20.iloc[-1],'sma60':sma60.iloc[-1],
        'weekly_sma60':weekly.mean(),'slope20_pct':100*(sma20.iloc[-1]/sma20.iloc[-6]-1),
        'slope60_pct':100*(sma60.iloc[-1]/sma60.iloc[-21]-1),
        'rs60_pp':100*(c.iloc[-1]/c.iloc[-61]-idx.iloc[-1]/idx.iloc[-61]),
        'mean_turnover20_krw':f.turnover_krw.iloc[-20:].mean(),
        'prior_run_pct':100*(c.iloc[p]/c.iloc[a]-1),'prior_pullback_count':prior,
        'base_depth_pct':100*(1-l.iloc[p+1:].min()/h.iloc[p]),
        'late_low_ratio':late.low.min()/early.low.min(),
        'support_fraction':(c.iloc[-5:]>=.98*sma20.iloc[-5:]).mean(),
        'ntr_contraction_ratio':ntr.iloc[-5:].median()/ntr.iloc[p+1:p+6].median(),
        'tight_range_pct':100*(late.high.max()/late.low.min()-1),
        'volume_dryup_ratio':late.volume.mean()/v.iloc[p-19:p+1].mean(),
        'base_volume_ratio':late.volume.mean()/early.volume.mean(),
        'pivot_adj':h.iloc[p:].max(),'pivot_distance_pct':100*(h.iloc[p:].max()/c.iloc[-1]-1)}
    for key,value in metrics.items():
        assert np.isclose(value,setup['features'][key],rtol=1e-10,atol=1e-8),(row['ticker'],date,key,value,setup['features'][key])
    return metrics


def draw(row, frame, calendar, reveal=False):
    setup=row['prebreakout_setup'] if row['kind']=='BREAKOUT_OBSERVED' else row['watch_setup']
    t=pd.Timestamp(row['evaluation_date']);f=setup['features']
    dates=calendar[calendar<=t][-140:]
    after=calendar[calendar>t][:20] if reveal else pd.DatetimeIndex([])
    dates=dates.append(after)
    hist=frame.reindex(calendar)
    price=hist.reindex(dates)
    sma20=hist.close.rolling(20).mean().reindex(dates)
    sma60=hist.close.rolling(60).mean().reindex(dates)
    # Weekly line has Friday labels: holiday-shortened current weeks appear only next week.
    endpoints=pd.Series(calendar,index=calendar).groupby(calendar.to_period('W-FRI')).last()
    endpoint_closes=hist.close.reindex(pd.DatetimeIndex(endpoints))
    weekly=pd.Series(endpoint_closes.to_numpy(),index=endpoints.index.to_timestamp(how='end').normalize()).rolling(60,min_periods=60).mean()
    weekly=weekly.reindex(weekly.index.union(dates)).sort_index().ffill().reindex(dates)
    fig,(ax,vol)=plt.subplots(2,1,figsize=(13.5,6.8),sharex=True,gridspec_kw={'height_ratios':[3.6,1]},layout='constrained')
    fig.patch.set_facecolor('#ffffff')
    x=np.arange(len(dates))
    for i,(_,bar) in enumerate(price.iterrows()):
        if pd.isna(bar.close):continue
        color='#d94c4c' if bar.close>=bar.open else '#3079bf'
        ax.vlines(i,bar.low,bar.high,color=color,linewidth=.75)
        bottom=min(bar.open,bar.close);height=abs(bar.close-bar.open)
        if height==0:ax.hlines(bottom,i-.32,i+.32,color=color,linewidth=1)
        else:ax.add_patch(Rectangle((i-.32,bottom),.64,height,facecolor=color,edgecolor=color,linewidth=.4))
        vol.bar(i,bar.volume/10000,width=.7,color=color,alpha=.7)
    ax.plot(x,sma20,color='#e6a11f',linewidth=1.4,label='20일 SMA')
    ax.plot(x,sma60,color='#7870c6',linewidth=1.5,label='60일 SMA')
    ax.plot(x,weekly,color='#238b67',linewidth=1.4,label='완성 주봉 60주 SMA')
    ax.axhline(f['pivot_adj'],color='#be4b9d',linestyle='--',label=f"Pivot {f['pivot_adj']:,.0f}")
    for date,label,level in [(setup['a_date'],'a · 상승 시작',frame.loc[setup['a_date'],'close']),
                              (setup['p_date'],'p · 고점',frame.loc[setup['p_date'],'high'])]:
        dt=pd.Timestamp(date)
        if dt in dates:
            i=dates.get_loc(dt);ax.scatter(i,level,color='#111827',s=20,zorder=4)
            ax.annotate(label,(i,level),xytext=(0,24),textcoords='offset points',ha='center',fontsize=9,
                        arrowprops={'arrowstyle':'->','color':'#374151'})
    for key,color,label in [('early','#f4b860','조정 초기 5일'),('late','#77bdd2','최근 5일')]:
        seq=setup['conditions']['V01']['input_dates'].get(key,[])
        pos=[dates.get_loc(pd.Timestamp(d)) for d in seq if pd.Timestamp(d) in dates]
        if pos:
            ax.axvspan(min(pos)-.5,max(pos)+.5,color=color,alpha=.2,label=label)
            vol.axvspan(min(pos)-.5,max(pos)+.5,color=color,alpha=.2)
    current=dates.get_loc(t)
    ax.axvline(current,color='#111827',linestyle=':',linewidth=1)
    if reveal and len(after):
        ax.axvspan(current+.5,len(dates)-.5,color='#d6e7ed',alpha=.18)
        ax.text(.99,.02,'점선 오른쪽은 평가 이후 데이터',transform=ax.transAxes,ha='right',color='#456')
    title='평가일 돌파 후보' if row['kind']=='BREAKOUT_OBSERVED' else '관찰 후보'
    ax.set_title(f"{row['name']} ({row['ticker']}) · {row['evaluation_date']} · {title} · {row['score']:.2f}점",loc='left',fontsize=14,pad=14)
    ax.set_ylabel('가격 (원)');vol.set_ylabel('거래량 (만 주)')
    ax.legend(loc='upper left',ncol=3,fontsize=8,framealpha=.85)
    ax.grid(alpha=.13);vol.grid(axis='y',alpha=.13)
    ticks=np.unique(np.linspace(0,len(dates)-1,9,dtype=int))
    vol.set_xticks(ticks,[dates[i].strftime('%y-%m-%d') for i in ticks],rotation=20)
    ax.set_xlim(-1,len(dates))
    buf=io.BytesIO();fig.savefig(buf,format='png',dpi=125);plt.close(fig)
    return buf.getvalue()


def main():
    summary=json.loads((OUT/'summary.json').read_text())
    rows=json.loads((OUT/'candidates.json').read_text())
    daily=json.loads((OUT/'daily_counts.json').read_text())
    near=json.loads((OUT/'near_misses.json').read_text())
    data=pd.read_csv(OUT/'input_bars.csv.gz',dtype={'ticker':str},parse_dates=['date'])
    calendar=pd.DatetimeIndex(pd.read_csv(OUT/'input_calendar.csv',parse_dates=['date']).date)
    benchmark=pd.read_csv(OUT/'input_benchmark.csv',index_col='date',parse_dates=True)['close']
    groups={t:f.set_index('date').sort_index() for t,f in data.groupby('ticker')}
    (OUT/'charts').mkdir(exist_ok=True)
    verified=[];flat=[];cards=[]
    for n,row in enumerate(rows):
        metrics=check_setup(row,groups[row['ticker']],benchmark,calendar)
        verified.append({'date':row['evaluation_date'],'ticker':row['ticker'],'kind':row['kind'],'checks':len(metrics),'result':'PASS'})
        setup=row['prebreakout_setup'] if row['kind']=='BREAKOUT_OBSERVED' else row['watch_setup']
        sf=setup['features'];dt=pd.Timestamp(row['evaluation_date'])
        after=calendar[calendar>dt]
        close=float(groups[row['ticker']].loc[dt,'close'])
        future={}
        for horizon in [5,10,20]:
            value=None
            if len(after)>=horizon:
                target=after[horizon-1]
                if target in groups[row['ticker']].index:
                    target_close=groups[row['ticker']].loc[target,'close']
                    if pd.notna(target_close):value=100*(target_close/close-1)
            future[f'close_return_{horizon}d_pct']=value
        flat.append({'date':row['evaluation_date'],'ticker':row['ticker'],'name':row['name'],'kind':row['kind'],
                     'rank':row['rank'],'score':row['score'],'setup_id':row['setup_id'],'setup_asof':setup['asof'],
                     'a_date':setup['a_date'],'p_date':setup['p_date'],**sf,**future})
        prefix=f"{row['evaluation_date']}_{row['ticker']}_{row['kind'].lower()}"
        encoded=[]
        for reveal in [False,True]:
            png=draw(row,groups[row['ticker']],calendar,reveal)
            suffix='after' if reveal else 'asof'
            (OUT/'charts'/f'{prefix}_{suffix}.png').write_bytes(png)
            encoded.append(base64.b64encode(png).decode())
        status='평가일 돌파 후보' if row['kind']=='BREAKOUT_OBSERVED' else '관찰 후보'
        condition_rows=[]
        for rule in setup['conditions'].values():
            value=rule['value']
            if isinstance(value,float):value=f'{value:,.6f}'
            elif isinstance(value,dict):value=json.dumps(value,ensure_ascii=False)
            elif value is None:value='확인 불가'
            condition_rows.append('<tr>'+''.join(f'<td>{html.escape(str(v))}</td>' for v in
                [rule['rule_id'],RULES[rule['rule_id']][0],rule['status'],value,rule['threshold']])+'</tr>')
        if row['kind']=='BREAKOUT_OBSERVED':
            for rule in row['conditions']:
                if rule['rule_id'].startswith('S'):
                    condition_rows.append('<tr>'+''.join(f'<td>{html.escape(str(v))}</td>' for v in
                        [rule['rule_id'],RULES[rule['rule_id']][0],rule['status'],rule['value'],rule['threshold']])+'</tr>')
        returns=' · '.join(f'{h}거래일: '+(f"{future[f'close_return_{h}d_pct']:+.2f}%" if future[f'close_return_{h}d_pct'] is not None else '기간 내 자료 부족') for h in [5,10,20])
        cards.append(f'''<article id="case-{n}" data-name="{html.escape(row['name'])} {row['ticker']}" data-date="{row['evaluation_date']}" data-kind="{row['kind']}">
<h2>{row['evaluation_date']} · {html.escape(row['name'])} ({row['ticker']}) <span class="tag">{status}</span></h2>
<p>당일 {row['rank']}위 · {row['score']:.2f}점 · 셋업 기준일 {setup['asof']} · 선행 상승 {sf['prior_run_pct']:.2f}% · 조정 {sf['base_sessions']}일 / {sf['base_depth_pct']:.2f}% · RS60 {sf['rs60_pp']:.2f}%p</p>
<img loading="lazy" src="data:image/png;base64,{encoded[0]}" alt="평가일까지의 가격과 거래량, 선행 상승 시작점, 고점, 수렴 구간">
<details><summary>판정 근거 전체 보기 · 독립 계산 {len(metrics)}개 일치</summary><div class="scroll"><table><tr><th>규칙</th><th>조건</th><th>판정</th><th>실제값</th><th>기준값</th></tr>{''.join(condition_rows)}</table></div></details>
<details><summary>이후 흐름 보기 · 판단을 마친 뒤 펼치기</summary><p>{returns}</p><p>평가일 종가 대비 참고 변화율입니다. 실제 매수·매도 수익률이 아니며 6월 30일 이후 자료는 사용하지 않습니다.</p><img loading="lazy" src="data:image/png;base64,{encoded[1]}" alt="평가 이후 최대 20거래일 참고 흐름"></details></article>''')
        print(f'chart {n+1}/{len(rows)} {row["name"]} {row["evaluation_date"]}',flush=True)
    pd.DataFrame(flat).to_csv(OUT/'candidate_events.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(daily).to_csv(OUT/'daily_counts.csv',index=False,encoding='utf-8-sig')
    (OUT/'independent_checks.json').write_text(json.dumps(verified,ensure_ascii=False,indent=2))
    monthly=pd.DataFrame(daily).assign(month=lambda x:x.date.str[:7]).groupby('month')[['watch_count','breakout_count']].sum()
    monthly_table_rows=''.join(f'<tr><td>{m}</td><td>{int(v.watch_count)}</td><td>{int(v.breakout_count)}</td></tr>' for m,v in monthly.iterrows())
    overview=''.join(f'<tr><td><a href="#case-{i}">{r["evaluation_date"]}</a></td><td>{html.escape(r["name"])} ({r["ticker"]})</td><td>{"관찰" if r["kind"]=="WATCH" else "돌파"}</td><td>{r["score"]:.2f}</td><td>{r["rank"]}</td></tr>' for i,r in enumerate(rows))
    near_table=[]
    for r in near:
        c=r['condition']; value=c['value']
        if isinstance(value,dict): value=f"평균 거래대금 {value['turnover_krw']/100000000:.2f}억원"
        elif isinstance(value,(float,int)):value=f"{value:,.6f}"
        near_table.append('<tr>'+''.join(f'<td>{html.escape(str(v))}</td>' for v in
            [r['date'],r['name'],RULES[c['rule_id']][0],value,c['threshold']])+'</tr>')
    timeline=json.loads((OUT/'s_oil_timeline.json').read_text())
    timeline_table=[]
    for r in timeline:
        if r['date']>'2026-01-07':break
        issues='; '.join(f"{RULES[k][0]}: {v:.4f}" if isinstance(v,(float,int)) else RULES[k][0] for k,v,_ in r['fail']) or '모든 기술 조건 충족'
        timeline_table.append('<tr>'+''.join(f'<td>{html.escape(str(v))}</td>' for v in
            [r['date'],f"{r['close']:,.0f}원",r['watch'],issues])+'</tr>')
    supplemental='<section><h2>S-Oil은 왜 하루만 추천됐나?</h2><div class="scroll"><table><tr><th>날짜</th><th>종가</th><th>관찰 판정</th><th>조건 변화</th></tr>'+''.join(timeline_table)+'</table></div><p>1월 6일은 전일 셋업은 통과했지만 종가 85,200원이 Pivot 90,600원을 넘지 않았습니다. 최근 진폭 비율 0.7992와 박스 폭 10.9434%도 관찰 기준을 벗어났습니다. 따라서 1월 5일은 매수 확정 신호가 아니라 돌파를 기다리는 관찰 후보입니다.</p></section>'
    supplemental+='<section><h2>한 조건만 부족했던 비교 사례 · 추천 제외</h2><p>임계값의 영향을 직접 검토할 수 있는 16건입니다. 실제 추천 목록에는 포함하지 않았습니다.</p><div class="scroll"><table><tr><th>날짜</th><th>종목</th><th>미충족 조건</th><th>실제값</th><th>기준</th></tr>'+''.join(near_table)+'</table></div></section>'
    allreason=''.join(f'<tr><td>{code}</td><td>{html.escape(RULES[code.split(":")[0]][0])}</td><td>{count:,}</td></tr>' for code,count in sorted(summary['reasons'].items(),key=lambda x:-x[1]))
    htmltext=f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>쿨라매기 과거 후보 검증 · 2026 상반기</title>
<style>body{{margin:0;background:#edf1f6;color:#192534;font:15px/1.65 system-ui,sans-serif}}main{{max-width:1400px;margin:auto;padding:28px}}header,section,article{{background:white;padding:24px;border:1px solid #dfe5ed;border-radius:14px;margin-bottom:22px}}h1{{font-size:29px}}h2{{font-size:21px}}p,small{{color:#536477}}.cards{{display:flex;gap:16px;flex-wrap:wrap}}.cards div{{background:#f0f4fa;padding:16px;flex:1;min-width:140px}}.cards b{{display:block;font-size:32px;color:#174da0}}.tag{{background:#e5eefb;color:#174da0;padding:4px 9px;border-radius:16px;font-size:12px}}img{{width:100%;height:auto}}table{{width:100%;border-collapse:collapse;font-size:13px}}td,th{{padding:9px;border-bottom:1px solid #e2e8f0;text-align:left;white-space:nowrap}}.scroll{{overflow:auto;max-height:600px}}details{{margin:14px 0;padding:12px;background:#f6f8fb;border-radius:8px}}summary{{cursor:pointer;font-weight:600}}a{{color:#174da0}}.notice{{background:#fff5d9;padding:14px;border-radius:8px}}input,select{{padding:10px;margin-right:12px;font:inherit;max-width:100%}}.filters{{position:sticky;top:0;z-index:20;border:1px solid #c9d6e5}}@media(max-width:650px){{main{{padding:10px}}header,section,article{{padding:14px}}h1{{font-size:23px}}}}</style></head><body><main>
<header><small>현재 KOSPI200 구성종목 · 기존 쿨라매기 관측 프로필 그대로</small><h1>2026년 상반기 추천 후보 검증</h1><p>2026-01-02 ~ 2026-06-30 · {summary['sessions']}거래일 × {summary['universe_count']}종목 = {summary['evaluations']:,}회 판정</p>
<div class="cards"><div>관찰 후보 발생<b>{summary['watch_events']}건</b></div><div>돌파 후보 발생<b>{summary['breakout_events']}건</b></div><div>후보 종목<b>{summary['unique_stocks']}종목</b></div><div>후보 발생일<b>{summary['candidate_days']}일</b></div></div>
<p>같은 종목이 여러 날짜에 조건을 충족하면 날짜별로 각각 집계했습니다. 서로 다른 셋업은 {summary['unique_setups']}개입니다. 개별 일자의 표시 한도는 목록별 10개이며 전체 통과 기록을 아래에 보존했습니다.</p>
<p class="notice">각 평가일 이후 데이터는 추천 판정에 사용하지 않았습니다. 60주선 계산을 위해 2026년 이전 이력을 함께 사용했습니다. 현재 구성종목과 현재 저장된 가격으로 재계산한 결과이며 당시의 구성종목·수정 기준·거래 상태를 완전히 복원한 결과는 아닙니다.</p></header>
<section><h2>월별 발생 건수</h2><table><tr><th>월</th><th>관찰 후보</th><th>돌파 후보</th></tr>{monthly_table_rows}</table></section>
<section><h2>전체 추천 기록</h2><p>날짜를 누르면 당시 차트와 판정 근거로 이동합니다.</p><div class="scroll"><table><tr><th>날짜</th><th>종목</th><th>구분</th><th>점수</th><th>당일 순위</th></tr>{overview}</table></div></section>
<section class="filters"><input id="search" placeholder="종목명 또는 코드 검색"><select id="kind"><option value="">전체 구분</option><option value="WATCH">관찰 후보</option><option value="BREAKOUT_OBSERVED">돌파 후보</option></select><select id="month"><option value="">전체 월</option>{''.join(f'<option value="2026-{m:02d}">{m}월</option>' for m in range(1,7))}</select><span id="visible"></span></section>
{''.join(cards)}
{supplemental}
<section><h2>후보가 적게 나오는 이유</h2><p>관찰 조건에서 규칙별 미충족·판정 불가 횟수를 중복 집계했습니다. 기준을 완화하거나 일부 규칙을 생략하지 않았습니다. U02 거래 상태는 모든 종목에서 미확인이며 관측 프로필의 통과 조건에는 포함하지 않습니다.</p><details><summary>필터별 제외 횟수</summary><table><tr><th>규칙:상태</th><th>조건</th><th>횟수</th></tr>{allreason}</table></details>
<p>공통 평가일의 가격이 없는 종목·날짜: {summary['missing_date_evaluations']}건. 한 조건만 부족한 관찰 사례: {summary['one_condition_near_misses']}건(추천에는 포함하지 않음).</p></section>
<section><h2>검증 파일</h2><ul><li><a href="candidate_events.csv">전체 추천 기록 CSV</a></li><li><a href="daily_counts.csv">120거래일별 발생 수 CSV</a></li><li><a href="candidates.json">후보별 원본 판정 JSON</a></li><li><a href="independent_checks.json">독립 계산 대조 결과</a></li><li><a href="summary.json">실행 요약·설정·입력 해시</a></li></ul><p>원본 데이터 스냅샷과 전체 종목 진단은 같은 폴더에 보관했습니다. JSONL gzip 파일은 모든 날짜·종목의 판정을 포함합니다.</p></section>
</main><script>function filter(){{const q=document.getElementById('search').value.trim().toLowerCase(),k=document.getElementById('kind').value,m=document.getElementById('month').value;let n=0;document.querySelectorAll('article').forEach(a=>{{const show=a.dataset.name.toLowerCase().includes(q)&&(!k||a.dataset.kind===k)&&(!m||a.dataset.date.startsWith(m));a.hidden=!show;if(show)n++;}});document.getElementById('visible').textContent=n+'개 기록 표시';}}['search','kind','month'].forEach(id=>document.getElementById(id).addEventListener('input',filter));filter();document.querySelectorAll('a[href^="#case-"]').forEach(a=>a.addEventListener('click',()=>{{['search','kind','month'].forEach(id=>document.getElementById(id).value='');filter();}}));</script></body></html>'''
    (OUT/'index.html').write_text(htmltext)
    print('Independent feature checks:',len(verified),'events; report saved',flush=True)

if __name__=='__main__':main()
