from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import pytest
import pandas as pd

from quant.strategy2 import EntryDecision, Strategy2
from quant.strategy2_backtesting import PositionLedger
from quant.strategy2_live import (
    LiveManagedPosition,
    LivePendingEntry,
    Strategy2LiveConfig,
    Strategy2LiveError,
    Strategy2LiveExecutor,
    Strategy2LiveState,
    Strategy2LiveStateStore,
    Strategy2OrderUncertain,
)
from quant.strategy2_position import ExitReason
from quant.strategy2_trade_report import Strategy2TradeReporter
from sys_trading.ls_security_openapi import LSSecurityOpenAPI


class FakeBroker:
    def __init__(self):
        self.holdings = {
            "OTHER": {
                "quantity": 3,
                "sellable_quantity": 3,
                "current_price": 50_000,
            }
        }
        self.prices = {"AAA": 10_000}
        self.orders = []

    def get_holding_stocks(self):
        return self.holdings

    def get_account_balance(self):
        return {"ord_able_amount": 40_000_000, "bal_eval_amount": 0}

    def get_current_stock_data(self, ticker):
        return {"price": self.prices[ticker], "volume": 1000}

    def order_stock_sync(self, **kwargs):
        ticker = kwargs["ticker"]
        quantity = kwargs["quantity"]
        side = kwargs["bns_tp_code"]
        self.orders.append((ticker, side, quantity))
        if side == "2":
            self.holdings[ticker] = {
                "quantity": quantity,
                "sellable_quantity": quantity,
                "current_price": self.prices[ticker],
            }
        else:
            remaining = self.holdings[ticker]["quantity"] - quantity
            if remaining:
                self.holdings[ticker]["quantity"] = remaining
                self.holdings[ticker]["sellable_quantity"] = remaining
            else:
                del self.holdings[ticker]
        return {
            "ord_no": str(len(self.orders)),
            "cheqty": quantity,
            "ordrem": 0,
            "cheprice": self.prices[ticker],
        }


def make_executor(tmp_path, broker=None, trade_event_callback=None, buy_enabled=True):
    broker = broker or FakeBroker()
    reporter = Strategy2TradeReporter(
        output_dir=tmp_path / "reports",
        ledger_path=tmp_path / "trades.csv",
    )
    executor = Strategy2LiveExecutor(
        broker,
        live_config=Strategy2LiveConfig(
            state_path=tmp_path / "state.json",
            order_wait_seconds=1,
            buy_enabled=buy_enabled,
        ),
        reporter=reporter,
        trade_event_callback=trade_event_callback,
    )
    return executor, broker, reporter


def test_live_state_round_trip_preserves_position_and_risk_control(tmp_path):
    strategy = Strategy2()
    entry_date = datetime(2026, 8, 20, 9, 5)
    position = strategy.open_position("AAA", entry_date, 10_000, 10)
    position.mark_breakeven(entry_date + timedelta(days=1))
    state = Strategy2LiveState(
        positions={
            "AAA": LiveManagedPosition(
                "테스트",
                position,
                PositionLedger(100_015, 10, 1.0),
            )
        }
    )
    for offset in range(3):
        state.risk_control.record_completed_exit(
            ExitReason.INITIAL_STOP,
            entry_date + timedelta(days=offset),
        )

    store = Strategy2LiveStateStore(tmp_path / "state.json")
    store.save(state)
    restored = store.load()

    assert restored.positions["AAA"].name == "테스트"
    assert restored.positions["AAA"].position.breakeven_reached is True
    assert restored.risk_control.cooldown_until == entry_date + timedelta(days=9)


def test_prior_signal_is_bought_and_unrelated_account_holding_is_ignored(tmp_path):
    executor, broker, _ = make_executor(tmp_path)
    signal_date = datetime(2026, 8, 20, 15, 31)
    executor.state.pending_entries["AAA"] = LivePendingEntry(
        "AAA", "테스트", signal_date, 120.0, 1.2, 2.0
    )
    executor.store.save(executor.state)

    messages = executor.execute_pending_entries(datetime(2026, 8, 21, 9, 5))

    assert broker.orders == [("AAA", "2", 571)]
    assert executor.state.positions["AAA"].position.quantity == 571
    assert "OTHER" in broker.holdings
    assert len(messages) == 1


