from datetime import date
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pandas as pd
import pytest

from quant.strategy3_backtesting import (
    Strategy3BacktestConfig, Strategy3Backtester, Strategy3HistoricalBacktest,
    parse_start_date, period_signals, write_reports,
)


def daily_prices(prices, start="2026-01-05"):
    return pd.DataFrame({"high": [p + 1 for p in prices],
                         "low": [p - 1 for p in prices], "close": prices},
                        index=pd.bdate_range(start, periods=len(prices)))


def fixed_signals(events):
    def build(history, calendar, end_date, timeframe):
        signals = pd.DataFrame({"signal": "NONE"}, index=history.index)
        for index, signal in events.items():
            if index < len(signals):
                signals.iloc[index, 0] = signal
        return signals, {"status": "OK", "ready_periods": 1}
    return build


def run_prices(prices, events, config=None, timeframe="weekly"):
    frame = daily_prices(prices)
    result = Strategy3Backtester(config, fixed_signals(events)).run(
        {"000001": frame}, "20260105", frame.index[-1].strftime("%Y%m%d"), timeframe,
    )
    return result


@pytest.mark.parametrize("exit_price, count", [(93, 1), (92, 1), (93.01, 0)])
@pytest.mark.parametrize("timeframe", ["weekly", "monthly"])
def test_daily_close_stop_boundary_and_actual_execution_price(exit_price, count, timeframe):
    result = run_prices([100, exit_price], {0: "BUY"}, timeframe=timeframe)
    assert len(result.trades) == count
    if count:
        trade = result.trades.iloc[0]
        assert trade.reason == "STOP_LOSS"
        assert trade.exit_date == "2026-01-06"
        assert trade.exit_price == exit_price
        assert trade.return_pct == pytest.approx(exit_price - 100)
    else:
        assert len(result.open_positions) == 1


def test_stochastic_sell_and_no_macd_or_oversold_filter():
    result = run_prices([100, 110], {0: "BUY", 1: "SELL"})
    assert result.trades.iloc[0].reason == "STOCH_SELL"
    assert result.summary["total_return_pct"] == pytest.approx(0.1)
    assert result.summary["win_rate_pct"] == 100


def test_stop_has_priority_over_simultaneous_stochastic_sell():
    result = run_prices([100, 92], {0: "BUY", 1: "SELL"})
    assert result.trades.iloc[0].reason == "STOP_LOSS"


def test_no_same_day_reentry_after_stop_even_if_buy_signal_present():
    result = run_prices([100, 92], {0: "BUY", 1: "BUY"})
    assert len(result.trades) == 1
    assert result.open_positions.empty


def test_unclosed_position_is_marked_to_market_without_forced_exit():
    result = run_prices([100, 110, 120], {0: "BUY"})
    assert result.trades.empty
    assert result.open_positions.iloc[0].unrealized_pnl == 80_000
    assert result.summary["final_equity"] == 40_080_000
    assert result.summary["total_return_pct"] == pytest.approx(0.2)


def test_position_cash_cap_integer_quantity_and_deterministic_tie_order():
    config = Strategy3BacktestConfig(initial_capital=1000, position_budget=900, max_positions=1)
    frame = daily_prices([31, 35])
    result = Strategy3Backtester(config, fixed_signals({0: "BUY"})).run(
        {"000002": frame, "000001": frame}, "20260105", "20260106",
    )
    assert result.open_positions.iloc[0].ticker == "000001"
    assert result.open_positions.iloc[0].quantity == 2
    assert result.equity.iloc[0]["cash"] == 938
    assert result.equity.iloc[0]["reserved_cash"] == 810
    assert result.skipped_entries == 1
    assert (result.equity["cash"] >= 0).all()


def test_unaffordable_share_is_skipped_instead_of_borrowing():
    config = Strategy3BacktestConfig(initial_capital=100, position_budget=100)
    result = run_prices([101, 110], {0: "BUY"}, config)
    assert result.open_positions.empty
    assert result.skipped_entries == 1
    assert result.summary["final_equity"] == 100


