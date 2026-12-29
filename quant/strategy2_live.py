"""Stateful LS Securities live executor for Strategy 2.

The broker account can contain positions owned by other strategies.  This executor
only buys, manages, and sells tickers recorded in its own persistent state file.
An uncertain order or an account/state quantity mismatch halts automatic orders so
that a retry cannot create a duplicate buy or an unintended sell.
"""

from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

import pandas as pd

from quant.price_levels import restore_price_level, valid_quote_price
from quant.strategy2 import EntryDecision, Strategy2, Strategy2Config
from quant.strategy2_backtesting import (
    BacktestConfig,
    ExitExecution,
    PositionLedger,
    TradeRecord,
)
from quant.strategy2_position import (
    ExitReason,
    PositionStatus,
    PriceBar,
    Strategy2Position,
)
from quant.strategy2_risk_control import CooldownPeriod, Strategy2RiskControl
from quant.strategy2_trade_report import Strategy2TradeReporter


class Strategy2LiveError(RuntimeError):
    """Base error for a live Strategy 2 cycle."""


class Strategy2OrderUncertain(Strategy2LiveError):
    """The broker accepted an order but its final fill could not be confirmed."""


@dataclass(frozen=True)
class Strategy2LiveConfig:
    state_path: str | Path = "data/strategy2_live_state.json"
    order_wait_seconds: float = 60.0
    paper_trading: bool = False
    # Temporary live-buy pause requested on 2026-10-06; sells remain enabled.
    buy_enabled: bool = False

    def __post_init__(self):
        if self.order_wait_seconds <= 0:
            raise ValueError("order_wait_seconds must be positive")


@dataclass(frozen=True)
class LivePendingEntry:
    ticker: str
    name: str
    signal_date: datetime
    score: float
    relative_strength: float
    volume_ratio: float


@dataclass
class LiveManagedPosition:
    name: str
    position: Strategy2Position
    ledger: PositionLedger


@dataclass
class Strategy2LiveState:
    positions: Dict[str, LiveManagedPosition] = field(default_factory=dict)
    pending_entries: Dict[str, LivePendingEntry] = field(default_factory=dict)
    entry_budget_multiplier: float = 1.0
    risk_control: Strategy2RiskControl = field(default_factory=Strategy2RiskControl)
    last_entry_run_date: Optional[str] = None
    last_close_run_date: Optional[str] = None
    last_signal_date: Optional[str] = None
    last_buy_dates: Dict[str, str] = field(default_factory=dict)
    halted_reason: str = ""
    manual_review_required: bool = False


class Strategy2LiveStateStore:
    SCHEMA_VERSION = 1

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self, config: Optional[Strategy2Config] = None) -> Strategy2LiveState:
        if not self.path.exists():
            return Strategy2LiveState()
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != self.SCHEMA_VERSION:
            raise Strategy2LiveError("지원하지 않는 전략2 실전 상태 파일입니다.")
        state = _state_from_dict(payload["state"])
        config = config or Strategy2Config()
        for managed in state.positions.values():
            position = managed.position
            position.initial_stop_price = restore_price_level(
                position.entry_price, position.initial_stop_price, -config.initial_stop_pct,
            )
            position.two_r_target_price = restore_price_level(
                position.entry_price, position.two_r_target_price, config.breakeven_trigger_pct,
            )
        return state

    def save(self, state: Strategy2LiveState):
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


