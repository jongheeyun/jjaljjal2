"""Read-only local DB adapter, versioned snapshots and standalone HTML report."""
from collections import Counter
from datetime import datetime
from html import escape
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from quant.qullamaggie import (Bars, PROFILE, RULES, TICK_SOURCE,
                               digest, evaluate_stock, rank_results, serialise, resolve_config, STRICT_PROFILE)

LIMITATIONS = [
    '기술 조건을 충족한 관측 후보입니다. 투자경고·거래정지 상태, 주가·거래량 수정 기준과 확정 시각은 미검증입니다.',
    'KOSPI200 CSV의 현재 구성종목만 사용합니다. 과거 평가도 당시 구성종목을 복원한 백테스트가 아닙니다.',
    '거래일은 DB 전체 종목과 KOSPI 지수의 관측일을 사용합니다. 결측을 채우거나 날짜를 건너뛰지 않습니다.',
    '60주선은 완성 주봉 60개로 계산합니다. 공식 휴장 달력이 없어 단축 주는 다음 주부터 완성으로 인정합니다.',
    '실행 당일 일봉은 제외합니다. 수집 시각을 확정 시각으로 간주하지 않으며 데이터 기준일을 확인해야 합니다.',
    '첫 조정은 선택한 저점→고점 상승 구간에서 8% 이상 하락이 5일 연속 나타난 이전 조정이 없다는 뜻입니다.',
    '정량 임계값은 선택한 프로필 기준이며 점수는 원문 설계의 고정 산식을 유지합니다. 쿨라매기의 공식 고정 수치나 예상 수익률이 아닙니다.',
    'DB 거래대금(value)의 백만원 단위를 원으로 환산합니다. EPS·외국인·기관 수급은 조건에 사용하지 않습니다.',
]


def download_benchmark(start, end):
    data = yf.download('^KS11', start=start.strftime('%Y-%m-%d'),
                       end=(end+pd.Timedelta(days=1)).strftime('%Y-%m-%d'),
                       auto_adjust=False, progress=False, timeout=15)
    if data.empty:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    close = data['Close']
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]
    close.index = pd.DatetimeIndex(close.index).tz_localize(None).normalize()
    return close.sort_index()


