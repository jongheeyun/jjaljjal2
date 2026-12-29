import math
from datetime import datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from quant.strategy2 import EntryDecision, Strategy2, Strategy2Config
from quant.strategy2_backtesting import BacktestConfig, Strategy2Backtester
from quant.strategy2_historical import Strategy2HistoricalBacktest
from quant.strategy2_position import ExitReason, PositionStatus, PriceBar


def make_bar(day: int, open_: float, high: float, low: float, close: float) -> PriceBar:
    return PriceBar(
        date=datetime(2026, 1, 1) + timedelta(days=day),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=100_000,
    )


def small_config(**overrides) -> Strategy2Config:
    values = {
        "breakout_lookback": 3,
        "annual_breakout_lookback": 3,
        "volume_lookback": 3,
        "volume_multiplier": 1.5,
        "relative_strength_lookback": 3,
        "market_ma_window": 3,
        "entry_daily_ma_window": 3,
        "entry_weekly_ma_window": 2,
        "max_entry_daily_gain_pct": 0.15,
        "initial_stop_pct": 0.07,
        "winner_target_pct": 0.21,
        "exit_ma10_days": 2,
        "exit_ma20_days": 3,
        "exit_ma60_days": 5,
        "min_average_trading_value": 0,
    }
    values.update(overrides)
    return Strategy2Config(**values)


def test_config_requires_winner_target_to_equal_three_r():
    with pytest.raises(ValueError, match="3R"):
        small_config(winner_target_pct=0.20)

    assert small_config().reward_risk_ratio == pytest.approx(3.0)


def test_entry_requires_breakout_volume_relative_strength_and_market_regime():
    dates = pd.date_range("2026-01-01", periods=4, freq="B")
    stock = pd.DataFrame(
        {
            "open": [99, 100, 101, 104],
            "high": [101, 102, 103, 106],
            "low": [98, 99, 100, 103],
            "close": [100, 101, 102, 105],
            "volume": [100, 100, 100, 300],
        },
        index=dates,
    )
    benchmark = pd.DataFrame(
        {"close": [100, 100.2, 100.4, 100.6]},
        index=dates,
    )

    decision = Strategy2(small_config()).evaluate_entry(stock, benchmark)

    assert decision.should_enter is True
    assert decision.relative_strength > 1.0
    assert decision.volume_ratio == pytest.approx(3.0)


def test_entry_requires_close_to_break_the_previous_52_week_high():
    dates = pd.date_range("2026-01-01", periods=6, freq="B")
    stock = pd.DataFrame(
        {
            "open": [99, 100, 101, 102, 111, 109],
            "high": [121, 102, 103, 104, 115, 111],
            "low": [98, 99, 100, 101, 110, 108],
            "close": [100, 101, 102, 103, 112, 110],
            "volume": [100, 100, 100, 100, 100, 300],
        },
        index=dates,
    )
    benchmark = pd.DataFrame(
        {"close": [100, 100.1, 100.2, 100.3, 100.4, 100.5]},
        index=dates,
    )
    strategy = Strategy2(small_config(annual_breakout_lookback=5))

    rejected = strategy.evaluate_entry(stock, benchmark)
    assert rejected.reason == "no 52-week high breakout"

    stock.loc[dates[-1], ["open", "high", "low", "close"]] = [
        121,
        123,
        120,
        122,
    ]
    accepted = strategy.evaluate_entry(stock, benchmark)
    assert accepted.should_enter is True


def test_entry_rejects_daily_gain_above_fifteen_percent_but_allows_exact_limit():
    dates = pd.date_range("2026-01-01", periods=4, freq="B")
    stock = pd.DataFrame(
        {
            "open": [79, 89, 99, 113],
            "high": [81, 91, 101, 116],
            "low": [78, 88, 98, 112],
            "close": [80.0, 90.0, 100.0, 115.0],
            "volume": [100, 100, 100, 300],
        },
        index=dates,
    )
    benchmark = pd.DataFrame(
        {"close": [100, 100.2, 100.4, 100.6]},
        index=dates,
    )
    strategy = Strategy2(small_config())

    exact_limit = strategy.evaluate_entry(stock, benchmark)
    assert exact_limit.should_enter is True

    stock.loc[dates[-1], "close"] = 115.01
    above_limit = strategy.evaluate_entry(stock, benchmark)
    assert above_limit.should_enter is False
    assert above_limit.reason == "daily gain exceeds entry limit"


