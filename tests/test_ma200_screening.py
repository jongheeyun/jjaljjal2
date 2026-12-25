from pathlib import Path
import json
import sqlite3

import pandas as pd
import pytest

from quant.ma200_screening import COLUMNS, and3, build_recommendations, rank_candidates, screen_stock


@pytest.fixture
def sample():
    dates = pd.bdate_range(end='2026-09-22', periods=220)
    frame = pd.DataFrame({'close': 100., 'volume': 100.,
                          'foreign_investor_volume': 1., 'institution_volume': 1.}, index=dates)
    frame.iloc[:20, 0] = 98
    frame.iloc[140:158, 0] = 99
    frame.iloc[200:219, 0] = 99
    frame.iloc[-1, 0] = 102
    frame.iloc[-1, 1] = 150
    return frame, pd.Series(100., index=dates), dates


def evaluate(sample, frame=None, benchmark=None):
    prices, index, dates = sample
    return screen_stock('005930', '테스트', prices if frame is None else frame,
                        index if benchmark is None else benchmark, dates, dates[-1])


def test_requirement_reference_fixture(sample):
    result = evaluate(sample)
    m = result['metrics']
    assert m['ma200'] == pytest.approx(99.825)
    assert m['ma60'] == pytest.approx(99.7166666667)
    assert m['distance_ma200_pct'] == pytest.approx(2.1788129226)
    assert m['rs60_pp'] == 2
    assert m['foreign_flow_20d'] == m['institution_flow_20d'] == 20
    assert m['volume_ratio'] == 1.5
    assert result['candidate_status'] == result['breakout_status'] == 'PASS'
    assert result['signal_status'] == 'UNKNOWN'
    assert not result['emit_signal']


@pytest.mark.parametrize('close, status', [('97', 'PASS'), ('105', 'PASS'),
                                         ('96.999999', 'FAIL'), ('105.000001', 'FAIL')])
def test_exact_distance_boundaries(sample, close, status):
    from decimal import Decimal
    frame = sample[0].astype(object)
    frame['close'] = Decimal('100')
    frame.iloc[-1, 0] = Decimal(close)
    frame.iloc[20, 0] = Decimal('200') - Decimal(close)  # Keep MA200 exactly 100.
    assert evaluate(sample, frame)['conditions']['distance']['status'] == status


def test_falling_long_average_fails_reference_comparison(sample):
    sample[0].iloc[:20, 0] = 100
    result = evaluate(sample)
    assert result['metrics']['ma200'] == pytest.approx(99.825)
    assert result['conditions']['slope_ma200']['status'] == 'FAIL'
    assert result['candidate_status'] == 'FAIL'


def test_equal_price_and_flat_slope_rules(sample):
    sample[0]['close'] = 100
    conditions = evaluate(sample)['conditions']
    assert conditions['above_ma60']['status'] == 'FAIL'
    assert conditions['slope_ma60']['status'] == 'FAIL'
    assert conditions['slope_ma200']['status'] == 'PASS'
    assert conditions['rs']['status'] == 'FAIL'
    assert conditions['cross']['status'] == 'FAIL'


@pytest.mark.parametrize('stock_end, index_end, rs, status', [
    (108, 105, 3, 'PASS'), (98, 90, 8, 'PASS'), (110, 110, 0, 'FAIL'), (100, 110, -10, 'FAIL')])
def test_rs_uses_60_intervals_and_percentage_point_difference(sample, stock_end, index_end, rs, status):
    sample[0].iloc[-1, 0] = stock_end
    sample[1].iloc[-1] = index_end
    result = evaluate(sample)
    assert result['metrics']['rs60_pp'] == rs
    assert result['conditions']['rs']['status'] == status


@pytest.mark.parametrize('value, expected', [(0, 'FAIL'), (-1, 'FAIL'), (None, 'UNKNOWN')])
def test_flow_does_not_pass_zero_negative_or_missing(sample, value, expected):
    sample[0]['foreign_investor_volume'] = value
    result = evaluate(sample)
    assert result['conditions']['foreign_flow']['status'] == expected
    assert result['candidate_status'] == expected
    if value is None:
        assert result['metrics']['foreign_flow_20d'] is None


def test_flow_uses_twenty_session_sum_not_daily_positive_streak(sample):
    sample[0].iloc[-2, 2] = -1
    result = evaluate(sample)
    assert result['metrics']['foreign_flow_20d'] == 18
    assert result['candidate_status'] == 'PASS'


@pytest.mark.parametrize('volume, expected', [(150, 'PASS'), (149, 'FAIL')])
def test_breakout_volume_excludes_today(sample, volume, expected):
    sample[0].iloc[-1, 1] = volume
    assert evaluate(sample)['breakout_status'] == expected


