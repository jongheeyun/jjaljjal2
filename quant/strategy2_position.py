"""Strategy 2 position state.

This module intentionally has no broker or database dependency.  A position belongs
to Strategy 2 explicitly so that another strategy cannot accidentally manage it.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional


class PositionStatus(str, Enum):
    OPEN = "OPEN"
    BREAKEVEN = "BREAKEVEN"
    WINNER = "WINNER"
    TREND_HOLD = "TREND_HOLD"
    CLOSED = "CLOSED"


class ExitReason(str, Enum):
    INITIAL_STOP = "INITIAL_STOP"
    BREAKEVEN_STOP = "BREAKEVEN_STOP"
    DAILY_MA10_PARTIAL = "DAILY_MA10_PARTIAL"
    DAILY_MA20_PARTIAL = "DAILY_MA20_PARTIAL"
    DAILY_MA60_EXIT = "DAILY_MA60_EXIT"
    END_OF_TEST = "END_OF_TEST"


@dataclass(frozen=True)
class PriceBar:
    date: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    def __post_init__(self):
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError("OHLC prices must be positive")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must be the greatest OHLC value")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low must be the smallest OHLC value")
        if self.volume < 0:
            raise ValueError("volume cannot be negative")


@dataclass
class Strategy2Position:
    ticker: str
    entry_date: datetime
    entry_price: float
    quantity: int
    original_quantity: int
    initial_stop_price: float
    two_r_target_price: float
    winner_target_price: float
    highest_price: float
    strategy_id: str = "strategy2"
    status: PositionStatus = PositionStatus.OPEN
    breakeven_reached: bool = False
    breakeven_date: Optional[datetime] = None
    winner_reached: bool = False
    winner_date: Optional[datetime] = None
    daily_ma10_reduction_done: bool = False
    daily_ma20_reduction_done: bool = False
    exit_date: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[ExitReason] = None

    def __post_init__(self):
        if self.strategy_id != "strategy2":
            raise ValueError("Strategy2Position must belong to strategy2")
        if self.entry_price <= 0:
            raise ValueError("entry_price must be positive")
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.original_quantity < self.quantity:
            raise ValueError("original_quantity cannot be smaller than quantity")
        if not 0 < self.initial_stop_price < self.entry_price:
            raise ValueError("initial stop must be between zero and entry price")
        if self.two_r_target_price <= self.entry_price:
            raise ValueError("2R target must be above entry price")
        if self.winner_target_price <= self.entry_price:
            raise ValueError("winner target must be above entry price")
        if self.winner_target_price <= self.two_r_target_price:
            raise ValueError("winner target must be above 2R target")
        if self.highest_price < self.entry_price:
            raise ValueError("highest_price cannot be below entry price")

    @property
    def active_stop_price(self) -> float:
        if self.breakeven_reached:
            return self.entry_price
        return self.initial_stop_price

    @property
    def sold_quantity(self) -> int:
        return self.original_quantity - self.quantity

    def mark_breakeven(self, date: datetime):
        self.breakeven_reached = True
        self.breakeven_date = self.breakeven_date or date
        if not self.winner_reached:
            self.status = PositionStatus.BREAKEVEN

    def mark_winner(self, date: datetime):
        self.mark_breakeven(date)
        self.winner_reached = True
        self.winner_date = self.winner_date or date
        self.status = PositionStatus.WINNER

    def sell(self, quantity: int, date: datetime, price: float, reason: ExitReason):
        if quantity <= 0 or quantity > self.quantity:
            raise ValueError("sale quantity must be within the remaining position")
        if price <= 0:
            raise ValueError("exit price must be positive")
        self.quantity -= quantity
        if self.quantity == 0:
            self.status = PositionStatus.CLOSED
            self.exit_date = date
            self.exit_price = price
            self.exit_reason = reason
        elif self.winner_reached:
            self.status = PositionStatus.TREND_HOLD

    def close(self, date: datetime, price: float, reason: ExitReason):
        self.sell(self.quantity, date, price, reason)