class Strategy2LiveExecutor:
    """Execute Strategy 2 against an injected LS Securities-compatible broker."""

    def __init__(
        self,
        broker,
        strategy: Optional[Strategy2] = None,
        portfolio_config: Optional[BacktestConfig] = None,
        live_config: Optional[Strategy2LiveConfig] = None,
        reporter: Optional[Strategy2TradeReporter] = None,
        trade_event_callback: Optional[Callable[[str], None]] = None,
    ):
        self.broker = broker
        self.strategy = strategy or Strategy2()
        self.portfolio_config = portfolio_config or BacktestConfig()
        self.live_config = live_config or Strategy2LiveConfig()
        self.reporter = reporter or Strategy2TradeReporter()
        self.trade_event_callback = trade_event_callback
        self.store = Strategy2LiveStateStore(self.live_config.state_path)
        self.state = self.store.load(self.strategy.config)

    def status_summary(self, at: Optional[datetime] = None) -> str:
        at = at or datetime.now()
        cooldown = self.state.risk_control.cooldown_until
        cooldown_text = (
            cooldown.strftime("%Y-%m-%d %H:%M")
            if cooldown and cooldown > at
            else "없음"
        )
        today_key = at.strftime("%Y-%m-%d")
        bought_today = sum(
            date_value == today_key
            for date_value in self.state.last_buy_dates.values()
        )
        return (
            f"신규 매수: {'허용' if self.live_config.buy_enabled else '일시 정지'}\n"
            f"전략2 실전상태: 보유 {len(self.state.positions)}종목, "
            f"오늘 매수 {bought_today}종목, "
            f"한도 {self.portfolio_config.max_positions}종목/"
            f"종목당 {self.portfolio_config.max_position_pct * 100:.1f}%, "
            f"예산배율 {self.state.entry_budget_multiplier:.2f}, "
            f"매수중단 종료 {cooldown_text}"
        )

    def reconcile_account(
        self,
        max_attempts: int = 3,
        retry_delay_seconds: float = 1.0,
        sleep_func: Callable[[float], None] = time.sleep,
    ) -> dict:
        """Validate Strategy 2 positions against LS execution-basis holdings."""
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if retry_delay_seconds < 0:
            raise ValueError("retry_delay_seconds cannot be negative")

        holdings = None
        problems = []
        for attempt in range(max_attempts):
            holdings = self.broker.get_holding_stocks()
            if holdings is None:
                # A failed lookup must never be interpreted as an empty account.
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
            raise Strategy2LiveError(self.state.halted_reason)
        if self.state.manual_review_required:
            raise Strategy2LiveError(
                "이전 주문의 체결 상태가 불확실하여 자동주문이 중단되어 있습니다: "
                + self.state.halted_reason
            )
        if self.state.halted_reason:
            # A pure account/state mismatch can recover once the user restores
            # exactly the expected quantity.  Uncertain orders never auto-clear.
            self.state.halted_reason = ""
            self.store.save(self.state)
        return holdings or {}

    def execute_pending_entries(self, at: datetime) -> list[str]:
        """Buy prior-session signals at market after account reconciliation."""
        if not self.live_config.buy_enabled:
            return []
        date_key = at.strftime("%Y-%m-%d")
        if self.state.last_entry_run_date == date_key:
            return []
        holdings = self.reconcile_account()
        if not self.state.risk_control.can_open_new_position(at):
            self.state.pending_entries.clear()
            self.state.last_entry_run_date = date_key
            self.store.save(self.state)
            return ["연속 손절 매매중단 기간이므로 신규 매수를 건너뜁니다."]

        account = self.broker.get_account_balance()
        cash = float(account.get("ord_able_amount", 0))
        holdings_value = sum(
            float(holding.get("evaluation_amount", 0) or 0)
            for holding in holdings.values()
        )
        if holdings_value <= 0:
            holdings_value = float(account.get("bal_eval_amount", 0))
        equity = cash + holdings_value
        if cash <= 0 or equity <= 0:
            raise Strategy2LiveError("주문가능금액 또는 계좌 평가금액이 0원입니다.")

        messages = []
        ranked = sorted(
            self.state.pending_entries.values(),
            key=lambda item: (item.score, item.relative_strength, item.volume_ratio),
            reverse=True,
        )
        for pending in ranked:
            if pending.signal_date.date() >= at.date():
                continue
            if len(self.state.positions) >= self.portfolio_config.max_positions:
                break
            if pending.ticker in holdings or pending.ticker in self.state.positions:
                self.state.pending_entries.pop(pending.ticker, None)
                continue
            quote = self.broker.get_current_stock_data(pending.ticker) or {}
            price = float(quote.get("price", 0))
            quantity = self._position_quantity(price, equity, cash)
            if quantity <= 0:
                self.state.pending_entries.pop(pending.ticker, None)
                continue
            fill_price = self._place_market_order(
                pending.ticker, pending.name, quantity, "2"
            )
            position = self.strategy.open_position(
                pending.ticker, at, fill_price, quantity
            )
            entry_cost = fill_price * quantity * (
                1.0 + self.portfolio_config.commission_rate
            )
            self.state.positions[pending.ticker] = LiveManagedPosition(
                name=pending.name,
                position=position,
                ledger=PositionLedger(
                    entry_cost=entry_cost,
                    original_quantity=quantity,
                    entry_budget_multiplier=self.state.entry_budget_multiplier,
                ),
            )
            self.state.pending_entries.pop(pending.ticker, None)
            cash -= entry_cost
            holdings[pending.ticker] = {"quantity": quantity}
            self.store.save(self.state)
            self._record_trade_message(
                messages,
                self._buy_message(
                    pending.ticker,
                    pending.name,
                    position,
                    entry_cost,
                    self.state.entry_budget_multiplier,
                ),
            )

        self.state.last_entry_run_date = date_key
        self.store.save(self.state)
        return messages

    def scan_intraday_entries(
        self,
        tickers_and_names: Sequence[Tuple[str, str]],
        stock_histories: Mapping[str, pd.DataFrame],
        benchmark_history: pd.DataFrame,
        at: datetime,
        pause_seconds: float = 3.0,
        sleep_func: Callable[[float], None] = time.sleep,
        now_func: Callable[[], datetime] = datetime.now,
        stop_at: Optional[datetime] = None,
    ) -> list[str]:
        """Scan KOSPI 200 sequentially using each symbol's LS current quote.

        Historical stock and benchmark frames contain completed sessions only.  A
        current LS quote is appended as today's temporary daily bar; therefore the
        price, high, volume and value portions of the entry rule are re-evaluated
        intraday.  KOSPI relative-strength/regime inputs use the most recent
        completed index close because this broker adapter has no live index quote.
        """
        if pause_seconds < 0:
            raise ValueError("pause_seconds cannot be negative")
        if not self.live_config.buy_enabled:
            return []
        holdings = self.reconcile_account()
        self.state.pending_entries.clear()
        if not self.state.risk_control.can_open_new_position(at):
            self.store.save(self.state)
            return ["연속 손절 매매중단 기간이므로 신규 매수 검사를 건너뜁니다."]
        if benchmark_history.empty or "close" not in benchmark_history.columns:
            raise Strategy2LiveError("KOSPI 기준 데이터가 없어 장중 매수를 검사할 수 없습니다.")

        account = self.broker.get_account_balance()
        cash = float(account.get("ord_able_amount", 0))
        holdings_value = sum(
            float(holding.get("evaluation_amount", 0) or 0)
            for holding in holdings.values()
        )
        if holdings_value <= 0:
            holdings_value = float(account.get("bal_eval_amount", 0))
        equity = cash + holdings_value
        if cash <= 0 or equity <= 0:
            raise Strategy2LiveError("주문가능금액 또는 계좌 평가금액이 0원입니다.")

        messages = []
        checked = 0
        matched = 0
        session_key = at.strftime("%Y-%m-%d")
        self.state.last_buy_dates = {
            ticker: date_value
            for ticker, date_value in self.state.last_buy_dates.items()
            if date_value == session_key
        }
        benchmark_session = pd.Timestamp(benchmark_history.index.max()).date()
        items = list(tickers_and_names)
        for ticker, name in items:
            current_time = now_func()
            if stop_at is not None and current_time >= stop_at:
                break

            quote = self.broker.get_current_stock_data(ticker) or {}
            checked += 1
            try:
                current_price = float(quote.get("price", 0))
            except (TypeError, ValueError):
                current_price = 0.0

            already_bought_today = self.state.last_buy_dates.get(ticker) == session_key
            is_already_owned = ticker in holdings or ticker in self.state.positions
            history = stock_histories.get(ticker, pd.DataFrame())
            history_is_current = (
                not history.empty
                and pd.Timestamp(history.index.max()).date() == benchmark_session
            )
            if (
                current_price > 0
                and not already_bought_today
                and not is_already_owned
                and history_is_current
                and len(self.state.positions) < self.portfolio_config.max_positions
            ):
                intraday_history = _append_or_replace_quote(history, current_time, quote)
                decision = self.strategy.evaluate_entry(
                    intraday_history,
                    benchmark_history,
                )
                if decision.should_enter:
                    matched += 1
                    quantity = self._position_quantity(current_price, equity, cash)
                    if quantity > 0:
                        fill_price = self._place_market_order(
                            ticker, name, quantity, "2"
                        )
                        entry_cost = fill_price * quantity * (
                            1.0 + self.portfolio_config.commission_rate
                        )
                        position = self.strategy.open_position(
                            ticker, current_time, fill_price, quantity
                        )
                        self.state.positions[ticker] = LiveManagedPosition(
                            name=name,
                            position=position,
                            ledger=PositionLedger(
                                entry_cost=entry_cost,
                                original_quantity=quantity,
                                entry_budget_multiplier=(
                                    self.state.entry_budget_multiplier
                                ),
                            ),
                        )
                        self.state.last_buy_dates[ticker] = session_key
                        holdings[ticker] = {"quantity": quantity}
                        cash -= entry_cost
                        self.store.save(self.state)
                        self._record_trade_message(
                            messages,
                            self._buy_message(
                                ticker,
                                name,
                                position,
                                entry_cost,
                                self.state.entry_budget_multiplier,
                            ),
                        )

            if pause_seconds > 0:
                next_time = now_func()
                if stop_at is None or next_time < stop_at:
                    sleep_func(pause_seconds)

        messages.append(
            f"장중 매수검사 완료: {checked}종목 확인, "
            f"조건충족 {matched}종목, 전략2 보유 {len(self.state.positions)}종목"
        )
        self.store.save(self.state)
        return messages

    def monitor_active_stops(
        self,
        at: datetime,
        pause_seconds: float = 0.0,
        sleep_func: Callable[[float], None] = time.sleep,
    ) -> list[str]:
        """Immediately market-sell a managed position at its active 1R/BE stop."""
        if pause_seconds < 0:
            raise ValueError("pause_seconds cannot be negative")
        self.reconcile_account()
        messages = []
        state_changed = False
        managed_items = list(self.state.positions.items())
        for ticker, managed in managed_items:
            quote = self.broker.get_current_stock_data(ticker) or {}
            current_price = valid_quote_price(quote.get("price"))
            if 0 < current_price <= managed.position.active_stop_price:
                reason = (
                    ExitReason.BREAKEVEN_STOP
                    if managed.position.breakeven_reached
                    else ExitReason.INITIAL_STOP
                )
                quantity = managed.position.quantity
                trade = self._sell(ticker, at, quantity, reason)
                self._record_trade_message(
                    messages,
                    self._sale_message(ticker, managed, trade, reason, quantity),
                )
            elif current_price > 0:
                position = managed.position
                if current_price > position.highest_price:
                    position.highest_price = current_price
                    state_changed = True
                if (
                    not position.breakeven_reached
                    and current_price >= position.two_r_target_price
                ):
                    position.mark_breakeven(at)
                    state_changed = True
                    messages.append(
                        f"2R 도달 {ticker} {managed.name}: 본전 손절을 활성화합니다."
                    )
                if (
                    not position.winner_reached
                    and current_price
                    >= position.winner_target_price * (1.0 - 1e-12)
                ):
                    position.mark_winner(at)
                    state_changed = True
                    messages.append(
                        f"3R 도달 {ticker} {managed.name}: 추세보유 상태로 전환합니다."
                    )
            if pause_seconds > 0:
                sleep_func(pause_seconds)
        if state_changed:
            self.store.save(self.state)
        return messages

    def manage_positions_at_close(
        self,
        stock_histories: Mapping[str, pd.DataFrame],
        at: datetime,
        pause_seconds: float = 0.0,
        sleep_func: Callable[[float], None] = time.sleep,
    ) -> list[str]:
        """At 15:00, update 2R/3R state and execute daily-MA reductions."""
        if pause_seconds < 0:
            raise ValueError("pause_seconds cannot be negative")
        date_key = at.strftime("%Y-%m-%d")
        if self.state.last_close_run_date == date_key:
            return []
        self.reconcile_account()
        messages = []
        managed_items = list(self.state.positions.items())
        for ticker, managed in managed_items:
            quote = self.broker.get_current_stock_data(ticker) or {}
            current_price = valid_quote_price(quote.get("price"))
            if current_price <= 0:
                if pause_seconds > 0:
                    sleep_func(pause_seconds)
                continue
            history = stock_histories.get(ticker, pd.DataFrame())
            history = _append_or_replace_close(history, at, current_price)
            daily_mas = self.strategy.calculate_exit_daily_moving_averages(history)
            candidate = copy.deepcopy(managed.position)
            bar = PriceBar(
                date=at,
                open=current_price,
                high=current_price,
                low=current_price,
                close=current_price,
                volume=max(float(quote.get("volume", 0)), 0.0),
            )
            decision = self.strategy.update_position(candidate, bar, daily_mas)
            if not decision.should_exit:
                managed.position = candidate
                self.store.save(self.state)
            else:
                self._copy_signal_state(candidate, managed.position)
                trade = self._sell(
                    ticker,
                    at,
                    decision.quantity,
                    decision.reason,
                )
                self._record_trade_message(
                    messages,
                    self._sale_message(
                        ticker,
                        managed,
                        trade,
                        decision.reason,
                        decision.quantity,
                    ),
                )
            if pause_seconds > 0:
                sleep_func(pause_seconds)

        self.state.last_close_run_date = date_key
        self.store.save(self.state)
        return messages

    def refresh_entry_signals(
        self,
        stock_histories: Mapping[str, pd.DataFrame],
        benchmark_history: pd.DataFrame,
        ticker_names: Mapping[str, str],
        at: datetime,
    ) -> list[LivePendingEntry]:
        """Replace tomorrow's candidates with signals from today's completed bars."""
        date_key = at.strftime("%Y-%m-%d")
        if self.state.last_signal_date == date_key:
            return list(self.state.pending_entries.values())
        if not self.state.risk_control.can_open_new_position(at):
            self.state.pending_entries.clear()
        else:
            candidates = {}
            for ticker, history in stock_histories.items():
                if ticker in self.state.positions or history.empty:
                    continue
                latest_session = pd.Timestamp(history.index.max()).date()
                if latest_session != at.date():
                    # Never turn a stale DB row into today's signal when an LS
                    # end-of-day update failed for one symbol.
                    continue
                decision = self.strategy.evaluate_entry(history, benchmark_history)
                if decision.should_enter:
                    candidates[ticker] = LivePendingEntry(
                        ticker=ticker,
                        name=ticker_names.get(ticker, ""),
                        signal_date=at,
                        score=decision.score,
                        relative_strength=decision.relative_strength,
                        volume_ratio=decision.volume_ratio,
                    )
            self.state.pending_entries = candidates
        self.state.last_signal_date = date_key
        self.store.save(self.state)
        return sorted(
            self.state.pending_entries.values(),
            key=lambda item: item.score,
            reverse=True,
        )

    def _position_quantity(self, price: float, equity: float, cash: float) -> int:
        if price <= 0:
            return 0
        multiplier = self.state.entry_budget_multiplier
        risk_per_share = price * self.strategy.config.initial_stop_pct
        risk_quantity = int(
            equity * self.portfolio_config.risk_per_trade * multiplier
            / risk_per_share
        )
        allocation_quantity = int(
            equity * self.portfolio_config.max_position_pct * multiplier / price
        )
        affordable_quantity = int(
            cash / (price * (1.0 + self.portfolio_config.commission_rate))
        )
        return max(0, min(risk_quantity, allocation_quantity, affordable_quantity))

    def _place_market_order(
        self, ticker: str, name: str, quantity: int, side: str
    ) -> float:
        if side == "2" and not self.live_config.buy_enabled:
            raise Strategy2LiveError("전략2 신규 매수가 일시 정지되어 있습니다.")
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
            # The exception may have happened after LS accepted the order.  It is
            # therefore unsafe to infer failure and submit the same order again.
            reason = f"{ticker} {name} 주문 요청/체결조회 예외: {exc}"
            self._halt(reason, manual_review_required=True)
            raise Strategy2OrderUncertain(reason) from exc
        try:
            filled_quantity = int(status.get("cheqty", 0)) if status else 0
            remaining = int(status.get("ordrem", quantity)) if status else quantity
        except (TypeError, ValueError) as exc:
            reason = f"{ticker} {name} 체결 응답 형식이 잘못되었습니다: {status}"
            self._halt(reason, manual_review_required=True)
            raise Strategy2OrderUncertain(reason) from exc
        if status.get("timed_out") or filled_quantity != quantity or remaining != 0:
            order_number = status.get("ord_no", "알 수 없음") if status else "없음"
            reason = (
                f"{ticker} {name} 주문번호 {order_number} 체결 불확실 "
                f"(요청 {quantity}, 체결 {filled_quantity}, 미체결 {remaining})"
            )
            self._halt(reason, manual_review_required=True)
            raise Strategy2OrderUncertain(reason)
        try:
            fill_price = float(status.get("cheprice", 0))
        except (TypeError, ValueError) as exc:
            reason = f"{ticker} {name} 체결가격 응답 형식이 잘못되었습니다: {status}"
            self._halt(reason, manual_review_required=True)
            raise Strategy2OrderUncertain(reason) from exc
        if fill_price <= 0:
            reason = f"{ticker} {name} 체결가격이 유효하지 않습니다: {status}"
            self._halt(reason, manual_review_required=True)
            raise Strategy2OrderUncertain(reason)
        return fill_price

    def _sell(
        self,
        ticker: str,
        at: datetime,
        quantity: int,
        reason: ExitReason,
    ) -> Optional[TradeRecord]:
        managed = self.state.positions[ticker]
        fill_price = self._place_market_order(
            ticker, managed.name, quantity, "1"
        )
        gross_proceeds = fill_price * quantity
        net_proceeds = gross_proceeds * (
            1.0
            - self.portfolio_config.commission_rate
            - self.portfolio_config.sell_tax_rate
        )
        managed.ledger.net_proceeds += net_proceeds
        managed.ledger.gross_exit_value += gross_proceeds
        managed.ledger.sold_quantity += quantity
        managed.ledger.executions.append(
            ExitExecution(at, fill_price, quantity, reason)
        )
        managed.position.sell(quantity, at, fill_price, reason)
        if managed.position.status != PositionStatus.CLOSED:
            self.store.save(self.state)
            return None

        ledger = managed.ledger
        if ledger.sold_quantity != ledger.original_quantity:
            self._halt(
                f"{ticker} 누적 체결수량과 원래 수량이 일치하지 않습니다.",
                manual_review_required=True,
            )
            raise Strategy2LiveError(self.state.halted_reason)
        pnl_amount = ledger.net_proceeds - ledger.entry_cost
        weighted_exit_price = ledger.gross_exit_value / ledger.original_quantity
        winner_realized = (
            managed.position.winner_reached
            and weighted_exit_price >= managed.position.winner_target_price
            and pnl_amount > 0
        )
        trade = TradeRecord(
            ticker=ticker,
            entry_date=managed.position.entry_date,
            exit_date=at,
            entry_price=managed.position.entry_price,
            exit_price=weighted_exit_price,
            quantity=ledger.original_quantity,
            entry_budget_multiplier=ledger.entry_budget_multiplier,
            pnl_amount=pnl_amount,
            return_pct=pnl_amount / ledger.entry_cost * 100.0,
            exit_reason=reason,
            winner_reached=managed.position.winner_reached,
            winner_realized=winner_realized,
            highest_price=managed.position.highest_price,
            exit_executions=tuple(ledger.executions),
        )
        self.reporter.record_completed_trade(trade, managed.name)
        self.state.risk_control.record_completed_exit(reason, at)
        self.state.entry_budget_multiplier = (
            1.0
            if winner_realized
            else self.portfolio_config.reduced_entry_budget_multiplier
        )
        del self.state.positions[ticker]
        self.store.save(self.state)
        return trade

    @staticmethod
    def _copy_signal_state(source: Strategy2Position, target: Strategy2Position):
        target.highest_price = source.highest_price
        target.breakeven_reached = source.breakeven_reached
        target.breakeven_date = source.breakeven_date
        target.winner_reached = source.winner_reached
        target.winner_date = source.winner_date
        target.daily_ma10_reduction_done = source.daily_ma10_reduction_done
        target.daily_ma20_reduction_done = source.daily_ma20_reduction_done
        if source.winner_reached:
            target.status = PositionStatus.TREND_HOLD
        elif source.breakeven_reached:
            target.status = PositionStatus.BREAKEVEN

    @staticmethod
    def _buy_message(
        ticker: str,
        name: str,
        position: Strategy2Position,
        entry_cost: float,
        budget_multiplier: float,
    ) -> str:
        return "\n".join(
            [
                "🔵 [전략2 매수 체결]",
                f"종목: {name} ({ticker})",
                f"체결: {position.quantity:,}주 @ {position.entry_price:,.0f}원",
                f"예상 매수금액(수수료 포함): {entry_cost:,.0f}원",
                f"초기 손절(-1R): {position.initial_stop_price:,.0f}원",
                f"2R 본전전환: {position.two_r_target_price:,.0f}원",
                f"3R 추세전환: {position.winner_target_price:,.0f}원",
                f"적용 예산배율: {budget_multiplier:.2f}",
            ]
        )

    @staticmethod
    def _sale_message(
        ticker: str,
        managed: LiveManagedPosition,
        trade: Optional[TradeRecord],
        reason: ExitReason,
        quantity: int,
    ) -> str:
        execution = managed.ledger.executions[-1]
        reason_label = Strategy2TradeReporter.EXIT_REASON_LABELS.get(
            reason, reason.value
        )
        lines = [
            "🔴 [전략2 매도 체결]",
            f"종목: {managed.name} ({ticker})",
            f"체결: {quantity:,}주 @ {execution.price:,.0f}원",
            f"체결금액: {execution.price * quantity:,.0f}원",
            f"매도 사유: {reason_label}",
            f"잔여수량: {managed.position.quantity:,}주",
        ]
        if trade is not None:
            lines.extend(
                [
                    f"실현손익: {trade.pnl_amount:+,.0f}원",
                    f"거래 수익률: {trade.return_pct:+.2f}%",
                    f"3R 도달/실현승리: "
                    f"{'Y' if trade.winner_reached else 'N'}/"
                    f"{'Y' if trade.winner_realized else 'N'}",
                ]
            )
        return "\n".join(lines)

    def _record_trade_message(self, messages: list[str], message: str):
        if self.trade_event_callback is None:
            messages.append(message)
            return
        try:
            self.trade_event_callback(message)
        except Exception:
            # Order and state persistence have already succeeded.  A notifier
            # failure must not roll back the trade or trigger a duplicate order.
            messages.append(message)

    def _halt(self, reason: str, manual_review_required: bool = False):
        self.state.halted_reason = reason
        self.state.manual_review_required = (
            self.state.manual_review_required or manual_review_required
        )
        self.store.save(self.state)


