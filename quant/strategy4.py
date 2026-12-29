"""Core rules, momentum ranking, and 5-unit risk manager for Strategy 4.

Strategy 4 implements the user-selected U5 model:
- Universe: KOSPI200 (liquid large/mid-caps with 20-day avg value >= 5B KRW)
- Eligibility (strictly on completed prior-day bars, zero look-ahead):
    * 20-day average trading value >= 5,000,000,000 KRW
    * close > 60-day SMA
    * close > causal 5-week MA (W-FRI)
    * 60-trading-day return > 0
- Ranking score (risk-adjusted dual momentum):
    * (0.5 * ret60 + 0.5 * ret120) / max(annualized_60d_vol, 0.15)
- 5-Unit Dynamic Capital Allocation (1 unit = 20% of equity, max 1 unit/stock):
    * Market units: KOSPI > causal 5-week MA -> 2 units; else -> 1 unit
    * Performance units: starts at 1, clamped to [1, 3];
      profit trade (pnl > 0) -> +1, loss trade (pnl <= 0) -> -1
    * Allowed concurrent units = market_units + perf_units in [2, 5]
- Exits & Rebalancing:
    * Daily/intraday hard stop-loss: -8% from entry price
    * Weekly rebalance (every 5 trading sessions):
      1. Exit managed holdings whose momentum rank > 12 (or ineligible)
      2. Trim weakest-ranked holdings if held count > allowed_units
      3. Fill open unit slots in descending momentum rank order
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from quant.price_levels import price_at_return


class Strategy4PositionStatus(str, Enum):
    OPEN = "open"
    CLOSED = "closed"


class Strategy4ExitReason(str, Enum):
    STOP_LOSS = "stop_loss"
    RANK_EXIT = "rank_exit"
    UNIT_TRIM = "unit_trim"
    END_OF_TEST = "end_of_test"


@dataclass(frozen=True)
class Strategy4Config:
    """Validated parameters for Strategy 4 (U5: Dual Momentum + 5-Unit Sizing)."""

    unit_pct: float = 0.20
    market_units_bull: int = 2
    market_units_bear: int = 1
    min_perf_units: int = 1
    max_perf_units: int = 3
    initial_perf_units: int = 1
    max_positions: Optional[int] = None
    hold_rank_buffer: int = 12
    rebalance_interval_days: int = 5
    trim_excess_on_rebal: bool = True
    stop_loss_pct: float = 0.08
    min_avg_trading_value: float = 5_000_000_000.0
    trading_value_window: int = 20
    daily_ma_window: int = 60
    weekly_ma_window: int = 5
    short_return_window: int = 60
    long_return_window: int = 120
    volatility_window: int = 60
    min_volatility_floor: float = 0.15
    min_short_return: float = 0.0

    def __post_init__(self):
        if not 0 < self.unit_pct <= 1.0:
            raise ValueError("unit_pct must be in (0, 1]")
        if self.market_units_bear < 0 or self.market_units_bull < self.market_units_bear:
            raise ValueError(
                "market_units_bull must be >= market_units_bear >= 0"
            )
        if self.min_perf_units < 0 or self.max_perf_units < self.min_perf_units:
            raise ValueError("max_perf_units must be >= min_perf_units >= 0")
        if not (self.min_perf_units <= self.initial_perf_units <= self.max_perf_units):
            raise ValueError(
                "initial_perf_units must be within [min_perf_units, max_perf_units]"
            )
        if self.max_positions is not None and self.max_positions <= 0:
            raise ValueError("max_positions must be positive when set")
        if self.max_units <= 0:
            raise ValueError("maximum allowed units must be positive")
        if self.max_units * self.unit_pct > 1.0 + 1e-9:
            raise ValueError("max_units * unit_pct cannot exceed 1.0")
        if self.hold_rank_buffer <= 0:
            raise ValueError("hold_rank_buffer must be positive")
        if self.rebalance_interval_days <= 0:
            raise ValueError("rebalance_interval_days must be positive")
        if not 0 < self.stop_loss_pct < 1.0:
            raise ValueError("stop_loss_pct must be in (0, 1)")
        if self.min_avg_trading_value < 0:
            raise ValueError("min_avg_trading_value cannot be negative")
        if self.trading_value_window <= 0:
            raise ValueError("trading_value_window must be positive")
        if self.daily_ma_window <= 0:
            raise ValueError("daily_ma_window must be positive")
        if self.weekly_ma_window <= 0:
            raise ValueError("weekly_ma_window must be positive")
        if self.short_return_window <= 0 or self.long_return_window <= 0:
            raise ValueError("return windows must be positive")
        if self.volatility_window < 2:
            raise ValueError("volatility_window must be at least 2")
        if self.min_volatility_floor <= 0:
            raise ValueError("min_volatility_floor must be positive")

    @property
    def min_units(self) -> int:
        raw = self.market_units_bear + self.min_perf_units
        return min(raw, self.max_positions) if self.max_positions is not None else raw

    @property
    def max_units(self) -> int:
        raw = self.market_units_bull + self.max_perf_units
        return min(raw, self.max_positions) if self.max_positions is not None else raw


@dataclass
class Strategy4UnitManager:
    """Tracks performance units [1..3] and calculates allowed units [2..5]."""

    perf_units: int = 1
    market_units_bull: int = 2
    market_units_bear: int = 1
    min_perf_units: int = 1
    max_perf_units: int = 3
    max_positions: Optional[int] = None

    def __post_init__(self):
        if self.max_perf_units < self.min_perf_units or self.min_perf_units < 0:
            raise ValueError("invalid performance unit bounds")
        if self.max_positions is not None and self.max_positions <= 0:
            raise ValueError("max_positions must be positive when set")
        self.perf_units = max(
            self.min_perf_units, min(self.max_perf_units, int(self.perf_units))
        )

    @classmethod
    def from_config(cls, config: Strategy4Config) -> Strategy4UnitManager:
        return cls(
            perf_units=config.initial_perf_units,
            market_units_bull=config.market_units_bull,
            market_units_bear=config.market_units_bear,
            min_perf_units=config.min_perf_units,
            max_perf_units=config.max_perf_units,
            max_positions=config.max_positions,
        )

    def market_units(self, kospi_above_weekly_ma: bool) -> int:
        return self.market_units_bull if kospi_above_weekly_ma else self.market_units_bear

    def allowed_units(self, kospi_above_weekly_ma: bool) -> int:
        raw = self.market_units(kospi_above_weekly_ma) + self.perf_units
        if self.max_positions is not None:
            return min(raw, self.max_positions)
        return raw

    def on_trade_closed(self, pnl_amount: float) -> int:
        """Adjust performance units after a completed trade closes."""
        if pnl_amount > 0:
            self.perf_units = min(self.max_perf_units, self.perf_units + 1)
        else:
            self.perf_units = max(self.min_perf_units, self.perf_units - 1)
        return self.perf_units

    def to_dict(self) -> dict:
        return {
            "perf_units": self.perf_units,
            "market_units_bull": self.market_units_bull,
            "market_units_bear": self.market_units_bear,
            "min_perf_units": self.min_perf_units,
            "max_perf_units": self.max_perf_units,
            "max_positions": self.max_positions,
        }

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, object],
        config: Optional[Strategy4Config] = None,
    ) -> Strategy4UnitManager:
        cfg = config or Strategy4Config()
        raw_max_pos = data.get("max_positions", cfg.max_positions)
        max_positions = int(raw_max_pos) if raw_max_pos is not None else None
        return cls(
            perf_units=int(data.get("perf_units", cfg.initial_perf_units)),
            market_units_bull=int(data.get("market_units_bull", cfg.market_units_bull)),
            market_units_bear=int(data.get("market_units_bear", cfg.market_units_bear)),
            min_perf_units=int(data.get("min_perf_units", cfg.min_perf_units)),
            max_perf_units=int(data.get("max_perf_units", cfg.max_perf_units)),
            max_positions=max_positions,
        )


@dataclass
class Strategy4Position:
    """Single stock position owned exclusively by Strategy 4."""

    ticker: str
    entry_date: datetime
    entry_price: float
    quantity: int
    stop_price: float
    strategy_id: str = "strategy4"
    status: Strategy4PositionStatus = Strategy4PositionStatus.OPEN
    highest_price: float = 0.0
    exit_date: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[Strategy4ExitReason] = None

    def __post_init__(self):
        if self.entry_price <= 0:
            raise ValueError("entry_price must be positive")
        if self.quantity < 0:
            raise ValueError("quantity cannot be negative")
        if self.stop_price <= 0:
            raise ValueError("stop_price must be positive")
        if self.highest_price <= 0:
            self.highest_price = self.entry_price

    def is_stop_triggered(self, price: float) -> bool:
        if self.status != Strategy4PositionStatus.OPEN or price <= 0:
            return False
        return price <= self.stop_price

    def close(
        self,
        at: datetime,
        price: float,
        reason: Strategy4ExitReason,
    ) -> None:
        if self.status != Strategy4PositionStatus.OPEN:
            raise ValueError("position is already closed")
        if price <= 0:
            raise ValueError("exit price must be positive")
        self.quantity = 0
        self.status = Strategy4PositionStatus.CLOSED
        self.exit_date = at
        self.exit_price = price
        self.exit_reason = reason


@dataclass(frozen=True)
class Strategy4Candidate:
    """Eligible KOSPI200 candidate ranked by risk-adjusted dual momentum."""

    ticker: str
    score: float
    rank: int
    close: float
    sma60: float
    weekly_ma: float
    ret60: float
    ret120: float
    vol_annualized: float
    avg_trading_value: float


def compute_causal_weekly_ma(close: pd.Series, window: int = 5) -> pd.Series:
    """Compute causal weekly moving average (W-FRI) without look-ahead bias.

    For any trading date ``t`` inside week ``W``, the weekly MA is the average of
    the last ``window - 1`` completed prior weeks' final closes plus ``close[t]``.
    """
    if window <= 0:
        raise ValueError("window must be positive")
    if close.empty:
        return pd.Series(dtype=float, index=close.index)

    series = pd.to_numeric(close, errors="coerce").sort_index()
    if window == 1:
        return series.astype(float)

    week_periods = series.index.to_period("W-FRI")
    weekly_last = series.groupby(week_periods).last()
    prior_sum = (
        weekly_last.shift(1)
        .rolling(window - 1, min_periods=window - 1)
        .sum()
        .reindex(week_periods)
        .to_numpy(dtype=float)
    )
    values = (prior_sum + series.to_numpy(dtype=float)) / float(window)
    return pd.Series(values, index=series.index, dtype=float)


def is_benchmark_above_weekly_ma(
    benchmark_history: pd.DataFrame,
    window: int = 5,
) -> bool:
    """Return True iff the latest completed benchmark close exceeds its causal weekly MA."""
    if benchmark_history is None or benchmark_history.empty or "close" not in benchmark_history.columns:
        return False
    frame = benchmark_history.copy()
    frame.index = pd.to_datetime(frame.index)
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    closes = pd.to_numeric(frame["close"], errors="coerce").dropna()
    if closes.empty:
        return False
    wma = compute_causal_weekly_ma(closes, window=window)
    latest_close = float(closes.iloc[-1])
    latest_wma = float(wma.iloc[-1])
    if math.isnan(latest_close) or math.isnan(latest_wma):
        return False
    return latest_close > latest_wma


def compute_stock_indicators(
    history: pd.DataFrame,
    config: Optional[Strategy4Config] = None,
) -> pd.DataFrame:
    """Attach Strategy 4's causal indicators onto a daily OHLCV DataFrame."""
    cfg = config or Strategy4Config()
    if history.empty:
        return history.copy()

    frame = history.copy()
    frame.index = pd.to_datetime(frame.index)
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()

    close = pd.to_numeric(frame["close"], errors="coerce")
    if "value" in frame.columns:
        trading_value = pd.to_numeric(frame["value"], errors="coerce")
    elif "volume" in frame.columns:
        trading_value = close * pd.to_numeric(frame["volume"], errors="coerce")
    else:
        trading_value = pd.Series(np.nan, index=frame.index, dtype=float)

    frame["sma60"] = close.rolling(cfg.daily_ma_window, min_periods=cfg.daily_ma_window).mean()
    frame["w5ma"] = compute_causal_weekly_ma(close, window=cfg.weekly_ma_window)
    frame["val20"] = trading_value.rolling(
        cfg.trading_value_window, min_periods=cfg.trading_value_window
    ).mean()
    frame["ret60"] = close / close.shift(cfg.short_return_window) - 1.0
    frame["ret120"] = close / close.shift(cfg.long_return_window) - 1.0
    frame["vol_std"] = (
        close.pct_change()
        .rolling(cfg.volatility_window, min_periods=cfg.volatility_window)
        .std()
        * math.sqrt(252.0)
    )
    frame["mom_score"] = (0.5 * frame["ret60"] + 0.5 * frame["ret120"]) / frame[
        "vol_std"
    ].clip(lower=cfg.min_volatility_floor)
    return frame


