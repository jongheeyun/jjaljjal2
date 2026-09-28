"""Read-only MA200 report screening using the existing LS daily-price database.

This adapted profile uses stored prices and net-buy SHARES. Corporate-action and
finality metadata are absent, so it ranks observed candidates and emits no signals.
"""
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

import pandas as pd

PROFILE = {
    'strategy_id': 'ma200_report_candidates', 'strategy_version': '1.0',
    'ma_short': 60, 'ma_long': 200, 'slope_sessions': 20,
    'distance_min_pct': -3, 'distance_max_pct': 5, 'rs_sessions': 60,
    'rs_min_pp': 0, 'flow_sessions': 20, 'flow_unit': 'SHARES',
    'volume_sessions': 20, 'volume_ratio_min': 1.5,
    'price_basis': 'LS_STORED_CLOSE_ADJUSTMENT_UNVERIFIED',
    'breakout_policy': 'SAME_DAY_RANKING_PRIORITY', 'limit': 10,
    'ranking': ['breakout_desc', 'rs60_desc', 'absolute_distance_asc', 'ticker_asc'],
}
CONFIG_HASH = hashlib.sha256(json.dumps(PROFILE, sort_keys=True).encode()).hexdigest()
COLUMNS = ['close', 'volume', 'foreign_investor_volume', 'institution_volume']
LIMITATIONS = [
    '수급은 순매수대금 대신 LS DB의 외국인·기관 순매수 수량(주)을 사용합니다.',
    '저장 종가의 분할·배당 수정 기준과 거래량 환산 기준은 미검증입니다.',
    '공식 거래일 달력 대신 DB 전체 거래일과 KOSPI 관측일의 합집합을 사용합니다.',
    '당일 데이터는 제외합니다. 확정 시각·공식 거래정지 정보가 없어 관측 후보로만 제공합니다.',
    '최근 220거래일의 종가·거래량이 필요하며, 누락 또는 거래량 0인 날이 있으면 추천에서 제외합니다.',
    '당일 돌파·거래량 1.5배는 우선순위 조건입니다. 추천 자체의 필수 조건은 아닙니다.',
]


def and3(*statuses):
    return 'FAIL' if 'FAIL' in statuses else 'UNKNOWN' if 'UNKNOWN' in statuses else 'PASS'


def _condition(value=None, reasons=()):
    return {'status': 'UNKNOWN' if value is None else 'PASS' if value else 'FAIL',
            'reason_codes': list(reasons)}


def _normalise(frame):
    result = frame.copy()
    result.index = pd.DatetimeIndex(pd.to_datetime(result.index)).tz_localize(None).normalize()
    return result.sort_index()