def test_entry_requires_price_above_daily_and_weekly_moving_averages():
    dates = pd.date_range("2026-01-01", periods=4, freq="B")
    benchmark = pd.DataFrame(
        {"close": [100, 100.2, 100.4, 100.6]},
        index=dates,
    )
    base = pd.DataFrame(
        {
            "open": [99, 100, 101, 104],
            "high": [101, 102, 103, 106],
            "low": [98, 99, 100, 103],
            "close": [100, 101, 102, 105],
            "volume": [100, 100, 100, 300],
        },
        index=dates,
    )
    strategy = Strategy2(small_config())

    below_daily = base.copy()
    below_daily.loc[dates[-1], "close"] = 100
    daily_decision = strategy.evaluate_entry(below_daily, benchmark)
    assert daily_decision.reason == "below entry daily moving average"

    weekly_dates = pd.date_range("2026-01-01", periods=6, freq="B")
    below_weekly = pd.DataFrame(
        {
            "open": [99, 199, 129, 139, 144, 150],
            "high": [101, 201, 131, 141, 146, 152],
            "low": [98, 198, 128, 138, 143, 149],
            "close": [100, 200, 130, 140, 145, 151],
            "volume": [100, 100, 100, 100, 100, 300],
        },
        index=weekly_dates,
    )
    weekly_benchmark = pd.DataFrame(
        {"close": [100, 100.1, 100.2, 100.3, 100.4, 100.5]},
        index=weekly_dates,
    )
    weekly_decision = strategy.evaluate_entry(below_weekly, weekly_benchmark)
    assert weekly_decision.reason == "below entry weekly moving average"


def test_backtest_defaults_limit_position_and_reduce_budget_after_failed_trade():
    config = BacktestConfig()
    backtester = Strategy2Backtester(config=config)

    assert config.max_position_pct == pytest.approx(0.15)
    assert backtester._position_quantity(100, 100_000, 100_000) == 142
    assert backtester._position_quantity(100, 100_000, 100_000, 0.5) == 71
    assert backtester._next_entry_budget_multiplier(
        [SimpleNamespace(winner_realized=False)]
    ) == pytest.approx(0.5)


def test_backtester_halves_next_position_after_completed_trade_misses_3r():
    dates = pd.date_range("2026-01-01", periods=8, freq="B")

    def stock_frame(signal_day, stop_day=None):
        frame = pd.DataFrame(
            {
                "open": [90, 91, 92, 95, 100, 98, 100, 100],
                "high": [91, 92, 93, 97, 102, 100, 102, 102],
                "low": [89, 90, 91, 94, 95, 94, 98, 98],
                "close": [90, 91, 92, 96, 100, 98, 100, 100],
                "volume": [100] * 8,
                "signal": [False] * 8,
            },
            index=dates,
        )
        frame.loc[dates[signal_day], "signal"] = True
        if stop_day is not None:
            frame.loc[dates[stop_day], ["open", "high", "low", "close"]] = [
                98,
                99,
                92,
                94,
            ]
        return frame

    class ScriptedEntryStrategy(Strategy2):
        def evaluate_entry(self, stock_history, benchmark_history):
            if bool(stock_history["signal"].iloc[-1]):
                return EntryDecision(True, score=1.0)
            return EntryDecision(False)

    benchmark = pd.DataFrame({"close": range(100, 108)}, index=dates)
    backtester = Strategy2Backtester(
        ScriptedEntryStrategy(small_config()),
        BacktestConfig(
            initial_capital=100_000,
            max_positions=2,
            commission_rate=0,
            sell_tax_rate=0,
            slippage_rate=0,
        ),
    )
    result = backtester.run(
        {
            "FIRST": stock_frame(signal_day=3, stop_day=5),
            "SECOND": stock_frame(signal_day=5),
        },
        benchmark,
    )

    first = next(trade for trade in result.trades if trade.ticker == "FIRST")
    second = next(trade for trade in result.trades if trade.ticker == "SECOND")
    assert first.exit_reason == ExitReason.INITIAL_STOP
    assert first.quantity == 142
    assert second.entry_budget_multiplier == pytest.approx(0.5)
    assert second.quantity == 70
    assert backtester._next_entry_budget_multiplier(
        [SimpleNamespace(winner_realized=True)]
    ) == pytest.approx(1.0)
    assert backtester._next_entry_budget_multiplier(
        [
            SimpleNamespace(winner_realized=True),
            SimpleNamespace(winner_realized=False),
        ]
    ) == pytest.approx(0.5)


