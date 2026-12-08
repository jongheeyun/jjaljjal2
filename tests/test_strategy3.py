from unittest.mock import Mock

import pandas as pd
import pytest

from quant.quant_strategy import QuantStrategy


def reversal_bars(freq):
    # Steady decline followed by a slow rebound. With (20, 10, 5),
    # the crossover is on bar 62, while %K remains below 30.
    close = [100.0] * 40 + [100.0 - i * 4 for i in range(1, 21)]
    close += [20.0 + i * 2 for i in range(1, 5)]
    return pd.DataFrame(
        {
            "open": close,
            "high": [value + 1 for value in close],
            "low": [value - 1 for value in close],
            "close": close,
            "volume": 1000,
        },
        index=pd.date_range("2020-01-01", periods=len(close), freq=freq),
    )


@pytest.mark.parametrize(
    "freq, method, attribute",
    [
        ("W", "strategy3_weekly", "weekly_data"),
        ("ME", "strategy3_monthly", "monthly_data"),
    ],
)
@pytest.mark.parametrize(
    "bar_count, expected",
    [(61, "NONE"), (62, "BUY"), (63, "BUY"), (64, "NONE")],
    ids=["no-cross", "current-cross", "previous-cross", "older-cross"],
)
def test_strategy3_recent_cross_with_real_stochastic(
    monkeypatch, freq, method, attribute, bar_count, expected
):
    strategy = QuantStrategy.__new__(QuantStrategy)
    bars = reversal_bars(freq).iloc[:bar_count].copy()
    setattr(strategy, attribute, bars)
    strategy.daily_data = bars
    monkeypatch.setattr(
        strategy, "_cal_macd_oscillator", Mock(return_value=pd.Series([-3., -2., -1.]))
    )

    assert getattr(strategy, method)() == expected


@pytest.mark.parametrize(
    "histogram",
    [
        [-3., -1., -2.],  # Negative but declining.
        [-3., -1., -1.],  # No improvement.
        [-3., -1., 1.],  # Latest bar is positive.
        [-3., -1.04, -1.01],  # Improvement disappears after rounding.
    ],
)
def test_strategy3_recent_cross_still_requires_macd_improvement(monkeypatch, histogram):
    strategy = QuantStrategy.__new__(QuantStrategy)
    bars = reversal_bars("ME").iloc[:63].copy()
    strategy.daily_data = bars
    monkeypatch.setattr(
        strategy, "_cal_macd_oscillator", Mock(return_value=pd.Series(histogram))
    )

    assert strategy.strategy3(bars) == "NONE"


def test_strategy3_recent_cross_still_requires_current_oversold(monkeypatch):
    strategy = QuantStrategy.__new__(QuantStrategy)
    monkeypatch.setattr(
        strategy, "_cal_macd_oscillator", Mock(return_value=pd.Series([-3., -2., -1.]))
    )
    monkeypatch.setattr(
        strategy,
        "_cal_stochastic_slow",
        Mock(return_value=pd.DataFrame({
            "Stoch_Status": ["OVERSOLD", "NEUTRAL"],
            "Stoch_Signal": ["BUY", None],
        })),
    )

    assert strategy.strategy3(pd.DataFrame()) == "NONE"


def test_strategy3_insufficient_history_returns_none():
    strategy = QuantStrategy.__new__(QuantStrategy)
    bars = reversal_bars("ME").iloc[:30].copy()
    strategy.daily_data = bars

    assert strategy.strategy3(bars) == "NONE"