def load_snapshot(ticker_names, evaluation_date=None, *, db_path='db/stock.db',
                  now=None, benchmark_loader=None):
    now = pd.Timestamp(now or datetime.now(ZoneInfo('Asia/Seoul')))
    now = now.tz_localize('Asia/Seoul') if now.tzinfo is None else now.tz_convert('Asia/Seoul')
    cutoff = now.tz_localize(None).normalize()
    names = dict(sorted((str(t).zfill(6), str(n)) for t, n in dict(ticker_names).items()))
    snapshot = {'names': names, 'evaluation_date': None, 'knowledge_cutoff': now.isoformat(),
                'generated_at': now.isoformat(), 'run_status': 'COMPLETE', 'errors': [],
                'data': pd.DataFrame(), 'benchmark': pd.Series(dtype=float),
                'sessions': pd.DatetimeIndex([]), 'source_revision': 'LS_DB_REVISION_UNAVAILABLE'}
    if not names:
        snapshot.update(run_status='BLOCKED', errors=['EMPTY_UNIVERSE'])
        return snapshot
    requested = pd.Timestamp(evaluation_date).normalize() if evaluation_date else None
    if requested is not None and requested >= cutoff:
        snapshot.update(run_status='BLOCKED', errors=['DATA_NOT_FINAL'], evaluation_date=str(requested.date()))
        return snapshot
    try:
        with sqlite3.connect(Path(db_path).resolve().as_uri()+'?mode=ro', uri=True) as conn:
            placeholders = ','.join('?' for _ in names)
            last = conn.execute(f'SELECT MAX(date) FROM stock_price WHERE ticker IN ({placeholders}) AND date < ?',
                                (*names, cutoff.strftime('%Y%m%d'))).fetchone()[0]
            if last is None:
                snapshot.update(run_status='BLOCKED', errors=['NO_COMPLETED_DB_DATA'])
                return snapshot
            date = requested if requested is not None else pd.to_datetime(str(last), format='%Y%m%d')
            snapshot['evaluation_date'] = str(date.date())
            start = date-pd.Timedelta(days=900)
            calendar = conn.execute('SELECT DISTINCT date FROM stock_price WHERE date BETWEEN ? AND ? ORDER BY date',
                                    (start.strftime('%Y%m%d'), date.strftime('%Y%m%d'))).fetchall()
            data = pd.read_sql_query(f'SELECT ticker,date,open,high,low,close,volume,value FROM stock_price '
                                     f'WHERE ticker IN ({placeholders}) AND date BETWEEN ? AND ? ORDER BY ticker,date',
                                     conn, params=(*names, start.strftime('%Y%m%d'), date.strftime('%Y%m%d')))
    except (sqlite3.Error, pd.errors.DatabaseError, OSError):
        snapshot.update(run_status='BLOCKED', errors=['DATABASE_UNAVAILABLE'])
        return snapshot
    try:
        benchmark = (benchmark_loader or download_benchmark)(start, date)
        if isinstance(benchmark, pd.DataFrame):
            benchmark = benchmark['close']
        benchmark = benchmark.copy()
        benchmark.index = pd.DatetimeIndex(benchmark.index).tz_localize(None).normalize()
        benchmark = benchmark.loc[(benchmark.index >= start) & (benchmark.index <= date)].sort_index()
        if benchmark.empty:
            raise ValueError('empty benchmark')
    except Exception:
        benchmark = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
        snapshot['errors'].append('BENCHMARK_UNAVAILABLE')
        snapshot['run_status'] = 'PARTIAL'
    sessions = pd.DatetimeIndex(pd.to_datetime([str(r[0]) for r in calendar], format='%Y%m%d'))
    sessions = sessions.union(benchmark.dropna().index).unique().sort_values()
    if requested is not None and date not in sessions:
        # Absence from an observed calendar cannot prove an official holiday.
        snapshot.update(run_status='BLOCKED', errors=['REQUESTED_SESSION_UNOBSERVED'])
        return snapshot
    sessions = sessions[sessions <= date][-401:]  # Q(d-1) also receives 400 sessions.
    data['date'] = pd.to_datetime(data['date'].astype(str), format='%Y%m%d')
    data = data[data['date'].isin(sessions)].copy()
    data['turnover_krw'] = pd.to_numeric(data.pop('value'), errors='coerce') * 1000000
    data = data.sort_values(['ticker', 'date']).reset_index(drop=True)
    snapshot.update(data=data, benchmark=benchmark, sessions=sessions)
    return snapshot


def _error_row(ticker, name, date, reason):
    return {'ticker': ticker, 'security_id': 'KOSPI:'+ticker, 'name': name, 'market': 'KOSPI',
            'evaluation_date': date, 'watch_status': 'UNKNOWN', 'prebreakout_status': 'UNKNOWN',
            'signal_status': 'UNKNOWN', 'candidate_status': 'UNKNOWN', 'verified_candidate_status': 'UNKNOWN',
            'display_state': 'UNKNOWN', 'score': None, 'rank': None, 'conditions': [],
            'reasons': [reason], 'order_eligible': False, 'watch_setup': None, 'prebreakout_setup': None}