def test_zero_volume_baseline_and_current_zero_are_not_candidates(sample):
    sample[0].iloc[-21:-1, 1] = 0
    result = evaluate(sample)
    assert result['conditions']['volume_confirmation']['status'] == 'UNKNOWN'
    assert result['metrics']['volume_ratio'] is None
    assert result['candidate_status'] == 'UNKNOWN'
    sample[0].iloc[-1, 1] = 0
    assert evaluate(sample)['candidate_status'] == 'FAIL'


def test_no_cross_if_already_above_yesterday(sample):
    sample[0].iloc[-2, 0] = 101
    result = evaluate(sample)
    assert result['conditions']['cross']['status'] == 'FAIL'
    assert result['breakout_date'] is None
    assert result['candidate_status'] == 'PASS'  # This profile ranks watch candidates too.


@pytest.mark.parametrize('position', [0, 100, 210, 219])
def test_missing_session_is_not_filled_or_skipped(sample, position):
    result = evaluate(sample, sample[0].drop(sample[2][position]))
    assert result['candidate_status'] == 'UNKNOWN'
    assert not result['emit_signal']


def test_missing_benchmark_middle_is_unknown_even_with_valid_endpoints(sample):
    result = evaluate(sample, benchmark=sample[1].drop(sample[2][-30]))
    assert result['metrics']['rs60_pp'] is None
    assert result['conditions']['rs']['status'] == 'UNKNOWN'


@pytest.mark.parametrize('column, value', [('close', 0), ('close', float('inf')), ('volume', -1)])
def test_invalid_values_are_excluded(sample, column, value):
    sample[0].loc[sample[2][-1], column] = value
    assert evaluate(sample)['candidate_status'] != 'PASS'


def test_conflicting_duplicates_and_identical_duplicate(sample):
    frame = pd.concat([sample[0], sample[0].iloc[[-1]]])
    result = evaluate(sample, frame)
    assert result['candidate_status'] == 'PASS'
    assert result['identical_duplicates_removed']
    frame.iloc[-1, 0] = 103
    result = evaluate(sample, frame)
    assert result['candidate_status'] == 'UNKNOWN'
    assert 'CONFLICTING_DUPLICATE' in result['reason_codes']


def test_future_data_cannot_change_result(sample):
    expected = evaluate(sample)
    frame = pd.concat([sample[0], sample[0].tail(1).set_axis([pd.Timestamp('2026-09-23')])])
    frame.iloc[-1, 0] = 1000
    benchmark = pd.concat([sample[1], pd.Series([999], index=[pd.Timestamp('2026-09-23')])])
    assert evaluate(sample, frame, benchmark) == expected


def test_rank_is_deterministic_and_never_pads_failures(sample):
    good = evaluate(sample)
    rows = [dict(good, ticker=f'{i:06d}') for i in range(14)]
    rows[0] = dict(rows[0], candidate_status='FAIL')
    ranked = rank_candidates(list(reversed(rows)))
    assert len(ranked) == 10
    assert [r['ticker'] for r in ranked] == [f'{i:06d}' for i in range(1, 11)]
    assert len(rank_candidates(rows[:3])) == 2
    assert rank_candidates([rows[0]]) == []
    # Breakout priority outranks RS; then RS outranks MA distance.
    rows[1] = dict(rows[1], breakout_status='FAIL', metrics=dict(good['metrics'], rs60_pp=100))
    assert rank_candidates(rows[:3])[0]['ticker'] == rows[2]['ticker']


def write_db(path, frame, tickers=('005930',)):
    with sqlite3.connect(path) as conn:
        chunks = []
        for ticker in tickers:
            chunk = frame.copy()
            chunk['date'] = chunk.index.strftime('%Y%m%d').astype(int)
            chunk['ticker'] = ticker
            chunks.append(chunk)
        pd.concat(chunks).to_sql('stock_price', conn, index=False)


def test_database_common_date_staleness_and_same_day_exclusion(tmp_path, sample):
    path = tmp_path / 'stock.db'
    frame = pd.concat([sample[0], sample[0].tail(1).set_axis([pd.Timestamp('2026-09-23')])])
    frame.iloc[-1, 0] = 200
    write_db(path, frame)
    original = path.read_bytes()
    benchmark = pd.concat([sample[1], pd.Series(100., index=pd.bdate_range('2026-09-23', periods=3))])
    result = build_recommendations({'005930': '테스트'}, benchmark, db_path=path, now='2026-09-23 16:00')
    assert result['evaluation_date'] == '2026-09-22'
    assert result['recommendations'][0]['metrics']['close'] == 102
    assert path.read_bytes() == original
    # Without today's DB bar the shared earlier date is disclosed, not changed per stock.
    path.unlink()
    write_db(path, sample[0])
    result = build_recommendations({'005930': '테스트'}, benchmark, db_path=path, now='2026-09-26 10:00')
    assert result['stale_sessions'] == 3
    assert result['evaluation_date'] == '2026-09-22'
    json.dumps(result, allow_nan=False)