def test_quantity_mismatch_halts_before_submitting_an_order(tmp_path):
    executor, broker, _ = make_executor(tmp_path)
    position = Strategy2().open_position(
        "AAA", datetime(2026, 8, 20, 9, 5), 10_000, 10
    )
    executor.state.positions["AAA"] = LiveManagedPosition(
        "테스트", position, PositionLedger(100_015, 10, 1.0)
    )
    broker.holdings["AAA"] = {
        "quantity": 9,
        "sellable_quantity": 9,
        "current_price": 9_500,
    }

    with pytest.raises(Strategy2LiveError, match="수량 불일치"):
        executor.reconcile_account(max_attempts=1)

    assert broker.orders == []
    assert "수량 불일치" in executor.state.halted_reason


def test_account_reconciliation_retries_until_new_fill_appears(tmp_path):
    executor, broker, _ = make_executor(tmp_path)
    position = Strategy2().open_position(
        "008930", datetime(2026, 8, 24, 14, 50), 57_100, 15
    )
    executor.state.positions["008930"] = LiveManagedPosition(
        "한미사이언스",
        position,
        PositionLedger(856_628, 15, 1.0),
    )
    executor.state.halted_reason = "008930(한미사이언스) 계좌 잔고 없음"
    responses = iter(
        [
            {},
            None,
            {
                "008930": {
                    "quantity": 15,
                    "sellable_quantity": 15,
                }
            },
        ]
    )
    broker.get_holding_stocks = lambda: next(responses)
    sleeps = []

    holdings = executor.reconcile_account(sleep_func=sleeps.append)

    assert holdings["008930"]["quantity"] == 15
    assert sleeps == [1.0, 1.0]
    assert executor.state.halted_reason == ""


def test_account_lookup_failure_is_not_treated_as_empty_account(tmp_path):
    executor, broker, _ = make_executor(tmp_path)
    position = Strategy2().open_position(
        "008930", datetime(2026, 8, 24, 14, 50), 57_100, 15
    )
    executor.state.positions["008930"] = LiveManagedPosition(
        "한미사이언스",
        position,
        PositionLedger(856_628, 15, 1.0),
    )
    broker.get_holding_stocks = lambda: None

    with pytest.raises(Strategy2LiveError, match="LS 계좌 잔고 조회 실패"):
        executor.reconcile_account(
            max_attempts=1,
            sleep_func=lambda _seconds: None,
        )

    assert "계좌 잔고 없음" not in executor.state.halted_reason


def test_ls_holding_lookup_uses_execution_balance_and_normalizes_ticker():
    api = LSSecurityOpenAPI.__new__(LSSecurityOpenAPI)
    api.config = {"base_url": "https://example.invalid"}
    api.token_info = {"access_token": "test"}
    api.logger = Mock()
    response = Mock(status_code=200)
    response.json.return_value = {
        "rsp_cd": "00000",
        "t0424OutBlock1": [
            {
                "expcode": "A008930",
                "hname": "한미사이언스",
                "marketgb": "1",
                "pamt": 57_100,
                "janqty": 15,
                "mdposqt": 15,
                "price": 57_100,
                "appamt": 856_500,
                "sunikrt": "0.00",
            }
        ],
    }

    with patch(
        "sys_trading.ls_security_openapi.requests.post",
        return_value=response,
    ) as post:
        holdings = api.get_holding_stocks()

    request = post.call_args.kwargs
    assert request["json"]["t0424InBlock"] == {
        "prcgb": "1",
        "chegb": "2",
        "dangb": "0",
        "charge": "0",
        "cts_expcode": "",
    }
    assert holdings["008930"]["quantity"] == 15


