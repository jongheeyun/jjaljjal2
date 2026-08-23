from datetime import datetime, timedelta

import pandas as pd

from quant.strategy2 import EntryDecision, Strategy2
from quant.strategy2_backtesting import BacktestConfig, Strategy2Backtester
from quant.strategy2_position import ExitReason
from quant.strategy2_risk_control import Strategy2RiskControl


def test_risk_control_requires_three_consecutive_initial_stops():
    control = Strategy2RiskControl()
    start = datetime(2026, 1, 5)

    assert control.record_completed_exit(ExitReason.INITIAL_STOP, start) is False
    assert control.record_completed_exit(ExitReason.INITIAL_STOP, start) is False
    assert control.record_completed_exit(ExitReason.BREAKEVEN_STOP, start) is False
    assert control.consecutive_stop_losses == 0

    for offset in range(2):
        assert control.record_completed_exit(
            ExitReason.INITIAL_STOP, start + timedelta(days=offset)
        ) is False
    triggered_at = start + timedelta(days=2)
    assert control.record_completed_exit(
        ExitReason.INITIAL_STOP, triggered_at
    ) is True

    assert control.can_open_new_position(triggered_at + timedelta(days=6)) is False
    assert control.can_open_new_position(triggered_at + timedelta(days=7)) is True
    assert control.cooldown_periods[0].resume_at == triggered_at + timedelta(days=7)


def test_backtester_pauses_entries_and_resumes_after_seven_calendar_days():
    dates = pd.date_range("2026-01-01", periods=12, freq="B")

    def frame(signal_dates, stop_date=None):
        data = pd.DataFrame(
            {
                "open": [100.0] * len(dates),
                "high": [102.0] * len(dates),
                "low": [98.0] * len(dates),
                "close": [100.0] * len(dates),
                "volume": [100.0] * len(dates),
                "signal": [date in signal_dates for date in dates],
            },
            index=dates,
        )
        if stop_date is not None:
            data.loc[stop_date, ["open", "high", "low", "close"]] = [
                100.0,
                101.0,
                92.0,
                94.0,
            ]
        return data

    class ScriptedStrategy(Strategy2):
        def evaluate_entry(self, stock_history, benchmark_history):
            return EntryDecision(bool(stock_history["signal"].iloc[-1]), score=1.0)

    signal_date = dates[0]
    stop_date = dates[2]
    resume_date = stop_date + timedelta(days=7)
    later_signals = set(dates[2:])
    stocks = {
        ticker: frame({signal_date}, stop_date)
        for ticker in ("STOP1", "STOP2", "STOP3")
    }
    stocks["NEXT"] = frame(later_signals)
    benchmark = pd.DataFrame(
        {"close": [100.0] * len(dates)},
        index=dates,
    )
    result = Strategy2Backtester(
        ScriptedStrategy(),
        BacktestConfig(
            initial_capital=100_000,
            max_positions=4,
            commission_rate=0,
            sell_tax_rate=0,
            slippage_rate=0,
        ),
    ).run(stocks, benchmark)

    stopped = [
        trade for trade in result.trades
        if trade.exit_reason == ExitReason.INITIAL_STOP
    ]
    resumed_trade = next(trade for trade in result.trades if trade.ticker == "NEXT")

    assert len(stopped) == 3
    assert len(result.cooldown_periods) == 1
    assert result.cooldown_periods[0].triggered_at == stop_date.to_pydatetime()
    assert result.cooldown_periods[0].resume_at == resume_date.to_pydatetime()
    assert resumed_trade.entry_date == resume_date.to_pydatetime()
