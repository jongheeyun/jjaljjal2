"""Event-driven portfolio backtester for Strategy 4 (U5).

Simulates daily -8% hard stop-losses and 5-trading-day weekly rebalancing with
strict zero look-ahead (all rankings and KOSPI 5-week MA regime checks use t-1
completed daily bars, while rebalance trades fill at day-t open with slippage
and Korean equity trading costs).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd

from quant.price_levels import price_at_return
from quant.strategy4 import (
    Strategy4,
    Strategy4Config,
    Strategy4ExitReason,
    Strategy4Position,
    Strategy4UnitManager,
    compute_causal_weekly_ma,
    compute_stock_indicators,
)


@dataclass(frozen=True)
class Strategy4BacktestConfig:
    """Capital and transaction-cost parameters for Strategy 4 backtests."""

    initial_capital: float = 40_000_000.0
    commission_rate: float = 0.00015
    sell_tax_rate: float = 0.0020
    slippage_rate: float = 0.0010

    def __post_init__(self):
        if self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        if self.commission_rate < 0:
            raise ValueError("commission_rate cannot be negative")
        if self.sell_tax_rate < 0:
            raise ValueError("sell_tax_rate cannot be negative")
        if not 0 <= self.slippage_rate < 1.0:
            raise ValueError("slippage_rate must be in [0, 1)")


@dataclass(frozen=True)
class Strategy4TradeRecord:
    """Completed round-trip trade record for Strategy 4."""

    ticker: str
    entry_date: datetime
    exit_date: datetime
    entry_price: float
    exit_price: float
    quantity: int
    entry_cost: float
    net_proceeds: float
    pnl_amount: float
    return_pct: float
    holding_days: int
    exit_reason: Strategy4ExitReason
    highest_price: float
    perf_units_after: int


@dataclass
class Strategy4BacktestResult:
    """Summary metrics, equity curve, and completed trade ledger."""

    initial_capital: float
    final_equity: float
    equity_curve: pd.Series
    trades: Tuple[Strategy4TradeRecord, ...] = field(default_factory=tuple)
    benchmark_return_pct: float = 0.0
    average_invested_pct: float = 0.0
    average_allowed_units: float = 0.0
    yearly_returns_pct: Dict[str, float] = field(default_factory=dict)

    @property
    def total_return_pct(self) -> float:
        return (self.final_equity / self.initial_capital - 1.0) * 100.0

    @property
    def cagr_pct(self) -> float:
        if len(self.equity_curve) < 2 or self.final_equity <= 0:
            return 0.0
        elapsed_days = max(
            (self.equity_curve.index[-1] - self.equity_curve.index[0]).days, 1
        )
        years = elapsed_days / 365.25
        return ((self.final_equity / self.initial_capital) ** (1.0 / years) - 1.0) * 100.0

    @property
    def max_drawdown_pct(self) -> float:
        if self.equity_curve.empty:
            return 0.0
        running_peak = self.equity_curve.cummax()
        drawdowns = (self.equity_curve / running_peak - 1.0) * 100.0
        return abs(float(drawdowns.min()))

    @property
    def calmar_ratio(self) -> float:
        mdd = self.max_drawdown_pct
        if mdd <= 0:
            return 0.0
        return self.cagr_pct / mdd

    @property
    def sharpe_ratio(self) -> float:
        if len(self.equity_curve) < 2:
            return 0.0
        daily_returns = self.equity_curve.pct_change().dropna()
        std = float(daily_returns.std()) if len(daily_returns) > 1 else 0.0
        if std <= 0:
            return 0.0
        return float((daily_returns.mean() / std) * math.sqrt(252.0))

    @property
    def win_rate_pct(self) -> float:
        if not self.trades:
            return 0.0
        wins = sum(1 for trade in self.trades if trade.pnl_amount > 0)
        return wins / len(self.trades) * 100.0

    @property
    def average_win_pct(self) -> float:
        wins = [trade.return_pct for trade in self.trades if trade.pnl_amount > 0]
        return float(np.mean(wins)) if wins else 0.0

    @property
    def average_loss_pct(self) -> float:
        losses = [
            abs(trade.return_pct) for trade in self.trades if trade.pnl_amount <= 0
        ]
        return float(np.mean(losses)) if losses else 0.0

    @property
    def payoff_ratio(self) -> float:
        avg_loss = self.average_loss_pct
        if avg_loss <= 0:
            return float("inf") if self.average_win_pct > 0 else 0.0
        return self.average_win_pct / avg_loss

    @property
    def profit_factor(self) -> float:
        gross_profit = sum(t.pnl_amount for t in self.trades if t.pnl_amount > 0)
        gross_loss = abs(sum(t.pnl_amount for t in self.trades if t.pnl_amount <= 0))
        if gross_loss <= 0:
            return float("inf") if gross_profit > 0 else 0.0
        return gross_profit / gross_loss

    @property
    def expectancy_pct(self) -> float:
        if not self.trades:
            return 0.0
        return float(np.mean([trade.return_pct for trade in self.trades]))

    @property
    def average_holding_days(self) -> float:
        if not self.trades:
            return 0.0
        return float(np.mean([trade.holding_days for trade in self.trades]))


@dataclass
class _OpenPositionRecord:
    position: Strategy4Position
    entry_cost: float
    holding_days: int = 0


class Strategy4Backtester:
    """Backtest Strategy 4 (U5) across a multi-stock daily OHLCV universe."""

    def __init__(
        self,
        strategy: Optional[Strategy4] = None,
        config: Optional[Strategy4BacktestConfig] = None,
    ):
        self.strategy = strategy or Strategy4()
        self.config = config or Strategy4BacktestConfig()

    def run(
        self,
        stock_data: Mapping[str, pd.DataFrame],
        benchmark_data: pd.DataFrame,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Strategy4BacktestResult:
        if benchmark_data is None or benchmark_data.empty:
            raise ValueError("benchmark_data is empty")

        cfg = self.strategy.config
        bench = benchmark_data.copy()
        bench.index = pd.to_datetime(bench.index)
        bench = bench[~bench.index.duplicated(keep="last")].sort_index()
        bench["close"] = pd.to_numeric(bench["close"], errors="coerce")
        bench = bench.dropna(subset=["close"])
        bench["w5ma"] = compute_causal_weekly_ma(bench["close"], window=cfg.weekly_ma_window)
        bench["p_close"] = bench["close"].shift(1)
        bench["p_w5ma"] = bench["w5ma"].shift(1)

        dates = bench.index
        if start_date is not None:
            dates = dates[dates >= pd.Timestamp(start_date)]
        if end_date is not None:
            dates = dates[dates <= pd.Timestamp(end_date)]
        if len(dates) == 0:
            raise ValueError("No benchmark trading sessions in the requested date range.")

        # Precompute strictly causal t-1 indicator snapshots for every ticker
        panel: Dict[str, Dict[pd.Timestamp, tuple]] = {}
        min_date = dates[0]
        max_date = dates[-1]
        for ticker, raw in stock_data.items():
            if raw is None or raw.empty:
                continue
            ind = compute_stock_indicators(raw, cfg)
            p_close = ind["close"].shift(1)
            p_sma60 = ind["sma60"].shift(1)
            p_w5ma = ind["w5ma"].shift(1)
            p_val20 = ind["val20"].shift(1)
            p_mom = ind["mom_score"].shift(1)
            p_ret60 = ind["ret60"].shift(1)

            sub = ind.loc[(ind.index >= min_date) & (ind.index <= max_date)]
            if sub.empty:
                continue
            idx = sub.index
            panel[ticker] = {
                dt: (
                    float(o),
                    float(h),
                    float(l),
                    float(c),
                    float(pc),
                    float(ps60),
                    float(pw5),
                    float(pval),
                    float(pmom),
                    float(pr60),
                )
                for dt, o, h, l, c, pc, ps60, pw5, pval, pmom, pr60 in zip(
                    idx,
                    pd.to_numeric(sub["open"], errors="coerce"),
                    pd.to_numeric(sub["high"], errors="coerce"),
                    pd.to_numeric(sub["low"], errors="coerce"),
                    pd.to_numeric(sub["close"], errors="coerce"),
                    p_close.reindex(idx),
                    p_sma60.reindex(idx),
                    p_w5ma.reindex(idx),
                    p_val20.reindex(idx),
                    p_mom.reindex(idx),
                    p_ret60.reindex(idx),
                )
            }

        cash = float(self.config.initial_capital)
        positions: Dict[str, _OpenPositionRecord] = {}
        trades: List[Strategy4TradeRecord] = []
        equity_values: List[float] = []
        invested_ratios: List[float] = []
        allowed_history: List[int] = []
        last_close: Dict[str, float] = {}
        unit_manager = Strategy4UnitManager.from_config(cfg)

        def sell_position(
            ticker: str,
            raw_price: float,
            at: pd.Timestamp,
            reason: Strategy4ExitReason,
        ) -> None:
            nonlocal cash
            record = positions[ticker]
            pos = record.position
            fill_price = raw_price * (1.0 - self.config.slippage_rate)
            gross_proceeds = fill_price * pos.quantity
            net_proceeds = gross_proceeds * (
                1.0 - self.config.commission_rate - self.config.sell_tax_rate
            )
            cash += net_proceeds
            pnl_amount = net_proceeds - record.entry_cost
            return_pct = (
                pnl_amount / record.entry_cost * 100.0
                if record.entry_cost > 0
                else 0.0
            )
            qty = pos.quantity
            pos.close(at.to_pydatetime(), fill_price, reason)
            perf_after = unit_manager.on_trade_closed(pnl_amount)
            trades.append(
                Strategy4TradeRecord(
                    ticker=ticker,
                    entry_date=pos.entry_date,
                    exit_date=at.to_pydatetime(),
                    entry_price=pos.entry_price,
                    exit_price=fill_price,
                    quantity=qty,
                    entry_cost=record.entry_cost,
                    net_proceeds=net_proceeds,
                    pnl_amount=pnl_amount,
                    return_pct=return_pct,
                    holding_days=max(record.holding_days, 1),
                    exit_reason=reason,
                    highest_price=pos.highest_price,
                    perf_units_after=perf_after,
                )
            )
            del positions[ticker]

        for session_idx, dt in enumerate(dates):
            brow = bench.loc[dt]
            p_close_b = float(brow["p_close"])
            p_w5ma_b = float(brow["p_w5ma"])
            kospi_above_5w = (
                not math.isnan(p_close_b)
                and not math.isnan(p_w5ma_b)
                and p_close_b > p_w5ma_b
            )
            allowed_history.append(unit_manager.allowed_units(kospi_above_5w))

            # 1. Daily hard stop-loss (-8%) check on existing positions
            for ticker in list(positions.keys()):
                bar = panel.get(ticker, {}).get(dt)
                if bar is None:
                    continue
                open_px, high_px, low_px, close_px = bar[:4]
                if any(math.isnan(v) or v <= 0 for v in (open_px, high_px, low_px, close_px)):
                    continue
                last_close[ticker] = close_px
                record = positions[ticker]
                record.holding_days += 1
                if high_px > record.position.highest_price:
                    record.position.highest_price = high_px
                if record.position.is_stop_triggered(low_px):
                    stop_exec = min(open_px, record.position.stop_price)
                    sell_position(ticker, stop_exec, dt, Strategy4ExitReason.STOP_LOSS)

            # 2. Periodic weekly rebalance (every rebalance_interval_days sessions)
            if session_idx % cfg.rebalance_interval_days == 0:
                scored: List[Tuple[str, float, float]] = []
                for ticker, bar_map in panel.items():
                    bar = bar_map.get(dt)
                    if bar is None:
                        continue
                    open_px, _h, _l, _c, pc, ps60, pw5, pval, pmom, pr60 = bar
                    if any(
                        math.isnan(v) or not math.isfinite(v)
                        for v in (open_px, pc, ps60, pw5, pval, pmom, pr60)
                    ):
                        continue
                    if open_px <= 0:
                        continue
                    if (
                        pval < cfg.min_avg_trading_value
                        or pc <= ps60
                        or pc <= pw5
                        or pr60 <= cfg.min_short_return
                    ):
                        continue
                    scored.append((ticker, pmom, open_px))

                scored.sort(key=lambda item: (-item[1], item[0]))
                rank_map = {ticker: rank + 1 for rank, (ticker, _, _) in enumerate(scored)}

                # 2a. Exit holdings whose rank > hold_rank_buffer (or became ineligible)
                for ticker in self.strategy.rank_exit_tickers(list(positions.keys()), rank_map):
                    bar = panel.get(ticker, {}).get(dt)
                    if bar is not None and not math.isnan(bar[0]) and bar[0] > 0:
                        sell_position(ticker, bar[0], dt, Strategy4ExitReason.RANK_EXIT)

                # 2b. Trim weakest holdings if count exceeds allowed_units (U5 rule)
                if cfg.trim_excess_on_rebal:
                    while len(positions) > unit_manager.allowed_units(kospi_above_5w):
                        weakest = self.strategy.weakest_held_ticker(
                            list(positions.keys()), rank_map
                        )
                        if weakest is None:
                            break
                        bar = panel.get(weakest, {}).get(dt)
                        if bar is None or math.isnan(bar[0]) or bar[0] <= 0:
                            break
                        sell_position(weakest, bar[0], dt, Strategy4ExitReason.UNIT_TRIM)

                # 2c. Buy top-ranked candidates up to allowed_units (1 unit = unit_pct equity)
                allowed = unit_manager.allowed_units(kospi_above_5w)
                if len(positions) < allowed:
                    open_mark = 0.0
                    for ticker, record in positions.items():
                        bar = panel.get(ticker, {}).get(dt)
                        ref_px = (
                            bar[0]
                            if bar is not None and not math.isnan(bar[0]) and bar[0] > 0
                            else last_close.get(ticker, record.position.entry_price)
                        )
                        open_mark += record.position.quantity * ref_px
                    equity_at_open = cash + open_mark
                    unit_budget = equity_at_open * cfg.unit_pct

                    for ticker, _score, open_px in scored:
                        if len(positions) >= allowed:
                            break
                        if ticker in positions:
                            continue
                        fill_price = price_at_return(open_px, self.config.slippage_rate)
                        unit_cost_per_share = fill_price * (1.0 + self.config.commission_rate)
                        budget = min(unit_budget, cash)
                        quantity = int(math.floor(budget / unit_cost_per_share))
                        if quantity <= 0:
                            continue
                        entry_cost = quantity * unit_cost_per_share
                        if entry_cost > cash:
                            continue
                        cash -= entry_cost
                        position = self.strategy.open_position(
                            ticker=ticker,
                            entry_date=dt.to_pydatetime(),
                            entry_price=fill_price,
                            quantity=quantity,
                        )
                        bar = panel.get(ticker, {}).get(dt)
                        if bar is not None and not math.isnan(bar[3]) and bar[3] > 0:
                            last_close[ticker] = bar[3]
                            if not math.isnan(bar[1]) and bar[1] > position.highest_price:
                                position.highest_price = bar[1]
                        positions[ticker] = _OpenPositionRecord(
                            position=position,
                            entry_cost=entry_cost,
                            holding_days=0,
                        )

            # 3. Mark-to-market at session close
            mark_value = sum(
                record.position.quantity * last_close.get(ticker, record.position.entry_price)
                for ticker, record in positions.items()
            )
            total_equity = cash + mark_value
            equity_values.append(total_equity)
            invested_ratios.append(mark_value / total_equity if total_equity > 0 else 0.0)

        # Liquidate remaining open positions on the final session
        final_dt = dates[-1]
        for ticker in list(positions.keys()):
            record = positions[ticker]
            exit_ref = last_close.get(ticker, record.position.entry_price)
            sell_position(ticker, exit_ref, final_dt, Strategy4ExitReason.END_OF_TEST)
        equity_values[-1] = cash

        equity_curve = pd.Series(equity_values, index=dates, dtype=float)
        bench_sub = bench.loc[dates, "close"]
        benchmark_return_pct = (
            (float(bench_sub.iloc[-1]) / float(bench_sub.iloc[0]) - 1.0) * 100.0
            if len(bench_sub) >= 2 and float(bench_sub.iloc[0]) > 0
            else 0.0
        )

        yearly_returns_pct: Dict[str, float] = {}
        for yr, group in equity_curve.groupby(equity_curve.index.year):
            prior = equity_curve[equity_curve.index < group.index[0]]
            start_val = float(prior.iloc[-1]) if len(prior) else float(self.config.initial_capital)
            if start_val > 0:
                yearly_returns_pct[str(yr)] = round(
                    (float(group.iloc[-1]) / start_val - 1.0) * 100.0, 2
                )

        return Strategy4BacktestResult(
            initial_capital=float(self.config.initial_capital),
            final_equity=float(cash),
            equity_curve=equity_curve,
            trades=tuple(trades),
            benchmark_return_pct=benchmark_return_pct,
            average_invested_pct=float(np.mean(invested_ratios) * 100.0)
            if invested_ratios
            else 0.0,
            average_allowed_units=float(np.mean(allowed_history))
            if allowed_history
            else 0.0,
            yearly_returns_pct=yearly_returns_pct,
        )