def screen(evaluation_date=None, profile=PROFILE, knowledge_cutoff=None, *, ticker_names=None,
           db_path='db/stock.db', benchmark_loader=None):
    """Historical requests use current/revised DB data, explicitly labelled research."""
    config = resolve_config(profile)
    config_hash = digest(config)
    if ticker_names is None:
        path = Path(__file__).resolve().parents[1]/'screener/kospi200_2025.csv'
        universe = pd.read_csv(path, dtype={'ticker': str})
        ticker_names = dict(zip(universe['ticker'], universe['name']))
    started = time.perf_counter()
    snapshot = load_snapshot(ticker_names, evaluation_date, db_path=db_path,
                             now=knowledge_cutoff, benchmark_loader=benchmark_loader)
    records = [{key: None if pd.isna(value) else str(value.date()) if isinstance(value, pd.Timestamp) else str(value)
                for key, value in record.items()} for record in snapshot['data'].to_dict('records')]
    benchmark_records = [[str(d.date()), None if pd.isna(v) else str(v)] for d, v in snapshot['benchmark'].items()]
    input_hash = digest({'names': snapshot['names'], 'data': records, 'benchmark': benchmark_records,
                         'sessions': [str(d.date()) for d in snapshot['sessions']],
                         'asof': snapshot['evaluation_date'], 'config_hash': config_hash,
                         'source_revision': snapshot['source_revision'], 'errors': snapshot['errors']})
    run = {'schema_version': '1.0.0', 'strategy_version': config['strategy_version'], 'scoring_version': config['scoring_version'],
           'run_id': input_hash[:16], 'evaluation_date': snapshot['evaluation_date'],
           'knowledge_cutoff': snapshot['knowledge_cutoff'], 'generated_at': snapshot['generated_at'],
           'profile_name': profile, 'config_hash': config_hash, 'input_hash': input_hash,
           'resolved_config': config, 'replay_mode': 'RESEARCH_REVISED_DATA',
           'run_status': snapshot['run_status'], 'errors': snapshot['errors'],
           'limitations': LIMITATIONS, 'watchlist': [], 'breakout_list': [],
           'watch_ranking': [], 'breakout_ranking': [], 'rows': [],
           'order_eligible': False,
           'data_manifest': {'price_source': 'LS stock_price (t1305)', 'benchmark_source': 'Yahoo ^KS11 Close',
                             'source_revision': snapshot['source_revision'], 'adjustment_basis': 'UNVERIFIED',
                             'calendar_version': config['calendar'], 'tick_schedule': config['tick_schedule'],
                             'tick_source': TICK_SOURCE, 'universe_hash': digest(snapshot['names']),
                             'session_count': len(snapshot['sessions']), 'row_count': len(records)}}
    if run['run_status'] != 'BLOCKED':
        groups = {str(t): group.set_index('date') for t, group in snapshot['data'].groupby('ticker')}
        empty = pd.DataFrame(columns=Bars.columns, index=pd.DatetimeIndex([]))
        for ticker, name in snapshot['names'].items():
            try:
                frame = groups.get(ticker, empty)
                if pd.Timestamp(run['evaluation_date']) not in frame.index:
                    row = _error_row(ticker, name, run['evaluation_date'], 'MISSING_EVALUATION_DATE')
                else:
                    row = evaluate_stock(ticker, name, frame, snapshot['benchmark'], snapshot['sessions'], profile=profile)
            except Exception as exc:
                row = _error_row(ticker, name, run['evaluation_date'], 'EVALUATION_ERROR:'+type(exc).__name__)
                run['run_status'] = 'PARTIAL'
            row['input_hash'], row['source_revision'] = input_hash, snapshot['source_revision']
            run['rows'].append(row)
        run['watch_ranking'] = rank_results(run['rows'], 'WATCH')
        run['breakout_ranking'] = rank_results(run['rows'], 'BREAKOUT_OBSERVED')
        run['watchlist'] = run['watch_ranking'][:10]
        run['breakout_list'] = run['breakout_ranking'][:10]
        ranks = {r['ticker']: r['rank'] for r in run['watch_ranking']+run['breakout_ranking']}
        for row in run['rows']:
            row['rank'] = ranks.get(row['ticker'])
    else:
        run['rows'] = [_error_row(t, n, run['evaluation_date'], '|'.join(run['errors'])) for t, n in snapshot['names'].items()]
    counts = dict(sorted(Counter(row['candidate_status'] for row in run['rows']).items()))
    reasons = dict(sorted(Counter(reason for row in run['rows'] for reason in set(row['reasons'])).items()))
    run['summary'] = {'universe_count': len(snapshot['names']), 'status_counts': counts, 'reason_counts': reasons,
                      'watch_count': len(run['watch_ranking']), 'breakout_count': len(run['breakout_ranking']),
                      'technical_unknown_warning': counts.get('UNKNOWN', 0) > len(snapshot['names'])*.05,
                      'metadata_unverified_count': len(snapshot['names']),
                      'elapsed_seconds': round(time.perf_counter()-started, 3)}
    run['_snapshot'] = {'data': records, 'benchmark': benchmark_records,
                        'sessions': [str(d.date()) for d in snapshot['sessions']], 'names': snapshot['names']}
    return run


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name+'.', suffix='.tmp', delete=False) as f:
            temp = f.name
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)