@pytest.mark.parametrize("at_close", [False, True])
def test_restored_initial_stop_at_exact_seven_percent(tmp_path, at_close):
    executor, broker, _ = make_executor(tmp_path, buy_enabled=False)
    at = datetime(2026, 10, 6, 15)
    position = executor.strategy.open_position("AAA", at - timedelta(days=1), 1_000, 10)
    position.initial_stop_price = 1_000 * (1 - 0.07)  # 이전 버전의 저장값
    position.two_r_target_price = 1_000 * (1 + 0.14)
    executor.state.positions["AAA"] = LiveManagedPosition(
        "테스트", position, PositionLedger(10_000, 10, 1.0)
    )
    executor.store.save(executor.state)
    broker.holdings["AAA"] = {"quantity": 10, "sellable_quantity": 10}
    restarted, _, _ = make_executor(tmp_path, broker, buy_enabled=False)
    restored = restarted.state.positions["AAA"].position
    assert restored.initial_stop_price == 930
    assert restored.two_r_target_price == 1140
    broker.prices["AAA"] = 931
    restarted.monitor_active_stops(at - timedelta(minutes=1))
    assert broker.orders == []
    broker.prices["AAA"] = 930
    if at_close:
        restarted.manage_positions_at_close({}, at)
    else:
        restarted.monitor_active_stops(at)
    assert broker.orders == [("AAA", "1", 10)]
    assert "OTHER" in broker.holdings


def test_restart_preserves_distinct_saved_stop_and_two_r(tmp_path):
    executor, _, _ = make_executor(tmp_path)
    position = executor.strategy.open_position("AAA", datetime(2026, 1, 1), 1_000, 10)
    position.initial_stop_price = 950
    position.two_r_target_price = 1100
    executor.state.positions["AAA"] = LiveManagedPosition(
        "테스트", position, PositionLedger(10_000, 10, 1.0)
    )
    executor.store.save(executor.state)
    restored = executor.store.load().positions["AAA"].position
    assert restored.initial_stop_price == 950
    assert restored.two_r_target_price == 1100


def test_initial_stop_sells_only_managed_position_and_records_trade(tmp_path):
    executor, broker, reporter = make_executor(tmp_path)
    signal_date = datetime(2026, 8, 20, 15, 31)
    executor.state.pending_entries["AAA"] = LivePendingEntry(
        "AAA", "테스트", signal_date, 120.0, 1.2, 2.0
    )
    executor.store.save(executor.state)
    executor.execute_pending_entries(datetime(2026, 8, 21, 9, 5))
    broker.prices["AAA"] = 9_000

    messages = executor.monitor_active_stops(datetime(2026, 8, 21, 10, 0))

    assert broker.orders[-1] == ("AAA", "1", 571)
    assert "AAA" not in executor.state.positions
    assert "OTHER" in broker.holdings
    assert reporter.ledger_path.exists()
    assert "거래 수익률" in messages[0]
    assert executor.state.entry_budget_multiplier == 0.5


def test_ls_fill_lookup_selects_the_requested_order_number():
    api = LSSecurityOpenAPI.__new__(LSSecurityOpenAPI)
    api.config = {"base_url": "https://example.invalid"}
    api.token_info = {"access_token": "test"}
    api.logger = Mock()
    response = Mock(status_code=200)
    response.json.return_value = {
        "t0425OutBlock1": [
            {
                "ordno": 111,
                "ordtime": "090001",
                "cheprice": 1_000,
                "cheqty": 1,
                "ordrem": 0,
                "status": "체결",
                "price1": 1_000,
                "ordgb": "시장가",
            },
            {
                "ordno": 222,
                "ordtime": "090002",
                "cheprice": 2_000,
                "cheqty": 7,
                "ordrem": 0,
                "status": "체결",
                "price1": 2_000,
                "ordgb": "시장가",
            },
        ]
    }

    with patch("sys_trading.ls_security_openapi.requests.post", return_value=response):
        status = api.check_order_status("AAA", "0", "2", "1", "222")

    assert status["ord_no"] == "222"
    assert status["cheqty"] == 7
    assert status["cheprice"] == 2_000


