from copy import deepcopy
from decimal import Decimal as D
import json
from pathlib import Path
import sqlite3
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from quant.qullamaggie import (Bars, CONFIG_HASH, PROFILE, STRICT_PROFILE, DataIssue, and3, count_pullbacks, evaluate_setup,
                               evaluate_stock, next_tick, or3, rank_results, score_setup, evaluate_filters, resolve_config, digest)
from quant.qullamaggie_report import (atomic_write, generate_qullamaggie_report, load_snapshot,
                                      persist_run, render_report, screen)

FIXTURES = Path(__file__).parent/'fixtures'


@pytest.fixture
def sample():
    frame = pd.read_csv(FIXTURES/'qullamaggie_bars.csv', index_col='date', parse_dates=True)
    calendar = pd.read_csv(FIXTURES/'qullamaggie_calendar.csv', index_col='date', parse_dates=True)
    return frame, calendar['index_close'], calendar.index


def evaluate(sample, frame=None, sessions=None, profile=PROFILE):
    f, index, dates = sample
    return evaluate_stock('005930', '테스트', f if frame is None else frame,
                          index, dates if sessions is None else sessions, profile=profile)


def test_frozen_integration_watch_then_breakout(sample):
    result = evaluate(sample)
    assert result['watch_status'] == 'FAIL'
    assert result['prebreakout_status'] == 'PASS'
    assert result['signal_status'] == 'PASS'
    assert result['display_state'] == 'BREAKOUT_OBSERVED'
    assert result['verified_candidate_status'] == 'UNKNOWN'
    assert result['order_eligible'] is False
    assert result['lifecycle'] == 'CONSUMED'
    assert result['prebreakout_setup']['features']['prior_run_pct'] == 50
    assert result['prebreakout_setup']['features']['base_sessions'] == 19
    assert result['prebreakout_setup']['features']['pivot_adj'] == 15200
    assert result['price_levels']['breakout_threshold_raw'] == 15210
    assert result['score'] == result['prebreakout_setup']['score']
    assert result['watch_setup']['score'] is None
    previous = evaluate(sample, sessions=sample[2][:-1])
    assert previous['watch_status'] == 'PASS'
    assert previous['display_state'] == 'WATCH'


def test_score_formula_requirement_example():
    features = {k:D(str(v)) for k,v in {'prior_run_pct':50,'rs60_pp':18,
        'ntr_contraction_ratio':'.50','volume_dryup_ratio':'.50',
        'base_depth_pct':10,'pivot_distance_pct':D(4)/3}.items()}
    score, components = score_setup(features)
    assert float(score) == pytest.approx(56.285714285714)
    assert sum(components.values()) == score
    features['prior_run_pct'] = D(150)
    assert score_setup(features)[1]['prior_run'] == 15


@pytest.mark.parametrize('price, expected', [('1999',2000),('2000',2005),('4999.5',5000),
    ('5000',5010),('19999',20000),('20000',20050),('49999',50000),('50000',50100),
    ('199999',200000),('200000',200500),('499999',500000),('500000',501000),('15200',15210)])
def test_tick_boundaries(price, expected):
    assert next_tick(D(price),'2026-09-23') == expected
    with pytest.raises(DataIssue):
        next_tick(D(price),'2022-12-30')


@pytest.mark.parametrize('sequence, expected', [([92]*4,0),([92]*5,1),([92]*10,1),
    ([92]*5+[93]+[92]*5,2),([D('92.000001')]*5,0)])
def test_first_pullback_streaks(sequence, expected):
    close = [D(100)] + [D(x) for x in sequence]+[D(100)]
    assert count_pullbacks([D(100)]*len(close), close, 0, len(close)-1) == expected


def test_second_pullback_rejects_setup(sample):
    frame = sample[0].copy()
    # A five-day drawdown inside the selected a→p pole, above its original low.
    for i in range(365,370):
        frame.iloc[i,frame.columns.get_loc('close')] = 12200
        frame.iloc[i,frame.columns.get_loc('open')] = 12200
        frame.iloc[i,frame.columns.get_loc('low')] = 12100
    result = evaluate(sample,frame)
    assert result['prebreakout_setup']['conditions']['P02']['status'] == 'FAIL'
    assert result['signal_status'] == 'FAIL'


def test_weak_breakout_volume_consumes_same_setup(sample):
    frame = sample[0].copy()
    frame.iloc[-1,frame.columns.get_loc('volume')] = 500000
    result = evaluate(sample,frame)
    assert result['prebreakout_status'] == 'PASS'
    assert result['signal_status'] == 'FAIL'
    assert result['lifecycle'] == 'CONSUMED'
    assert result['prebreakout_setup']['score'] == evaluate(sample)['prebreakout_setup']['score']
    assert result['score'] is None
    assert 'BREAKOUT_VOLUME_WEAK' in result['reasons']


