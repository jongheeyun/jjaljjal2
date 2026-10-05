from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from main import JjalJjalE


def test_recent_stock_update_waits_one_second_between_ls_api_calls(monkeypatch):
    app = object.__new__(JjalJjalE)
    requested_tickers = []
    stored_tickers = []
    sleeps = []

    class FakeOpenAPI:
        def get_historical_stock_data(self, ticker, name, recent_days):
            requested_tickers.append((ticker, name, recent_days))
            return {"data": [{"ticker": ticker}]}

    class FakeStockDB:
        def store_stock_data(self, price_data):
            stored_tickers.append(price_data["data"][0]["ticker"])

        def close(self):
            pass

    monkeypatch.setattr("main.StockDB", FakeStockDB)
    app.ls_openapi = FakeOpenAPI()

    failures = JjalJjalE.update_recent_all_stock_data(
        app,
        recent_days=5,
        tickers=[
            ("000001", "KOSPI A"),
            ("100001", "KOSDAQ A"),
            ("200001", "ETF A"),
        ],
        sleep_func=sleeps.append,
    )

    assert failures == []
    assert requested_tickers == [
        ("000001", "KOSPI A", 5),
        ("100001", "KOSDAQ A", 5),
        ("200001", "ETF A", 5),
    ]
    assert stored_tickers == ["000001", "100001", "200001"]
    assert sleeps == [1.0, 1.0]


@pytest.mark.asyncio
async def test_opening_update_waits_until_0800_and_updates_every_universe():
    app = object.__new__(JjalJjalE)
    app.kospi_tickers = [("000001", "KOSPI A"), ("000002", "KOSPI B")]
    app.kosdaq_tickers = [("100001", "KOSDAQ A")]
    app.etf_tickers = [("200001", "ETF A"), ("000001", "DUPLICATE")]
    app.all_tickers = app.kosdaq_tickers + app.kospi_tickers + app.etf_tickers
    app._print_logger_telegram = AsyncMock()

    sleeps = []
    update_calls = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    def fake_update(recent_days, tickers):
        update_calls.append((recent_days, tickers))
        return []

    failures = await JjalJjalE._update_strategy2_opening_market_data(
        app,
        reference_time=datetime(2026, 8, 24, 7, 30),
        sleep_func=fake_sleep,
        update_func=fake_update,
    )

    assert failures == []
    assert sleeps == [30 * 60]
    assert update_calls == [
        (
            5,
            [
                ("000001", "KOSPI A"),
                ("000002", "KOSPI B"),
                ("100001", "KOSDAQ A"),
                ("200001", "ETF A"),
            ],
        )
    ]
    messages = [call.args[0] for call in app._print_logger_telegram.await_args_list]
    assert "08:00까지 대기" in messages[0]
    assert "성공 4종목, 실패 0종목" in messages[-1]


@pytest.mark.asyncio
async def test_opening_update_runs_immediately_after_0800_and_reports_failures():
    app = object.__new__(JjalJjalE)
    app.kospi_tickers = [("000001", "KOSPI A")]
    app.kosdaq_tickers = [("100001", "KOSDAQ A")]
    app.etf_tickers = [("200001", "ETF A")]
    app.all_tickers = app.kosdaq_tickers + app.kospi_tickers + app.etf_tickers
    app._print_logger_telegram = AsyncMock()

    async def unexpected_sleep(_seconds):
        raise AssertionError("08:00 이후에는 대기하면 안 됩니다.")

    failure = ("200001", "ETF A", "API error")

    failures = await JjalJjalE._update_strategy2_opening_market_data(
        app,
        reference_time=datetime(2026, 8, 24, 8, 1),
        sleep_func=unexpected_sleep,
        update_func=lambda _recent_days, _tickers: [failure],
    )

    assert failures == [failure]
    messages = [call.args[0] for call in app._print_logger_telegram.await_args_list]
    assert "실패 1종목" in messages[-1]
    assert messages[-1].startswith("⚠️")


@pytest.mark.asyncio
@pytest.mark.parametrize("during_session", [False, True])
async def test_live_waits_for_market_open_and_does_not_refresh_at_close(monkeypatch, during_session):
    from types import SimpleNamespace
    from unittest.mock import Mock
    import pandas as pd
    import main

    current = [datetime(2026, 9, 30, 11, 5) if during_session else datetime(2026, 9, 30, 15, 20)]

    class Clock(datetime):
        @classmethod
        def now(cls):
            return current[0]

    monkeypatch.setattr(main, 'datetime', Clock)
    monkeypatch.setattr('quant.strategy2_settings.load_strategy2_portfolio_config', Mock())
    history = pd.DataFrame({'close': [100]}, index=pd.to_datetime(['2026-09-29']))
    monkeypatch.setattr('quant.strategy2_historical.Strategy2HistoricalBacktest._download_kospi',
                        Mock(return_value=history))
    monkeypatch.setattr('quant.strategy2_live.load_strategy2_stock_histories',
                        Mock(return_value={'000001': history}))
    events = []

    def monitor(*args, **kwargs):
        events.append('stops')
        current[0] = datetime(2026, 9, 30, 15)
        return []

    def manage(*args, **kwargs):
        events.append('close')
        current[0] = datetime(2026, 9, 30, 15, 20)
        return []

    executor = SimpleNamespace(
        live_config=SimpleNamespace(buy_enabled=False),
        monitor_active_stops=Mock(side_effect=monitor),
        manage_positions_at_close=Mock(side_effect=manage),
        scan_intraday_entries=Mock(side_effect=AssertionError('매수 검사는 중지되어야 합니다.')),
        state=SimpleNamespace(pending_entries={}, positions={'AAA': object()}, last_close_run_date=None),
        status_summary=Mock(return_value='summary'),
        store=SimpleNamespace(save=Mock(side_effect=lambda _: events.append('save'))),
    )
    monkeypatch.setattr('quant.strategy2_live.Strategy2LiveExecutor', Mock(return_value=executor))
    app = object.__new__(JjalJjalE)
    app.ls_openapi = Mock()
    app.logger = Mock()
    app.kospi_tickers = [('000001', 'A')]
    app._print_logger_telegram = AsyncMock()
    app._update_strategy2_opening_market_data = AsyncMock(side_effect=lambda: events.append('update'))
    app._wait_for_market_open = AsyncMock(side_effect=lambda _: events.append('open'))
    app.update_recent_all_stock_data = Mock()
    await app.execute_strategy2_live()
    assert events == ['update', 'open', 'save'] + (['stops', 'close'] if during_session else [])
    executor.scan_intraday_entries.assert_not_called()
    app.update_recent_all_stock_data.assert_not_called()
    assert '오늘의 실전매매를 종료' in app._print_logger_telegram.await_args_list[-1].args[0]


@pytest.mark.asyncio
async def test_trading_open_wait_blocks_before_nine(monkeypatch):
    from unittest.mock import Mock
    import main
    times = iter([datetime(2026, 9, 30, 8, 59), datetime(2026, 9, 30, 9)])

    class Clock(datetime):
        @classmethod
        def now(cls):
            return next(times)

    monkeypatch.setattr(main, 'datetime', Clock)
    sleep = AsyncMock()
    monkeypatch.setattr(main.asyncio, 'sleep', sleep)
    app = object.__new__(JjalJjalE)
    app._print_logger = Mock()
    await app._wait_for_market_open('strategy2')
    sleep.assert_awaited_once_with(60)