def screen_stock(ticker, name, frame, benchmark, sessions, evaluation_date):
    """Evaluate a single common date; never fill missing sessions or use future rows."""
    t = pd.Timestamp(evaluation_date).normalize()
    dates = pd.DatetimeIndex(sessions).tz_localize(None).normalize().unique().sort_values()
    dates = dates[dates <= t][-220:]
    frame = _normalise(frame).reindex(columns=COLUMNS)
    frame = frame.loc[frame.index <= t]
    benchmark = _normalise(benchmark.to_frame('benchmark'))
    benchmark = benchmark.loc[benchmark.index <= t]
    conflicts = {}
    duplicate_removed = False
    for data in [frame, benchmark]:
        counts = data.groupby(level=0).nunique(dropna=False)
        for column in data.columns:
            conflicts[column] = set(counts.index[counts[column] > 1])
        duplicate_removed |= data.reset_index().duplicated().any()
    frame = frame[~frame.index.duplicated(keep='first')].reindex(dates)
    benchmark = benchmark[~benchmark.index.duplicated(keep='first')].reindex(dates)
    conditions, metrics = {}, {}

    def window(column, size, offset=0):
        stop = len(dates) - offset
        if stop < size or len(dates) == 0 or dates[-1] != t:
            return None, ['INSUFFICIENT_HISTORY']
        idx = dates[stop-size:stop]
        source = benchmark if column == 'benchmark' else frame
        if conflicts[column].intersection(idx):
            return None, ['CONFLICTING_DUPLICATE']
        values = []
        for raw in source.loc[idx, column]:
            try:
                value = Decimal(str(raw))
            except (InvalidOperation, ValueError):
                return None, ['INVALID_OR_MISSING_VALUE']
            if not value.is_finite():
                return None, ['MISSING_SESSION_OR_VALUE']
            if column in ('close', 'benchmark') and value <= 0:
                return None, ['NONPOSITIVE_PRICE']
            if column == 'volume' and value < 0:
                return None, ['NEGATIVE_VOLUME']
            values.append(value)
        return values, []

    def judge(key, dependencies, calculation):
        errors = sorted({reason for _, reasons in dependencies for reason in reasons})
        if errors:
            conditions[key] = _condition(reasons=errors)
        else:
            passed = bool(calculation(*[values for values, _ in dependencies]))
            conditions[key] = _condition(passed, () if passed else (key.upper() + '_NOT_MET',))

    c = window('close', 1)
    c60, old60 = window('close', 60), window('close', 60, 20)
    c200, old200 = window('close', 200), window('close', 200, 20)
    prev200, prev_c = window('close', 200, 1), window('close', 1, 1)
    prices, index = window('close', 61), window('benchmark', 61)
    vol, basevol = window('volume', 1), window('volume', 20, 1)
    judge('distance', [c, c200], lambda x, y: 97 * sum(y) <= 20000 * x[0] <= 105 * sum(y))
    judge('above_ma60', [c, c60], lambda x, y: 60 * x[0] > sum(y))
    judge('slope_ma60', [c60, old60], lambda x, y: sum(x) > sum(y))
    judge('slope_ma200', [c200, old200], lambda x, y: sum(x) >= sum(y))
    judge('rs', [prices, index], lambda x, y: x[-1] * y[0] > y[-1] * x[0])
    for key, column in [('foreign_flow', 'foreign_investor_volume'), ('institution_flow', 'institution_volume')]:
        flow = window(column, 20)
        judge(key, [flow], lambda x: sum(x) > 0)
        metrics[key + '_20d'] = float(sum(flow[0])) if flow[0] is not None else None
    judge('cross', [prev_c, prev200, c, c200],
          lambda a, b, x, y: 200 * a[0] <= sum(b) and 200 * x[0] > sum(y))
    if basevol[0] is not None and sum(basevol[0]) == 0:
        conditions['volume_confirmation'] = _condition(reasons=['ZERO_VOLUME_BASELINE'])
    else:
        judge('volume_confirmation', [vol, basevol], lambda x, y: 20 * x[0] >= Decimal('1.5') * sum(y))

    # A zero-volume day is a conservative exclusion, not a verified halt diagnosis.
    history, all_vol = window('close', 220), window('volume', 220)
    judge('eligibility', [history, all_vol], lambda _, v: all(x > 0 for x in v))
    if vol[0] is not None and vol[0][0] == 0:
        conditions['eligibility'] = _condition(False, ['CURRENT_ZERO_VOLUME'])
    elif all_vol[0] is not None and 0 in all_vol[0]:
        conditions['eligibility'] = _condition(reasons=['ZERO_VOLUME_IN_WINDOW'])

    def metric(key, dependencies, calculation):
        metrics[key] = (float(calculation(*[x for x, _ in dependencies]))
                        if all(x is not None for x, _ in dependencies) else None)

    metric('close', [c], lambda x: x[0])
    metric('ma60', [c60], lambda x: sum(x) / 60)
    metric('ma200', [c200], lambda x: sum(x) / 200)
    metric('distance_ma200_pct', [c, c200], lambda x, y: (200 * x[0] / sum(y) - 1) * 100)
    metric('slope_ma60_pct', [c60, old60], lambda x, y: (sum(x) / sum(y) - 1) * 100)
    metric('slope_ma200_pct', [c200, old200], lambda x, y: (sum(x) / sum(y) - 1) * 100)
    metric('rs60_pp', [prices, index], lambda x, y: 100 * (x[-1] / x[0] - y[-1] / y[0]))
    metric('stock_return_60d_pct', [prices], lambda x: 100 * (x[-1] / x[0] - 1))
    metric('benchmark_return_60d_pct', [index], lambda x: 100 * (x[-1] / x[0] - 1))
    metric('volume_avg20', [basevol], lambda x: sum(x) / 20)
    metrics['volume_ratio'] = None
    if basevol[0] is not None and sum(basevol[0]) > 0:
        metric('volume_ratio', [vol, basevol], lambda x, y: 20 * x[0] / sum(y))
    candidate = and3(*(conditions[k]['status'] for k in
                       ['distance', 'above_ma60', 'slope_ma60', 'slope_ma200', 'rs',
                        'foreign_flow', 'institution_flow', 'eligibility']))
    breakout = and3(conditions['cross']['status'], conditions['volume_confirmation']['status'])
    return {
        'ticker': str(ticker), 'name': str(name), 'evaluation_date': t.strftime('%Y-%m-%d'),
        'metrics': metrics, 'conditions': conditions, 'candidate_status': candidate,
        'breakout_status': breakout,
        'breakout_date': t.strftime('%Y-%m-%d') if conditions['cross']['status'] == 'PASS' else None,
        'signal_status': and3(candidate, breakout, 'UNKNOWN'), 'emit_signal': False,
        'reason_codes': sorted({r for v in conditions.values() for r in v['reason_codes']} |
                               {'ADJUSTMENT_AND_FINALITY_UNVERIFIED'}),
        'identical_duplicates_removed': bool(duplicate_removed),
    }


