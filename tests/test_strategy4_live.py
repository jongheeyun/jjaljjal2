"""Unit tests for Strategy 4 LS live executor, safety guards, and menu wiring."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pandas as pd
import pytest

import main as app_main
from quant.strategy4 import Strategy4, Strategy4Config, Strategy4ExitReason
from quant.strategy4_live import (
    LiveStrategy4Position,
    Strategy4LiveConfig,
    Strategy4LiveError,
    Strategy4LiveExecutor,
    Strategy4OrderUncertain,
)
from quant.strategy4_trade_report import Strategy4TradeReporter


class FakeBroker:
    """In-memory mock LS Securities broker for zero-network live tests."""

    def __init__(
        self,
        cash: float = 40_000_000.0,
        holdings: dict | None = None,
        quotes: dict | None = None,
    ):
        self.cash = cash
        self.holdings = dict(holdings or {})
        self.quotes = dict(quotes or {})
        self.orders = []
        self.holding_responses = []
        self.next_order_response = None
        self.order_exception = None

    def get_holding_stocks(self):
        if self.holding_responses:
            return self.holding_responses.pop(0)
        return {ticker: dict(info) for ticker, info in self.holdings.items()}

    def get_account_balance(self):
        bal_eval = sum(
            float(h.get("evaluation_amount", h["quantity"] * h["price"]))
            for h in self.holdings.values()
        )
        return {
            "ord_able_amount": self.cash,
            "bal_eval_amount": bal_eval,
        }

    def get_current_stock_data(self, ticker: str):
        return dict(self.quotes.get(ticker, {}))

    def order_stock_sync(
        self,
        ticker: str,
        name: str,
        price: int,
        quantity: int,
        bns_tp_code: str,
        ordprc_ptn_code: str,
        paper_trading: bool = False,
        max_wait_seconds: float = 60.0,
    ):
        self.orders.append(
            {
                "ticker": ticker,
                "name": name,
                "quantity": quantity,
                "side": bns_tp_code,
                "ordprc_ptn_code": ordprc_ptn_code,
                "paper_trading": paper_trading,
                "max_wait_seconds": max_wait_seconds,
            }
        )
        if self.order_exception is not None:
            raise self.order_exception
        if self.next_order_response is not None:
            resp = self.next_order_response
            self.next_order_response = None
            return resp

        quote_price = float(self.quotes[ticker]["price"])
        if bns_tp_code == "2":  # Buy
            self.cash -= quote_price * quantity
            self.holdings[ticker] = {
                "name": name,
                "quantity": quantity,
                "sellable_quantity": quantity,
                "price": quote_price,
                "evaluation_amount": quote_price * quantity,
            }
        elif bns_tp_code == "1":  # Sell
            self.cash += quote_price * quantity
            existing = self.holdings[ticker]
            remaining = existing["quantity"] - quantity
            if remaining <= 0:
                del self.holdings[ticker]
            else:
                existing["quantity"] = remaining
                existing["sellable_quantity"] = remaining
                existing["evaluation_amount"] = remaining * quote_price
        return {
            "ord_no": f"ORD{len(self.orders):04d}",
            "cheqty": quantity,
            "ordrem": 0,
            "cheprice": quote_price,
            "timed_out": False,
        }


def _make_histories(slopes: dict[str, float], periods: int = 150):
    dates = pd.bdate_range("2024-01-02", periods=periods)
    histories = {}
    for ticker, slope in slopes.items():
        closes = 50_000.0 * np.exp(np.arange(periods) * slope)
        histories[ticker] = pd.DataFrame(
            {
                "open": closes,
                "high": closes * 1.01,
                "low": closes * 0.99,
                "close": closes,
                "volume": np.full(periods, 200_000.0),
                "value": np.full(periods, 15_000_000_000.0),
            },
            index=dates,
        )
    bull_bench = pd.DataFrame(
        {"close": np.linspace(2500.0, 2900.0, periods)}, index=dates
    )
    bear_bench = pd.DataFrame(
        {"close": np.linspace(2900.0, 2400.0, periods)}, index=dates
    )
    return histories, bull_bench, bear_bench


def _build_executor(tmp_path: Path, broker: FakeBroker, buy_enabled: bool = True, callback=None):
    return Strategy4LiveExecutor(
        broker=broker,
        strategy=Strategy4(Strategy4Config()),
        live_config=Strategy4LiveConfig(
            state_path=tmp_path / "strategy4_live_state.json",
            buy_enabled=buy_enabled,
        ),
        reporter=Strategy4TradeReporter(
            output_dir=tmp_path / "reports",
            ledger_path=tmp_path / "completed_trades.csv",
        ),
        trade_event_callback=callback,
    )


def test_rebalance_buys_allowed_units_and_respects_other_strategy_ownership(tmp_path: Path):
    histories, bull_bench, _ = _make_histories(
        {"005930": 0.0045, "000660": 0.0040, "035420": 0.0035, "051910": 0.0030}
    )
    # 005930 is already owned by Strategy 2 / manual holding -> Strategy 4 MUST skip it!
    broker = FakeBroker(
        cash=32_000_000.0,
        holdings={
            "005930": {
                "name": "삼성전자",
                "quantity": 100,
                "sellable_quantity": 100,
                "price": 80_000.0,
                "evaluation_amount": 8_000_000.0,
            }
        },
        quotes={
            "005930": {"price": 80_000.0, "name": "삼성전자"},
            "000660": {"price": 100_000.0, "name": "SK하이닉스"},
            "035420": {"price": 200_000.0, "name": "NAVER"},
            "051910": {"price": 250_000.0, "name": "LG화학"},
        },
    )
    executor = _build_executor(tmp_path, broker)
    names = {
        "005930": "삼성전자",
        "000660": "SK하이닉스",
        "035420": "NAVER",
        "051910": "LG화학",
    }

    # Bull market (2) + initial perf_units (1) = 3 units allowed
    msgs = executor.execute_rebalance(
        histories, bull_bench, names, at=datetime(2026, 3, 2, 9, 5)
    )
    assert len(msgs) == 3
    assert set(executor.state.positions.keys()) == {"000660", "035420", "051910"}
    # Strategy 2 / manual position 005930 is untouched!
    assert broker.holdings["005930"]["quantity"] == 100
    assert "005930" not in executor.state.positions

    # Same-day re-run is idempotent (no duplicate buys)
    before_orders = len(broker.orders)
    assert executor.execute_rebalance(
        histories, bull_bench, names, at=datetime(2026, 3, 2, 10, 0)
    ) == []
    assert len(broker.orders) == before_orders

    # Reload from disk preserves positions and unit state
    reloaded = _build_executor(tmp_path, broker)
    assert set(reloaded.state.positions.keys()) == {"000660", "035420", "051910"}
    assert reloaded.state.unit_manager.perf_units == 1


def test_rebalance_cadence_trim_on_bear_and_perf_unit_update(tmp_path: Path):
    histories, bull_bench, bear_bench = _make_histories(
        {"A": 0.0045, "B": 0.0038, "C": 0.0030}
    )
    broker = FakeBroker(
        cash=40_000_000.0,
        quotes={
            "A": {"price": 100_000.0, "name": "종목A"},
            "B": {"price": 100_000.0, "name": "종목B"},
            "C": {"price": 100_000.0, "name": "종목C"},
        },
    )
    executor = _build_executor(tmp_path, broker)
    names = {"A": "종목A", "B": "종목B", "C": "종목C"}

    # Day 0 (Mon): initial rebalance buys A, B, C (allowed=3)
    executor.execute_rebalance(histories, bull_bench, names, at=datetime(2026, 3, 2, 9, 5))
    assert set(executor.state.positions) == {"A", "B", "C"}

    # Days 1..4 (Tue..Fri): not due yet -> returns []
    for day in (3, 4, 5, 6):
        assert executor.execute_rebalance(
            histories, bear_bench, names, at=datetime(2026, 3, day, 9, 5)
        ) == []
    assert executor.state.sessions_since_rebalance == 4

    # Day 5 (next Mon, Mar 9): 5 trading sessions elapsed -> rebalance due!
    # KOSPI now bearish (1 market unit) + perf_units=1 -> allowed=2 -> trims weakest C!
    # Suppose C dropped slightly (loss -> perf_units stays at min 1)
    broker.quotes["C"]["price"] = 95_000.0
    msgs = executor.execute_rebalance(
        histories, bear_bench, names, at=datetime(2026, 3, 9, 9, 5)
    )
    assert len(msgs) == 1
    assert "허용 유닛 축소" in msgs[0]
    assert set(executor.state.positions) == {"A", "B"}
    assert executor.state.unit_manager.perf_units == 1
    assert (tmp_path / "completed_trades.csv").exists()


def test_restart_after_rate_change_keeps_original_stop_boundary(tmp_path):
    broker = FakeBroker(
        holdings={"A": {"quantity": 10, "sellable_quantity": 10, "price": 1000}},
        quotes={"A": {"price": 931}},
    )
    executor = _build_executor(tmp_path, broker)
    original = Strategy4(Strategy4Config(stop_loss_pct=0.07))
    position = original.open_position("A", datetime(2026, 2, 27), 1000, 10)
    position.stop_price = 1000 * (1 - 0.07)  # 기존 산식으로 저장된 7% 손절가
    executor.state.positions["A"] = LiveStrategy4Position("종목A", position, 10_000)
    executor.store.save(executor.state)

    # 새 매수에는 8%를 적용해도 기존 종목은 7% 기준을 유지한다.
    restarted = _build_executor(tmp_path, broker)
    assert restarted.strategy.config.stop_loss_pct == 0.08
    assert restarted.state.positions["A"].position.stop_price == 930
    restarted.store.save(restarted.state)
    restarted = _build_executor(tmp_path, broker)
    restarted.monitor_active_stops(datetime(2026, 3, 2, 10))
    assert broker.orders == []
    broker.quotes["A"]["price"] = 930
    restarted.monitor_active_stops(datetime(2026, 3, 2, 11))
    assert [(o["ticker"], o["side"], o["quantity"]) for o in broker.orders] == [("A", "1", 10)]


def test_restored_stop_is_exact_and_preserves_other_saved_rates(tmp_path):
    broker = FakeBroker(
        holdings={"A": {"quantity": 10, "sellable_quantity": 10, "price": 1015}},
        quotes={"A": {"price": 933.8000000000001}},
    )
    executor = _build_executor(tmp_path, broker)
    at = datetime(2026, 3, 2, 10)
    position = executor.strategy.open_position("A", datetime(2026, 2, 27), 1015, 10)
    executor.state.positions["A"] = LiveStrategy4Position("종목A", position, 10_150)
    position.stop_price = 950
    executor.store.save(executor.state)
    assert executor.store.load().positions["A"].position.stop_price == 950
    position.stop_price = 1015 * (1 - 0.08)
    executor.store.save(executor.state)
    restarted = _build_executor(tmp_path, broker)
    assert restarted.state.positions["A"].position.stop_price == 933.8
    broker.quotes["A"]["price"] = float("inf")
    restarted.monitor_active_stops(at)
    assert restarted.state.positions["A"].position.highest_price == 1015
    broker.quotes["A"]["price"] = 933.8000000000001
    restarted.monitor_active_stops(at)
    assert broker.orders == []
    broker.quotes["A"]["price"] = 933.8
    restarted.monitor_active_stops(at)
    assert [(o["ticker"], o["side"], o["quantity"]) for o in broker.orders] == [("A", "1", 10)]


@pytest.mark.parametrize("sale_price", [92_000.0, 91_500.0])
def test_intraday_stop_loss_triggers_at_minus_8_pct_and_updates_units(tmp_path: Path, sale_price):
    histories, bull_bench, _ = _make_histories({"A": 0.0045})
    broker = FakeBroker(
        cash=40_000_000.0,
        holdings={
            "MANUAL": {
                "name": "수동종목",
                "quantity": 50,
                "sellable_quantity": 50,
                "price": 10_000.0,
                "evaluation_amount": 500_000.0,
            }
        },
        quotes={
            "A": {"price": 100_000.0, "name": "종목A"},
            "MANUAL": {"price": 5_000.0, "name": "수동종목"},  # -50%, MUST NOT BE SOLD!
        },
    )
    executor = _build_executor(tmp_path, broker)
    executor.state.unit_manager.perf_units = 2  # start with 2 perf units
    executor.store.save(executor.state)

    executor.execute_rebalance(
        histories, bull_bench, {"A": "종목A"}, at=datetime(2026, 3, 2, 9, 5)
    )
    assert "A" in executor.state.positions

    # One won above the stop must not trigger a sale.
    broker.quotes["A"]["price"] = 92_001.0
    assert executor.monitor_active_stops(at=datetime(2026, 3, 2, 10, 0)) == []
    assert "A" in executor.state.positions

    broker.quotes["A"]["price"] = sale_price
    msgs = executor.monitor_active_stops(at=datetime(2026, 3, 2, 10, 30))
    assert len(msgs) == 1
    assert "하드 손절(-8%)" in msgs[0]
    assert "A" not in executor.state.positions
    assert executor.state.unit_manager.perf_units == 1  # decremented on loss
    # Manual holding was NEVER touched
    assert broker.holdings["MANUAL"]["quantity"] == 50


def test_uncertain_order_halts_without_retry_and_persists_manual_review(tmp_path: Path):
    histories, bull_bench, _ = _make_histories({"A": 0.0045})
    broker = FakeBroker(
        cash=40_000_000.0,
        quotes={"A": {"price": 100_000.0, "name": "종목A"}},
    )
    broker.next_order_response = {
        "ord_no": "ORD9999",
        "cheqty": 0,
        "ordrem": 80,
        "cheprice": 0,
        "timed_out": True,
    }
    executor = _build_executor(tmp_path, broker)

    with pytest.raises(Strategy4OrderUncertain):
        executor.execute_rebalance(
            histories, bull_bench, {"A": "종목A"}, at=datetime(2026, 3, 2, 9, 5)
        )

    # Exactly ONE order attempt — zero auto-retries!
    assert len(broker.orders) == 1
    assert executor.state.manual_review_required is True

    # Reloading from disk still refuses to trade automatically
    reloaded = _build_executor(tmp_path, broker)
    with pytest.raises(Strategy4LiveError, match="체결 상태가 불확실"):
        reloaded.reconcile_account(retry_delay_seconds=0.0)


def test_reconcile_never_treats_none_as_empty_account(tmp_path: Path):
    broker = FakeBroker()
    broker.holding_responses = [None, None, None]
    executor = _build_executor(tmp_path, broker)

    with pytest.raises(Strategy4LiveError, match="잔고 조회 실패"):
        executor.reconcile_account(max_attempts=3, retry_delay_seconds=0.0)


def test_telegram_callback_failure_does_not_rollback_filled_order(tmp_path: Path):
    histories, bull_bench, _ = _make_histories({"A": 0.0045})
    broker = FakeBroker(
        cash=40_000_000.0,
        quotes={"A": {"price": 100_000.0, "name": "종목A"}},
    )

    def broken_telegram(_msg: str):
        raise RuntimeError("telegram outage")

    executor = _build_executor(tmp_path, broker, callback=broken_telegram)
    msgs = executor.execute_rebalance(
        histories, bull_bench, {"A": "종목A"}, at=datetime(2026, 3, 2, 9, 5)
    )
    assert "A" in executor.state.positions
    assert len(msgs) == 1  # fallback captured message instead of raising


def test_menu_16_and_17_dispatch_and_live_confirmation(monkeypatch):
    called_backtest = []
    monkeypatch.setattr(
        app_main,
        "execute_strategy4_backtesting",
        lambda start, end: called_backtest.append((start, end)),
    )

    inputs_16 = iter(["20250101", "20251231"])

    async def fake_input_16(_prompt: str) -> str:
        return next(inputs_16)

    asyncio.run(app_main._execute_menu_choice("16", fake_input_16))
    assert called_backtest == [("20250101", "20251231")]

    # Menu 17 without exact "LIVE" must NOT instantiate JjalJjalE or run live
    live_runs = []

    class DummyApp:
        async def execute_strategy4_live(self):
            live_runs.append(True)

    monkeypatch.setattr(app_main, "JjalJjalE", DummyApp)

    async def fake_cancel(_prompt: str) -> str:
        return "yes"

    asyncio.run(app_main._execute_menu_choice("17", fake_cancel))
    assert live_runs == []

    async def fake_confirm(_prompt: str) -> str:
        return "LIVE"

    asyncio.run(app_main._execute_menu_choice("17", fake_confirm))
    assert live_runs == [True]


def test_live_max_investment_amount_and_max_positions_cap(tmp_path: Path):
    histories, bull_bench, _ = _make_histories(
        {"A": 0.0045, "B": 0.0040, "C": 0.0035, "D": 0.0030}
    )
    # Account has 50M cash, but Strategy 4 is capped to 2M total (1M x 2 stocks)
    broker = FakeBroker(
        cash=50_000_000.0,
        quotes={
            "A": {"price": 50_000.0, "name": "종목A"},
            "B": {"price": 50_000.0, "name": "종목B"},
            "C": {"price": 50_000.0, "name": "종목C"},
            "D": {"price": 50_000.0, "name": "종목D"},
        },
    )
    executor = Strategy4LiveExecutor(
        broker=broker,
        strategy=Strategy4(Strategy4Config(unit_pct=0.50, max_positions=2)),
        live_config=Strategy4LiveConfig(
            state_path=tmp_path / "state.json",
            max_investment_amount=2_000_000.0,
        ),
        reporter=Strategy4TradeReporter(
            output_dir=tmp_path / "reports",
            ledger_path=tmp_path / "trades.csv",
        ),
    )

    summary = executor.status_summary(datetime(2026, 3, 2, 9, 0))
    assert "최대 2종목" in summary
    assert "2,000,000원" in summary

    msgs = executor.execute_rebalance(
        histories,
        bull_bench,
        {"A": "종목A", "B": "종목B", "C": "종목C", "D": "종목D"},
        at=datetime(2026, 3, 2, 9, 5),
    )
    assert len(msgs) == 2
    assert set(executor.state.positions.keys()) == {"A", "B"}
    for managed in executor.state.positions.values():
        assert managed.entry_cost <= 1_000_000.0
    total_cost = sum(m.entry_cost for m in executor.state.positions.values())
    assert total_cost <= 2_000_000.0

    # Restart with updated max_positions=3 keeps persisted perf_units and updates limit
    reloaded = Strategy4LiveExecutor(
        broker=broker,
        strategy=Strategy4(Strategy4Config(unit_pct=0.20, max_positions=3)),
        live_config=Strategy4LiveConfig(
            state_path=tmp_path / "state.json",
            max_investment_amount=10_000_000.0,
        ),
    )
    assert reloaded.state.unit_manager.max_positions == 3
    assert reloaded.state.unit_manager.allowed_units(True) == 3
