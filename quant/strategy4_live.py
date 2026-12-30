"""Stateful LS Securities live executor for Strategy 4 (U5).

Safety invariants mirrored from Strategy 2:
- Dedicated atomic JSON state file (``data/strategy4_live_state.json``).
- Strict ownership isolation: Strategy 4 only buys, monitors, trims, and sells
  positions recorded in its own state file (``strategy_id="strategy4"``).  It
  never sells Strategy 2, Strategy 1, or manually held positions and skips
  buying any ticker already held elsewhere in the account.
- Account reconciliation via LS ``t0424`` execution-basis holdings never treats
  ``None`` as an empty account.
- Uncertain or timed-out broker orders immediately halt automatic trading, set
  ``manual_review_required=True``, persist state, and never auto-retry.
- Telegram callback errors never roll back an already-filled broker order.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, Mapping, Optional

import pandas as pd

from quant.price_levels import restore_price_level, valid_quote_price
from quant.strategy4 import (
    Strategy4,
    Strategy4Config,
    Strategy4ExitReason,
    Strategy4Position,
    Strategy4PositionStatus,
    Strategy4UnitManager,
)
from quant.strategy4_backtesting import (
    Strategy4BacktestConfig,
    Strategy4TradeRecord,
)
from quant.strategy4_trade_report import Strategy4TradeReporter


class Strategy4LiveError(RuntimeError):
    """Base error for a live Strategy 4 execution cycle."""


class Strategy4OrderUncertain(Strategy4LiveError):
    """The broker accepted an order or timed out before fill was confirmed."""


@dataclass(frozen=True)
class Strategy4LiveConfig:
    state_path: str | Path = "data/strategy4_live_state.json"
    order_wait_seconds: float = 60.0
    paper_trading: bool = False
    buy_enabled: bool = True
    max_investment_amount: Optional[float] = None

    def __post_init__(self):
        if self.order_wait_seconds <= 0:
            raise ValueError("order_wait_seconds must be positive")
        if self.max_investment_amount is not None and self.max_investment_amount <= 0:
            raise ValueError("max_investment_amount must be positive when set")


@dataclass
class LiveStrategy4Position:
    name: str
    position: Strategy4Position
    entry_cost: float


@dataclass
class Strategy4LiveState:
    positions: Dict[str, LiveStrategy4Position] = field(default_factory=dict)
    unit_manager: Strategy4UnitManager = field(default_factory=Strategy4UnitManager)
    last_rebalance_date: Optional[str] = None
    sessions_since_rebalance: int = 0
    last_counted_session_date: Optional[str] = None
    last_buy_dates: Dict[str, str] = field(default_factory=dict)
    halted_reason: str = ""
    manual_review_required: bool = False


class Strategy4LiveStateStore:
    SCHEMA_VERSION = 1

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self, strategy: Optional[Strategy4] = None) -> Strategy4LiveState:
        cfg = strategy.config if strategy is not None else None
        if not self.path.exists():
            return Strategy4LiveState(
                unit_manager=(
                    Strategy4UnitManager.from_config(cfg)
                    if cfg is not None
                    else Strategy4UnitManager()
                )
            )
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != self.SCHEMA_VERSION:
            raise Strategy4LiveError("지원하지 않는 전략4 실전 상태 파일입니다.")
        state = _state_from_dict(payload["state"], cfg)
        stop_loss_pct = (cfg or Strategy4Config()).stop_loss_pct
        for managed in state.positions.values():
            position = managed.position
            position.stop_price = restore_price_level(
                position.entry_price, position.stop_price, -stop_loss_pct,
            )
        return state

    def save(self, state: Strategy4LiveState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self.path.with_suffix(self.path.suffix + ".tmp")
        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "saved_at": datetime.now().isoformat(),
            "state": _state_to_dict(state),
        }
        temporary_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary_path.replace(self.path)


class Strategy4LiveExecutor:
    """Execute Strategy 4 (U5) against an injected LS Securities-compatible broker."""

    def __init__(
        self,
        broker,
        strategy: Optional[Strategy4] = None,
        portfolio_config: Optional[Strategy4BacktestConfig] = None,
        live_config: Optional[Strategy4LiveConfig] = None,
        reporter: Optional[Strategy4TradeReporter] = None,
        trade_event_callback: Optional[Callable[[str], None]] = None,
    ):
        self.broker = broker
        self.strategy = strategy or Strategy4()
        self.portfolio_config = portfolio_config or Strategy4BacktestConfig()
        self.live_config = live_config or Strategy4LiveConfig()
        self.reporter = reporter or Strategy4TradeReporter()
        self.trade_event_callback = trade_event_callback
        self.store = Strategy4LiveStateStore(self.live_config.state_path)
        self.state = self.store.load(self.strategy)
        # Keep live config caps in sync with config.ini across restarts while
        # preserving persisted perf_units.
        cfg = self.strategy.config
        self.state.unit_manager.market_units_bull = cfg.market_units_bull
        self.state.unit_manager.market_units_bear = cfg.market_units_bear
        self.state.unit_manager.min_perf_units = cfg.min_perf_units
        self.state.unit_manager.max_perf_units = cfg.max_perf_units
        self.state.unit_manager.max_positions = cfg.max_positions
        self.state.unit_manager.perf_units = max(
            cfg.min_perf_units,
            min(cfg.max_perf_units, self.state.unit_manager.perf_units),
        )

    def status_summary(
        self,
        at: Optional[datetime] = None,
        kospi_above_weekly_ma: Optional[bool] = None,
    ) -> str:
        at = at or datetime.now()
        today_key = at.strftime("%Y-%m-%d")
        bought_today = sum(
            date_value == today_key
            for date_value in self.state.last_buy_dates.values()
        )
        um = self.state.unit_manager
        if kospi_above_weekly_ma is None:
            min_u = um.allowed_units(False)
            max_u = um.allowed_units(True)
            unit_line = (
                f"종목유닛 {um.perf_units}/{um.max_perf_units} "
                f"(허용범위 {min_u}~{max_u}유닛)"
            )
        else:
            mkt = um.market_units(kospi_above_weekly_ma)
            allowed = um.allowed_units(kospi_above_weekly_ma)
            regime = "5주선 상회" if kospi_above_weekly_ma else "5주선 하회"
            unit_line = (
                f"허용유닛 {allowed}유닛 "
                f"(지수[{regime}] {mkt} + 종목 {um.perf_units})"
            )
        cap_text = (
            f"{self.live_config.max_investment_amount:,.0f}원"
            if self.live_config.max_investment_amount is not None
            else "계좌전체"
        )
        max_pos_text = (
            f"최대 {um.max_positions}종목"
            if um.max_positions is not None
            else f"최대 {self.strategy.config.max_units}종목"
        )
        last_rebal = self.state.last_rebalance_date or "없음"
        return (
            f"신규 매수: {'허용' if self.live_config.buy_enabled else '일시 정지'}\n"
            f"전략4 실전상태: 보유 {len(self.state.positions)}종목 ({max_pos_text}), "
            f"오늘 매수 {bought_today}종목, "
            f"투자한도 {cap_text} / 유닛당 {self.strategy.config.unit_pct * 100:.0f}%, "
            f"{unit_line}, "
            f"최근 리밸런싱 {last_rebal} "
            f"(경과 {self.state.sessions_since_rebalance}/"
            f"{self.strategy.config.rebalance_interval_days}거래일)"
        )

    def reconcile_account(
        self,
        max_attempts: int = 3,
        retry_delay_seconds: float = 1.0,
        sleep_func: Callable[[float], None] = time.sleep,
    ) -> dict:
        """Validate Strategy 4 positions against LS execution-basis holdings."""
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if retry_delay_seconds < 0:
            raise ValueError("retry_delay_seconds cannot be negative")

        holdings = None
        problems = []
        for attempt in range(max_attempts):
            holdings = self.broker.get_holding_stocks()
            if holdings is None:
                problems = ["LS 계좌 잔고 조회 실패"]
            else:
                problems = []
                for ticker, managed in self.state.positions.items():
                    holding = holdings.get(ticker)
                    if holding is None:
                        problems.append(f"{ticker}({managed.name}) 계좌 잔고 없음")
                        continue
                    account_quantity = int(holding.get("quantity", 0))
                    if account_quantity != managed.position.quantity:
                        problems.append(
                            f"{ticker}({managed.name}) 수량 불일치 "
                            f"상태={managed.position.quantity}, 계좌={account_quantity}"
                        )
                    sellable = int(holding.get("sellable_quantity", account_quantity))
                    if sellable < managed.position.quantity:
                        problems.append(
                            f"{ticker}({managed.name}) 매도가능수량 부족 "
                            f"필요={managed.position.quantity}, 가능={sellable}"
                        )

            if not problems:
                break
            if attempt + 1 < max_attempts and retry_delay_seconds > 0:
                sleep_func(retry_delay_seconds)

        if problems:
            self._halt("; ".join(problems))
            raise Strategy4LiveError(self.state.halted_reason)
        if self.state.manual_review_required:
            raise Strategy4LiveError(
                "이전 주문의 체결 상태가 불확실하여 자동주문이 중단되어 있습니다: "
                + self.state.halted_reason
            )
        if self.state.halted_reason:
            self.state.halted_reason = ""
            self.store.save(self.state)
        return holdings or {}

    def register_trading_session(self, at: datetime) -> None:
        """Increment trading-session counter once per distinct calendar date."""
        date_key = at.strftime("%Y-%m-%d")
        if self.state.last_counted_session_date == date_key:
            return
        if self.state.last_rebalance_date is not None:
            self.state.sessions_since_rebalance += 1
        self.state.last_counted_session_date = date_key
        self.store.save(self.state)

    def is_rebalance_due(self, at: datetime) -> bool:
        date_key = at.strftime("%Y-%m-%d")
        if self.state.last_rebalance_date == date_key:
            return False
        if self.state.last_rebalance_date is None:
            return True
        return (
            self.state.sessions_since_rebalance
            >= self.strategy.config.rebalance_interval_days
        )

    def execute_rebalance(
        self,
        stock_histories: Mapping[str, pd.DataFrame],
        benchmark_history: pd.DataFrame,
        ticker_names: Mapping[str, str],
        at: datetime,
        force: bool = False,
        pause_seconds: float = 0.0,
        sleep_func: Callable[[float], None] = time.sleep,
    ) -> list[str]:
        """Run the U5 weekly rebalance using t-1 completed daily bars."""
        if pause_seconds < 0:
            raise ValueError("pause_seconds cannot be negative")

        self.register_trading_session(at)
        if not force and not self.is_rebalance_due(at):
            return []

        date_key = at.strftime("%Y-%m-%d")
        self.reconcile_account()

        kospi_above_5w = self.strategy.is_market_bullish(benchmark_history)
        candidates = self.strategy.rank_candidates(stock_histories)
        rank_map = {item.ticker: item.rank for item in candidates}
        messages: list[str] = []

        # 1. Sell Strategy 4 holdings outside Top 12 (or failing eligibility)
        for ticker in self.strategy.rank_exit_tickers(
            list(self.state.positions.keys()), rank_map
        ):
            managed = self.state.positions[ticker]
            trade = self._sell(ticker, at, Strategy4ExitReason.RANK_EXIT)
            self._record_trade_message(
                messages,
                self._sale_message(ticker, managed, trade, Strategy4ExitReason.RANK_EXIT),
            )
            if pause_seconds > 0:
                sleep_func(pause_seconds)

        # 2. Trim weakest Strategy 4 holdings when held count > allowed_units
        if self.strategy.config.trim_excess_on_rebal:
            while len(self.state.positions) > self.state.unit_manager.allowed_units(
                kospi_above_5w
            ):
                weakest = self.strategy.weakest_held_ticker(
                    list(self.state.positions.keys()), rank_map
                )
                if weakest is None:
                    break
                managed = self.state.positions[weakest]
                trade = self._sell(weakest, at, Strategy4ExitReason.UNIT_TRIM)
                self._record_trade_message(
                    messages,
                    self._sale_message(
                        weakest, managed, trade, Strategy4ExitReason.UNIT_TRIM
                    ),
                )
                if pause_seconds > 0:
                    sleep_func(pause_seconds)

        # 3. Fill open slots up to allowed_units in descending momentum rank order
        allowed = self.state.unit_manager.allowed_units(kospi_above_5w)
        if self.live_config.buy_enabled and len(self.state.positions) < allowed:
            holdings = self.reconcile_account()
            account = self.broker.get_account_balance()
            if not account:
                raise Strategy4LiveError("LS 계좌 잔고(주문가능금액) 조회 실패")
            cash = float(account.get("ord_able_amount", 0))
            holdings_value = sum(
                float(holding.get("evaluation_amount", 0) or 0)
                for holding in holdings.values()
            )
            if holdings_value <= 0:
                holdings_value = float(account.get("bal_eval_amount", 0))
            equity = cash + holdings_value
            if equity <= 0:
                raise Strategy4LiveError("계좌 평가금액이 0원입니다.")
            if self.live_config.max_investment_amount is not None:
                strategy4_invested = sum(
                    float(
                        holdings.get(ticker, {}).get("evaluation_amount", 0)
                        or managed.entry_cost
                    )
                    for ticker, managed in self.state.positions.items()
                )
                effective_equity = min(equity, self.live_config.max_investment_amount)
                remaining_cap = max(
                    0.0, self.live_config.max_investment_amount - strategy4_invested
                )
            else:
                effective_equity = equity
                remaining_cap = cash
            unit_budget = effective_equity * self.strategy.config.unit_pct

            for candidate in candidates:
                if len(self.state.positions) >= allowed:
                    break
                ticker = candidate.ticker
                if ticker in self.state.positions:
                    continue
                if ticker in holdings:
                    # Never buy or merge into a ticker already owned by another
                    # strategy or held manually in the same account.
                    continue
                if self.state.last_buy_dates.get(ticker) == date_key:
                    continue

                quote = self.broker.get_current_stock_data(ticker) or {}
                try:
                    current_price = float(quote.get("price", 0))
                except (TypeError, ValueError):
                    current_price = 0.0
                if current_price <= 0:
                    if pause_seconds > 0:
                        sleep_func(pause_seconds)
                    continue

                available_cash = min(cash, remaining_cap)
                quantity = self._unit_quantity(
                    current_price, unit_budget, available_cash
                )
                if quantity <= 0:
                    if pause_seconds > 0:
                        sleep_func(pause_seconds)
                    continue

                name = ticker_names.get(ticker, "") or str(quote.get("name", ""))
                fill_price = self._place_market_order(ticker, name, quantity, "2")
                entry_cost = (
                    fill_price
                    * quantity
                    * (1.0 + self.portfolio_config.commission_rate)
                )
                position = self.strategy.open_position(
                    ticker=ticker,
                    entry_date=at,
                    entry_price=fill_price,
                    quantity=quantity,
                )
                self.state.positions[ticker] = LiveStrategy4Position(
                    name=name,
                    position=position,
                    entry_cost=entry_cost,
                )
                self.state.last_buy_dates[ticker] = date_key
                cash = max(0.0, cash - entry_cost)
                remaining_cap = max(0.0, remaining_cap - entry_cost)
                self.store.save(self.state)
                self.reporter.record_buy_event(
                    ticker=ticker,
                    ticker_name=name,
                    executed_at=at,
                    entry_price=fill_price,
                    quantity=quantity,
                    entry_cost=entry_cost,
                    stop_price=position.stop_price,
                    rank=candidate.rank,
                    score=candidate.score,
                    allowed_units=allowed,
                )
                self._record_trade_message(
                    messages,
                    self._buy_message(
                        ticker=ticker,
                        name=name,
                        position=position,
                        entry_cost=entry_cost,
                        rank=candidate.rank,
                        score=candidate.score,
                        allowed_units=allowed,
                    ),
                )
                if pause_seconds > 0:
                    sleep_func(pause_seconds)

        self.state.last_rebalance_date = date_key
        self.state.sessions_since_rebalance = 0
        self.state.last_counted_session_date = date_key
        self.store.save(self.state)
        return messages

    def monitor_active_stops(
        self,
        at: datetime,
        pause_seconds: float = 0.0,
        sleep_func: Callable[[float], None] = time.sleep,
    ) -> list[str]:
        """Monitor Strategy 4 holdings for intraday -8% hard stop breaches."""
        if pause_seconds < 0:
            raise ValueError("pause_seconds cannot be negative")
        if not self.state.positions:
            return []

        self.reconcile_account()
        messages: list[str] = []
        state_changed = False
        for ticker, managed in list(self.state.positions.items()):
            quote = self.broker.get_current_stock_data(ticker) or {}
            current_price = valid_quote_price(quote.get("price"))
            if current_price <= 0:
                if pause_seconds > 0:
                    sleep_func(pause_seconds)
                continue

            if current_price > managed.position.highest_price:
                managed.position.highest_price = current_price
                state_changed = True

            if managed.position.is_stop_triggered(current_price):
                trade = self._sell(ticker, at, Strategy4ExitReason.STOP_LOSS)
                state_changed = False
                self._record_trade_message(
                    messages,
                    self._sale_message(
                        ticker, managed, trade, Strategy4ExitReason.STOP_LOSS
                    ),
                )
            if pause_seconds > 0:
                sleep_func(pause_seconds)

        if state_changed:
            self.store.save(self.state)
        return messages

    def _unit_quantity(
        self, price: float, unit_budget: float, cash: float
    ) -> int:
        if price <= 0 or unit_budget <= 0 or cash <= 0:
            return 0
        budget = min(unit_budget, cash)
        unit_cost = price * (1.0 + self.portfolio_config.commission_rate)
        return max(0, int(math.floor(budget / unit_cost)))

    def _place_market_order(
        self, ticker: str, name: str, quantity: int, side: str
    ) -> float:
        if side == "2" and not self.live_config.buy_enabled:
            raise Strategy4LiveError("전략4 신규 매수가 일시 정지되어 있습니다.")
        try:
            status = self.broker.order_stock_sync(
                ticker=ticker,
                name=name,
                price=0,
                quantity=quantity,
                bns_tp_code=side,
                ordprc_ptn_code="03",
                paper_trading=self.live_config.paper_trading,
                max_wait_seconds=self.live_config.order_wait_seconds,
            )
        except Exception as exc:
            reason = f"{ticker} {name} 주문 요청/체결조회 예외: {exc}"
            self._halt(reason, manual_review_required=True)
            raise Strategy4OrderUncertain(reason) from exc

        try:
            filled_quantity = int(status.get("cheqty", 0)) if status else 0
            remaining = int(status.get("ordrem", quantity)) if status else quantity
        except (TypeError, ValueError) as exc:
            reason = f"{ticker} {name} 체결 응답 형식이 잘못되었습니다: {status}"
            self._halt(reason, manual_review_required=True)
            raise Strategy4OrderUncertain(reason) from exc

        if status.get("timed_out") or filled_quantity != quantity or remaining != 0:
            order_number = status.get("ord_no", "알 수 없음") if status else "없음"
            reason = (
                f"{ticker} {name} 주문번호 {order_number} 체결 불확실 "
                f"(요청 {quantity}, 체결 {filled_quantity}, 미체결 {remaining})"
            )
            self._halt(reason, manual_review_required=True)
            raise Strategy4OrderUncertain(reason)

        try:
            fill_price = float(status.get("cheprice", 0))
        except (TypeError, ValueError) as exc:
            reason = f"{ticker} {name} 체결가격 응답 형식이 잘못되었습니다: {status}"
            self._halt(reason, manual_review_required=True)
            raise Strategy4OrderUncertain(reason) from exc

        if fill_price <= 0:
            reason = f"{ticker} {name} 체결가격이 유효하지 않습니다: {status}"
            self._halt(reason, manual_review_required=True)
            raise Strategy4OrderUncertain(reason)
        return fill_price

    def _sell(
        self,
        ticker: str,
        at: datetime,
        reason: Strategy4ExitReason,
    ) -> Strategy4TradeRecord:
        managed = self.state.positions[ticker]
        quantity = managed.position.quantity
        fill_price = self._place_market_order(ticker, managed.name, quantity, "1")
        gross_proceeds = fill_price * quantity
        net_proceeds = gross_proceeds * (
            1.0
            - self.portfolio_config.commission_rate
            - self.portfolio_config.sell_tax_rate
        )
        pnl_amount = net_proceeds - managed.entry_cost
        return_pct = (
            pnl_amount / managed.entry_cost * 100.0
            if managed.entry_cost > 0
            else 0.0
        )
        holding_days = max(1, (at.date() - managed.position.entry_date.date()).days)
        managed.position.close(at, fill_price, reason)
        perf_after = self.state.unit_manager.on_trade_closed(pnl_amount)
        trade = Strategy4TradeRecord(
            ticker=ticker,
            entry_date=managed.position.entry_date,
            exit_date=at,
            entry_price=managed.position.entry_price,
            exit_price=fill_price,
            quantity=quantity,
            entry_cost=managed.entry_cost,
            net_proceeds=net_proceeds,
            pnl_amount=pnl_amount,
            return_pct=return_pct,
            holding_days=holding_days,
            exit_reason=reason,
            highest_price=managed.position.highest_price,
            perf_units_after=perf_after,
        )
        self.reporter.record_completed_trade(trade, managed.name)
        del self.state.positions[ticker]
        self.store.save(self.state)
        return trade

    @staticmethod
    def _buy_message(
        ticker: str,
        name: str,
        position: Strategy4Position,
        entry_cost: float,
        rank: int,
        score: float,
        allowed_units: int,
    ) -> str:
        return "\n".join(
            [
                "🔵 [전략4 매수 체결]",
                f"종목: {name} ({ticker})",
                f"모멘텀 순위: #{rank} (점수 {score:.2f})",
                f"체결: {position.quantity:,}주 @ {position.entry_price:,.0f}원",
                f"예상 매수금액(수수료 포함): {entry_cost:,.0f}원",
                f"하드 손절(-8%): {position.stop_price:,.0f}원",
                f"현재 허용 유닛: {allowed_units}유닛",
            ]
        )

    @staticmethod
    def _sale_message(
        ticker: str,
        managed: LiveStrategy4Position,
        trade: Strategy4TradeRecord,
        reason: Strategy4ExitReason,
    ) -> str:
        reason_label = Strategy4TradeReporter.EXIT_REASON_LABELS.get(
            reason, reason.value
        )
        return "\n".join(
            [
                "🔴 [전략4 매도 체결]",
                f"종목: {managed.name} ({ticker})",
                f"체결: {trade.quantity:,}주 @ {trade.exit_price:,.0f}원",
                f"매도 사유: {reason_label}",
                f"실현손익: {trade.pnl_amount:+,.0f}원 ({trade.return_pct:+.2f}%)",
                f"거래 후 종목유닛: {trade.perf_units_after}유닛",
            ]
        )

    def _record_trade_message(self, messages: list[str], message: str) -> None:
        if self.trade_event_callback is None:
            messages.append(message)
            return
        try:
            self.trade_event_callback(message)
        except Exception:
            messages.append(message)

    def _halt(self, reason: str, manual_review_required: bool = False) -> None:
        self.state.halted_reason = reason
        self.state.manual_review_required = (
            self.state.manual_review_required or manual_review_required
        )
        self.store.save(self.state)


def load_strategy4_stock_histories(
    ticker_codes: Iterable[str],
    start_date: str,
    end_date: str,
    db_factory,
) -> Dict[str, pd.DataFrame]:
    """Load and normalize LS daily OHLCV data for Strategy 4 live ranking."""
    codes = list(dict.fromkeys(ticker_codes))
    if not codes:
        return {}
    db = db_factory()
    try:
        rows = db.get_stock_data(codes, start_date, end_date)
        frame = db.convert_db_data_to_df(rows)
    finally:
        db.close()
    if frame.empty:
        return {}
    if "value" in frame.columns:
        frame["value"] = pd.to_numeric(frame["value"], errors="coerce") * 1_000_000
    return {
        ticker: group.sort_index().copy()
        for ticker, group in frame.groupby("ticker")
    }


def _datetime_to_text(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _datetime_from_text(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def _position_to_dict(position: Strategy4Position) -> dict:
    return {
        "ticker": position.ticker,
        "entry_date": position.entry_date.isoformat(),
        "entry_price": position.entry_price,
        "quantity": position.quantity,
        "stop_price": position.stop_price,
        "strategy_id": position.strategy_id,
        "status": position.status.value,
        "highest_price": position.highest_price,
        "exit_date": _datetime_to_text(position.exit_date),
        "exit_price": position.exit_price,
        "exit_reason": position.exit_reason.value if position.exit_reason else None,
    }


def _position_from_dict(data: Mapping[str, object]) -> Strategy4Position:
    return Strategy4Position(
        ticker=str(data["ticker"]),
        entry_date=datetime.fromisoformat(str(data["entry_date"])),
        entry_price=float(data["entry_price"]),
        quantity=int(data["quantity"]),
        stop_price=float(data["stop_price"]),
        strategy_id=str(data.get("strategy_id", "strategy4")),
        status=Strategy4PositionStatus(str(data["status"])),
        highest_price=float(data.get("highest_price", data["entry_price"])),
        exit_date=_datetime_from_text(
            str(data["exit_date"]) if data.get("exit_date") else None
        ),
        exit_price=(
            float(data["exit_price"]) if data.get("exit_price") is not None else None
        ),
        exit_reason=(
            Strategy4ExitReason(str(data["exit_reason"]))
            if data.get("exit_reason")
            else None
        ),
    )


def _state_to_dict(state: Strategy4LiveState) -> dict:
    return {
        "positions": {
            ticker: {
                "name": managed.name,
                "entry_cost": managed.entry_cost,
                "position": _position_to_dict(managed.position),
            }
            for ticker, managed in state.positions.items()
        },
        "unit_manager": state.unit_manager.to_dict(),
        "last_rebalance_date": state.last_rebalance_date,
        "sessions_since_rebalance": state.sessions_since_rebalance,
        "last_counted_session_date": state.last_counted_session_date,
        "last_buy_dates": state.last_buy_dates,
        "halted_reason": state.halted_reason,
        "manual_review_required": state.manual_review_required,
    }


def _state_from_dict(
    data: Mapping[str, object],
    config=None,
) -> Strategy4LiveState:
    return Strategy4LiveState(
        positions={
            str(ticker): LiveStrategy4Position(
                name=str(item["name"]),
                entry_cost=float(item["entry_cost"]),
                position=_position_from_dict(item["position"]),
            )
            for ticker, item in dict(data.get("positions", {})).items()
        },
        unit_manager=Strategy4UnitManager.from_dict(
            dict(data.get("unit_manager", {})), config=config
        ),
        last_rebalance_date=(
            str(data["last_rebalance_date"])
            if data.get("last_rebalance_date")
            else None
        ),
        sessions_since_rebalance=int(data.get("sessions_since_rebalance", 0)),
        last_counted_session_date=(
            str(data["last_counted_session_date"])
            if data.get("last_counted_session_date")
            else None
        ),
        last_buy_dates={
            str(k): str(v) for k, v in dict(data.get("last_buy_dates", {})).items()
        },
        halted_reason=str(data.get("halted_reason", "")),
        manual_review_required=bool(data.get("manual_review_required", False)),
    )