def rank_candidates(results):
    candidates = [r for r in results if r['candidate_status'] == 'PASS']
    candidates.sort(key=lambda r: (r['breakout_status'] != 'PASS', -r['metrics']['rs60_pp'],
                                  abs(r['metrics']['distance_ma200_pct']), r['ticker']))
    return [dict(row, rank=i + 1) for i, row in enumerate(candidates[:PROFILE['limit']])]


def build_recommendations(ticker_names, benchmark, *, db_path='db/stock.db', now=None):
    """Read the existing DB only. Use one completed date for every candidate."""
    now = pd.Timestamp(now or datetime.now(ZoneInfo('Asia/Seoul')))
    now = now.tz_localize('Asia/Seoul') if now.tzinfo is None else now.tz_convert('Asia/Seoul')
    cutoff = now.tz_localize(None).normalize()  # No same-day unfinalized rows.
    benchmark = _normalise(benchmark.to_frame('benchmark'))['benchmark']
    benchmark = benchmark.loc[benchmark.index < cutoff]
    report = {
        'profile': PROFILE, 'config_hash': CONFIG_HASH, 'evaluated_at': now.isoformat(),
        'evaluation_date': None, 'universe_count': len(ticker_names), 'pass_count': 0,
        'recommendations': [], 'results': [], 'status_counts': {}, 'reason_counts': {},
        'limitations': LIMITATIONS, 'error': None, 'stale_sessions': None,
        'source': 'LS stock_price + Yahoo ^KS11 observed Close',
    }
    tickers = list(ticker_names)
    if not tickers:
        report['error'] = '분석할 KOSPI200 종목이 없습니다.'
        return report
    try:
        # mode=ro prevents creation of an empty DB or any changes to the trading DB.
        with sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True) as conn:
            last = conn.execute(
                f"SELECT MAX(date) FROM stock_price WHERE ticker IN ({','.join('?' for _ in tickers)}) AND date < ?",
                (*tickers, cutoff.strftime('%Y%m%d'))).fetchone()[0]
            if last is None:
                report['error'] = '완료된 거래일의 DB 일봉이 없습니다.'
                return report
            t = pd.to_datetime(str(last), format='%Y%m%d')
            start = (t - pd.Timedelta(days=600)).strftime('%Y%m%d')
            data = pd.read_sql_query(
                f"SELECT ticker, date, {', '.join(COLUMNS)} FROM stock_price WHERE ticker IN ({','.join('?' for _ in tickers)}) AND date BETWEEN ? AND ?",
                conn, params=(*tickers, start, t.strftime('%Y%m%d')))
            calendar = pd.read_sql_query('SELECT DISTINCT date FROM stock_price WHERE date BETWEEN ? AND ? ORDER BY date',
                                         conn, params=(start, t.strftime('%Y%m%d')))
    except (sqlite3.Error, pd.errors.DatabaseError, OSError):
        report['error'] = '종목 추천용 DB를 읽지 못했습니다. 일봉 DB를 확인해 주세요.'
        return report
    report['evaluation_date'] = t.strftime('%Y-%m-%d')
    data['date'] = pd.to_datetime(data['date'].astype(str), format='%Y%m%d')
    sessions = pd.DatetimeIndex(pd.to_datetime(calendar['date'].astype(str), format='%Y%m%d'))
    sessions = sessions.union(benchmark.dropna().index).sort_values()
    sessions = sessions[(sessions <= t) & (sessions >= pd.Timestamp(start))]
    groups = {str(k): v.set_index('date')[COLUMNS] for k, v in data.groupby('ticker')}
    empty = pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([]))
    results = [screen_stock(ticker, name, groups.get(ticker, empty), benchmark, sessions, t)
               for ticker, name in ticker_names.items()]
    report['results'] = results
    report['recommendations'] = rank_candidates(results)
    report['status_counts'] = dict(Counter(r['candidate_status'] for r in results))
    report['pass_count'] = report['status_counts'].get('PASS', 0)
    report['reason_counts'] = dict(Counter(reason for r in results for reason in r['reason_codes']
                                          if reason != 'ADJUSTMENT_AND_FINALITY_UNVERIFIED'))
    report['stale_sessions'] = int((benchmark.dropna().index > t).sum())
    # Keep dated input fingerprints with the report; historical DB revisions are unavailable.
    fingerprint = hashlib.sha256()
    for obj in [data.sort_values(['ticker', 'date']).reset_index(drop=True), benchmark.loc[benchmark.index <= t], pd.Series(sessions)]:
        fingerprint.update(pd.util.hash_pandas_object(obj, index=True).values.tobytes())
    report['input_hash'] = fingerprint.hexdigest()
    return report