class Strategy4:
    """Pure decision engine for Strategy 4 (Dual Momentum Leader Rotation + 5-Unit)."""

    def __init__(self, config: Optional[Strategy4Config] = None):
        self.config = config or Strategy4Config()

    def is_market_bullish(self, benchmark_history: pd.DataFrame) -> bool:
        return is_benchmark_above_weekly_ma(
            benchmark_history, window=self.config.weekly_ma_window
        )

    def evaluate_candidate(
        self,
        ticker: str,
        history: pd.DataFrame,
    ) -> Optional[Strategy4Candidate]:
        """Evaluate whether a ticker's latest completed bar passes all U5 filters."""
        min_rows = max(
            self.config.long_return_window + 1,
            self.config.daily_ma_window,
            self.config.volatility_window + 1,
            self.config.trading_value_window,
        )
        if history is None or len(history) < min_rows:
            return None
        indicators = compute_stock_indicators(history, self.config)
        row = indicators.iloc[-1]
        close = float(row["close"])
        sma60 = float(row["sma60"])
        w5ma = float(row["w5ma"])
        val20 = float(row["val20"])
        ret60 = float(row["ret60"])
        ret120 = float(row["ret120"])
        vol_std = float(row["vol_std"])
        mom_score = float(row["mom_score"])

        if any(
            math.isnan(v) or not math.isfinite(v)
            for v in (close, sma60, w5ma, val20, ret60, ret120, vol_std, mom_score)
        ):
            return None
        if close <= 0:
            return None
        if val20 < self.config.min_avg_trading_value:
            return None
        if close <= sma60:
            return None
        if close <= w5ma:
            return None
        if ret60 <= self.config.min_short_return:
            return None

        return Strategy4Candidate(
            ticker=ticker,
            score=mom_score,
            rank=0,
            close=close,
            sma60=sma60,
            weekly_ma=w5ma,
            ret60=ret60,
            ret120=ret120,
            vol_annualized=vol_std,
            avg_trading_value=val20,
        )

    def rank_candidates(
        self,
        stock_histories: Mapping[str, pd.DataFrame],
    ) -> List[Strategy4Candidate]:
        """Rank all eligible candidates in descending risk-adjusted momentum order."""
        raw: List[Strategy4Candidate] = []
        for ticker, history in stock_histories.items():
            candidate = self.evaluate_candidate(ticker, history)
            if candidate is not None:
                raw.append(candidate)
        raw.sort(key=lambda item: (-item.score, item.ticker))
        return [
            Strategy4Candidate(
                ticker=item.ticker,
                score=item.score,
                rank=idx + 1,
                close=item.close,
                sma60=item.sma60,
                weekly_ma=item.weekly_ma,
                ret60=item.ret60,
                ret120=item.ret120,
                vol_annualized=item.vol_annualized,
                avg_trading_value=item.avg_trading_value,
            )
            for idx, item in enumerate(raw)
        ]

    def open_position(
        self,
        ticker: str,
        entry_date: datetime,
        entry_price: float,
        quantity: int,
    ) -> Strategy4Position:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        stop_price = price_at_return(entry_price, -self.config.stop_loss_pct)
        return Strategy4Position(
            ticker=ticker,
            entry_date=entry_date,
            entry_price=entry_price,
            quantity=quantity,
            stop_price=stop_price,
        )

    def rank_exit_tickers(
        self,
        held_tickers: Iterable[str],
        rank_map: Mapping[str, int],
    ) -> List[str]:
        """Return held tickers that fell outside the hold rank buffer (or ineligible)."""
        return [
            ticker
            for ticker in held_tickers
            if rank_map.get(ticker, 999_999) > self.config.hold_rank_buffer
        ]

    @staticmethod
    def weakest_held_ticker(
        held_tickers: Sequence[str],
        rank_map: Mapping[str, int],
    ) -> Optional[str]:
        """Pick the lowest-ranked (largest rank number) held ticker for excess trimming."""
        if not held_tickers:
            return None
        return max(
            held_tickers,
            key=lambda ticker: (rank_map.get(ticker, 999_999), ticker),
        )