def test_backtest_stop_uses_exact_entry_after_buy_slippage():
    class FirstDayEntry(Strategy2):
        def evaluate_entry(self, stock_history, benchmark_history):
            return EntryDecision(len(stock_history) == 1)

    dates = pd.bdate_range("2026-01-05", periods=3)
    stock = pd.DataFrame(
        {"open": 100_000, "high": 101_000, "low": [99_000, 93_094, 93_093],
         "close": 100_000, "volume": 100_000},
        index=dates,
    )
    result = Strategy2Backtester(FirstDayEntry()).run({"AAA": stock}, stock[["close"]])
    trade, = result.trades
    assert trade.entry_price == 100_100
    assert trade.exit_date == dates[2]
    assert trade.exit_reason == ExitReason.INITIAL_STOP


@pytest.mark.parametrize("entry, stop", [(1_000, 930), (1_000_000, 930_000), (1015, 943.95)])
def test_initial_stop_includes_exact_boundary_only(entry, stop):
    strategy = Strategy2()
    position = strategy.open_position("AAA", datetime(2026, 1, 1), entry, 10)
    assert position.active_stop_price == stop
    above = math.nextafter(stop, math.inf)
    assert not strategy.update_position(position, make_bar(1, entry, entry, above, entry)).should_exit
    decision = strategy.update_position(position, make_bar(2, entry, entry, stop, entry))
    assert decision.reason == ExitReason.INITIAL_STOP
    assert decision.price == stop


def test_breakeven_requires_exact_two_r_then_stops_at_entry():
    strategy = Strategy2()
    position = strategy.open_position("AAA", datetime(2026, 1, 1), 1_000, 10)
    below = math.nextafter(1140, -math.inf)
    strategy.update_position(position, make_bar(1, 1000, 1140, 990, below))
    assert not position.breakeven_reached
    strategy.update_position(position, make_bar(2, 1100, 1140, 1090, 1140))
    assert position.breakeven_reached
    decision = strategy.update_position(position, make_bar(3, 1010, 1020, 1000, 1010))
    assert decision.reason == ExitReason.BREAKEVEN_STOP
    assert decision.price == 1000


def test_initial_stop_uses_gap_open_instead_of_promised_stop_price():
    strategy = Strategy2(small_config())
    position = strategy.open_position("000001", datetime(2026, 1, 2), 100, 10)

    decision = strategy.update_position(
        position,
        make_bar(1, open_=90, high=92, low=88, close=91),
    )

    assert decision.should_exit is True
    assert decision.reason == ExitReason.INITIAL_STOP
    assert decision.price == 90
    assert position.status == PositionStatus.CLOSED


def test_stop_wins_when_one_bar_touches_stop_and_winner_target():
    strategy = Strategy2(small_config())
    position = strategy.open_position("000001", datetime(2026, 1, 2), 100, 10)

    decision = strategy.update_position(
        position,
        make_bar(1, open_=100, high=130, low=92, close=125),
    )

    assert decision.should_exit is True
    assert decision.reason == ExitReason.INITIAL_STOP
    assert decision.price == pytest.approx(93.0)
    assert position.winner_reached is False


def test_2r_close_moves_stop_to_breakeven_for_the_next_session():
    strategy = Strategy2(small_config())
    position = strategy.open_position("000001", datetime(2026, 1, 2), 100, 10)

    two_r = strategy.update_position(
        position,
        make_bar(1, open_=110, high=116, low=109, close=115),
    )
    assert two_r.should_exit is False
    assert position.status == PositionStatus.BREAKEVEN
    assert position.breakeven_reached is True
    assert position.active_stop_price == pytest.approx(100.0)

    breakeven_exit = strategy.update_position(
        position,
        make_bar(2, open_=105, high=106, low=99, close=101),
    )

    assert breakeven_exit.should_exit is True
    assert breakeven_exit.reason == ExitReason.BREAKEVEN_STOP
    assert breakeven_exit.price == pytest.approx(100.0)
    assert breakeven_exit.quantity == 10
    assert position.status == PositionStatus.CLOSED