def test_sell_proceeds_are_available_to_other_ticker_same_day():
    config = Strategy3BacktestConfig(initial_capital=1000, position_budget=1000, max_positions=1)
    frames = {"000002": daily_prices([50, 60]), "000001": daily_prices([100, 110])}

    def builder(history, calendar, end_date, timeframe):
        events = {0: "BUY", 1: "SELL"} if history.iloc[0]["close"] == 100 else {1: "BUY"}
        return fixed_signals(events)(history, calendar, end_date, timeframe)

    result = Strategy3Backtester(config, builder).run(frames, "20260105", "20260106")
    assert len(result.trades) == 1
    assert result.open_positions.iloc[0].ticker == "000002"
    assert result.open_positions.iloc[0].quantity == 1
    assert result.equity.iloc[-1]["cash"] == 950


def test_fees_are_included_in_quantity_cash_trade_pnl_and_equity():
    config = Strategy3BacktestConfig(initial_capital=1000, position_budget=1000, commission_rate=0.01)
    result = run_prices([10, 11], {0: "BUY", 1: "SELL"}, config)
    assert result.trades.iloc[0].quantity == 9
    assert result.trades.iloc[0].pnl == pytest.approx(7.11)
    assert result.summary["final_equity"] == pytest.approx(1007.11)


def test_missing_held_close_is_marked_stale_and_does_not_trigger_order():
    frame = daily_prices([100, 110, 120]).drop(pd.Timestamp("2026-01-06"))
    other = daily_prices([50, 50, 50])
    result = Strategy3Backtester(signal_builder=fixed_signals({0: "BUY"})).run(
        {"000001": frame, "000002": other}, "20260105", "20260107",
    )
    assert result.equity.iloc[1].stale_positions == 1
    assert result.trades.empty
    row = result.diagnostics.set_index("ticker").loc["000001"]
    assert row.missing_test_days == 1


@pytest.mark.parametrize("timeframe", ["weekly", "monthly"])
def test_four_weekly_stages_spend_fixed_ten_twenty_thirty_forty_percent(timeframe):
    config = Strategy3BacktestConfig(initial_capital=1_000_000, position_budget=1_000_000)
    result = run_prices([100] * 26, {0: "BUY"}, config, timeframe)
    buys = result.buy_ledger
    assert buys["date"].tolist() == ["2026-01-05", "2026-01-12", "2026-01-19", "2026-01-26"]
    assert buys.stage.tolist() == [1, 2, 3, 4]
    assert buys.stage_budget.tolist() == [100_000, 200_000, 300_000, 400_000]
    assert buys.quantity.tolist() == [1000, 2000, 3000, 4000]
    assert buys.total_quantity.tolist() == [1000, 3000, 6000, 10000]
    assert buys.total_cost.sum() == 1_000_000
    assert result.open_positions.iloc[0].buy_count == 4
    assert result.open_positions.iloc[0].reserved_budget == 0
    assert result.open_positions.iloc[0].next_buy_date == ""
    assert result.summary["final_equity"] == 1_000_000
    assert result.equity.iloc[-1]["cash"] == 0
    assert (result.equity["cash"] >= result.equity["reserved_cash"]).all()


def test_weighted_average_updates_after_each_purchase_and_all_shares_exit():
    config = Strategy3BacktestConfig(initial_capital=1_000_000, position_budget=1_000_000)
    prices = [100] * 5 + [125] * 5 + [150] * 5 + [160, 131, 130.98]
    result = run_prices(prices, {0: "BUY"}, config)
    assert result.buy_ledger.quantity.tolist() == [1000, 1600, 2000, 2500]
    # Weighted by the actual shares, not the four prices or planned percentages.
    expected_average = 1_000_000 / 7100
    assert result.buy_ledger.iloc[-1].average_entry_price == pytest.approx(expected_average)
    assert result.equity.iloc[-2].positions == 1  # 131 is still above the new stop.
    trade = result.trades.iloc[0]
    assert trade.entry_price == pytest.approx(expected_average)
    assert trade.first_entry_price == 100
    assert trade.quantity == 7100
    assert trade.buy_count == 4
    assert trade.reason == "STOP_LOSS"
    assert trade.pnl == pytest.approx(7100 * 130.98 - 1_000_000)
    assert result.open_positions.empty
    assert result.equity.iloc[-1].reserved_cash == 0


