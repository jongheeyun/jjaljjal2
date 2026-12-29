"""Unit tests for Strategy 4 (U5) core engine, 5-unit manager, backtester, and settings."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from db.stock_db import StockDB
from quant.strategy4 import (
    Strategy4,
    Strategy4Config,
    Strategy4ExitReason,
    Strategy4UnitManager,
    compute_causal_weekly_ma,
    is_benchmark_above_weekly_ma,
)
from quant.strategy4_backtesting import (
    Strategy4BacktestConfig,
    Strategy4Backtester,
)
from quant.strategy4_historical import Strategy4HistoricalBacktest
from quant.strategy4_settings import load_strategy4_settings
from quant.strategy4_trade_report import Strategy4TradeReporter


def _make_ohlcv(
    dates: pd.DatetimeIndex,
    closes: np.ndarray,
    daily_value_krw: float = 10_000_000_000.0,
    low_overrides: dict | None = None,
) -> pd.DataFrame:
    low_overrides = low_overrides or {}
    closes = np.asarray(closes, dtype=float)
    opens = closes.copy()
    highs = closes * 1.01
    lows = closes * 0.99
    for idx, low_val in low_overrides.items():
        lows[idx] = low_val
    volumes = np.maximum(1.0, daily_value_krw / np.maximum(closes, 1.0))
    return pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
            "value": np.full(len(dates), daily_value_krw, dtype=float),
        },
        index=dates,
    )


def test_strategy4_config_validation():
    cfg = Strategy4Config()
    assert cfg.min_units == 2
    assert cfg.max_units == 5
    assert cfg.unit_pct == pytest.approx(0.20)

    with pytest.raises(ValueError):
        Strategy4Config(unit_pct=0.25)  # 5 * 0.25 > 1.0
    with pytest.raises(ValueError):
        Strategy4Config(initial_perf_units=4)
    with pytest.raises(ValueError):
        Strategy4Config(stop_loss_pct=0.0)
    with pytest.raises(ValueError):
        Strategy4Config(market_units_bull=1, market_units_bear=2)


def test_unit_manager_dynamic_transitions_and_serialization():
    um = Strategy4UnitManager.from_config(Strategy4Config())
    # Starts at perf_units=1: bear -> 2 units, bull -> 3 units
    assert um.perf_units == 1
    assert um.allowed_units(kospi_above_weekly_ma=False) == 2
    assert um.allowed_units(kospi_above_weekly_ma=True) == 3

    # Profit trades increment perf_units up to 3 (max 5 total in bull, 4 in bear)
    assert um.on_trade_closed(100_000.0) == 2
    assert um.allowed_units(True) == 4
    assert um.on_trade_closed(50_000.0) == 3
    assert um.allowed_units(True) == 5
    assert um.allowed_units(False) == 4
    assert um.on_trade_closed(200_000.0) == 3  # clamped at 3

    # Loss or breakeven trades decrement perf_units down to 1
    assert um.on_trade_closed(0.0) == 2
    assert um.on_trade_closed(-10_000.0) == 1
    assert um.on_trade_closed(-50_000.0) == 1  # clamped at 1

    restored = Strategy4UnitManager.from_dict(um.to_dict())
    assert restored.to_dict() == um.to_dict()


def test_compute_causal_weekly_ma_has_zero_lookahead():
    # 6 full weeks (30 business days)
    dates = pd.bdate_range("2025-01-06", periods=30)
    base_closes = np.linspace(100.0, 158.0, len(dates))
    s_original = pd.Series(base_closes, index=dates)
    wma_original = compute_causal_weekly_ma(s_original, window=5)

    # First 4 weeks must be NaN (need 4 prior completed weeks + current bar)
    assert wma_original.iloc[:20].isna().all()
    # Tuesday of week 5 (index 21): average of Fridays of weeks 1..4 + Tuesday close
    prior_4_fridays = [base_closes[4], base_closes[9], base_closes[14], base_closes[19]]
    expected_tue = (sum(prior_4_fridays) + base_closes[21]) / 5.0
    assert wma_original.iloc[21] == pytest.approx(expected_tue)

    # Mutate Thursday & Friday of week 5 heavily -> Tuesday's causal MA MUST NOT change
    s_mutated = s_original.copy()
    s_mutated.iloc[23] = 9999.0
    s_mutated.iloc[24] = 1.0
    wma_mutated = compute_causal_weekly_ma(s_mutated, window=5)
    assert wma_mutated.iloc[21] == pytest.approx(wma_original.iloc[21])


def test_benchmark_weekly_ma_regime():
    dates = pd.bdate_range("2025-01-06", periods=40)
    bull_df = pd.DataFrame({"close": np.linspace(2500.0, 2900.0, len(dates))}, index=dates)
    bear_df = pd.DataFrame({"close": np.linspace(2900.0, 2400.0, len(dates))}, index=dates)
    short_df = pd.DataFrame({"close": [2500.0, 2600.0]}, index=dates[:2])

    assert is_benchmark_above_weekly_ma(bull_df) is True
    assert is_benchmark_above_weekly_ma(bear_df) is False
    assert is_benchmark_above_weekly_ma(short_df) is False


def test_strategy4_candidate_filtering_and_ranking():
    dates = pd.bdate_range("2024-01-02", periods=160)
    rng = np.random.default_rng(7)
    noise = rng.normal(0.0, 0.002, len(dates))

    # Fast steady leader: high return, low volatility
    leader_closes = 10_000.0 * np.exp(np.cumsum(np.full(len(dates), 0.004) + noise))
    # Slower steady runner
    runner_closes = 10_000.0 * np.exp(np.cumsum(np.full(len(dates), 0.0015) + noise))
    # Illiquid stock (< 5B KRW/day)
    illiquid_closes = leader_closes.copy()
    # Downtrend stock (below SMA60 & negative ret60)
    down_closes = 20_000.0 * np.exp(np.cumsum(np.full(len(dates), -0.002)))

    histories = {
        "000001": _make_ohlcv(dates, leader_closes, daily_value_krw=20_000_000_000.0),
        "000002": _make_ohlcv(dates, runner_closes, daily_value_krw=20_000_000_000.0),
        "000003": _make_ohlcv(dates, illiquid_closes, daily_value_krw=1_000_000_000.0),
        "000004": _make_ohlcv(dates, down_closes, daily_value_krw=20_000_000_000.0),
    }

    strategy = Strategy4()
    ranked = strategy.rank_candidates(histories)
    assert [c.ticker for c in ranked] == ["000001", "000002"]
    assert ranked[0].rank == 1
    assert ranked[1].rank == 2
    assert ranked[0].score > ranked[1].score


@pytest.mark.parametrize("entry, rate, stop", [(100_000, 0.08, 92_000), (1015, 0.08, 933.8), (1000, 0.07, 930)])
def test_stop_includes_exact_boundary_but_not_next_float(entry, rate, stop):
    strategy = Strategy4(Strategy4Config(stop_loss_pct=rate))
    position = strategy.open_position("AAA", datetime(2026, 1, 1), entry, 10)
    assert position.stop_price == stop
    assert not position.is_stop_triggered(np.nextafter(stop, np.inf))
    assert position.is_stop_triggered(stop)
    assert position.is_stop_triggered(stop - 1)


def test_backtester_stop_at_exact_eight_percent_after_buy_slippage():
    dates = pd.bdate_range("2024-01-02", periods=133)
    benchmark = pd.DataFrame({"close": np.linspace(2400, 2900, len(dates))}, index=dates)
    closes = 100_000 * np.exp((np.arange(len(dates)) - 130) * 0.0045)
    stock = _make_ohlcv(dates, closes, low_overrides={131: 92_093, 132: 92_092})
    result = Strategy4Backtester().run(
        {"AAA": stock}, benchmark, start_date=dates[130].strftime("%Y%m%d")
    )
    trade, = result.trades
    assert trade.entry_price == 100_100
    assert trade.exit_date == dates[132]
    assert trade.exit_reason == Strategy4ExitReason.STOP_LOSS


def test_backtester_stop_loss_rebalance_and_excess_unit_trim():
    # 170 business days: 130 warmup + 40 test sessions
    dates = pd.bdate_range("2024-01-02", periods=170)
    test_start = dates[130]
    test_end = dates[-1]

    # KOSPI bullish through day 149, then sharply drops below 5w MA on days 150..169
    bench_closes = np.linspace(2400.0, 2900.0, 150).tolist() + np.linspace(2850.0, 2300.0, 20).tolist()
    bench = pd.DataFrame({"close": bench_closes}, index=dates)

    # 4 rising stocks with distinct momentum slopes; stock "000001" suffers a -12% crash on day 133
    stock_data = {}
    slopes = {"000001": 0.0045, "000002": 0.0038, "000003": 0.0030, "000004": 0.0022}
    for ticker, slope in slopes.items():
        closes = 10_000.0 * np.exp(np.arange(len(dates)) * slope)
        low_overrides = {}
        if ticker == "000001":
            # Force intraday -12% crash on day 133 (3 days after initial entry on day 130)
            low_overrides[133] = closes[130] * 0.88
            closes[133:] = closes[130] * 0.87
        stock_data[ticker] = _make_ohlcv(
            dates, closes, daily_value_krw=15_000_000_000.0, low_overrides=low_overrides
        )

    result = Strategy4Backtester().run(
        stock_data,
        bench,
        start_date=test_start.strftime("%Y%m%d"),
        end_date=test_end.strftime("%Y%m%d"),
    )

    assert len(result.equity_curve) == 40
    assert any(t.ticker == "000001" and t.exit_reason == Strategy4ExitReason.STOP_LOSS for t in result.trades)
    # In bull regime with perf_units=1..3, average allowed units stays within [2, 5]
    assert 2.0 <= result.average_allowed_units <= 5.0
    # Verify per-stock entry cost never exceeds ~20% of equity (1 unit cap)
    for trade in result.trades:
        assert trade.entry_cost <= result.initial_capital * 0.30


def test_backtester_trims_weakest_when_market_turns_bearish():
    # Setup: 145 days total (130 warmup + 15 test days).
    # Day 130 (rebal 0): bull -> allowed=3 -> buys 3 stocks (A, B, C)
    # Day 135 (rebal 1): KOSPI crashes below 5w MA -> allowed drops to 2 -> trims weakest (C) with UNIT_TRIM!
    dates = pd.bdate_range("2024-01-02", periods=145)
    bench_closes = np.linspace(2400.0, 2900.0, 133).tolist() + [2500.0] * 12
    bench = pd.DataFrame({"close": bench_closes}, index=dates)

    stock_data = {
        "A": _make_ohlcv(dates, 10_000.0 * np.exp(np.arange(len(dates)) * 0.0045)),
        "B": _make_ohlcv(dates, 10_000.0 * np.exp(np.arange(len(dates)) * 0.0035)),
        "C": _make_ohlcv(dates, 10_000.0 * np.exp(np.arange(len(dates)) * 0.0025)),
    }

    result = Strategy4Backtester().run(
        stock_data,
        bench,
        start_date=dates[130].strftime("%Y%m%d"),
        end_date=dates[-1].strftime("%Y%m%d"),
    )

    trim_trades = [t for t in result.trades if t.exit_reason == Strategy4ExitReason.UNIT_TRIM]
    assert len(trim_trades) >= 1
    assert trim_trades[0].ticker == "C"


def test_historical_runner_normalizes_db_million_krw_units_and_writes_csv(
    tmp_path: Path, monkeypatch
):
    (tmp_path / "db").mkdir()
    monkeypatch.chdir(tmp_path)
    dates = pd.bdate_range("2024-01-02", periods=150)

    db = StockDB()
    for ticker, name, slope in (
        ("005930", "삼성전자", 0.0035),
        ("000660", "SK하이닉스", 0.0025),
    ):
        closes = 50_000.0 * np.exp(np.arange(len(dates)) * slope)
        # LS t8410 stores value in KRW millions: 10,000 == 10B KRW
        db.store_stock_data(
            {
                "ticker": ticker,
                "name": name,
                "data": [
                    {
                        "date": dt.strftime("%Y%m%d"),
                        "close": float(px),
                        "open": float(px),
                        "high": float(px * 1.01),
                        "low": float(px * 0.99),
                        "volume": 200_000,
                        "diff_volume": 0.0,
                        "value": 10_000,
                        "diff": 0.0,
                        "market_cap": 0,
                        "foreign_investor_volume": 0,
                        "institution_volume": 0,
                        "individual_volume": 0,
                        "sign": 2,
                    }
                    for dt, px in zip(dates, closes)
                ],
            }
        )
    db.close()

    bench = pd.DataFrame(
        {"close": np.linspace(2500.0, 2900.0, len(dates))}, index=dates
    )

    class DummyScreener:
        @staticmethod
        def get_kospi200_tickers():
            return [("005930", "삼성전자"), ("000660", "SK하이닉스")]

    runner = Strategy4HistoricalBacktest(
        screener=DummyScreener(),
        db_factory=StockDB,
        benchmark_loader=lambda _s, _e: bench,
    )
    start_str = dates[130].strftime("%Y%m%d")
    end_str = dates[-1].strftime("%Y%m%d")
    result = runner.run(start_str, end_str)

    assert len(result.trades) >= 2
    summary = runner.format_summary(result)
    assert "전략4 백테스트 결과" in summary
    assert "평균 허용 유닛" in summary

    reporter = Strategy4TradeReporter(
        output_dir=tmp_path / "reports",
        ledger_path=tmp_path / "ledger.csv",
    )
    csv_path, count = runner.write_trade_report(
        result, start_str, end_str, reporter=reporter
    )
    assert Path(csv_path).exists()
    assert count == len(result.trades)


def test_load_strategy4_settings_defaults_and_validation(tmp_path: Path):
    missing = tmp_path / "missing.ini"
    defaults = load_strategy4_settings(missing, require_section=False)
    assert defaults.strategy_config == Strategy4Config()
    assert defaults.buy_enabled is True

    with pytest.raises(FileNotFoundError):
        load_strategy4_settings(missing, require_section=True)

    cfg_file = tmp_path / "config.ini"
    cfg_file.write_text(
        "[strategy4]\n"
        "max_investment_amount = 10000000\n"
        "max_positions = 2\n"
        "unit_pct = 0.10\n"
        "hold_rank_buffer = 10\n"
        "stop_loss_pct = 0.07\n"
        "trim_excess_on_rebal = false\n"
        "buy_enabled = false\n",
        encoding="utf-8",
    )
    loaded = load_strategy4_settings(cfg_file, require_section=True)
    assert loaded.max_investment_amount == pytest.approx(10_000_000.0)
    assert loaded.strategy_config.max_positions == 2
    assert loaded.strategy_config.unit_pct == pytest.approx(0.10)
    assert loaded.strategy_config.hold_rank_buffer == 10
    assert loaded.strategy_config.stop_loss_pct == pytest.approx(0.07)
    assert loaded.strategy_config.trim_excess_on_rebal is False
    assert loaded.buy_enabled is False

    # 2 positions * 50% = 100% is valid when max_positions = 2
    two_slot_cfg = Strategy4Config(max_positions=2, unit_pct=0.50)
    assert two_slot_cfg.max_units == 2
    um = Strategy4UnitManager.from_config(two_slot_cfg)
    um.on_trade_closed(100_000.0)
    um.on_trade_closed(100_000.0)
    assert um.perf_units == 3
    assert um.allowed_units(kospi_above_weekly_ma=True) == 2

    with pytest.raises(ValueError):
        Strategy4Config(max_positions=2, unit_pct=0.60)

    # Zero values disable caps cleanly
    zero_cap_file = tmp_path / "zero.ini"
    zero_cap_file.write_text(
        "[strategy4]\nmax_investment_amount = 0\nmax_positions = 0\n",
        encoding="utf-8",
    )
    zero_loaded = load_strategy4_settings(zero_cap_file, require_section=True)
    assert zero_loaded.max_investment_amount is None
    assert zero_loaded.strategy_config.max_positions is None

    bad_file = tmp_path / "bad.ini"
    bad_file.write_text("[strategy4]\nunit_pct = not_a_number\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_strategy4_settings(bad_file)
