"""Pure signal and position-management engine for Strategy 2.

Entry signals are calculated after a daily bar has closed.  A caller must execute a
new position no earlier than the next trading day's open.  The engine does not know
about LS Securities, Telegram, cash, or portfolio limits.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import pandas as pd

from quant.price_levels import price_at_return
from quant.strategy2_position import (
    ExitReason,
    PositionStatus,
    PriceBar,
    Strategy2Position,
)


@dataclass(frozen=True)
class Strategy2Config:
    breakout_lookback: int = 20
    annual_breakout_lookback: int = 252
    volume_lookback: int = 20
    volume_multiplier: float = 1.5
    relative_strength_lookback: int = 60
    relative_strength_min: float = 1.0
    market_ma_window: int = 25
    entry_daily_ma_window: int = 60
    entry_weekly_ma_window: int = 5
    max_entry_daily_gain_pct: float = 0.15
    initial_stop_pct: float = 0.07
    winner_target_pct: float = 0.21
    exit_ma10_days: int = 10
    exit_ma20_days: int = 20
    exit_ma60_days: int = 60
    exit_ma10_sell_pct: float = 0.20
    exit_ma20_sell_pct: float = 0.30
    min_average_trading_value: float = 1_000_000_000

    def __post_init__(self):
        integer_fields = (
            self.breakout_lookback,
            self.annual_breakout_lookback,
            self.volume_lookback,
            self.relative_strength_lookback,
            self.market_ma_window,
            self.entry_daily_ma_window,
            self.entry_weekly_ma_window,
            self.exit_ma10_days,
            self.exit_ma20_days,
            self.exit_ma60_days,
        )
        if any(value < 2 for value in integer_fields):
            raise ValueError("lookback periods must be at least 2")
        if self.volume_multiplier <= 0:
            raise ValueError("volume_multiplier must be positive")
        if self.relative_strength_min <= 0:
            raise ValueError("relative_strength_min must be positive")
        if self.max_entry_daily_gain_pct <= 0:
            raise ValueError("max_entry_daily_gain_pct must be positive")
        if not 0 < self.initial_stop_pct < 1:
            raise ValueError("initial_stop_pct must be between 0 and 1")
        if self.winner_target_pct <= 0:
            raise ValueError("winner_target_pct must be positive")
        if abs(self.winner_target_pct - self.initial_stop_pct * 3.0) > 1e-12:
            raise ValueError("winner target must equal exactly 3R")
        if not self.exit_ma10_days < self.exit_ma20_days < self.exit_ma60_days:
            raise ValueError("exit daily moving-average windows must be increasing")
        if not 0 < self.exit_ma10_sell_pct < 1 or not 0 < self.exit_ma20_sell_pct < 1:
            raise ValueError("partial-sale percentages must be between zero and one")
        if self.exit_ma10_sell_pct + self.exit_ma20_sell_pct >= 1:
            raise ValueError("partial sales must leave shares for the 60-day exit")
        if self.min_average_trading_value < 0:
            raise ValueError("min_average_trading_value cannot be negative")

    @property
    def reward_risk_ratio(self) -> float:
        return self.winner_target_pct / self.initial_stop_pct

    @property
    def breakeven_trigger_pct(self) -> float:
        return self.initial_stop_pct * 2.0


@dataclass(frozen=True)
class EntryDecision:
    should_enter: bool
    score: float = 0.0
    relative_strength: float = 0.0
    volume_ratio: float = 0.0
    reason: str = ""


@dataclass(frozen=True)
class ExitDecision:
    should_exit: bool
    price: Optional[float] = None
    reason: Optional[ExitReason] = None
    quantity: int = 0


class Strategy2:
    strategy_id = "strategy2"

    def __init__(self, config: Optional[Strategy2Config] = None):
        self.config = config or Strategy2Config()

    def evaluate_entry(
        self,
        stock_history: pd.DataFrame,
        benchmark_history: pd.DataFrame,
    ) -> EntryDecision:
        """Evaluate an end-of-day entry signal without using future data."""
        required_stock_columns = {"close", "high", "volume"}
        required_benchmark_columns = {"close"}
        if not required_stock_columns.issubset(stock_history.columns):
            return EntryDecision(False, reason="missing stock columns")
        if not required_benchmark_columns.issubset(benchmark_history.columns):
            return EntryDecision(False, reason="missing benchmark columns")

        stock = stock_history.sort_index()
        benchmark = benchmark_history.sort_index()
        min_stock_rows = max(
            self.config.breakout_lookback + 1,
            self.config.annual_breakout_lookback + 1,
            self.config.volume_lookback + 1,
            self.config.relative_strength_lookback + 1,
            self.config.entry_daily_ma_window,
        )
        min_benchmark_rows = max(
            self.config.relative_strength_lookback + 1,
            self.config.market_ma_window,
        )
        if len(stock) < min_stock_rows or len(benchmark) < min_benchmark_rows:
            return EntryDecision(False, reason="insufficient history")

        current_close = float(stock["close"].iloc[-1])
        previous_close = float(stock["close"].iloc[-2])
        if previous_close <= 0:
            return EntryDecision(False, reason="invalid previous close")
        daily_gain_pct = (current_close - previous_close) / previous_close
        if daily_gain_pct > self.config.max_entry_daily_gain_pct + 1e-12:
            return EntryDecision(False, reason="daily gain exceeds entry limit")

        daily_ma = float(
            stock["close"].iloc[-self.config.entry_daily_ma_window:].mean()
        )
        if current_close <= daily_ma:
            return EntryDecision(False, reason="below entry daily moving average")

        weekly_close = stock["close"].resample("W-FRI").last().dropna()
        if len(weekly_close) < self.config.entry_weekly_ma_window:
            return EntryDecision(False, reason="insufficient weekly history")
        weekly_ma = float(
            weekly_close.iloc[-self.config.entry_weekly_ma_window:].mean()
        )
        if current_close <= weekly_ma:
            return EntryDecision(False, reason="below entry weekly moving average")

        previous_52_week_high = float(
            stock["high"]
            .iloc[-self.config.annual_breakout_lookback - 1:-1]
            .max()
        )
        if current_close <= previous_52_week_high:
            return EntryDecision(False, reason="no 52-week high breakout")

        previous_high = float(
            stock["high"].iloc[-self.config.breakout_lookback - 1:-1].max()
        )
        if current_close <= previous_high:
            return EntryDecision(False, reason="no breakout")

        previous_volume = stock["volume"].iloc[-self.config.volume_lookback - 1:-1]
        average_volume = float(previous_volume.mean())
        if average_volume <= 0:
            return EntryDecision(False, reason="invalid average volume")
        volume_ratio = float(stock["volume"].iloc[-1]) / average_volume
        if volume_ratio < self.config.volume_multiplier:
            return EntryDecision(False, volume_ratio=volume_ratio, reason="low volume")

        if self.config.min_average_trading_value > 0:
            if "value" in stock.columns:
                average_value = float(
                    stock["value"].iloc[-self.config.volume_lookback - 1:-1].mean()
                )
            else:
                average_value = float(
                    (
                        stock["close"].iloc[-self.config.volume_lookback - 1:-1]
                        * previous_volume
                    ).mean()
                )
            if average_value < self.config.min_average_trading_value:
                return EntryDecision(
                    False,
                    volume_ratio=volume_ratio,
                    reason="insufficient liquidity",
                )

        stock_base = float(stock["close"].iloc[-self.config.relative_strength_lookback - 1])
        benchmark_base = float(
            benchmark["close"].iloc[-self.config.relative_strength_lookback - 1]
        )
        benchmark_close = float(benchmark["close"].iloc[-1])
        if min(stock_base, benchmark_base, benchmark_close) <= 0:
            return EntryDecision(False, reason="invalid relative strength price")

        stock_growth = current_close / stock_base
        benchmark_growth = benchmark_close / benchmark_base
        relative_strength = stock_growth / benchmark_growth
        if relative_strength <= self.config.relative_strength_min:
            return EntryDecision(
                False,
                relative_strength=relative_strength,
                volume_ratio=volume_ratio,
                reason="weak relative strength",
            )

        market_ma = float(
            benchmark["close"].iloc[-self.config.market_ma_window:].mean()
        )
        if benchmark_close < market_ma:
            return EntryDecision(
                False,
                relative_strength=relative_strength,
                volume_ratio=volume_ratio,
                reason="weak market regime",
            )

        # RS is the primary rank key and volume is the tie-break component.
        score = relative_strength * 100.0 + min(volume_ratio, 10.0)
        return EntryDecision(
            True,
            score=score,
            relative_strength=relative_strength,
            volume_ratio=volume_ratio,
            reason="breakout with relative strength and volume",
        )

    def open_position(
        self,
        ticker: str,
        entry_date: datetime,
        entry_price: float,
        quantity: int,
    ) -> Strategy2Position:
        return Strategy2Position(
            ticker=ticker,
            entry_date=entry_date,
            entry_price=entry_price,
            quantity=quantity,
            original_quantity=quantity,
            initial_stop_price=price_at_return(entry_price, -self.config.initial_stop_pct),
            two_r_target_price=price_at_return(entry_price, self.config.breakeven_trigger_pct),
            winner_target_price=entry_price * (1.0 + self.config.winner_target_pct),
            highest_price=entry_price,
        )

    def update_position(
        self,
        position: Strategy2Position,
        bar: PriceBar,
        daily_mas: Optional[dict[int, Optional[float]]] = None,
    ) -> ExitDecision:
        """Advance one position by one completed bar.

        An already-active stop is evaluated before close-based state changes.  The
        2R breakeven stop and 3R trend state therefore become active next session.
        """
        if position.strategy_id != self.strategy_id:
            raise ValueError("cannot manage a position owned by another strategy")
        if position.status == PositionStatus.CLOSED:
            raise ValueError("cannot update a closed position")

        active_stop = position.active_stop_price
        if bar.open <= active_stop:
            reason = self._active_stop_reason(position)
            quantity = position.quantity
            position.close(bar.date, bar.open, reason)
            return ExitDecision(True, bar.open, reason, quantity)
        if bar.low <= active_stop:
            reason = self._active_stop_reason(position)
            quantity = position.quantity
            position.close(bar.date, active_stop, reason)
            return ExitDecision(True, active_stop, reason, quantity)

        position.highest_price = max(position.highest_price, bar.close)

        if (
            not position.breakeven_reached
            and bar.close >= position.two_r_target_price
        ):
            position.mark_breakeven(bar.date)

        if not position.winner_reached:
            if bar.close >= position.winner_target_price * (1.0 - 1e-12):
                position.mark_winner(bar.date)
            return ExitDecision(False)

        if position.status == PositionStatus.WINNER:
            position.status = PositionStatus.TREND_HOLD

        return self._daily_ma_exit(position, bar, daily_mas or {})

    @staticmethod
    def _active_stop_reason(position: Strategy2Position) -> ExitReason:
        if position.breakeven_reached:
            return ExitReason.BREAKEVEN_STOP
        return ExitReason.INITIAL_STOP

    def close_at_end(
        self,
        position: Strategy2Position,
        date: datetime,
        close_price: float,
    ) -> ExitDecision:
        quantity = position.quantity
        position.close(date, close_price, ExitReason.END_OF_TEST)
        return ExitDecision(True, close_price, ExitReason.END_OF_TEST, quantity)

    def calculate_exit_daily_moving_averages(
        self, history: pd.DataFrame
    ) -> dict[int, Optional[float]]:
        if "close" not in history.columns:
            return {}
        data = history.sort_index()
        daily_close = data["close"].dropna()
        windows = (
            self.config.exit_ma10_days,
            self.config.exit_ma20_days,
            self.config.exit_ma60_days,
        )
        return {
            window: (
                float(daily_close.iloc[-window:].mean())
                if len(daily_close) >= window
                else None
            )
            for window in windows
        }

    def _daily_ma_exit(
        self,
        position: Strategy2Position,
        bar: PriceBar,
        daily_mas: dict[int, Optional[float]],
    ) -> ExitDecision:
        ma60 = daily_mas.get(self.config.exit_ma60_days)
        if ma60 is not None and bar.close < ma60:
            position.daily_ma10_reduction_done = True
            position.daily_ma20_reduction_done = True
            quantity = position.quantity
            position.close(bar.date, bar.close, ExitReason.DAILY_MA60_EXIT)
            return ExitDecision(
                True, bar.close, ExitReason.DAILY_MA60_EXIT, quantity
            )

        ma20 = daily_mas.get(self.config.exit_ma20_days)
        if (
            ma20 is not None
            and bar.close < ma20
            and not position.daily_ma20_reduction_done
        ):
            target_fraction = (
                self.config.exit_ma10_sell_pct
                + self.config.exit_ma20_sell_pct
            )
            desired_sold = max(1, int(position.original_quantity * target_fraction))
            quantity = min(position.quantity, max(0, desired_sold - position.sold_quantity))
            position.daily_ma10_reduction_done = True
            position.daily_ma20_reduction_done = True
            if quantity > 0:
                position.sell(
                    quantity,
                    bar.date,
                    bar.close,
                    ExitReason.DAILY_MA20_PARTIAL,
                )
                return ExitDecision(
                    True,
                    bar.close,
                    ExitReason.DAILY_MA20_PARTIAL,
                    quantity,
                )

        ma10 = daily_mas.get(self.config.exit_ma10_days)
        if (
            ma10 is not None
            and bar.close < ma10
            and not position.daily_ma10_reduction_done
        ):
            desired_sold = max(
                1,
                int(
                    position.original_quantity
                    * self.config.exit_ma10_sell_pct
                ),
            )
            quantity = min(position.quantity, max(0, desired_sold - position.sold_quantity))
            position.daily_ma10_reduction_done = True
            if quantity > 0:
                position.sell(
                    quantity,
                    bar.date,
                    bar.close,
                    ExitReason.DAILY_MA10_PARTIAL,
                )
                return ExitDecision(
                    True,
                    bar.close,
                    ExitReason.DAILY_MA10_PARTIAL,
                    quantity,
                )

        return ExitDecision(False)