def test_3r_starts_one_time_20_30_and_remaining_daily_ma_sales():
    strategy = Strategy2(small_config())
    position = strategy.open_position("000001", datetime(2026, 1, 2), 100, 10)

    winner = strategy.update_position(
        position,
        make_bar(1, open_=115, high=123, low=114, close=122),
    )
    assert winner.should_exit is False
    assert position.status == PositionStatus.WINNER
    assert position.winner_reached is True
    assert position.active_stop_price == pytest.approx(100.0)

    ma10_sale = strategy.update_position(
        position,
        make_bar(2, open_=136, high=137, low=134, close=135),
        daily_mas={2: 136, 3: 130, 5: 125},
    )
    assert ma10_sale.reason == ExitReason.DAILY_MA10_PARTIAL
    assert ma10_sale.quantity == 2
    assert position.quantity == 8

    repeated_ma10 = strategy.update_position(
        position,
        make_bar(3, open_=136, high=137, low=134, close=135),
        daily_mas={2: 136, 3: 130, 5: 125},
    )
    assert repeated_ma10.should_exit is False
    assert position.quantity == 8

    ma20_sale = strategy.update_position(
        position,
        make_bar(4, open_=132, high=133, low=129, close=130),
        daily_mas={2: 134, 3: 132, 5: 125},
    )
    assert ma20_sale.reason == ExitReason.DAILY_MA20_PARTIAL
    assert ma20_sale.quantity == 3
    assert position.quantity == 5

    ma60_sale = strategy.update_position(
        position,
        make_bar(5, open_=126, high=127, low=123, close=124),
        daily_mas={2: 130, 3: 128, 5: 126},
    )
    assert ma60_sale.reason == ExitReason.DAILY_MA60_EXIT
    assert ma60_sale.quantity == 5
    assert position.quantity == 0
    assert position.status == PositionStatus.CLOSED


def test_daily_ma60_break_sells_all_remaining_shares_immediately():
    strategy = Strategy2(small_config())
    position = strategy.open_position("000001", datetime(2026, 1, 2), 100, 10)
    strategy.update_position(
        position,
        make_bar(1, open_=115, high=123, low=114, close=122),
    )

    exit_decision = strategy.update_position(
        position,
        make_bar(2, open_=111, high=112, low=108, close=110),
        daily_mas={2: 125, 3: 120, 5: 115},
    )

    assert exit_decision.reason == ExitReason.DAILY_MA60_EXIT
    assert exit_decision.quantity == 10
    assert position.status == PositionStatus.CLOSED


def test_strategy_refuses_to_manage_another_strategys_position():
    strategy = Strategy2(small_config())
    position = strategy.open_position("000001", datetime(2026, 1, 2), 100, 10)
    position.strategy_id = "manual"

    with pytest.raises(ValueError, match="another strategy"):
        strategy.update_position(
            position,
            make_bar(1, open_=100, high=102, low=99, close=101),
        )


def test_backtester_aggregates_daily_partial_sales_into_one_winning_trade():
    dates = pd.date_range("2026-01-02", periods=10, freq="B")
    stock = pd.DataFrame(
        {
            "open": [99, 100, 101, 104, 106, 120, 140, 155, 148, 140],
            "high": [101, 102, 103, 106, 111, 131, 161, 156, 149, 141],
            "low": [98, 99, 100, 103, 105, 119, 139, 149, 144, 129],
            "close": [100, 101, 102, 105, 110, 130, 160, 150, 145, 130],
            "volume": [100, 100, 100, 300, 100, 100, 100, 100, 100, 100],
        },
        index=dates,
    )
    benchmark = pd.DataFrame(
        {"close": [100 + index * 0.2 for index in range(10)]},
        index=dates,
    )
    strategy = Strategy2(small_config())
    backtester = Strategy2Backtester(
        strategy,
        BacktestConfig(
            initial_capital=100_000,
            max_positions=1,
            risk_per_trade=0.01,
            max_position_pct=1.0,
            commission_rate=0,
            sell_tax_rate=0,
            slippage_rate=0,
        ),
    )

    result = backtester.run({"000001": stock}, benchmark)

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.entry_date == dates[4].to_pydatetime()
    assert trade.entry_price == pytest.approx(106.0)
    assert trade.exit_date == dates[9].to_pydatetime()
    assert trade.exit_reason == ExitReason.DAILY_MA60_EXIT
    assert trade.winner_reached is True
    assert trade.winner_realized is True
    assert [execution.reason for execution in trade.exit_executions] == [
        ExitReason.DAILY_MA10_PARTIAL,
        ExitReason.DAILY_MA20_PARTIAL,
        ExitReason.DAILY_MA60_EXIT,
    ]
    assert [execution.quantity for execution in trade.exit_executions] == [26, 41, 67]
    assert trade.exit_price == pytest.approx((26 * 150 + 41 * 145 + 67 * 130) / 134)
    assert trade.return_pct > 21.0
    assert result.total_return_pct > 0
    assert result.win_rate_pct == 100.0
    assert result.positive_trade_rate_pct == 100.0
    assert result.winner_target_rate_pct == 100.0
    assert result.max_drawdown_pct >= 0
    assert math.isinf(result.payoff_ratio)
    assert math.isinf(result.profit_factor)
    assert result.equity_curve.index.is_monotonic_increasing


