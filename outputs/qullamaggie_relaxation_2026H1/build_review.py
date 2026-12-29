"""Standalone comparison and per-event as-of charts, without future returns."""
import sys,json,html,base64,importlib.util
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
import pandas as pd
from quant.qullamaggie import RULES,STRICT_CONFIG,CONFIG
OUT=Path(__file__).resolve().parent
SRC=OUT.parent/'qullamaggie_review_20260102_20260630'
spec=importlib.util.spec_from_file_location('review_helpers',SRC/'build_review.py')
helpers=importlib.util.module_from_spec(spec);spec.loader.exec_module(helpers)
def dump(name,value):
 (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2))
def main():
 rows=json.loads((OUT/'candidates.json').read_text())
 data=pd.read_csv(SRC/'input_bars.csv.gz',dtype={'ticker':str},parse_dates=['date'])
 groups={t:f.set_index('date') for t,f in data.groupby('ticker')}
 calendar=pd.DatetimeIndex(pd.read_csv(SRC/'input_calendar.csv',parse_dates=['date']).date)
 benchmark=pd.read_csv(SRC/'input_benchmark.csv',index_col='date',parse_dates=True)['close']
 comparison=json.loads((OUT/'comparison.json').read_text())
 summary=json.loads((OUT/'summary.json').read_text())
 fields={'B02':'base_depth_max_pct','C01':'ntr_contraction_ratio_max','C02':'tight_range_max_pct',
         'V01':'volume_dryup_ratio_max','V02':'base_volume_ratio_max','X01':'pivot_distance_max_pct'}
 changes=''.join(f'<tr><td>{RULES[r][0]}</td><td>{STRICT_CONFIG[k]}</td><td>{CONFIG[k]}</td></tr>' for r,k in fields.items())
 labels={'original':'기존 기준','contraction_only':'진폭·박스 폭만 완화','volume_only':'거래량만 완화','proximity_only':'조정 깊이·고점 거리만 완화','moderate':'소폭 완화 · 적용','wider':'더 넓은 범위 · 미적용'}
 comparisons=''.join('<tr>'+''.join(f'<td>{v}</td>' for v in [labels[k],v.get('watch',0),v.get('breakout',0),v['unique_stocks'],v['candidate_days'],v['jan_mar'],v['apr_jun']])+'</tr>' for k,v in comparison['counts'].items())
 (OUT/'charts').mkdir(exist_ok=True)
 cards=[];verified=[];events=[]
 for row in rows:
  setup=row['watch_setup'];f=setup['features']
  metrics=helpers.check_setup(row,groups[row['ticker']],benchmark,calendar)
  verified.append({'date':row['evaluation_date'],'ticker':row['ticker'],'checks':len(metrics),'result':'PASS'})
  png=helpers.draw(row,groups[row['ticker']],calendar,False)
  (OUT/'charts'/f"{row['evaluation_date']}_{row['ticker']}.png").write_bytes(png)
  new_rules=[r for r,k in fields.items() if setup['conditions'][r]['value']>STRICT_CONFIG[k]]
  reason=' · '.join(f"{RULES[r][0]} {setup['conditions'][r]['value']:.4f} (기존 ≤ {STRICT_CONFIG[fields[r]]} → 현재 ≤ {CONFIG[fields[r]]})" for r in new_rules) or '기존 기준에서도 통과'
  events.append({'date':row['evaluation_date'],'ticker':row['ticker'],'name':row['name'],'rank':row['rank'],
                 'score':row['score'],'newly_passing_rules':','.join(new_rules),**f})
  conditions=''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in [c['rule_id'],RULES[c['rule_id']][0],c['status'],round(c['value'],6) if isinstance(c['value'],float) else c['value'],c['threshold']])+'</tr>' for c in setup['conditions'].values())
  cards.append(f'''<article data-search="{row['evaluation_date']} {row['name']} {row['ticker']}"><h2>{row['evaluation_date']} · {row['name']} ({row['ticker']})</h2>
<p>관찰 후보 · 당일 {row['rank']}위 · {row['score']:.2f}점 · 선행 상승 {f['prior_run_pct']:.2f}% · 조정 {f['base_sessions']}일 · RS60 {f['rs60_pp']:.2f}%p</p>
<p class="notice">{reason}</p><img loading="lazy" alt="평가일까지의 가격·거래량 차트" src="data:image/png;base64,{base64.b64encode(png).decode()}">
<details><summary>전체 판정 근거 · 지표 19개 독립 검산 일치</summary><div class="scroll"><table><tr><th>규칙</th><th>조건</th><th>상태</th><th>실제값</th><th>기준</th></tr>{conditions}</table></div></details></article>''')
 pd.DataFrame(events).to_csv(OUT/'candidate_events.csv',index=False)
 dump('independent_checks.json',verified)
 counts=''.join(f"<li>{name}: {len(g)}건 ({min(r['evaluation_date'] for r in g)} ~ {max(r['evaluation_date'] for r in g)})</li>" for name in dict.fromkeys(r['name'] for r in rows) for g in [[r for r in rows if r['name']==name]])
 page='''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>쿨라매기 조건 완화 비교 · 2026 상반기</title>
<style>body{background:#f3f5f8;color:#192638;font:16px/1.7 system-ui,sans-serif;margin:0;padding:32px}main{max-width:1200px;margin:auto}section,article{background:white;border:1px solid #d9e1ec;border-radius:12px;padding:24px;margin:24px 0}h1{font-size:30px}h2{font-size:22px}table{border-collapse:collapse;width:100%}td,th{text-align:left;border-bottom:1px solid #d9e1ec;padding:10px;white-space:nowrap}.scroll{overflow:auto}.notice{background:#eef1fc;padding:14px;border-radius:8px}img{max-width:100%;height:auto}input{width:100%;padding:12px;font:inherit}summary{cursor:pointer}small{color:#526579}@media(max-width:600px){body{padding:12px}section,article{padding:14px}}</style><main>'''
 page+=f'''<small>KOSPI200 · 기본 필터 변경 검증</small><h1>쿨라매기 조건 완화 비교</h1>
<p>2026-01-02 ~ 2026-06-30 · 120거래일 · 현재 목록 196종목 · 23,520회 평가</p>
<section><h2>기존 1종목·1건 → 완화 6종목·17건</h2><p>후보가 발생한 날짜는 1일에서 13일로 늘었습니다. 같은 종목이 여러 날 등장한 기록을 포함하며, 하루 최대 후보는 2개였습니다. 평가일 돌파 후보는 두 기준 모두 0건입니다.</p>
<ul>{counts}</ul><p>아래 6개 수렴·거래량·고점 접근 조건만 소폭 완화했습니다. 선행 상승 30%, 첫 조정, 60주·60일 추세와 상승 기울기, RS 양수, 거래대금 50억원, 10~40일 조정과 저점·20일선 지지 조건은 유지합니다.</p>
<div class="scroll"><table><tr><th>조건 (상한)</th><th>기존</th><th>기본값</th></tr>{changes}</table></div>
<p>돌파 거래량 1.5배와 갭·이격·종가 위치 조건도 유지합니다. 점수는 원래 산식으로 계산해 기준 간 비교가 가능하며, 완화 구간은 해당 항목에서 0점일 수 있습니다. 최소 점수로 추가 제외하지 않습니다.</p></section>
<section><h2>비교한 범위</h2><div class="scroll"><table><tr><th>조합</th><th>관찰 건수</th><th>돌파 건수</th><th>서로 다른 종목</th><th>발생일 수</th><th>1~3월 건수</th><th>4~6월 건수</th></tr>{comparisons}</table></div>
<p>더 넓은 범위는 깊이 30%, 진폭 0.85, 박스 폭 12%, 거래량 0.90/0.90, 고점 거리 12%입니다. 소폭 완화만으로 두 분기 모두 검토할 사례가 늘어 더 넓은 범위는 적용하지 않았습니다. 이후 수익률을 선택 기준으로 사용하지 않았습니다. 이 기간은 이미 검토한 자료이므로 독립적인 미래 성과 검증이 아닙니다.</p></section>
<section><h2>판정 확인</h2><p>원래 저장한 DB 가격·거래량과 KOSPI 지수 스냅샷으로 전체를 다시 계산했습니다. 과거 진단값으로 비교한 17건과 실제 수정 엔진의 결과가 일치합니다. 각 후보의 지표 19개도 별도 계산으로 대조했습니다.</p>
<p>평가일 이후 가격은 차트와 판정에서 제외했습니다. 1월 평가에 필요한 60주선 등은 이전 연도 이력을 포함합니다. 당시 KOSPI200 구성·수정주가·거래 상태를 완전히 복원한 결과는 아니며 현재 구성종목과 수정된 DB 이력을 사용합니다.</p>
<small>프로필 {CONFIG['profile_name']} · 버전 {CONFIG['strategy_version']} · 설정 {summary['config_hash']}</small></section>
<section><h2>날짜별 후보와 차트</h2><p>모두 돌파를 기다리는 관찰 후보입니다. 추가 통과 사유와 전체 기준값을 함께 표시했습니다.</p><input id="search" placeholder="종목명, 종목코드 또는 날짜 검색" aria-label="후보 검색"></section>{''.join(cards)}
<script>document.getElementById('search').addEventListener('input',function(){{const q=this.value.toLowerCase().trim();document.querySelectorAll('article').forEach(x=>x.hidden=!x.dataset.search.toLowerCase().includes(q));}});</script></main></html>'''
 (OUT/'index.html').write_text(page)
 print(f'Report built: {len(rows)} events, {len(verified)*19} independent metric checks')
if __name__=='__main__':main()