def persist_run(run, archive_dir='data/qullamaggie'):
    """Immutable input revisions, then atomically publish one pointer per as-of date.

    No notification events are emitted. Same-input reruns reuse the same revision;
    changed-input revisions keep old snapshots and record removed setup candidates.
    """
    directory = Path(archive_dir)/(run['evaluation_date'] or 'unavailable')/run['config_hash']
    path = directory/(run['input_hash']+'.json')
    pointer = directory/'latest.json'
    stored = serialise(run)
    stored['diagnostics_ref'] = str(path.resolve())
    old = json.loads(pointer.read_text()) if pointer.exists() else None
    if not path.exists():
        prior_setups = set(old.get('candidate_setup_ids', [])) if old else set()
        current = {r['setup_id'] for r in run['watch_ranking']+run['breakout_ranking']}
        stored['revision'] = {'previous_input_hash': old['input_hash'] if old else None,
                              'retracted_setup_ids': sorted(prior_setups-current)}
        atomic_write(path, json.dumps(stored, ensure_ascii=False, separators=(',', ':'), allow_nan=False))
    atomic_write(pointer, json.dumps({'input_hash': run['input_hash'], 'file': path.name,
        'candidate_setup_ids': sorted({r['setup_id'] for r in run['watch_ranking']+run['breakout_ranking']})},
        ensure_ascii=False, indent=2))
    run['diagnostics_ref'] = str(path.resolve())
    return path


def _fmt(value, digits=2):
    return '—' if value is None else f'{value:,.{digits}f}'


