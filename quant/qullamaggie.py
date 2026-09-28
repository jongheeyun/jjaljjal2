"""Pure KOSPI first-base calculations. No broker, account or notification access.

The default profile modestly relaxes base shape and volume thresholds.
The original DB_OBSERVED profile remains available for reproducible comparisons.
It explicitly separates observed technical candidates from verified data/status.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_EVEN
import hashlib
import json
from statistics import median

import pandas as pd

D = Decimal
VERSION = '1.1.0'
SCORING_VERSION = '1.0.0'
STRICT_PROFILE = 'KOSPI200_DB_OBSERVED_V1'
PROFILE = 'KOSPI200_DB_RELAXED_V1'
TICK_SOURCE = 'https://global.krx.co.kr/contents/GLB/06/0602/0602010201/GLB0602010201T3.jsp'
STRICT_CONFIG = {
    'strategy_id': 'QM_KR_FIRST_BASE_V1', 'strategy_version': '1.0.0',
    'scoring_version': SCORING_VERSION, 'profile_name': STRICT_PROFILE, 'universe': 'KOSPI200_CSV',
    'weekly_sma_period': 60, 'daily_fast_sma_period': 20, 'daily_slow_sma_period': 60,
    'fast_slope_lookback': 5, 'slow_slope_lookback': 20, 'rs_lookback': 60,
    'rs_min_pp_exclusive': 0, 'liquidity_window': 20, 'min_avg_turnover_krw': 5000000000,
    'peak_lookback': 63, 'pole_min_sessions': 5, 'pole_max_sessions': 63,
    'prior_run_min_pct': 30, 'previous_pullback_min_drawdown_pct': 8,
    'previous_pullback_min_consecutive_sessions': 5, 'allowed_previous_pullbacks': 0,
    'base_min_sessions': 10, 'base_max_sessions': 40, 'base_depth_min_pct': 3,
    'base_depth_max_pct': 25, 'comparison_window': 5, 'late_low_ratio_min': 1,
    'support_ma20_tolerance_pct': 2, 'support_fraction_min': 0.8,
    'ntr_contraction_ratio_max': 0.7, 'tight_range_max_pct': 8,
    'pole_volume_window': 20, 'volume_dryup_ratio_max': 0.7,
    'base_volume_ratio_max': 0.8, 'pivot_distance_max_pct': 8,
    'breakout_volume_window': 20, 'breakout_volume_ratio_min': 1.5,
    'breakout_gap_max_pct': 5, 'breakout_extension_max_pct': 5,
    'breakout_close_location_min': 0.7, 'max_results_per_list': 10,
    'emit_order': False, 'eps_filter_enabled': False, 'market_regime_filter_enabled': False,
    'score_weights': [15, 20, 20, 20, 10, 15],
    'score_offsets': [30, 0, 0.70, 0.70, 25, 8],
    'score_divisors': [70, 30, 0.40, 0.40, 20, 8],
    'calendar': 'OBSERVED_SESSIONS_COMPLETED_CALENDAR_WEEKS',
    'tick_schedule': 'KRX_CASH_EQUITY_2023_01_25_VERIFIED_2026_09_28',
}


CONFIG = {
    **STRICT_CONFIG, 'strategy_version': VERSION, 'profile_name': PROFILE,
    'base_depth_max_pct': 28, 'ntr_contraction_ratio_max': 0.8,
    'tight_range_max_pct': 10, 'volume_dryup_ratio_max': 0.85,
    'base_volume_ratio_max': 0.9, 'pivot_distance_max_pct': 10,
}


def resolve_config(profile=PROFILE):
    configs = {STRICT_PROFILE: STRICT_CONFIG, PROFILE: CONFIG}
    if profile not in configs:
        raise ValueError('CONFIG_ERROR: 지원하지 않는 프로필: '+str(profile))
    return deepcopy(configs[profile])


def serialise(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: serialise(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [serialise(v) for v in value]
    return value


def digest(value):
    # Decimal strings preserve raw precision in fingerprints.
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     default=str, allow_nan=False).encode()).hexdigest()


CONFIG_HASH = digest(CONFIG)


def and3(*states):
    return 'FAIL' if 'FAIL' in states else 'UNKNOWN' if not states or 'UNKNOWN' in states else 'PASS'


def or3(*states):
    return 'PASS' if 'PASS' in states else 'UNKNOWN' if not states or 'UNKNOWN' in states else 'FAIL'


class DataIssue(Exception):
    pass


def number(raw):
    try:
        value = D(str(raw))
    except (InvalidOperation, ValueError):
        raise DataIssue('INVALID_OR_MISSING_VALUE') from None
    if not value.is_finite():
        raise DataIssue('INVALID_OR_MISSING_VALUE')
    return value


def ratio(a, b):
    if b <= 0:
        raise DataIssue('DIVISION_UNDEFINED')
    return a / b


def next_tick(price, asof):
    """Versioned KRX cash-stock tick table. No assumptions outside verified dates."""
    if pd.Timestamp(asof) < pd.Timestamp('2023-01-25'):
        raise DataIssue('TICK_RULE_UNVERIFIED')
    price = number(price)
    if price <= 0:
        raise DataIssue('INVALID_PRICE')
    bands = [(2000, 1), (5000, 5), (20000, 10), (50000, 50),
             (200000, 100), (500000, 500), (D('Infinity'), 1000)]
    for upper, tick in bands:
        if price < upper:
            return (price / tick).to_integral_value(rounding=ROUND_FLOOR) * tick + tick


def count_pullbacks(high, close, a, p):
    peak, streak, count = high[a], 0, 0
    for i in range(a + 1, p):
        peak = max(peak, high[i])
        if 100 * close[i] <= 92 * peak:
            streak += 1
            if streak == 5:
                count += 1
        else:
            streak = 0
    return count


def score_setup(f):
    clip = lambda x: min(D(1), max(D(0), x))
    components = {
        'prior_run': 15 * clip((f['prior_run_pct'] - 30) / 70),
        'relative_strength': 20 * clip(f['rs60_pp'] / 30),
        'contraction': 20 * clip((D('.70') - f['ntr_contraction_ratio']) / D('.40')),
        'volume': 20 * clip((D('.70') - f['volume_dryup_ratio']) / D('.40')),
        'depth': 10 * clip((25 - f['base_depth_pct']) / 20),
        'pivot': 15 * clip((8 - f['pivot_distance_pct']) / 8),
    }
    return sum(components.values()), components


class Bars:
    """Aligned Decimal arrays, with invalid/missing rows retained as errors."""
    columns = ['open', 'high', 'low', 'close', 'volume', 'turnover_krw']

    def __init__(self, frame, sessions, benchmark):
        self.dates = pd.DatetimeIndex(sessions).normalize()
        self.values = {col: [] for col in self.columns + ['index']}
        self.errors = {col: [] for col in self.values}
        frame = frame.copy()
        frame.index = pd.DatetimeIndex(frame.index).tz_localize(None).normalize()
        bench = benchmark.to_frame('index').copy()
        bench.index = pd.DatetimeIndex(bench.index).tz_localize(None).normalize()
        for data in [frame.reindex(columns=self.columns), bench]:
            counts = data.groupby(level=0).nunique(dropna=False)
            conflicts = {c: set(counts.index[counts[c] > 1]) for c in data.columns}
            data = data[~data.index.duplicated(keep='first')].reindex(self.dates)
            for col in data.columns:
                for date, raw in data[col].items():
                    error, value = None, None
                    try:
                        if date in conflicts[col]:
                            raise DataIssue('CONFLICTING_DUPLICATE')
                        value = number(raw)
                        if value < 0 or (col in ['open', 'high', 'low', 'close', 'index'] and value == 0):
                            raise DataIssue('INVALID_PRICE_OR_VOLUME')
                    except DataIssue as exc:
                        error = str(exc)
                    self.values[col].append(value)
                    self.errors[col].append(error)
        for i in range(len(self.dates)):
            if all(self.errors[c][i] is None for c in ['open', 'high', 'low', 'close']):
                o, h, l, c = [self.values[k][i] for k in ['open', 'high', 'low', 'close']]
                if not 0 < l <= min(o, c) <= max(o, c) <= h:
                    for col in ['open', 'high', 'low', 'close']:
                        self.errors[col][i] = 'INVALID_OHLC'

    def get(self, col, start, end):
        if start < 0 or end < start or end >= len(self.dates):
            raise DataIssue('INSUFFICIENT_HISTORY')
        errors = {e for e in self.errors[col][start:end+1] if e}
        if errors:
            raise DataIssue('|'.join(sorted(errors)))
        return self.values[col][start:end+1]

    def one(self, col, i):
        return self.get(col, i, i)[0]

    def mean(self, col, end, count):
        return sum(self.get(col, end-count+1, end)) / count

    def ntr(self, start, end):
        out = []
        for i in range(start, end+1):
            h, l, prev = self.one('high', i), self.one('low', i), self.one('close', i-1)
            out.append(100 * max(h-l, abs(h-prev), abs(l-prev)) / prev)
        return out

    def weekly_end_indices(self, t, week_ends=None):
        # An explicit calendar can identify shortened weeks; the observed fallback
        # only closes a week on Friday or after the calendar week has ended.
        dates = self.dates[:t+1]
        if week_ends is not None:
            ends = [i for i, date in enumerate(dates) if date in week_ends]
        else:
            weeks = dates.to_period('W-FRI')
            ends = [i for i, date in enumerate(dates)
                    if (i == t or weeks[i] != weeks[i+1])
                    and (date.weekday() == 4 or weeks[i] < weeks[-1])]
        return ends[-60:]

    def weekly(self, t, week_ends=None):
        ends = self.weekly_end_indices(t, week_ends)
        if len(ends) < 60:
            raise DataIssue('INSUFFICIENT_WEEKLY_HISTORY')
        return sum(self.one('close', i) for i in ends) / 60


RULES = {
    'U01': ('KOSPI200 구성종목', 'OUT_OF_UNIVERSE'), 'U02': ('종목 거래 상태', 'RESTRICTED_SECURITY'),
    'U03': ('20일 평균 거래대금 ≥ 50억원, 무거래 없음', 'LOW_LIQUIDITY_OR_ZERO_VOLUME'),
    'T01': ('종가 > 완성 주봉 60주선', 'BELOW_WEEKLY_MA60'),
    'T02': ('종가 > 60일선', 'BELOW_MA60'), 'T03': ('20일선 상승', 'MA20_NOT_RISING'),
    'T04': ('60일선 상승', 'MA60_NOT_RISING'), 'R01': ('KOSPI 대비 RS60 > 0', 'RS_NOT_POSITIVE'),
    'P01': ('선행 상승 ≥ 30%', 'PRIOR_RUN_TOO_SMALL'), 'P02': ('첫 조정', 'NOT_FIRST_PULLBACK'),
    'B01': ('조정 10~40일', 'BASE_DURATION_OUTSIDE_RANGE'),
    'B02': ('조정 깊이', 'BASE_DEPTH_OUTSIDE_RANGE'), 'B03': ('저점 유지', 'LOWS_DETERIORATING'),
    'B04': ('최근 5일 중 4일 이상 20일선 지지', 'MA20_SUPPORT_WEAK'),
    'C01': ('진폭 수렴 비율', 'RANGE_NOT_CONTRACTING'), 'C02': ('최근 5일 박스 폭', 'RANGE_TOO_WIDE'),
    'V01': ('고점 거래량 대비 비율', 'VOLUME_NOT_DRYING'),
    'V02': ('조정 초반 거래량 대비 비율', 'BASE_VOLUME_NOT_FALLING'),
    'X01': ('Pivot 거리', 'TOO_FAR_FROM_PIVOT'),
    'S00': ('전일 셋업 통과', 'PREBREAKOUT_SETUP_NOT_PASS'), 'S01': ('종가 돌파', 'NO_CLOSE_BREAKOUT'),
    'S02': ('돌파 거래량 ≥ 1.5배', 'BREAKOUT_VOLUME_WEAK'), 'S03': ('시가 갭 ≤ 5%', 'GAP_TOO_LARGE'),
    'S04': ('돌파 이격 0~5%', 'BREAKOUT_TOO_EXTENDED'), 'S05': ('종가 위치 ≥ 0.70', 'WEAK_BREAKOUT_CLOSE'),
    'S06': ('평가일 추세·RS 유지', 'TODAY_ELIGIBILITY_FAILED'),
    'S07': ('평가일 유효 봉·양수 거래량·호가', 'INVALID_BREAKOUT_DATA'),
}
TECH_RULES = [r for r in RULES if not r.startswith('S') and r != 'U02']


def condition(rule, date, calculate, test, threshold, unit='', operator=''):
    try:
        value = calculate()
        passed = test(value)
        return {'rule_id': rule, 'asof': str(date.date()), 'status': 'PASS' if passed else 'FAIL',
                'value': value, 'unit': unit, 'operator': operator, 'threshold': threshold,
                'reason_codes': [] if passed else [RULES[rule][1]]}
    except DataIssue as exc:
        return {'rule_id': rule, 'asof': str(date.date()), 'status': 'UNKNOWN', 'value': None,
                'unit': unit, 'operator': operator, 'threshold': threshold,
                'reason_codes': str(exc).split('|')}


def evaluate_filters(features, date, errors=None, *, profile=PROFILE):
    """Evaluate base filters without rounding or treating missing values as passes."""
    config = resolve_config(profile)
    c = lambda key: number(config[key])
    def get(key):
        if features.get(key) is None:
            raise DataIssue((errors or {}).get(key, 'DEPENDENCY_UNAVAILABLE'))
        return features[key]
    tests = [
        ('P01', 'prior_run_pct', lambda x: x >= c('prior_run_min_pct'), '>=30', '%'),
        ('P02', 'prior_pullback_count', lambda x: x == 0, '=0', '회'),
        ('B01', 'base_sessions', lambda x: 10 <= x <= 40, '10~40', '거래일'),
        ('B02', 'base_depth_pct', lambda x: 3 <= x <= c('base_depth_max_pct'), f"3~{config['base_depth_max_pct']}", '%'),
        ('B03', 'late_low_ratio', lambda x: x >= 1, '>=1.00', '배'),
        ('B04', 'support_fraction', lambda x: x >= D('.80'), '>=0.80', '비율'),
        ('C01', 'ntr_contraction_ratio', lambda x: x <= c('ntr_contraction_ratio_max'), f"<={config['ntr_contraction_ratio_max']}", '배'),
        ('C02', 'tight_range_pct', lambda x: x <= c('tight_range_max_pct'), f"<={config['tight_range_max_pct']}", '%'),
        ('V01', 'volume_dryup_ratio', lambda x: x <= c('volume_dryup_ratio_max'), f"<={config['volume_dryup_ratio_max']}", '배'),
        ('V02', 'base_volume_ratio', lambda x: x <= c('base_volume_ratio_max'), f"<={config['base_volume_ratio_max']}", '배'),
        ('X01', 'pivot_distance_pct', lambda x: 0 <= x <= c('pivot_distance_max_pct'), f"0~{config['pivot_distance_max_pct']}", '%'),
    ]
    return {code: condition(code, date, lambda k=key: get(k), predicate, threshold, unit)
            for code, key, predicate, threshold, unit in tests}


def evaluate_setup(bars, t, ticker, *, week_ends=None, profile=PROFILE):
    """Q(t), using only rows <= t. U02 remains UNKNOWN in the observed profile."""
    config = resolve_config(profile)
    f, errors, rules = {}, {}, {}
    date = bars.dates[t]

    def feature(key, calculation):
        try:
            f[key] = calculation()
        except DataIssue as exc:
            f[key], errors[key] = None, str(exc)
        return f[key]

    def get(key):
        if f.get(key) is None:
            raise DataIssue(errors.get(key, 'DEPENDENCY_UNAVAILABLE'))
        return f[key]

    def rule(code, calc, test, threshold, unit='', operator=''):
        rules[code] = condition(code, date, calc, test, threshold, unit, operator)

    feature('close', lambda: bars.one('close', t))
    feature('sma20', lambda: bars.mean('close', t, 20))
    feature('sma60', lambda: bars.mean('close', t, 60))
    feature('weekly_sma60', lambda: bars.weekly(t, week_ends))
    feature('slope20_pct', lambda: 100 * (get('sma20') / bars.mean('close', t-5, 20)-1))
    feature('slope60_pct', lambda: 100 * (get('sma60') / bars.mean('close', t-20, 60)-1))

    def rs():
        prices, index = bars.get('close', t-60, t), bars.get('index', t-60, t)
        return 100 * (prices[-1]/prices[0] - index[-1]/index[0])

    feature('rs60_pp', rs)
    feature('mean_turnover20_krw', lambda: bars.mean('turnover_krw', t, 20))
    feature('min_volume20', lambda: min(bars.get('volume', t-19, t)))
    feature('adr20_pct', lambda: sum(100*(h/l-1) for h, l in
            zip(bars.get('high', t-19, t), bars.get('low', t-19, t))) / 20)
    feature('atr20_sma', lambda: sum(n*bars.one('close', i-1)/100 for i, n in
            zip(range(t-19, t+1), bars.ntr(t-19, t))) / 20)

    rule('U01', lambda: True, bool, 'KOSPI200 CSV')
    rule('U02', lambda: (_ for _ in ()).throw(DataIssue('SECURITY_STATUS_UNAVAILABLE')), bool, '정상 거래')
    rule('U03', lambda: {'turnover_krw': get('mean_turnover20_krw'), 'min_volume': get('min_volume20')},
         lambda v: v['turnover_krw'] >= 5000000000 and v['min_volume'] > 0,
         {'turnover_krw_min': 5000000000, 'min_volume_exclusive': 0})
    for code, average in [('T01', 'weekly_sma60'), ('T02', 'sma60')]:
        rule(code, lambda avg=average: get('close')-get(avg), lambda v: v > 0, 0, 'KRW', '>')
    for code, field in [('T03', 'slope20_pct'), ('T04', 'slope60_pct'), ('R01', 'rs60_pp')]:
        rule(code, lambda key=field: get(key), lambda v: v > 0, 0, '%p' if code == 'R01' else '%', '>')

    p = a = None
    try:
        highs = bars.get('high', t-62, t)
        p = max(range(t-62, t+1), key=lambda i: (highs[i-(t-62)], i))
        lows = bars.get('close', p-63, p-5)
        a = min(range(p-63, p-4), key=lambda i: (lows[i-(p-63)], -i))
        f['base_sessions'], f['pole_sessions'] = t-p, p-a
        feature('prior_run_pct', lambda: 100*(bars.one('close', p)/bars.one('close', a)-1))
        feature('prior_pullback_count', lambda: count_pullbacks(
            bars.get('high', a, p), bars.get('close', a, p), 0, p-a))
        feature('pivot_adj', lambda: max(bars.get('high', p, t)))
        feature('pivot_distance_pct', lambda: 100*(get('pivot_adj')/get('close')-1))
        if t > p:
            feature('base_low', lambda: min(bars.get('low', p+1, t)))
            feature('base_depth_pct', lambda: 100*(1-get('base_low')/bars.one('high', p)))
        if t-p >= 10:
            feature('late_low_ratio', lambda: min(bars.get('low', t-4, t))/min(bars.get('low', p+1, p+5)))
            feature('early_ntr_median', lambda: median(bars.ntr(p+1, p+5)))
            feature('late_ntr_median', lambda: median(bars.ntr(t-4, t)))
            feature('ntr_contraction_ratio', lambda: ratio(get('late_ntr_median'), get('early_ntr_median')))
            feature('tight_range_pct', lambda: 100*(max(bars.get('high', t-4, t))/min(bars.get('low', t-4, t))-1))
            feature('pole_volume_mean', lambda: bars.mean('volume', p, 20))
            feature('early_volume_mean', lambda: bars.mean('volume', p+5, 5))
            feature('late_volume_mean', lambda: bars.mean('volume', t, 5))
            feature('volume_dryup_ratio', lambda: ratio(get('late_volume_mean'), get('pole_volume_mean')))
            feature('base_volume_ratio', lambda: ratio(get('late_volume_mean'), get('early_volume_mean')))
            feature('support_fraction', lambda: D(sum(100*bars.one('close', i) >= 98*bars.mean('close', i, 20)
                    for i in range(t-4, t+1))) / 5)
    except DataIssue as exc:
        for field in ['prior_run_pct', 'prior_pullback_count', 'base_sessions', 'base_depth_pct',
                      'late_low_ratio', 'support_fraction', 'ntr_contraction_ratio', 'tight_range_pct',
                      'volume_dryup_ratio', 'base_volume_ratio', 'pivot_distance_pct']:
            if field not in f:
                errors[field] = str(exc)
    rules.update(evaluate_filters(f, date, errors, profile=profile))
    status = and3(*(rules[r]['status'] for r in TECH_RULES))
    score, components = score_setup(f) if status == 'PASS' else (None, {})
    setup_id = digest([config['strategy_version'], digest(config), ticker, str(bars.dates[a]), str(bars.dates[p])]) if a is not None else None
    input_dates = {'loaded_history_start': str(bars.dates[0].date()), 'asof': str(date.date())}
    if p is not None and a is not None:
        input_dates.update(a=str(bars.dates[a].date()), p=str(bars.dates[p].date()))
        if t-p >= 10:
            input_dates.update(early=[str(x.date()) for x in bars.dates[p+1:p+6]],
                               late=[str(x.date()) for x in bars.dates[t-4:t+1]],
                               pole_volume=[str(x.date()) for x in bars.dates[p-19:p+1]])
    for item in rules.values():
        item['input_dates'] = dict(input_dates)
    rules['T01']['input_dates']['weekly_closes'] = [str(bars.dates[i].date())
        for i in bars.weekly_end_indices(t, week_ends)]
    return {'asof': str(date.date()), 'status': status, 'verified_status': and3(status, 'UNKNOWN'),
            'features': f, 'conditions': rules, 'score': score, 'score_components': components,
            'a_date': str(bars.dates[a].date()) if a is not None else None,
            'p_date': str(bars.dates[p].date()) if p is not None else None,
            'setup_id': setup_id, 'lifecycle': 'EXPIRED' if f.get('base_sessions', 0) > 40 else
            'WATCH' if status == 'PASS' else 'INACTIVE'}


def evaluate_stock(ticker, name, frame, benchmark, sessions, *, week_ends=None, profile=PROFILE):
    bars = Bars(frame, sessions, benchmark)
    t = len(bars.dates)-1
    if t < 1:
        raise DataIssue('INSUFFICIENT_HISTORY')
    watch = evaluate_setup(bars, t, ticker, week_ends=week_ends, profile=profile)
    previous = evaluate_setup(bars, t-1, ticker, week_ends=week_ends, profile=profile)
    f, conditions, feature_errors = {}, {}, {}
    date = bars.dates[t]

    def feat(key, calc):
        try:
            f[key] = calc()
        except DataIssue as exc:
            f[key] = None
            feature_errors[key] = str(exc)

    def pivot():
        v = previous['features'].get('pivot_adj')
        if v is None:
            raise DataIssue('PREBREAKOUT_PIVOT_UNAVAILABLE')
        return v

    def rule(code, calc, test, threshold):
        conditions[code] = condition(code, date, calc, test, threshold)
        conditions[code]['input_dates'] = [str(bars.dates[t-1].date()), str(date.date())]

    feat('breakout_threshold_raw', lambda: next_tick(pivot(), date))
    feat('breakout_volume_ratio', lambda: ratio(bars.one('volume', t), bars.mean('volume', t-1, 20)))
    feat('gap_pct', lambda: 100*(bars.one('open', t)/bars.one('close', t-1)-1))
    feat('extension_pct', lambda: 100*(bars.one('close', t)/pivot()-1))
    feat('close_location', lambda: ratio(bars.one('close', t)-bars.one('low', t),
                                      bars.one('high', t)-bars.one('low', t)))

    def observed(key):
        if f.get(key) is None:
            raise DataIssue(feature_errors.get(key, 'INVALID_OR_MISSING_BREAKOUT_VALUE'))
        return f[key]

    rule('S00', lambda: previous['status'], lambda x: x == 'PASS', 'PASS')
    if previous['status'] == 'UNKNOWN':
        conditions['S00'].update(status='UNKNOWN', value=None, reason_codes=['PREBREAKOUT_SETUP_UNKNOWN'])
    rule('S01', lambda: bars.one('close', t-1) <= pivot() and bars.one('close', t) >= observed('breakout_threshold_raw'), bool, True)
    rule('S02', lambda: observed('breakout_volume_ratio'), lambda x: x >= D('1.5'), '>=1.50')
    rule('S03', lambda: observed('gap_pct'), lambda x: x <= 5, '<=5%')
    rule('S04', lambda: observed('extension_pct'), lambda x: 0 < x <= 5, '0<x<=5%')
    rule('S05', lambda: observed('close_location'), lambda x: x >= D('.70'), '>=0.70')
    today = and3(*(watch['conditions'][r]['status'] for r in ['U01', 'T01', 'T02', 'T03', 'T04', 'R01']))
    rule('S06', lambda: today, lambda x: x == 'PASS', 'PASS')
    if today == 'UNKNOWN':
        conditions['S06'].update(status='UNKNOWN', value=None, reason_codes=['TODAY_ELIGIBILITY_UNKNOWN'])
    rule('S07', lambda: all(bars.one(c, t) > 0 for c in ['open', 'high', 'low', 'close', 'volume'])
         and observed('breakout_threshold_raw') > 0, bool, True)
    signal = and3(*(r['status'] for r in conditions.values()))
    candidate = or3(watch['status'], signal)
    # With latest-maximum p, any earlier close above this pivot necessarily selects
    # a newer p. Reconstruct consumption directly even when no saved run exists.
    consumed = conditions['S01']['status'] == 'PASS'
    if consumed:
        previous['lifecycle'] = 'CONSUMED'
    selected = previous if signal == 'PASS' or consumed else watch
    state = 'BREAKOUT_OBSERVED' if signal == 'PASS' else 'WATCH' if watch['status'] == 'PASS' else 'UNKNOWN' if candidate == 'UNKNOWN' else 'EXCLUDED'
    selected_threshold = None
    try:
        selected_threshold = next_tick(selected['features'].get('pivot_adj'), date)
    except DataIssue:
        pass
    all_conditions = list(watch['conditions'].values()) + list(previous['conditions'].values()) + list(conditions.values())
    reasons = sorted({r for c in all_conditions for r in c['reason_codes']})
    return {'ticker': str(ticker), 'security_id': 'KOSPI:'+str(ticker), 'name': str(name), 'market': 'KOSPI',
            'evaluation_date': str(date.date()), 'watch_status': watch['status'],
            'prebreakout_status': previous['status'], 'signal_status': signal,
            'candidate_status': candidate, 'verified_candidate_status': and3(candidate, 'UNKNOWN'),
            'display_state': state, 'setup_id': selected['setup_id'], 'setup_asof': selected['asof'],
            'a_date': selected['a_date'], 'p_date': selected['p_date'],
            'lifecycle': 'CONSUMED' if consumed else selected['lifecycle'],
            'score': selected['score'] if candidate == 'PASS' else None, 'rank': None,
            'score_components': selected['score_components'] if candidate == 'PASS' else {},
            'watch_setup': watch, 'prebreakout_setup': previous, 'daily_features': f,
            'price_levels': {'pivot_adjusted': selected['features'].get('pivot_adj'),
                             'breakout_threshold_raw': selected_threshold, 'basis_date': str(date.date())},
            'conditions': all_conditions, 'reasons': reasons,
            'warnings': ['SECURITY_STATUS_UNAVAILABLE', 'ADJUSTMENT_UNVERIFIED', 'SESSION_SCOPE_UNAVAILABLE',
                         'FINALITY_UNVERIFIED', 'CURRENT_CONSTITUENTS_ONLY', 'OBSERVED_CALENDAR'],
            'order_eligible': False}


def rank_results(rows, kind):
    key = 'prebreakout_setup' if kind == 'BREAKOUT_OBSERVED' else 'watch_setup'
    status = 'signal_status' if kind == 'BREAKOUT_OBSERVED' else 'watch_status'
    selected = [r for r in rows if r[status] == 'PASS']
    def ordering(r):
        s, f = r[key], r[key]['features']
        return (-s['score'].quantize(D('.000001'), rounding=ROUND_HALF_EVEN), -f['rs60_pp'],
                f['pivot_distance_pct'], -f['mean_turnover20_krw'], r['ticker'], r['security_id'])
    selected.sort(key=ordering)
    return [dict(r, rank=i+1, score=r[key]['score']) for i, r in enumerate(selected)]