@pytest.mark.parametrize('multiple, expected', [('1.5','PASS'),('1.499999','FAIL')])
def test_breakout_volume_threshold_excludes_today(sample, multiple, expected):
    frame=sample[0].astype(object)
    baseline=sum(D(str(v)) for v in frame.volume.iloc[-21:-1])/20
    frame.iloc[-1,frame.columns.get_loc('volume')]=baseline*D(multiple)
    result=evaluate(sample,frame)
    condition=next(c for c in result['conditions'] if c['rule_id']=='S02')
    assert condition['status']==expected


def test_intraday_high_does_not_substitute_for_close(sample):
    frame=sample[0].copy()
    frame.iloc[-1,frame.columns.get_loc('close')]=15200
    result=evaluate(sample,frame)
    assert result['signal_status']=='FAIL'
    assert 'NO_CLOSE_BREAKOUT' in result['reasons']
    assert result['lifecycle']!='CONSUMED'


def test_single_price_bar_has_unknown_close_location(sample):
    frame=sample[0].copy()
    frame.loc[frame.index[-1],['open','high','low','close']]=15600
    result=evaluate(sample,frame)
    c=next(c for c in result['conditions'] if c['rule_id']=='S05')
    assert c['status']=='UNKNOWN' and c['value'] is None
    assert result['signal_status']!='PASS'


def test_last_equal_peak_is_used_and_does_not_revive_old_base(sample):
    frame=sample[0].copy()
    frame.iloc[-2,frame.columns.get_loc('high')]=15200
    result=evaluate(sample,frame)
    assert result['prebreakout_setup']['p_date']==str(frame.index[-2].date())
    assert result['prebreakout_setup']['features']['base_sessions']==0
    assert result['prebreakout_status']=='FAIL'


def test_latest_equal_low_is_selected(sample):
    result=evaluate(sample)
    assert result['prebreakout_setup']['a_date']==str(sample[2][330].date())


def test_60_completed_weeks_not_300_daily_bars(sample):
    frame,index,dates=sample
    bars=Bars(frame,dates,index)
    expected=frame.close.iloc[:400].resample('W-FRI').last()
    expected=expected[expected.index<=dates[-2]].tail(60).mean()
    assert float(bars.weekly(399))==pytest.approx(expected)
    with pytest.raises(DataIssue,match='INSUFFICIENT_WEEKLY_HISTORY'):
        bars.weekly(290)
    # Explicit calendar knows a holiday-shortened Thursday is the week's last day.
    ends=set(dates[dates.weekday==4])
    thursday=next(i for i in range(350,399) if dates[i].weekday()==3)
    ends.add(dates[thursday])
    explicit=bars.weekly(thursday,ends)
    normal=bars.weekly(thursday)
    assert explicit!=normal


def test_missing_week_end_is_not_filled(sample):
    frame=sample[0].copy()
    friday=next(d for d in reversed(frame.index[:-1]) if d.weekday()==4)
    frame=frame.drop(friday)
    result=evaluate(sample,frame)
    assert result['prebreakout_setup']['conditions']['T01']['status']=='UNKNOWN'
    assert result['signal_status']!='PASS'


def test_future_rows_do_not_change_past_result(sample):
    original=evaluate(sample)
    future=sample[0].tail(1).copy()
    future.index=[sample[2][-1]+pd.Timedelta(days=1)]
    future[['open','high','low','close']]=1000000
    assert evaluate(sample,pd.concat([sample[0],future]))==original


def test_conflicting_duplicate_and_invalid_bar_are_not_dropped(sample):
    frame=pd.concat([sample[0],sample[0].iloc[[-2]]])
    assert evaluate(sample,frame)['signal_status']=='PASS'
    frame.iloc[-1,frame.columns.get_loc('close')]=14500
    assert evaluate(sample,frame)['signal_status']!='PASS'
    frame=sample[0].copy()
    frame.iloc[-1,frame.columns.get_loc('low')]=999999
    assert 'INVALID_OHLC' in evaluate(sample,frame)['reasons']


def test_missing_index_middle_disables_rs(sample):
    frame,index,dates=sample
    index=index.drop(dates[-30])
    result=evaluate_stock('005930','test',frame,index,dates)
    assert result['prebreakout_setup']['conditions']['R01']['status']=='UNKNOWN'
    assert result['signal_status']!='PASS'