def render_report(run):
    """Server-rendered report: usable offline, without remote fonts or scripts."""
    config = run['resolved_config']
    profile_label = '원문 기준' if run['profile_name'] == STRICT_PROFILE else '소폭 완화 기준 (기본)'
    def table(rows, kind):
        if not rows:
            return '<p class="empty">조건을 모두 충족한 종목이 없습니다. 진단에서 제외 사유를 확인하세요.</p>'
        body = []
        for row in rows:
            setup = row['prebreakout_setup'] if kind == 'breakout' else row['watch_setup']
            f = setup['features']
            code = escape(row['ticker'], quote=True)
            body.append('<tr>'+''.join(f'<td>{v}</td>' for v in [row['rank'],
                f'<a href="https://stockeasy.intellio.kr/stock-analysis/stock-info/{code}" target="_blank" rel="noopener noreferrer">{escape(row["name"])}<small>{code}</small></a>',
                _fmt(row['score']), _fmt(f.get('prior_run_pct'))+'%',
                f'{f.get("base_sessions", "—")}일 / {_fmt(f.get("base_depth_pct"))}%',
                _fmt(f.get('rs60_pp'))+'%p', _fmt(f.get('volume_dryup_ratio'))+'배',
                _fmt(f.get('ntr_contraction_ratio'))+'배', _fmt(f.get('pivot_adj'), 0),
                _fmt(f.get('pivot_distance_pct'))+'%',
                _fmt(row['daily_features'].get('breakout_volume_ratio'))+'배' if kind == 'breakout' else '돌파 대기',
                escape(setup['asof'])])+ '</tr>')
        headers = ['순위', '종목', '점수', '선행 상승', '조정 기간 / 깊이', 'RS60', '거래량 감소',
                   '진폭 수렴', 'Pivot(원)', 'Pivot 거리', '돌파 거래량', '셋업 기준일']
        return '<div class="scroll"><table><thead><tr>'+''.join(f'<th>{h}</th>' for h in headers)+'</tr></thead><tbody>'+''.join(body)+'</tbody></table></div>'
    diagnostics = []
    for row in run['rows']:
        conditions = []
        for c in row['conditions']:
            value = c['value']
            text = json.dumps(serialise(value), ensure_ascii=False) if isinstance(value, (dict, list)) else str(value) if value is not None else '판정 불가'
            conditions.append('<tr>'+''.join(f'<td>{escape(str(v))}</td>' for v in [c['asof'], c['rule_id'],
                RULES[c['rule_id']][0], c['status'], text, c['threshold'], ', '.join(c['reason_codes'])])+'</tr>')
        diagnostics.append(f'<details class="diagnostic"><summary>{escape(row["name"])} ({escape(row["ticker"])}) · {row["display_state"]}</summary>'
                           '<div class="scroll"><table><tr><th>기준일</th><th>규칙</th><th>조건</th><th>상태</th><th>실제값</th><th>기준값</th><th>사유</th></tr>'+
                           ''.join(conditions)+'</table></div><p>'+escape(', '.join(row['reasons']))+'</p></details>')
    summary = run['summary']
    counts = summary['status_counts']
    reason_labels = {v[1]: v[0] for v in RULES.values()}
    reason_summary = ' · '.join(f'{reason_labels.get(reason, reason)} {count}' for reason, count in summary['reason_counts'].items()
                               if reason != 'SECURITY_STATUS_UNAVAILABLE')
    notices = ''.join('<li>'+escape(text)+'</li>' for text in run['limitations'])
    errors = '<p class="notice">'+escape(' / '.join(run['errors']))+'</p>' if run['errors'] else ''
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>쿨라매기 종목 추천 · {run['evaluation_date'] or '데이터 없음'}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#0b1120;color:#e5e7eb;font:15px/1.6 system-ui,sans-serif;padding:32px}}main{{max-width:1500px;margin:auto}}
h1{{margin-bottom:8px}}h2{{font-size:21px}}p,li,small{{color:#aebbd0}}small{{display:block}}section{{background:#141e31;border:1px solid #29364d;border-radius:14px;padding:24px;margin:22px 0}}
.cards{{display:flex;gap:16px;flex-wrap:wrap}}.card{{flex:1;min-width:180px;background:#182640;border-radius:12px;padding:18px}}.card b{{display:block;color:#a5b4fc;font-size:30px}}
.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{padding:12px;text-align:right;border-bottom:1px solid #2a374f;white-space:nowrap}}th{{color:#b8c7df}}td:nth-child(2){{text-align:left}}
a{{color:#a5b4fc;text-decoration:none}}.notice,.empty{{background:#302b1d;border-radius:8px;padding:16px;color:#f4d99c}}details{{margin:14px 0}}summary{{cursor:pointer}}.diagnostic{{border-top:1px solid #29364d;padding-top:12px}}
@media(max-width:700px){{body{{padding:14px}}section{{padding:16px}}h1{{font-size:26px}}}}
</style></head><body><main><small>KOSPI200 · FIRST BASE · 관측 프로필</small><h1>쿨라매기 종목 추천</h1><p>적용 조건: <b>{profile_label}</b></p>
<p>데이터 기준일: <b>{run['evaluation_date'] or '확인 불가'}</b> · 생성: {escape(run['generated_at'])} · 실행 상태: {run['run_status']}</p>
<p class="notice">60주선 위의 강한 선행 상승 → 첫 조정 → 가격·거래량 수렴을 찾습니다. 미확인 거래 상태·수정 기준이 있어 확정 매매 신호가 아닌 관측 후보입니다.</p>{errors}
<div class="cards"><div class="card">분석 대상<b>{summary['universe_count']}</b></div><div class="card">관찰 후보<b>{summary['watch_count']}</b></div><div class="card">평가일 돌파 후보<b>{summary['breakout_count']}</b></div><div class="card">기술 판정 불가<b>{counts.get('UNKNOWN', 0)}</b></div></div>
<section><h2>관찰 후보 · 상위 10종목</h2><p>모든 기술 조건을 통과하고 Pivot 아래에서 수렴 중인 종목입니다. 돌파 가격은 표의 Pivot보다 높은 첫 유효 호가입니다.</p>{table(run['watchlist'], 'watch')}</section>
<section><h2>평가일 돌파 후보 · 상위 10종목</h2><p>전일 셋업을 고정해 평가일 종가 돌파·거래량 1.5배·갭/이격 5% 이내·종가 위치 70% 이상을 확인합니다. 점수는 전일 셋업 기준입니다.</p>{table(run['breakout_list'], 'breakout')}</section>
<section><h2>진단 보기</h2><p>기술 조건 미충족 {counts.get('FAIL', 0)}종목 · 판정 불가 {counts.get('UNKNOWN', 0)}종목. 전 종목의 거래 상태·수정 기준은 미검증입니다.</p><p>사유별 중복 집계: {escape(reason_summary or '없음')}</p>{''.join(diagnostics)}</section>
<section><h2>계산 기준과 데이터 한계</h2><ul>{notices}</ul><p>선행 상승 30% 이상 · 조정 10~40일/깊이 3~{config['base_depth_max_pct']}% · 평균 거래대금 50억원 이상. 조건 미충족 종목으로 수를 채우지 않습니다.</p>
<p>진폭 비율 ≤ {config['ntr_contraction_ratio_max']} · 최근 박스 폭 ≤ {config['tight_range_max_pct']}% · 고점 거래량 대비 ≤ {config['volume_dryup_ratio_max']} · 조정 초반 거래량 대비 ≤ {config['base_volume_ratio_max']} · Pivot 거리 0~{config['pivot_distance_max_pct']}%.</p>
<p>점수 산식은 기존 기준을 유지합니다. 완화로 추가된 구간은 해당 항목 0점일 수 있으며 최소 점수로 제외하지 않습니다.</p>
<p>점수는 선행 상승 15 + 상대강도 20 + 진폭 수렴 20 + 거래량 감소 20 + 조정 깊이 10 + Pivot 접근 15점이며, 예상 수익률이 아닙니다.</p>
<p>호가 기준: <a href="{TICK_SOURCE}">KRX 공식 호가가격단위</a> · 프로필 {run['profile_name']} · 버전 {run['strategy_version']}<br>입력 {run['input_hash'][:16]} · 설정 {run['config_hash'][:16]}</p></section></main></body></html>'''


def generate_qullamaggie_report(ticker_names=None, evaluation_date=None, *, db_path='db/stock.db',
                                output_dir='reports', archive_dir='data/qullamaggie',
                                knowledge_cutoff=None, benchmark_loader=None, profile=PROFILE):
    run = screen(evaluation_date, profile=profile, ticker_names=ticker_names, db_path=db_path,
                 knowledge_cutoff=knowledge_cutoff, benchmark_loader=benchmark_loader)
    persist_run(run, archive_dir)
    path = Path(output_dir)/f'qullamaggie_{run["evaluation_date"] or "unavailable"}.html'
    atomic_write(path, render_report(run))
    print(f'쿨라매기 분석: 기준일 {run["evaluation_date"]}, 관찰 {run["summary"]["watch_count"]}개, '
          f'돌파 {run["summary"]["breakout_count"]}개, {run["summary"]["elapsed_seconds"]:.2f}초')
    print(f'보고서: {path.resolve()}')
    return str(path.resolve())