def load_strategy2_stock_histories(
    ticker_codes: Iterable[str],
    start_date: str,
    end_date: str,
    db_factory,
) -> Dict[str, pd.DataFrame]:
    """Load and normalize LS daily data for live close/signals."""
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


def _append_or_replace_close(
    history: pd.DataFrame, at: datetime, current_price: float
) -> pd.DataFrame:
    frame = history.copy()
    frame.index = pd.to_datetime(frame.index)
    session = pd.Timestamp(at.date())
    if "close" not in frame.columns:
        frame["close"] = pd.Series(dtype=float)
    frame.loc[session, "close"] = current_price
    return frame[~frame.index.duplicated(keep="last")].sort_index()


def _append_or_replace_quote(
    history: pd.DataFrame,
    at: datetime,
    quote: Mapping[str, object],
) -> pd.DataFrame:
    """Append an LS t1102 quote as today's temporary daily OHLCV row."""
    frame = history.copy()
    frame.index = pd.to_datetime(frame.index)
    current_price = float(quote.get("price", 0))

    def positive_price(key: str) -> float:
        try:
            value = float(quote.get(key, current_price))
        except (TypeError, ValueError):
            return current_price
        return value if value > 0 else current_price

    session = pd.Timestamp(at.date())
    frame.loc[session, "close"] = current_price
    frame.loc[session, "open"] = positive_price("open")
    frame.loc[session, "high"] = max(
        positive_price("high"),
        current_price,
        positive_price("open"),
    )
    frame.loc[session, "low"] = min(
        positive_price("low"),
        current_price,
        positive_price("open"),
    )
    try:
        frame.loc[session, "volume"] = max(float(quote.get("volume", 0)), 0.0)
    except (TypeError, ValueError):
        frame.loc[session, "volume"] = 0.0
    try:
        # LS t1102/t1305 accumulated trading value is expressed in KRW millions.
        frame.loc[session, "value"] = max(float(quote.get("value", 0)), 0.0) * 1_000_000
    except (TypeError, ValueError):
        frame.loc[session, "value"] = 0.0
    return frame[~frame.index.duplicated(keep="last")].sort_index()