@pytest.mark.parametrize("price, stop", [(9.8952, True), (9.8951, True), (9.8953, False)])
def test_exact_seven_percent_boundary_uses_new_average_after_second_stage(price, stop):
    config = Strategy3BacktestConfig(initial_capital=900, position_budget=900)
    result = run_prices([10] * 5 + [11, price], {0: "BUY"}, config)
    # 9 shares at 10 + 16 at 11: average 10.64, stop 9.8952.
    assert result.buy_ledger.quantity.tolist() == [9, 16]
    assert result.buy_ledger.iloc[-1].average_entry_price == pytest.approx(10.64)
    assert bool(len(result.trades)) == stop
    if stop:
        assert result.trades.iloc[0].quantity == 25
        assert result.trades.iloc[0].reason == "STOP_LOSS"


def test_average_price_stop_excludes_fees_while_profit_includes_every_fee():
    config = Strategy3BacktestConfig(initial_capital=1000, position_budget=1000, commission_rate=0.01)
    result = run_prices([10] * 5 + [11, 9.93, 9.92], {0: "BUY"}, config)
    assert result.buy_ledger.quantity.tolist() == [9, 18]
    assert result.equity.iloc[-2].positions == 1  # Gross average stop is 9.92.
    trade = result.trades.iloc[0]
    assert trade.entry_price == pytest.approx(288 / 27)
    assert trade.invested_amount == pytest.approx(290.88)
    assert trade.exit_price == 9.92
    assert trade.quantity == 27
    assert trade.pnl == pytest.approx(27 * 9.92 * 0.99 - 290.88)


@pytest.mark.parametrize("sell_price, signal, reason", [(92, "BUY", "STOP_LOSS"), (110, "SELL", "STOCH_SELL")])
def test_sale_on_addition_date_cancels_later_stages(sell_price, signal, reason):
    config = Strategy3BacktestConfig(initial_capital=1_000_000, position_budget=1_000_000)
    result = run_prices([100] * 5 + [sell_price] + [110] * 20, {0: "BUY", 5: signal}, config)
    assert result.buy_ledger.stage.tolist() == [1]
    assert result.trades.iloc[0].buy_count == 1
    assert result.trades.iloc[0].quantity == 1000
    assert result.trades.iloc[0].reason == reason
    assert result.open_positions.empty
    assert (result.equity.iloc[5:]["reserved_cash"] == 0).all()


@pytest.mark.parametrize("timeframe", ["weekly", "monthly"])
def test_missing_scheduled_day_defers_buy_and_restarts_seven_day_interval(timeframe):
    config = Strategy3BacktestConfig(initial_capital=1_000_000, position_budget=1_000_000)
    frame = daily_prices([100] * 19).drop(pd.Timestamp("2026-01-12"))
    result = Strategy3Backtester(config, fixed_signals({0: "BUY"})).run(
        {"000001": frame}, "20260105", "20260129", timeframe,
    )
    assert result.buy_ledger["date"].tolist() == ["2026-01-05", "2026-01-13", "2026-01-20", "2026-01-27"]