def test_historical_runner_loads_database_and_formats_menu_summary():
    dates = pd.date_range("2026-01-01", periods=8, freq="B")
    stock_frame = pd.DataFrame(
        {
            "ticker": ["000001"] * 8,
            "open": [99, 100, 101, 104, 106, 111, 130, 128],
            "high": [101, 102, 103, 106, 111, 131, 131, 129],
            "low": [98, 99, 100, 103, 105, 110, 128, 127],
            "close": [100, 101, 102, 105, 110, 130, 129, 128],
            "volume": [100, 100, 100, 300, 100, 100, 100, 100],
            # LS historical API/DB values are expressed in KRW millions.
            "value": [2_000] * 8,
        },
        index=dates,
    )
    benchmark = pd.DataFrame(
        {"close": [100, 100.2, 100.4, 100.6, 100.8, 101, 101.2, 101.4]},
        index=dates,
    )

    class FakeScreener:
        def get_kospi200_tickers(self):
            return [("000001", "테스트")]

        def get_kosdaq150_tickers(self):
            raise AssertionError("전략2는 KOSDAQ150 종목을 조회하면 안 됩니다.")

    class FakeDB:
        def __init__(self):
            self.closed = False

        def get_stock_data(self, tickers, start_date, end_date):
            assert tickers == ["000001"]
            assert start_date == (
                datetime(2026, 1, 1)
                - timedelta(days=Strategy2HistoricalBacktest.WARMUP_CALENDAR_DAYS)
            ).strftime("%Y%m%d")
            assert end_date == "20260112"
            return ["sentinel"]

        def convert_db_data_to_df(self, rows):
            assert rows == ["sentinel"]
            return stock_frame

        def close(self):
            self.closed = True

    fake_db = FakeDB()
    benchmark_calls = []

    def benchmark_loader(start_date, end_date):
        benchmark_calls.append((start_date, end_date))
        return benchmark

    runner = Strategy2HistoricalBacktest(
        strategy=Strategy2(
            small_config(min_average_trading_value=1_000_000_000)
        ),
        backtest_config=BacktestConfig(
            initial_capital=100_000,
            max_positions=1,
            risk_per_trade=0.01,
            max_position_pct=1.0,
            commission_rate=0,
            sell_tax_rate=0,
            slippage_rate=0,
        ),
        screener=FakeScreener(),
        db_factory=lambda: fake_db,
        benchmark_loader=benchmark_loader,
    )

    result = runner.run("20260101", "20260112")
    summary = runner.format_summary(result)

    assert fake_db.closed is True
    expected_warmup = (
        datetime(2026, 1, 1)
        - timedelta(days=Strategy2HistoricalBacktest.WARMUP_CALENDAR_DAYS)
    ).strftime("%Y%m%d")
    assert benchmark_calls == [(expected_warmup, "20260112")]
    assert len(result.trades) == 1
    assert result.win_rate_pct == 0.0
    assert "[전략2 백테스트 결과]" in summary
    assert "승률(3R 이상 실현):" in summary
    assert "+21% 목표 도달률: 100.00%" in summary
    assert "현재 저장된 KOSPI200 목록" in summary
    assert "KOSDAQ150" not in summary
    assert "평균 손실: 0.00%" in summary
    assert "평균 손실: -0.00%" not in summary


def test_historical_runner_converts_ls_trading_value_from_millions_to_krw():
    raw = pd.DataFrame({"value": [1_000, "2,500", None]})

    # Commas are not part of the DB's integer representation; invalid values stay
    # NaN rather than silently turning into a misleading amount.
    normalized = Strategy2HistoricalBacktest._normalize_db_units(raw)

    assert normalized["value"].iloc[0] == 1_000_000_000
    assert pd.isna(normalized["value"].iloc[1])
    assert pd.isna(normalized["value"].iloc[2])
    assert raw["value"].iloc[0] == 1_000