def test_price_volume_split_invariance(sample):
    original=evaluate(sample)
    frame=sample[0].copy()
    # Same basis transformation for every historical bar including the event day.
    frame[['open','high','low','close']]/=2
    frame.volume*=2
    split=evaluate(sample,frame)
    assert split['prebreakout_setup']['score']==original['prebreakout_setup']['score']
    assert split['signal_status']=='PASS'
    assert split['daily_features']['breakout_volume_ratio']==original['daily_features']['breakout_volume_ratio']


def test_three_states():
    assert and3('FAIL','UNKNOWN')=='FAIL'
    assert and3('PASS','UNKNOWN')=='UNKNOWN'
    assert or3('FAIL','PASS')=='PASS'
    assert or3('FAIL','UNKNOWN')=='UNKNOWN'


def make_db(path,frame,tickers=('005930',)):
    data=frame.copy()
    data['value']=data.pop('turnover_krw')/1000000
    data['date']=data.index.strftime('%Y%m%d').astype(int)
    chunks=[data.assign(ticker=t) for t in tickers]
    with sqlite3.connect(path) as conn:
        pd.concat(chunks).to_sql('stock_price',conn,index=False)


def test_adapter_snapshot_replay_units_and_immutable_db(tmp_path,sample):
    db=tmp_path/'stock.db'
    make_db(db,sample[0])
    before=db.read_bytes()
    kwargs={'db_path':db,'knowledge_cutoff':'2026-09-28','benchmark_loader':lambda a,b:sample[1],
            'ticker_names':{'005930':'test'}}
    result=screen('2026-09-23',**kwargs)
    assert result['summary']['breakout_count']==1
    assert result['rows'][0]['prebreakout_setup']['features']['mean_turnover20_krw']==10000000000
    assert result['replay_mode']=='RESEARCH_REVISED_DATA'
    assert before==db.read_bytes()
    assert screen('2026-09-23',**kwargs)['input_hash']==result['input_hash']
    assert screen('2026-09-28',**kwargs)['run_status']=='BLOCKED'
    assert screen('2026-09-20',**kwargs)['run_status']=='BLOCKED'
    # Preserve history and references across same-input runs and data corrections.
    archive=tmp_path/'archive'
    path=persist_run(result,archive)
    original=path.read_bytes()
    assert persist_run(result,archive)==path and path.read_bytes()==original
    saved=json.loads(path.read_text())
    assert saved['_snapshot']['data']
    assert saved['rows'][0]['order_eligible'] is False
    changed=deepcopy(result)
    changed['input_hash']='different'
    changed['watch_ranking']=changed['breakout_ranking']=[]
    revised=persist_run(changed,archive)
    assert path.read_bytes()==original
    assert json.loads(revised.read_text())['revision']['retracted_setup_ids']


def test_missing_db_and_benchmark_are_diagnosed(tmp_path,sample):
    db=tmp_path/'missing.db'
    result=screen(ticker_names={'005930':'test'},db_path=db,knowledge_cutoff='2026-09-28')
    assert result['run_status']=='BLOCKED'
    assert not db.exists()
    make_db(db,sample[0])
    def fail(a,b):
        raise OSError('offline')
    result=screen(ticker_names={'005930':'test'},db_path=db,knowledge_cutoff='2026-09-28',benchmark_loader=fail)
    assert result['run_status']=='PARTIAL'
    assert result['breakout_list']==result['watchlist']==[]
    assert 'BENCHMARK_UNAVAILABLE' in result['errors']


def test_rank_all_passes_and_display_only_ten(tmp_path,sample):
    db=tmp_path/'stock.db'
    tickers=[f'{i:06d}' for i in range(15)]
    make_db(db,sample[0],tickers)
    kwargs={'ticker_names':{t:'<script>alert(1)</script>' for t in reversed(tickers)},
            'db_path':db,'knowledge_cutoff':'2026-09-28','benchmark_loader':lambda a,b:sample[1]}
    run=screen(**kwargs)
    assert len(run['breakout_ranking'])==15 and len(run['breakout_list'])==10
    assert [r['ticker'] for r in run['breakout_list']]==tickers[:10]
    html=render_report(run)
    assert '<script>' not in html
    assert '&lt;script&gt;' in html
    assert '평가일 돌파 후보' in html
    assert 'stockeasy.intellio.kr/stock-analysis/stock-info/000000' in html
    path=generate_qullamaggie_report(output_dir=tmp_path/'reports',archive_dir=tmp_path/'archive',**kwargs)
    from quant.market_report_export import build_report, markdown
    card = dict(id="qullamaggie", title="쿨라매기", desc="설명", filename=Path(path).name)
    document = build_report([card], "2026-09-28", tmp_path / "reports")
    report = document["reports"]["qullamaggie"]
    assert len(report["diagnostics"]) == 15
    first = report["diagnostics"][0]
    assert first["ticker"] == run["rows"][0]["ticker"]
    assert len(first["conditions"]["rows"]) == len(run["rows"][0]["conditions"])
    assert first["conditions"]["rows"][0][1] == run["rows"][0]["conditions"][0]["rule_id"]
    table, = [block for block in report["blocks"] if "columns" in block]
    assert [row[0] for row in table["rows"]] == tickers[:10]
    assert tickers[0] in markdown(document) and tickers[-1] not in markdown(document)
    assert Path(path).exists()
    assert len(list((tmp_path/'archive').rglob('latest.json')))==1


