from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from main import JjalJjalE


@pytest.mark.asyncio
async def test_opening_update_waits_until_0900_and_updates_every_universe():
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
        reference_time=datetime(2026, 8, 24, 8, 30),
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
    assert "09:00까지 대기" in messages[0]
    assert "성공 4종목, 실패 0종목" in messages[-1]


@pytest.mark.asyncio
async def test_opening_update_runs_immediately_after_0900_and_reports_failures():
    app = object.__new__(JjalJjalE)
    app.kospi_tickers = [("000001", "KOSPI A")]
    app.kosdaq_tickers = [("100001", "KOSDAQ A")]
    app.etf_tickers = [("200001", "ETF A")]
    app.all_tickers = app.kosdaq_tickers + app.kospi_tickers + app.etf_tickers
    app._print_logger_telegram = AsyncMock()

    async def unexpected_sleep(_seconds):
        raise AssertionError("09:00 이후에는 대기하면 안 됩니다.")

    failure = ("200001", "ETF A", "API error")

    failures = await JjalJjalE._update_strategy2_opening_market_data(
        app,
        reference_time=datetime(2026, 8, 24, 9, 1),
        sleep_func=unexpected_sleep,
        update_func=lambda _recent_days, _tickers: [failure],
    )

    assert failures == [failure]
    messages = [call.args[0] for call in app._print_logger_telegram.await_args_list]
    assert "실패 1종목" in messages[-1]
    assert messages[-1].startswith("⚠️")