def test_prolonged_quote_gap_does_not_combine_multiple_additions_on_one_day():
    config = Strategy3BacktestConfig(initial_capital=1_000_000, position_budget=1_000_000)
    frame = daily_prices([100] * 27)
    frame = frame.loc[(frame.index <= "2026-01-05") | (frame.index >= "2026-01-26")]
    other = daily_prices([200] * 27)

    def builder(history, *args):
        return fixed_signals({0: "BUY"} if history.iloc[0]["close"] == 100 else {})(history, *args)

    result = Strategy3Backtester(config, builder).run(
        {"000001": frame, "000002": other}, "20260105", "20260210",
    )
    assert result.buy_ledger["date"].tolist() == ["2026-01-05", "2026-01-26", "2026-02-02", "2026-02-09"]
    assert result.buy_ledger.stage.tolist() == [1, 2, 3, 4]


def test_future_stage_money_cannot_be_spent_on_another_new_position():
    config = Strategy3BacktestConfig(initial_capital=1000, position_budget=600)
    frame = daily_prices([10] * 20)
    result = Strategy3Backtester(config, fixed_signals({0: "BUY"})).run(
        {"000001": frame, "000002": frame}, "20260105", "20260130",
    )
    assert result.open_positions.ticker.tolist() == ["000001"]
    assert result.skipped_entries == 1
    assert result.equity.iloc[0]["cash"] == 940
    assert result.equity.iloc[0].reserved_cash == 540
    assert result.equity.iloc[0].available_cash == 400
    assert result.buy_ledger.total_cost.sum() == 600
    assert result.equity.iloc[-1]["cash"] == 400


def test_zero_share_addition_is_reported_without_transferring_its_budget():
    config = Strategy3BacktestConfig(initial_capital=1000, position_budget=1000)
    result = run_prices([100] * 5 + [250] * 5 + [300] * 5 + [400] * 5, {0: "BUY"}, config)
    assert result.buy_ledger.quantity.tolist() == [1, 0, 1, 1]
    assert result.buy_ledger.stage_budget.tolist() == [100, 200, 300, 400]
    assert result.buy_ledger.iloc[1].status == "SKIPPED_ZERO_QUANTITY"
    assert result.skipped_additions == 1
    assert result.open_positions.iloc[0].processed_stages == 4
    assert result.open_positions.iloc[0].buy_count == 3
    assert result.open_positions.iloc[0].invested_amount == 800
    assert result.equity.iloc[-1]["cash"] == 200
    assert result.equity.iloc[-1].reserved_cash == 0


def test_sell_then_new_signal_starts_a_fresh_four_stage_lifecycle():
    config = Strategy3BacktestConfig(initial_capital=1000, position_budget=1000)
    result = run_prices([100] * 18, {0: "BUY", 1: "SELL", 2: "BUY"}, config)
    assert result.buy_ledger.stage.tolist() == [1, 1, 2, 3, 4]
    assert result.buy_ledger["date"].tolist() == ["2026-01-05", "2026-01-07", "2026-01-14", "2026-01-21", "2026-01-28"]
    assert result.trades.iloc[0].buy_count == 1
    assert result.open_positions.iloc[0].buy_count == 4
    assert result.open_positions.iloc[0].quantity == 10


def reversal_history(timeframe):
    close = [100.] * 40 + [100. - i * 4 for i in range(1, 21)]
    close += [20. + i * 2 for i in range(1, 16)] + [50. - i * 2 for i in range(1, 16)]
    frequency = "W-FRI" if timeframe == "weekly" else "M"
    periods = pd.period_range("2020-01-06" if timeframe == "weekly" else "2020-01-01",
                              periods=len(close), freq=frequency)
    rows = []
    for period, price in zip(periods, close):
        for day in pd.bdate_range(period.start_time.normalize(), period.end_time.normalize()):
            rows.append({"date": day, "high": price + 1, "low": price - 1, "close": price})
    return pd.DataFrame(rows).set_index("date")