def test_atomic_write_failure_preserves_previous_result(tmp_path,monkeypatch):
    path=tmp_path/'run.json'
    path.write_text('previous')
    monkeypatch.setattr('quant.qullamaggie_report.os.replace',lambda *args: (_ for _ in ()).throw(OSError()))
    with pytest.raises(OSError):
        atomic_write(path,'new')
    assert path.read_text()=='previous'
    assert not list(tmp_path.glob('*.tmp'))


@pytest.mark.asyncio
async def test_menu_21_uses_only_kospi_and_retains_report(tmp_path,monkeypatch,capsys):
    from quant.market_trend import MarketTrend
    market=MarketTrend.__new__(MarketTrend)
    inputs=iter(['21','q'])
    monkeypatch.setattr('builtins.input',lambda _:next(inputs))
    path=tmp_path/'report.html'
    path.write_text('report')
    calls=[]
    def generate(names):
        calls.append(names)
        return str(path)
    monkeypatch.setattr('quant.qullamaggie_report.generate_qullamaggie_report',generate)
    send=AsyncMock()
    kospi=[('005930','삼성전자')]
    await market.display_market_trend_menu(kospi,[('000001','코스닥')],AsyncMock(),AsyncMock(),send)
    assert calls==[kospi]
    send.assert_awaited_once_with(str(path))
    assert path.exists()
    assert '21. 쿨라매기 종목 추천' in capsys.readouterr().out


@pytest.mark.parametrize('value, expected', [('5000000000','PASS'),('4999999999','FAIL')])
def test_liquidity_exact_krw_boundary(sample,value,expected):
    frame=sample[0].astype(object)
    frame['turnover_krw']=D(value)
    result=evaluate(sample,frame)
    assert result['prebreakout_setup']['conditions']['U03']['status']==expected


@pytest.mark.parametrize('ratio_value, expected', [('0.70','PASS'),('0.700001','FAIL')])
def test_volume_dryup_exact_boundary(sample,ratio_value,expected):
    frame=sample[0].astype(object)
    frame.loc[frame.index[395:400],'volume']=D(1000000)*D(ratio_value)
    assert evaluate(sample,frame,profile=STRICT_PROFILE)['prebreakout_setup']['conditions']['V01']['status']==expected


@pytest.mark.parametrize('duration, expected', [(9,'FAIL'),(10,'PASS'),(40,'PASS'),(41,'FAIL')])
def test_base_duration_boundaries(sample,duration,expected):
    frame,index,dates=sample
    frame=frame.iloc[:400].copy()
    if duration>19:
        extra_dates=pd.bdate_range(start=dates[400],periods=duration-19)
        extra=pd.concat([frame.tail(1)]*(duration-19)).set_axis(extra_dates)
        frame=pd.concat([frame,extra])
    else:
        frame=frame.iloc[:381+duration]
    bars=Bars(frame,frame.index,pd.Series(100,index=frame.index))
    setup=evaluate_setup(bars,len(frame)-1,'005930')
    assert setup['conditions']['B01']['status']==expected


def test_same_day_bar_excluded_without_moving_each_stock_date(tmp_path,sample):
    db=tmp_path/'stock.db'
    make_db(db,sample[0])
    snap=load_snapshot({'005930':'test'},db_path=db,now='2026-09-23 16:00',benchmark_loader=lambda a,b:sample[1])
    assert snap['evaluation_date']=='2026-09-22'
    assert snap['data'].date.max()==pd.Timestamp('2026-09-22')
    run=screen(ticker_names={'005930':'test','000001':'missing'},db_path=db,
               knowledge_cutoff='2026-09-28',benchmark_loader=lambda a,b:sample[1])
    missing=next(r for r in run['rows'] if r['ticker']=='000001')
    assert missing['candidate_status']=='UNKNOWN'
    assert missing['reasons']==['MISSING_EVALUATION_DATE']