@pytest.mark.parametrize("buy_enabled", [True, False])
def test_daily_ma10_reduction_is_executed_only_once(tmp_path, buy_enabled):
    executor, broker, _ = make_executor(tmp_path, buy_enabled=buy_enabled)
    entry_date = datetime(2026, 5, 1, 9, 5)
    position = Strategy2().open_position("AAA", entry_date, 10_000, 10)
    position.mark_winner(datetime(2026, 6, 1, 15, 0))
    executor.state.positions["AAA"] = LiveManagedPosition(
        "테스트",
        position,
        PositionLedger(100_015, 10, 1.0),
    )
    broker.holdings["AAA"] = {
        "quantity": 10,
        "sellable_quantity": 10,
        "current_price": 12_000,
    }
    broker.prices["AAA"] = 12_000
    dates = pd.date_range("2026-05-20", periods=59, freq="B")
    closes = [8_000.0] * 40 + [10_000.0] * 10 + [13_000.0] * 9
    history = pd.DataFrame({"close": closes}, index=dates)

    first_date = datetime(2026, 8, 12, 15, 0)
    first_messages = executor.manage_positions_at_close(
        {"AAA": history}, first_date
    )
    second_messages = executor.manage_positions_at_close(
        {"AAA": history}, first_date + timedelta(days=1)
    )

    assert broker.orders == [("AAA", "1", 2)]
    assert executor.state.positions["AAA"].position.quantity == 8
    assert executor.state.positions["AAA"].position.daily_ma10_reduction_done is True
    assert len(first_messages) == 1
    assert second_messages == []


def test_broker_exception_after_order_attempt_requires_manual_review(tmp_path):
    class UncertainBroker(FakeBroker):
        def order_stock_sync(self, **kwargs):
            raise TimeoutError("체결조회 실패")

    executor, _, _ = make_executor(tmp_path, UncertainBroker())
    executor.state.pending_entries["AAA"] = LivePendingEntry(
        "AAA",
        "테스트",
        datetime(2026, 8, 20, 15, 31),
        120.0,
        1.2,
        2.0,
    )

    with pytest.raises(Strategy2OrderUncertain, match="체결조회 실패"):
        executor.execute_pending_entries(datetime(2026, 8, 21, 9, 5))

    restored = executor.store.load()
    assert restored.manual_review_required is True
    assert "체결조회 실패" in restored.halted_reason


def test_intraday_scan_uses_current_quote_waits_three_seconds_and_avoids_rebuy(
    tmp_path,
):
    class CurrentQuoteStrategy(Strategy2):
        def __init__(self):
            super().__init__()
            self.seen_closes = []

        def evaluate_entry(self, stock_history, benchmark_history):
            self.seen_closes.append(float(stock_history["close"].iloc[-1]))
            return EntryDecision(True, score=1.0)

    broker = FakeBroker()
    broker.prices.update({"AAA": 10_000, "BBB": 20_000})
    strategy = CurrentQuoteStrategy()
    executor = Strategy2LiveExecutor(
        broker,
        strategy=strategy,
        live_config=Strategy2LiveConfig(
            state_path=tmp_path / "state.json",
            order_wait_seconds=1,
            buy_enabled=True,
        ),
        reporter=Strategy2TradeReporter(
            output_dir=tmp_path / "reports",
            ledger_path=tmp_path / "trades.csv",
        ),
    )
    completed_session = pd.Timestamp("2026-08-20")
    histories = {
        ticker: pd.DataFrame(
            {
                "close": [9_000.0],
                "open": [9_000.0],
                "high": [9_000.0],
                "low": [9_000.0],
                "volume": [100.0],
                "value": [1_000_000_000.0],
            },
            index=[completed_session],
        )
        for ticker in ("AAA", "BBB")
    }
    benchmark = pd.DataFrame(
        {"close": [3_000.0]}, index=[completed_session]
    )
    sleeps = []
    scan_time = datetime(2026, 8, 21, 11, 0)

    executor.scan_intraday_entries(
        [("AAA", "에이"), ("BBB", "비비")],
        histories,
        benchmark,
        scan_time,
        pause_seconds=3,
        sleep_func=sleeps.append,
        now_func=lambda: scan_time,
        stop_at=scan_time.replace(hour=15),
    )

    assert strategy.seen_closes == [10_000, 20_000]
    assert [order[:2] for order in broker.orders] == [("AAA", "2"), ("BBB", "2")]
    assert sleeps == [3, 3]

    # Even after a same-day manual/state removal, the ticker must not be bought
    # again during the next KOSPI 200 turn.
    del executor.state.positions["AAA"]
    del broker.holdings["AAA"]
    executor.scan_intraday_entries(
        [("AAA", "에이")],
        histories,
        benchmark,
        scan_time,
        pause_seconds=3,
        sleep_func=sleeps.append,
        now_func=lambda: scan_time,
        stop_at=scan_time.replace(hour=15),
    )
    assert [order[0] for order in broker.orders].count("AAA") == 1
    assert sleeps == [3, 3, 3]