@pytest.mark.parametrize("timeframe", ["weekly", "monthly"])
def test_real_period_stochastic_20_10_5_and_strict_crossover(timeframe):
    frame = reversal_history(timeframe)
    end = frame.index[-1] + pd.Timedelta(days=3)
    signals, diagnostic = period_signals(frame, frame.index, end, timeframe)
    buys = signals[signals.signal == "BUY"]
    sells = signals[signals.signal == "SELL"]
    assert len(buys) == 1
    assert len(sells) == 1
    # Independently calculated: Fast %K over 20 bars, 10-bar SMA, then 5-bar SMA.
    assert buys.iloc[0].k == pytest.approx(2.32449807713)
    assert buys.iloc[0].d == pytest.approx(1.87120755442)
    assert sells.iloc[0].k > 30
    assert diagnostic["status"] == "OK"


@pytest.mark.parametrize("timeframe", ["weekly", "monthly"])
def test_incomplete_period_excluded_and_future_prices_do_not_change_earlier_results(timeframe):
    frame = reversal_history(timeframe)
    frequency = "W-FRI" if timeframe == "weekly" else "ME"
    periods = frame.resample(frequency).last()
    signal_end = periods.index[61]
    cutoff = signal_end - pd.Timedelta(days=4)
    past = frame.loc[:cutoff]
    signals, _ = period_signals(past, past.index, cutoff, timeframe)
    assert not signals.signal.eq("BUY").any()
    altered = frame.copy()
    altered.loc[altered.index > signal_end, ["high", "low", "close"]] *= 5
    start = frame.index[0].strftime("%Y%m%d")
    end = signal_end.strftime("%Y%m%d")
    first = Strategy3Backtester().run({"000001": frame}, start, end, timeframe)
    second = Strategy3Backtester().run({"000001": altered}, start, end, timeframe)
    pd.testing.assert_frame_equal(first.trades, second.trades)
    pd.testing.assert_frame_equal(first.equity, second.equity)
    assert len(first.open_positions) == 1


def test_missing_day_invalidates_period_without_compressing_history():
    frame = reversal_history("weekly")
    # Remove a Wednesday in the crossover week; common calendar still expects it.
    missing_day = frame.resample("W-FRI").last().index[61] - pd.Timedelta(days=2)
    incomplete = frame.drop(missing_day)
    signals, _ = period_signals(incomplete, frame.index, frame.index[-1], "weekly")
    assert not signals.signal.eq("BUY").any()


@pytest.mark.parametrize("timeframe", ["weekly", "monthly"])
def test_stale_db_tail_does_not_become_a_completed_signal_period(timeframe):
    frame = reversal_history(timeframe)
    frequency = "W-FRI" if timeframe == "weekly" else "ME"
    signal_end = frame.resample(frequency).last().index[61]
    history = frame.loc[:signal_end - pd.Timedelta(days=4)]
    signals, _ = period_signals(history, history.index, signal_end + pd.Timedelta(days=7), timeframe)
    assert not signals.signal.eq("BUY").any()


def test_start_boundary_does_not_enter_from_a_warmup_signal():
    frame = daily_prices([100, 110, 120])
    result = Strategy3Backtester(signal_builder=fixed_signals({0: "BUY"})).run(
        {"000001": frame}, "20260106", "20260107",
    )
    assert result.open_positions.empty
    assert result.summary["final_equity"] == 40_000_000


def test_short_monthly_history_is_reported_as_insufficient():
    frame = daily_prices([100, 101, 102])
    result = Strategy3Backtester().run({"000001": frame}, "20260105", "20260107", "monthly")
    assert result.diagnostics.iloc[0].status == "INSUFFICIENT_HISTORY"
    assert result.trades.empty
    assert result.summary["total_return_pct"] == 0


@pytest.mark.parametrize("value", ["2026-01-01", "20261301", "2026011", "20260230", ""])
def test_invalid_start_date(value):
    with pytest.raises(ValueError):
        parse_start_date(value)


def make_test_db(path):
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE stock_price (ticker TEXT, date TEXT, high REAL, low REAL, close REAL)")
        conn.executemany("INSERT INTO stock_price VALUES (?, ?, ?, ?, ?)", [
            ("000001", "20251231", 101, 99, 100),  # Warmup.
            ("000001", "20260105", 101, 99, 100),
            ("000001", "20260106", 111, 109, 110),
            ("000001", "20260107", 201, 199, 200),  # Today: excluded.
            ("000001", "20260108", 301, 299, 300),  # Future: excluded.
            ("999999", "20260106", 11, 9, 10),  # Outside current universe.
        ])