def test_conflicting_benchmark_does_not_abort_entire_scan(tmp_path,sample):
    db=tmp_path/'stock.db'
    make_db(db,sample[0])
    duplicate=pd.concat([sample[1],pd.Series([999],index=[sample[2][-2]])])
    run=screen(ticker_names={'005930':'test'},db_path=db,knowledge_cutoff='2026-09-28',
               benchmark_loader=lambda a,b:duplicate)
    assert run['run_status']=='COMPLETE'
    assert run['breakout_list']==[]
    assert 'CONFLICTING_DUPLICATE' in run['rows'][0]['reasons']


@pytest.mark.parametrize('rule,feature,strict_max,relaxed_max', [
    ('B02','base_depth_pct','25','28'),
    ('C01','ntr_contraction_ratio','.70','.80'),
    ('C02','tight_range_pct','8','10'),
    ('V01','volume_dryup_ratio','.70','.85'),
    ('V02','base_volume_ratio','.80','.90'),
    ('X01','pivot_distance_pct','8','10'),
])
def test_relaxed_boundaries_and_missing_values(rule,feature,strict_max,relaxed_max):
    date=pd.Timestamp('2026-01-05')
    for profile,edge in [(STRICT_PROFILE,D(strict_max)),(PROFILE,D(relaxed_max))]:
        for value,expected in [(edge,'PASS'),(edge+D('.000001'),'FAIL'),(None,'UNKNOWN')]:
            result=evaluate_filters({feature:value},date,profile=profile)[rule]
            assert result['status']==expected
    assert evaluate_filters({feature:D(relaxed_max)},date,profile=STRICT_PROFILE)[rule]['status']=='FAIL'


def test_profile_used_for_previous_setup_and_breakout(sample):
    frame=sample[0].astype(object)
    frame.loc[frame.index[381:386],'volume']=D(1000000)
    frame.loc[frame.index[395:400],'volume']=D(800000)
    relaxed=evaluate(sample,frame)
    strict=evaluate(sample,frame,profile=STRICT_PROFILE)
    assert strict['prebreakout_status']=='FAIL'
    assert relaxed['prebreakout_status']=='PASS'
    assert relaxed['signal_status']=='PASS'
    assert relaxed['prebreakout_setup']['conditions']['V01']['threshold']=='<=0.85'
    assert relaxed['prebreakout_setup']['score_components']['volume']==0
    assert relaxed['setup_id']!=strict['setup_id']
    # The relaxed setup still needs the unchanged breakout volume confirmation.
    frame.iloc[-1,frame.columns.get_loc('volume')]=D(1000000)
    assert evaluate(sample,frame)['signal_status']=='FAIL'


def test_profiles_have_separate_archives_and_report_thresholds(tmp_path,sample):
    db=tmp_path/'stock.db'
    make_db(db,sample[0])
    kwargs={'ticker_names':{'005930':'test'},'db_path':db,'knowledge_cutoff':'2026-09-28',
            'benchmark_loader':lambda a,b:sample[1]}
    strict=screen(profile=STRICT_PROFILE,**kwargs)
    relaxed=screen(**kwargs)
    assert relaxed['profile_name']==PROFILE
    assert strict['config_hash']!=relaxed['config_hash']==CONFIG_HASH
    assert strict['input_hash']!=relaxed['input_hash']
    assert relaxed['scoring_version']==strict['scoring_version']=='1.0.0'
    strict_path=persist_run(strict,tmp_path/'archive')
    relaxed_path=persist_run(relaxed,tmp_path/'archive')
    assert strict_path.parent!=relaxed_path.parent
    assert len(list((tmp_path/'archive').rglob('latest.json')))==2
    for run,depth,volume,label in [(strict,25,.7,'원문 기준'),(relaxed,28,.85,'소폭 완화 기준')]:
        html=render_report(run)
        assert label in html
        assert f'깊이 3~{depth}%' in html
        assert f'고점 거래량 대비 ≤ {volume}' in html
        assert run['config_hash'][:16] in html
    with pytest.raises(ValueError,match='CONFIG_ERROR'):
        screen(profile='typo',**kwargs)


def test_profile_config_copy_does_not_mutate_defaults():
    copied=resolve_config()
    copied['base_depth_max_pct']=999
    copied['score_weights'][0]=0
    assert resolve_config()['base_depth_max_pct']==28
    assert resolve_config()['score_weights'][0]==15
    assert digest(resolve_config())==CONFIG_HASH