def test_missing_database_is_read_only_empty_state(tmp_path, sample):
    path = tmp_path / 'missing.db'
    result = build_recommendations({'005930': '테스트'}, sample[1], db_path=path, now='2026-09-26')
    assert result['error'] and result['recommendations'] == []
    assert not path.exists()


def test_fail_and_unknown_keeps_both_reasons(sample):
    sample[0]['foreign_investor_volume'] = None
    sample[0]['institution_volume'] = -1
    result = evaluate(sample)
    assert result['candidate_status'] == 'FAIL'
    assert 'INSTITUTION_FLOW_NOT_MET' in result['reason_codes']
    assert 'INVALID_OR_MISSING_VALUE' in result['reason_codes']
    assert and3('PASS', 'UNKNOWN') == 'UNKNOWN'
    assert and3('FAIL', 'UNKNOWN') == 'FAIL'


def test_report_integration_without_network_or_orders(tmp_path, sample, monkeypatch):
    import quant.market_breadth as breadth
    from datetime import datetime
    root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'db').mkdir()
    tickers = [f'{i:06d}' for i in range(1, 13)]
    write_db(tmp_path / 'db/stock.db', sample[0], tickers)
    names = pd.DataFrame({'ticker': tickers, 'name': ['테스트 <종목>'] * 12})
    names.to_csv('universe.csv', index=False)
    close = pd.DataFrame({t + '.KS': sample[0]['close'] for t in tickers})
    close['^KS11'] = sample[1]
    close['226490.KS'] = sample[1]
    raw = pd.concat({'Close': close}, axis=1)
    calls = []
    def download(*args, **kwargs):
        calls.append(kwargs)
        return raw
    monkeypatch.setattr(breadth.yf, 'download', download)
    class Clock(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 9, 26)
    monkeypatch.setattr(breadth, 'datetime', Clock)
    from quant.ma200_screening import build_recommendations as real_build
    monkeypatch.setattr(breadth, 'build_recommendations', lambda names, index:
                        real_build(names, index, now='2026-09-26'))
    data = {}
    report_path = breadth.calculate_market_breadth('universe.csv', root / 'templates/market_breadth_template.html',
                                                  export=data)
    html = Path(report_path).read_text()
    saved = json.loads(next((tmp_path / 'reports').glob('ma200_recommendations_*.json')).read_text())
    assert len(saved['recommendations']) == 10
    assert saved['pass_count'] == 12
    assert saved['recommendations'][0]['ticker'] == '000001'
    assert '조건 충족 추천 종목 TOP 10' in html
    assert '구성 종목별 200일선 이격도 및 현황' not in html
    assert '{{' not in html
    assert r'\u003c종목>' in html
    assert 'stockeasy.intellio.kr/stock-analysis/stock-info/' in html
    assert calls[0]['auto_adjust'] is True

    from quant.market_report_export import build_report, markdown
    card = dict(id="breadth", title="시장 폭", desc="설명", filename=Path(report_path).name, data=data)
    document = build_report([card], "2026-09-26")
    report = document["reports"]["breadth"]
    assert report["screening"] == saved
    assert report["metrics"]["assessment"]["label"] in html
    assert report["series"]["rows"] == [list(row.values()) for row in data["series"]]
    assert len(report["series"]["rows"]) > 20
    table, = [b for b in report["blocks"] if "columns" in b]
    assert len(table["rows"]) == 10
    assert table["rows"][0][1] == "000001"
    md = markdown(document)
    assert "최근 20행" in md and "12종목" in md
    assert data["series"][0]["date"] not in md and data["series"][-1]["date"] in md


def test_flow_duplicate_conflict_does_not_erase_price_metrics(sample):
    frame = pd.concat([sample[0], sample[0].iloc[[-1]]])
    frame.iloc[-1, 2] = 99
    result = evaluate(sample, frame)
    assert result['conditions']['foreign_flow']['status'] == 'UNKNOWN'
    assert result['conditions']['distance']['status'] == 'PASS'
    assert result['metrics']['ma200'] == pytest.approx(99.825)
    assert result['candidate_status'] == 'UNKNOWN'


def test_219_sessions_cannot_supply_200_day_slope(sample):
    frame, index, dates = sample
    result = screen_stock('005930', '테스트', frame.iloc[1:], index.iloc[1:], dates[1:], dates[-1])
    assert result['conditions']['slope_ma200']['status'] == 'UNKNOWN'
    assert 'INSUFFICIENT_HISTORY' in result['reason_codes']
    assert result['candidate_status'] == 'UNKNOWN'