def test_historical_runner_yesterday_cutoff_readonly_and_missing_ticker(tmp_path, monkeypatch):
    path = tmp_path / "stock.db"
    make_test_db(path)
    original = path.read_bytes()
    screener = SimpleNamespace(
        get_kospi200_tickers=lambda: [("000001", "<Test & Name>"), ("000002", "missing")],
        get_kosdaq150_tickers=lambda: [("000001", "duplicate")],
    )
    captured = {}
    original_run = Strategy3Backtester.run

    def capture(self, data, *args):
        captured.update(data)
        return original_run(self, data, *args)

    monkeypatch.setattr(Strategy3Backtester, "run", capture)
    result = Strategy3HistoricalBacktest(path, screener=screener).run("20260105", today=date(2026, 1, 7))
    assert result.end_date == "20260106"
    assert set(captured) == {"000001", "000002"}
    assert captured["000001"].index.min() == pd.Timestamp("2025-12-31")
    assert captured["000001"].index.max() == pd.Timestamp("2026-01-06")
    assert path.read_bytes() == original
    assert result.diagnostics.set_index("ticker").loc["000002", "status"] == "INSUFFICIENT_HISTORY"


def test_historical_runner_rejects_start_today_before_loading_db(tmp_path):
    runner = Strategy3HistoricalBacktest(tmp_path / "absent.db")
    with pytest.raises(ValueError, match="어제"):
        runner.run("20260107", today=date(2026, 1, 7))
    assert not (tmp_path / "absent.db").exists()


def test_empty_trade_reports_and_json_are_written_and_html_escapes_names(tmp_path):
    frame = daily_prices([100, 110])
    result = Strategy3Backtester(signal_builder=fixed_signals({0: "BUY"})).run(
        {"000001": frame}, "20260105", "20260106", ticker_names={"000001": "<Test & Name>"},
    )
    paths = write_reports(result, tmp_path)
    assert set(paths) == {"trades", "open_positions", "buys", "equity", "diagnostics", "summary", "html"}
    assert pd.read_csv(paths["trades"]).empty
    summary = json.loads(paths["summary"].read_text())
    assert summary["completed_trades"] == 0
    assert summary["open_positions"] == 1
    assert summary["buy_stage_pct"] == [10, 20, 30, 40]
    buys = pd.read_csv(paths["buys"])
    assert buys.iloc[0].budget_pct == 10
    assert buys.iloc[0].average_entry_price == 100
    html = paths["html"].read_text()
    assert "&lt;Test &amp; Name&gt;" in html
    assert "<Test & Name>" not in html
    assert "<svg" in html
    assert "평균매수가" in html
    assert "매수 단계 내역" in html


@pytest.mark.asyncio
@pytest.mark.parametrize("period, expected", [("1", "weekly"), ("2", "monthly"), ("", "weekly")])
async def test_menu_14_start_and_timeframe_no_broker_initialization(monkeypatch, period, expected):
    import main

    monkeypatch.setattr(main, "JjalJjalE", Mock(side_effect=AssertionError("broker must not initialize")))
    execute = Mock()
    monkeypatch.setattr(main, "execute_strategy3_backtesting", execute)
    ask = AsyncMock(side_effect=["20250101", period])
    await main._execute_menu_choice("14", ask)
    execute.assert_called_once_with("20250101", expected)
    assert ask.await_count == 2


@pytest.mark.asyncio
async def test_menu_invalid_timeframe_does_not_execute(monkeypatch):
    import main

    execute = Mock()
    monkeypatch.setattr(main, "execute_strategy3_backtesting", execute)
    await main._execute_menu_choice("14", AsyncMock(side_effect=["20250101", "3"]))
    execute.assert_not_called()
