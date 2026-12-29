"""Event-driven backtester that uses the production Strategy 2 engine.

Signals are produced at a completed close and filled at the next available open.
Trading costs and slippage are explicit, all positions are marked to market daily,
and remaining positions are closed on the final test date.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from quant.price_levels import price_at_return
from quant.strategy2 import EntryDecision, Strategy2
from quant.strategy2_position import (
    ExitReason,
    PositionStatus,
    PriceBar,
    Strategy2Position,
)
from quant.strategy2_risk_control import CooldownPeriod, Strategy2RiskControl


@dataclass(frozen=True)
class BacktestConfig:
    initial_capital: float = 40_000_000
    max_positions: int = 10
    risk_per_trade: float = 0.01
    max_position_pct: float = 0.15
    reduced_entry_budget_multiplier: float = 0.50
    commission_rate: float = 0.00015
    sell_tax_rate: float = 0.0020
    slippage_rate: float = 0.0010
    stop_loss_streak_limit: int = 3
    cooldown_calendar_days: int = 7

    def __post_init__(self):
        if self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        if self.max_positions <= 0:
            raise ValueError("max_positions must be positive")
        if self.stop_loss_streak_limit <= 0:
            raise ValueError("stop_loss_streak_limit must be positive")
        if self.cooldown_calendar_days <= 0:
            raise ValueError("cooldown_calendar_days must be positive")
        for name, value in (
            ("risk_per_trade", self.risk_per_trade),
            ("max_position_pct", self.max_position_pct),
            ("reduced_entry_budget_multiplier", self.reduced_entry_budget_multiplier),
            ("commission_rate", self.commission_rate),
            ("sell_tax_rate", self.sell_tax_rate),
            ("slippage_rate", self.slippage_rate),
        ):
            if value < 0:
                raise ValueError(f"{name} cannot be negative")
        if self.risk_per_trade >= 1 or self.max_position_pct > 1:
            raise ValueError("risk and position percentages must be valid fractions")
        if not 0 < self.reduced_entry_budget_multiplier <= 1:
            raise ValueError("reduced entry budget multiplier must be in (0, 1]")


@dataclass(frozen=True)
class PendingEntry:
    ticker: str
    signal_date: datetime
    decision: EntryDecision


@dataclass(frozen=True)
class ExitExecution:
    date: datetime
    price: float
    quantity: int
    reason: ExitReason


@dataclass
class PositionLedger:
    entry_cost: float
    original_quantity: int
    entry_budget_multiplier: float
    net_proceeds: float = 0.0
    gross_exit_value: float = 0.0
    sold_quantity: int = 0
    executions: List[ExitExecution] = field(default_factory=list)


@dataclass(frozen=True)
class TradeRecord:
    ticker: str
    entry_date: datetime
    exit_date: datetime
    entry_price: float
    exit_price: float
    quantity: int
    entry_budget_multiplier: float
    pnl_amount: float
    return_pct: float
    exit_reason: ExitReason
    winner_reached: bool
    winner_realized: bool
    highest_price: float
    exit_executions: Tuple[ExitExecution, ...] = ()


@dataclass
class BacktestResult:
    initial_capital: float
    final_equity: float
    total_return_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    benchmark_return_pct: float
    trades: List[TradeRecord] = field(default_factory=list)
    equity_curve: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))
    win_rate_pct: float = 0.0
    positive_trade_rate_pct: float = 0.0
    winner_target_rate_pct: float = 0.0
    average_win_pct: float = 0.0
    average_loss_pct: float = 0.0
    payoff_ratio: float = 0.0
    profit_factor: float = 0.0
    expectancy_pct: float = 0.0
    cooldown_periods: Tuple[CooldownPeriod, ...] = ()

    def as_dict(self) -> dict:
        return {
            "initial_capital": self.initial_capital,
            "final_equity": self.final_equity,
            "total_return_pct": self.total_return_pct,
            "cagr_pct": self.cagr_pct,
            "max_drawdown_pct": self.max_drawdown_pct,
            "benchmark_return_pct": self.benchmark_return_pct,
            "num_trades": len(self.trades),
            "win_rate_pct": self.win_rate_pct,
            "positive_trade_rate_pct": self.positive_trade_rate_pct,
            "winner_target_rate_pct": self.winner_target_rate_pct,
            "average_win_pct": self.average_win_pct,
            "average_loss_pct": self.average_loss_pct,
            "payoff_ratio": self.payoff_ratio,
            "profit_factor": self.profit_factor,
            "expectancy_pct": self.expectancy_pct,
            "cooldown_count": len(self.cooldown_periods),
        }


class Strategy2Backtester:
    def __init__(
        self,
        strategy: Optional[Strategy2] = None,
        config: Optional[BacktestConfig] = None,
    ):
        self.strategy = strategy or Strategy2()
        self.config = config or BacktestConfig()

    def run(
        self,
        stock_data: Dict[str, pd.DataFrame],
        benchmark_data: pd.DataFrame,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> BacktestResult:
        stocks = {
            ticker: self._normalize_frame(frame)
            for ticker, frame in stock_data.items()
            if not frame.empty
        }
        benchmark = self._normalize_frame(benchmark_data)
        if not stocks:
            raise ValueError("stock_data must contain at least one non-empty frame")
        if benchmark.empty or "close" not in benchmark.columns:
            raise ValueError("benchmark_data must contain close prices")

        all_dates = sorted(
            set().union(*(set(frame.index) for frame in stocks.values()))
            & set(benchmark.index)
        )
        if start_date is not None:
            start_timestamp = pd.to_datetime(start_date, format="%Y%m%d")
            all_dates = [date for date in all_dates if date >= start_timestamp]
        if end_date is not None:
            end_timestamp = pd.to_datetime(end_date, format="%Y%m%d")
            all_dates = [date for date in all_dates if date <= end_timestamp]
        if not all_dates:
            raise ValueError("stock and benchmark data have no common dates in the test period")

        cash = float(self.config.initial_capital)
        positions: Dict[str, Strategy2Position] = {}
        ledgers: Dict[str, PositionLedger] = {}
        pending_entries: Dict[str, PendingEntry] = {}
        trades: List[TradeRecord] = []
        last_prices: Dict[str, float] = {}
        equity_points: List[Tuple[pd.Timestamp, float]] = []
        entry_budget_multiplier = 1.0
        risk_control = Strategy2RiskControl(
            stop_loss_streak_limit=self.config.stop_loss_streak_limit,
            cooldown_calendar_days=self.config.cooldown_calendar_days,
        )

        for date_index, date in enumerate(all_dates):
            current_datetime = self._as_datetime(date)
            can_enter_today = risk_control.can_open_new_position(current_datetime)
            if not can_enter_today:
                pending_entries.clear()
            current_bars = {
                ticker: frame.loc[date]
                for ticker, frame in stocks.items()
                if date in frame.index
            }
            for ticker, row in current_bars.items():
                last_prices[ticker] = float(row["close"])

            # Signals from the prior completed bar are ranked and filled at today's open.
            fillable = [
                pending
                for ticker, pending in pending_entries.items()
                if can_enter_today
                and ticker in current_bars
                and ticker not in positions
            ]
            fillable.sort(
                key=lambda item: (
                    item.decision.score,
                    item.decision.relative_strength,
                    item.decision.volume_ratio,
                ),
                reverse=True,
            )
            equity_at_open = self._portfolio_equity(
                cash, positions, current_bars, last_prices, use_open=True
            )
            for pending in fillable:
                pending_entries.pop(pending.ticker, None)
                if len(positions) >= self.config.max_positions:
                    continue
                row = current_bars[pending.ticker]
                raw_open = float(row["open"])
                entry_price = price_at_return(raw_open, self.config.slippage_rate)
                quantity = self._position_quantity(
                    entry_price,
                    equity_at_open,
                    cash,
                    entry_budget_multiplier,
                )
                if quantity <= 0:
                    continue
                gross_cost = entry_price * quantity
                commission = gross_cost * self.config.commission_rate
                total_cost = gross_cost + commission
                if total_cost > cash:
                    continue
                position = self.strategy.open_position(
                    pending.ticker,
                    self._as_datetime(date),
                    entry_price,
                    quantity,
                )
                positions[pending.ticker] = position
                ledgers[pending.ticker] = PositionLedger(
                    entry_cost=total_cost,
                    original_quantity=quantity,
                    entry_budget_multiplier=entry_budget_multiplier,
                )
                cash -= total_cost

            # Existing stops are active throughout today's bar.  State changes based
            # on today's close create stops that become active on the next bar.
            completed_trades_today: List[TradeRecord] = []
            for ticker, position in list(positions.items()):
                if ticker not in current_bars:
                    continue
                history = stocks[ticker].loc[:date]
                bar = self._to_bar(date, current_bars[ticker])
                daily_mas = self.strategy.calculate_exit_daily_moving_averages(history)
                decision = self.strategy.update_position(position, bar, daily_mas)
                if decision.should_exit:
                    cash, trade = self._settle_sale(
                        cash,
                        position,
                        float(decision.price),
                        self._as_datetime(date),
                        decision.quantity,
                        decision.reason,
                        ledgers[ticker],
                    )
                    if trade is not None:
                        trades.append(trade)
                        completed_trades_today.append(trade)
                        positions.pop(ticker)
                        ledgers.pop(ticker)

            if completed_trades_today:
                entry_budget_multiplier = self._next_entry_budget_multiplier(
                    completed_trades_today
                )
                for trade in completed_trades_today:
                    risk_control.record_completed_exit(
                        trade.exit_reason,
                        trade.exit_date,
                    )

            equity = self._portfolio_equity(
                cash, positions, current_bars, last_prices, use_open=False
            )
            equity_points.append((pd.Timestamp(date), equity))

            # Generate close-confirmed signals for the next available open.
            next_date = (
                self._as_datetime(all_dates[date_index + 1])
                if date_index + 1 < len(all_dates)
                else None
            )
            if (
                date in benchmark.index
                and next_date is not None
                and risk_control.can_open_new_position(next_date)
            ):
                benchmark_history = benchmark.loc[:date]
                for ticker, frame in stocks.items():
                    if ticker in positions or ticker in pending_entries or date not in frame.index:
                        continue
                    decision = self.strategy.evaluate_entry(frame.loc[:date], benchmark_history)
                    if decision.should_enter:
                        pending_entries[ticker] = PendingEntry(
                            ticker=ticker,
                            signal_date=self._as_datetime(date),
                            decision=decision,
                        )

        final_date = all_dates[-1]
        # Close remaining positions explicitly so final metrics contain no hidden
        # unrealized holdings.
        for ticker, position in list(positions.items()):
            raw_close = last_prices[ticker]
            decision = self.strategy.close_at_end(
                position, self._as_datetime(final_date), raw_close
            )
            cash, trade = self._settle_sale(
                cash,
                position,
                raw_close,
                self._as_datetime(final_date),
                decision.quantity,
                decision.reason,
                ledgers.pop(ticker),
            )
            if trade is None:
                raise RuntimeError("end-of-test sale did not close the position")
            trades.append(trade)
            positions.pop(ticker)

        final_equity = cash
        if equity_points:
            equity_points[-1] = (pd.Timestamp(final_date), final_equity)
        equity_curve = pd.Series(
            [value for _, value in equity_points],
            index=[date for date, _ in equity_points],
            dtype=float,
            name="equity",
        )
        return self._build_result(
            trades=trades,
            equity_curve=equity_curve,
            benchmark=benchmark.loc[all_dates[0]:all_dates[-1]],
            cooldown_periods=tuple(risk_control.cooldown_periods),
        )

    def _position_quantity(
        self,
        price: float,
        equity: float,
        cash: float,
        budget_multiplier: float = 1.0,
    ) -> int:
        risk_per_share = price * self.strategy.config.initial_stop_pct
        if risk_per_share <= 0:
            return 0
        risk_quantity = int(
            (equity * self.config.risk_per_trade * budget_multiplier) / risk_per_share
        )
        allocation_quantity = int(
            (equity * self.config.max_position_pct * budget_multiplier) / price
        )
        affordable_quantity = int(
            cash / (price * (1.0 + self.config.commission_rate))
        )
        return max(0, min(risk_quantity, allocation_quantity, affordable_quantity))

    def _next_entry_budget_multiplier(
        self, completed_trades: List[TradeRecord]
    ) -> float:
        if completed_trades and all(
            trade.winner_realized for trade in completed_trades
        ):
            return 1.0
        return self.config.reduced_entry_budget_multiplier

    def _settle_sale(
        self,
        cash: float,
        position: Strategy2Position,
        raw_exit_price: float,
        sale_date: datetime,
        quantity: int,
        reason: ExitReason,
        ledger: PositionLedger,
    ) -> Tuple[float, Optional[TradeRecord]]:
        if quantity <= 0:
            raise ValueError("sale quantity must be positive")
        exit_price = raw_exit_price * (1.0 - self.config.slippage_rate)
        gross_proceeds = exit_price * quantity
        exit_cost = gross_proceeds * (
            self.config.commission_rate + self.config.sell_tax_rate
        )
        net_proceeds = gross_proceeds - exit_cost
        cash += net_proceeds

        ledger.net_proceeds += net_proceeds
        ledger.gross_exit_value += gross_proceeds
        ledger.sold_quantity += quantity
        ledger.executions.append(
            ExitExecution(
                date=sale_date,
                price=exit_price,
                quantity=quantity,
                reason=reason,
            )
        )
        # Partial reductions release cash immediately but form a single trade only
        # after the original position is completely closed.
        if position.status != PositionStatus.CLOSED:
            return cash, None

        if ledger.sold_quantity != ledger.original_quantity:
            raise RuntimeError("settled quantities do not match the original position")
        pnl_amount = ledger.net_proceeds - ledger.entry_cost
        return_pct = pnl_amount / ledger.entry_cost * 100.0
        weighted_exit_price = ledger.gross_exit_value / ledger.original_quantity
        winner_realized = (
            position.winner_reached
            and weighted_exit_price >= position.winner_target_price
            and pnl_amount > 0
        )
        trade = TradeRecord(
            ticker=position.ticker,
            entry_date=position.entry_date,
            exit_date=position.exit_date,
            entry_price=position.entry_price,
            exit_price=weighted_exit_price,
            quantity=ledger.original_quantity,
            entry_budget_multiplier=ledger.entry_budget_multiplier,
            pnl_amount=pnl_amount,
            return_pct=return_pct,
            exit_reason=reason,
            winner_reached=position.winner_reached,
            winner_realized=winner_realized,
            highest_price=position.highest_price,
            exit_executions=tuple(ledger.executions),
        )
        return cash, trade

    def _build_result(
        self,
        trades: List[TradeRecord],
        equity_curve: pd.Series,
        benchmark: pd.DataFrame,
        cooldown_periods: Tuple[CooldownPeriod, ...] = (),
    ) -> BacktestResult:
        final_equity = float(equity_curve.iloc[-1])
        total_return = final_equity / self.config.initial_capital - 1.0
        elapsed_days = max((equity_curve.index[-1] - equity_curve.index[0]).days, 1)
        cagr = (final_equity / self.config.initial_capital) ** (365.25 / elapsed_days) - 1.0

        running_high = equity_curve.cummax()
        drawdown = equity_curve / running_high - 1.0
        max_drawdown = abs(float(drawdown.min())) if not drawdown.empty else 0.0

        benchmark_return = 0.0
        if len(benchmark) >= 2:
            benchmark_return = (
                float(benchmark["close"].iloc[-1])
                / float(benchmark["close"].iloc[0])
                - 1.0
            )

        returns = np.array([trade.return_pct for trade in trades], dtype=float)
        positive_returns = returns[returns > 0]
        losses = returns[returns < 0]
        win_rate = (
            sum(trade.winner_realized for trade in trades) / len(trades) * 100.0
            if trades
            else 0.0
        )
        positive_trade_rate = (
            len(positive_returns) / len(returns) * 100.0 if len(returns) else 0.0
        )
        winner_target_rate = (
            sum(trade.winner_reached for trade in trades) / len(trades) * 100.0
            if trades
            else 0.0
        )
        average_win = float(positive_returns.mean()) if len(positive_returns) else 0.0
        average_loss = abs(float(losses.mean())) if len(losses) else 0.0
        payoff_ratio = (
            average_win / average_loss
            if average_loss > 0
            else (float("inf") if average_win > 0 else 0.0)
        )

        positive_pnl = sum(max(trade.pnl_amount, 0.0) for trade in trades)
        negative_pnl = abs(sum(min(trade.pnl_amount, 0.0) for trade in trades))
        profit_factor = (
            positive_pnl / negative_pnl
            if negative_pnl > 0
            else (float("inf") if positive_pnl > 0 else 0.0)
        )
        expectancy = float(returns.mean()) if len(returns) else 0.0

        return BacktestResult(
            initial_capital=self.config.initial_capital,
            final_equity=final_equity,
            total_return_pct=total_return * 100.0,
            cagr_pct=cagr * 100.0,
            max_drawdown_pct=max_drawdown * 100.0,
            benchmark_return_pct=benchmark_return * 100.0,
            trades=trades,
            equity_curve=equity_curve,
            win_rate_pct=win_rate,
            positive_trade_rate_pct=positive_trade_rate,
            winner_target_rate_pct=winner_target_rate,
            average_win_pct=average_win,
            average_loss_pct=average_loss,
            payoff_ratio=payoff_ratio,
            profit_factor=profit_factor,
            expectancy_pct=expectancy,
            cooldown_periods=cooldown_periods,
        )

    @staticmethod
    def _normalize_frame(frame: pd.DataFrame) -> pd.DataFrame:
        normalized = frame.copy()
        normalized.index = pd.to_datetime(normalized.index)
        normalized = normalized[~normalized.index.duplicated(keep="last")]
        return normalized.sort_index()

    @staticmethod
    def _to_bar(date: pd.Timestamp, row: pd.Series) -> PriceBar:
        return PriceBar(
            date=Strategy2Backtester._as_datetime(date),
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row.get("volume", 0.0)),
        )

    @staticmethod
    def _as_datetime(value) -> datetime:
        if isinstance(value, pd.Timestamp):
            return value.to_pydatetime()
        if isinstance(value, datetime):
            return value
        return pd.Timestamp(value).to_pydatetime()

    @staticmethod
    def _portfolio_equity(
        cash: float,
        positions: Dict[str, Strategy2Position],
        current_bars: Dict[str, pd.Series],
        last_prices: Dict[str, float],
        use_open: bool,
    ) -> float:
        market_value = 0.0
        for ticker, position in positions.items():
            if ticker in current_bars:
                column = "open" if use_open else "close"
                price = float(current_bars[ticker][column])
            else:
                price = last_prices[ticker]
            market_value += price * position.quantity
        return cash + market_value