@pytest.mark.parametrize("at_close", [False, True])
@pytest.mark.parametrize("price", [float("inf"), float("nan"), True, None])
def test_invalid_quote_cannot_change_stop_or_sell(tmp_path, at_close, price):
    executor, broker, _ = make_executor(tmp_path, buy_enabled=False)
    at = datetime(2026, 8, 21, 15)
    position = executor.strategy.open_position("AAA", at - timedelta(days=1), 1_000, 10)
    executor.state.positions["AAA"] = LiveManagedPosition(
        "테스트", position, PositionLedger(10_000, 10, 1.0)
    )
    broker.holdings["AAA"] = {"quantity": 10, "sellable_quantity": 10}
    broker.prices["AAA"] = price
    if at_close:
        executor.manage_positions_at_close({}, at)
    else:
        executor.monitor_active_stops(at)
    assert broker.orders == []
    assert not executor.state.positions["AAA"].position.breakeven_reached
    broker.prices["AAA"] = 999
    executor.monitor_active_stops(at + timedelta(minutes=1))
    assert broker.orders == []


def test_intraday_exit_turn_activates_2r_breakeven_then_sells_at_entry(tmp_path):
    executor, broker, _ = make_executor(tmp_path)
    entry_time = datetime(2026, 8, 20, 11, 0)
    position = Strategy2().open_position("AAA", entry_time, 10_000, 10)
    executor.state.positions["AAA"] = LiveManagedPosition(
        "테스트",
        position,
        PositionLedger(100_015, 10, 1.0),
    )
    broker.holdings["AAA"] = {
        "quantity": 10,
        "sellable_quantity": 10,
        "current_price": 11_400,
    }
    broker.prices["AAA"] = 11_400
    sleeps = []

    messages = executor.monitor_active_stops(
        datetime(2026, 8, 21, 11, 15),
        pause_seconds=3,
        sleep_func=sleeps.append,
    )

    assert executor.state.positions["AAA"].position.breakeven_reached is True
    assert any("2R 도달" in message for message in messages)
    assert broker.orders == []
    assert sleeps == [3]

    broker.prices["AAA"] = 10_000
    executor.monitor_active_stops(datetime(2026, 8, 21, 11, 30))
    assert broker.orders == [("AAA", "1", 10)]
    assert "AAA" not in executor.state.positions


def test_trade_callback_receives_buy_and_sell_details_without_deferred_duplicate(
    tmp_path,
):
    events = []
    executor, broker, _ = make_executor(
        tmp_path,
        trade_event_callback=events.append,
    )
    executor.state.pending_entries["AAA"] = LivePendingEntry(
        "AAA",
        "테스트",
        datetime(2026, 8, 20, 15, 31),
        120.0,
        1.2,
        2.0,
    )

    deferred_buy_messages = executor.execute_pending_entries(
        datetime(2026, 8, 21, 9, 5)
    )

    assert deferred_buy_messages == []
    assert len(events) == 1
    assert "[전략2 매수 체결]" in events[0]
    assert "테스트 (AAA)" in events[0]
    assert "초기 손절(-1R)" in events[0]
    assert "적용 예산배율" in events[0]

    broker.prices["AAA"] = 9_000
    deferred_sell_messages = executor.monitor_active_stops(
        datetime(2026, 8, 21, 11, 0)
    )

    assert deferred_sell_messages == []
    assert len(events) == 2
    assert "[전략2 매도 체결]" in events[1]
    assert "초기 손절(-1R)" in events[1]
    assert "실현손익" in events[1]
    assert "거래 수익률" in events[1]