def _datetime_to_text(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _datetime_from_text(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def _position_to_dict(position: Strategy2Position) -> dict:
    return {
        "ticker": position.ticker,
        "entry_date": position.entry_date.isoformat(),
        "entry_price": position.entry_price,
        "quantity": position.quantity,
        "original_quantity": position.original_quantity,
        "initial_stop_price": position.initial_stop_price,
        "two_r_target_price": position.two_r_target_price,
        "winner_target_price": position.winner_target_price,
        "highest_price": position.highest_price,
        "strategy_id": position.strategy_id,
        "status": position.status.value,
        "breakeven_reached": position.breakeven_reached,
        "breakeven_date": _datetime_to_text(position.breakeven_date),
        "winner_reached": position.winner_reached,
        "winner_date": _datetime_to_text(position.winner_date),
        "daily_ma10_reduction_done": position.daily_ma10_reduction_done,
        "daily_ma20_reduction_done": position.daily_ma20_reduction_done,
        "exit_date": _datetime_to_text(position.exit_date),
        "exit_price": position.exit_price,
        "exit_reason": position.exit_reason.value if position.exit_reason else None,
    }


def _position_from_dict(data: dict) -> Strategy2Position:
    return Strategy2Position(
        ticker=data["ticker"],
        entry_date=datetime.fromisoformat(data["entry_date"]),
        entry_price=float(data["entry_price"]),
        quantity=int(data["quantity"]),
        original_quantity=int(data["original_quantity"]),
        initial_stop_price=float(data["initial_stop_price"]),
        two_r_target_price=float(data["two_r_target_price"]),
        winner_target_price=float(data["winner_target_price"]),
        highest_price=float(data["highest_price"]),
        strategy_id=data.get("strategy_id", "strategy2"),
        status=PositionStatus(data["status"]),
        breakeven_reached=bool(data["breakeven_reached"]),
        breakeven_date=_datetime_from_text(data.get("breakeven_date")),
        winner_reached=bool(data["winner_reached"]),
        winner_date=_datetime_from_text(data.get("winner_date")),
        daily_ma10_reduction_done=bool(data["daily_ma10_reduction_done"]),
        daily_ma20_reduction_done=bool(data["daily_ma20_reduction_done"]),
        exit_date=_datetime_from_text(data.get("exit_date")),
        exit_price=data.get("exit_price"),
        exit_reason=(ExitReason(data["exit_reason"]) if data.get("exit_reason") else None),
    )


def _ledger_to_dict(ledger: PositionLedger) -> dict:
    return {
        "entry_cost": ledger.entry_cost,
        "original_quantity": ledger.original_quantity,
        "entry_budget_multiplier": ledger.entry_budget_multiplier,
        "net_proceeds": ledger.net_proceeds,
        "gross_exit_value": ledger.gross_exit_value,
        "sold_quantity": ledger.sold_quantity,
        "executions": [
            {
                "date": execution.date.isoformat(),
                "price": execution.price,
                "quantity": execution.quantity,
                "reason": execution.reason.value,
            }
            for execution in ledger.executions
        ],
    }


def _ledger_from_dict(data: dict) -> PositionLedger:
    return PositionLedger(
        entry_cost=float(data["entry_cost"]),
        original_quantity=int(data["original_quantity"]),
        entry_budget_multiplier=float(data["entry_budget_multiplier"]),
        net_proceeds=float(data.get("net_proceeds", 0)),
        gross_exit_value=float(data.get("gross_exit_value", 0)),
        sold_quantity=int(data.get("sold_quantity", 0)),
        executions=[
            ExitExecution(
                date=datetime.fromisoformat(item["date"]),
                price=float(item["price"]),
                quantity=int(item["quantity"]),
                reason=ExitReason(item["reason"]),
            )
            for item in data.get("executions", [])
        ],
    )


def _state_to_dict(state: Strategy2LiveState) -> dict:
    return {
        "positions": {
            ticker: {
                "name": managed.name,
                "position": _position_to_dict(managed.position),
                "ledger": _ledger_to_dict(managed.ledger),
            }
            for ticker, managed in state.positions.items()
        },
        "pending_entries": {
            ticker: {
                "ticker": pending.ticker,
                "name": pending.name,
                "signal_date": pending.signal_date.isoformat(),
                "score": pending.score,
                "relative_strength": pending.relative_strength,
                "volume_ratio": pending.volume_ratio,
            }
            for ticker, pending in state.pending_entries.items()
        },
        "entry_budget_multiplier": state.entry_budget_multiplier,
        "risk_control": {
            "stop_loss_streak_limit": state.risk_control.stop_loss_streak_limit,
            "cooldown_calendar_days": state.risk_control.cooldown_calendar_days,
            "consecutive_stop_losses": state.risk_control.consecutive_stop_losses,
            "cooldown_until": _datetime_to_text(state.risk_control.cooldown_until),
            "cooldown_periods": [
                {
                    "triggered_at": period.triggered_at.isoformat(),
                    "resume_at": period.resume_at.isoformat(),
                }
                for period in state.risk_control.cooldown_periods
            ],
        },
        "last_entry_run_date": state.last_entry_run_date,
        "last_close_run_date": state.last_close_run_date,
        "last_signal_date": state.last_signal_date,
        "last_buy_dates": state.last_buy_dates,
        "halted_reason": state.halted_reason,
        "manual_review_required": state.manual_review_required,
    }


def _state_from_dict(data: dict) -> Strategy2LiveState:
    risk_data = data.get("risk_control", {})
    risk_control = Strategy2RiskControl(
        stop_loss_streak_limit=int(risk_data.get("stop_loss_streak_limit", 3)),
        cooldown_calendar_days=int(risk_data.get("cooldown_calendar_days", 7)),
        consecutive_stop_losses=int(risk_data.get("consecutive_stop_losses", 0)),
        cooldown_until=_datetime_from_text(risk_data.get("cooldown_until")),
        cooldown_periods=[
            CooldownPeriod(
                triggered_at=datetime.fromisoformat(item["triggered_at"]),
                resume_at=datetime.fromisoformat(item["resume_at"]),
            )
            for item in risk_data.get("cooldown_periods", [])
        ],
    )
    return Strategy2LiveState(
        positions={
            ticker: LiveManagedPosition(
                name=item["name"],
                position=_position_from_dict(item["position"]),
                ledger=_ledger_from_dict(item["ledger"]),
            )
            for ticker, item in data.get("positions", {}).items()
        },
        pending_entries={
            ticker: LivePendingEntry(
                ticker=item["ticker"],
                name=item.get("name", ""),
                signal_date=datetime.fromisoformat(item["signal_date"]),
                score=float(item["score"]),
                relative_strength=float(item["relative_strength"]),
                volume_ratio=float(item["volume_ratio"]),
            )
            for ticker, item in data.get("pending_entries", {}).items()
        },
        entry_budget_multiplier=float(data.get("entry_budget_multiplier", 1.0)),
        risk_control=risk_control,
        last_entry_run_date=data.get("last_entry_run_date"),
        last_close_run_date=data.get("last_close_run_date"),
        last_signal_date=data.get("last_signal_date"),
        last_buy_dates={
            str(ticker): str(date_value)
            for ticker, date_value in data.get("last_buy_dates", {}).items()
        },
        halted_reason=data.get("halted_reason", ""),
        manual_review_required=bool(data.get("manual_review_required", False)),
    )