def test_live_buys_paused_by_default_across_all_entry_paths(tmp_path):
    broker = Mock()
    executor = Strategy2LiveExecutor(
        broker, live_config=Strategy2LiveConfig(state_path=tmp_path / 'state.json'),
    )
    assert executor.live_config.buy_enabled is False
    executor.state.pending_entries['AAA'] = LivePendingEntry(
        'AAA', '테스트', datetime(2026, 10, 5), 120, 1.2, 2,
    )
    executor.store.save(executor.state)
    before = executor.store.path.read_bytes()
    assert executor.execute_pending_entries(datetime(2026, 10, 6, 11)) == []
    assert executor.scan_intraday_entries(
        [('AAA', '테스트')], {}, pd.DataFrame(), datetime(2026, 10, 6, 11),
    ) == []
    with pytest.raises(Strategy2LiveError, match='신규 매수가 일시 정지'):
        executor._place_market_order('AAA', '테스트', 10, '2')
    assert broker.mock_calls == []
    assert executor.store.path.read_bytes() == before
    assert not executor.state.manual_review_required
    assert '신규 매수: 일시 정지' in executor.status_summary()
    # Existing saved entry signals do not re-enable buying on restart.
    restarted = Strategy2LiveExecutor(
        broker, live_config=Strategy2LiveConfig(state_path=tmp_path / 'state.json'),
    )
    assert restarted.execute_pending_entries(datetime(2026, 10, 7, 11)) == []
    assert broker.mock_calls == []


@pytest.mark.parametrize('breakeven,price', [(False, 9200), (True, 9900)])
def test_buy_pause_preserves_active_stop_sells(tmp_path, breakeven, price):
    executor, broker, reporter = make_executor(tmp_path, buy_enabled=False)
    at = datetime(2026, 10, 6, 11)
    position = Strategy2().open_position('AAA', at - timedelta(days=1), 10000, 10)
    if breakeven:
        position.mark_breakeven(at - timedelta(hours=1))
    executor.state.positions['AAA'] = LiveManagedPosition(
        '테스트', position, PositionLedger(100015, 10, 1.0),
    )
    broker.holdings['AAA'] = {'quantity': 10, 'sellable_quantity': 10}
    broker.prices['AAA'] = price
    messages = executor.monitor_active_stops(at)
    assert broker.orders == [('AAA', '1', 10)]
    assert 'AAA' not in executor.state.positions
    assert 'OTHER' in broker.holdings
    assert reporter.ledger_path.exists()
    assert len(messages) == 1


def test_buy_pause_preserves_ma60_full_exit(tmp_path):
    executor, broker, _ = make_executor(tmp_path, buy_enabled=False)
    at = datetime(2026, 10, 6, 15)
    position = Strategy2().open_position('AAA', at - timedelta(days=100), 10000, 10)
    position.mark_winner(at - timedelta(days=10))
    executor.state.positions['AAA'] = LiveManagedPosition(
        '테스트', position, PositionLedger(100015, 10, 1.0),
    )
    broker.holdings['AAA'] = {'quantity': 10, 'sellable_quantity': 10}
    broker.prices['AAA'] = 12000
    history = pd.DataFrame({'close': [13000] * 60},
                           index=pd.bdate_range(end='2026-10-05', periods=60))
    executor.manage_positions_at_close({'AAA': history}, at)
    assert broker.orders == [('AAA', '1', 10)]
    assert 'AAA' not in executor.state.positions
    assert 'OTHER' in broker.holdings
