"""추세 전략의 지수 판단, 매수 후보 알림, 손절 주문을 외부 연결 없이 검증한다."""

from datetime import datetime
from unittest.mock import AsyncMock, Mock

import pandas as pd
import pytest

from quant import strategy_trend


TODAY = datetime(2026, 6, 26, 11)
TICKER = "005930"
NAME = "삼성전자"


def kospi(prices):
    return pd.DataFrame(
        {"Open": prices, "High": prices, "Low": prices, "Close": prices, "Volume": 100},
        index=pd.bdate_range(end=TODAY.date(), periods=len(prices)),
    )


@pytest.fixture
def strategy(monkeypatch):
    monkeypatch.setattr(strategy_trend, "datetime", Mock(now=Mock(return_value=TODAY)))
    monkeypatch.setattr(strategy_trend, "sleep", Mock())
    monkeypatch.setattr(strategy_trend.yf, "download", Mock(return_value=kospi([100] * 61)))
    broker = Mock(spec_set=["get_current_stock_data", "order_stock_sync"])
    screener = Mock(spec_set=["get_kospi200_tickers"])
    screener.get_kospi200_tickers.return_value = [(TICKER, NAME)]
    return strategy_trend.StrategyTrend(
        "strategy_trend", {"amount_per_stock": 3_000_000}, broker, screener, Mock()
    )


@pytest.mark.parametrize("last, above", [(110, True), (100, False), (90, False)])
def test_weekly_trend_uses_last_five_weekly_closes(strategy, last, above):
    # 첫 주와 주중 가격을 다르게 두어 일봉 평균 또는 6주 평균 사용을 구분한다.
    prices = [10_000] * 5 + [80, 80, 80, 80, 100] * 4 + [80, 80, 80, 80, last]
    frame = kospi(prices)
    frame.columns = pd.MultiIndex.from_product([frame.columns, ["^KS11"]])
    strategy_trend.yf.download.return_value = frame
    assert strategy._get_kospi_weekly_trend() == (above, last, (400 + last) / 5)
    strategy_trend.yf.download.assert_called_once()
    assert strategy_trend.yf.download.call_args.args == ("^KS11",)


@pytest.mark.parametrize("days", [0, 20])
def test_missing_or_short_index_is_not_bullish(strategy, days):
    strategy_trend.yf.download.return_value = kospi([100] * days)
    assert strategy._get_kospi_weekly_trend() == (False, 1.0, 1.0)


def history(days=60):
    return pd.DataFrame(
        {"ticker": TICKER, "close": 50_000, "volume": 100_000},
        index=pd.bdate_range(end=TODAY.date(), periods=days + 1)[:-1],
    )


async def buy_alerts(strategy, bars, volume=250_000):
    strategy.ls_openapi.get_current_stock_data.return_value = {
        "price": 60_000, "open": 50_000, "high": 60_000, "low": 49_000,
        "volume": volume, "value": volume * 60_000, "sign": "2", "diff": 10_000,
    }
    notify = AsyncMock()
    await strategy.execute_buy_monitoring(bars, Mock(), notify)
    strategy.ls_openapi.get_current_stock_data.assert_called_once_with(TICKER)
    strategy.ls_openapi.order_stock_sync.assert_not_called()
    return [call.args[0] for call in notify.await_args_list if TICKER in call.args[0]]


@pytest.mark.asyncio
@pytest.mark.parametrize("index_close, units, amount", [(110, 2, "2,000,000"), (90, 1, "1,000,000")])
async def test_breakout_alert_at_volume_threshold(strategy, index_close, units, amount):
    strategy_trend.yf.download.return_value = kospi([100] * 60 + [index_close])
    alerts = await buy_alerts(strategy, history(250))
    assert len(alerts) == 1
    assert "52주 신고가" in alerts[0] and "최근 20거래일 최고가" in alerts[0]
    assert "+150.0%" in alerts[0]
    assert f"{units} 유닛" in alerts[0] and f"{amount}원" in alerts[0]


@pytest.mark.asyncio
async def test_twenty_day_high_is_enough_without_a_year_of_history(strategy):
    alerts = await buy_alerts(strategy, history())
    assert len(alerts) == 1
    assert "최근 20거래일 최고가" in alerts[0]
    assert "52주 신고가" not in alerts[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "volume, index_close, previous_high",
    [(249_999, 100, 50_000), (250_000, 120, 50_000), (250_000, 100, 61_000)],
    ids=["low-volume", "rs-equals-100", "below-20-day-high"],
)
async def test_each_failed_filter_blocks_alert(strategy, volume, index_close, previous_high):
    bars = history()
    bars.loc[bars.index[-2], "close"] = previous_high
    strategy_trend.yf.download.return_value = kospi([100] * 60 + [index_close])
    assert await buy_alerts(strategy, bars, volume) == []


async def sell_messages(strategy, price, buy_price=100_000):
    holdings = {TICKER: {"name": NAME, "price": buy_price, "quantity": 10}}
    strategy.ls_openapi.get_current_stock_data.return_value = {"price": price}
    notify = AsyncMock()
    await strategy.execute_sell_monitoring(holdings, history(), lambda code, name, df: df, notify)
    strategy.ls_openapi.get_current_stock_data.assert_called_once_with(TICKER)
    return "\n".join(call.args[0] for call in notify.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("price", [93_000, 92_900, 90_000])
async def test_stop_loss_sells_entire_position_once(strategy, price):
    order = strategy.ls_openapi.order_stock_sync
    order.return_value = {"cheqty": 10, "cheprice": price - 100}
    messages = await sell_messages(strategy, price)
    order.assert_called_once_with(
        ticker=TICKER, name=NAME, price=100_000, quantity=10, bns_tp_code="1", ordprc_ptn_code="03"
    )
    assert "즉시 손절 완료" in messages
    assert f"{(price - 100 - 100_000) * 10:,}원" in messages


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "buy_price, price",
    [(100_000, 93_001), (99_999.99, 93_000), (100_000, 0), (100_000, float("nan")),
     (100_000, None), (0, 93_000), (float("inf"), 93_000)],
)
async def test_above_stop_or_invalid_price_does_not_sell(strategy, buy_price, price):
    messages = await sell_messages(strategy, price, buy_price)
    strategy.ls_openapi.order_stock_sync.assert_not_called()
    assert "즉시 손절" not in messages


@pytest.mark.asyncio
async def test_unconfirmed_stop_is_not_retried_or_reported_as_filled(strategy):
    order = strategy.ls_openapi.order_stock_sync
    order.return_value = None
    messages = await sell_messages(strategy, 90_000)
    order.assert_called_once()
    assert "즉시 손절 에러" in messages
    assert "즉시 손절 완료" not in messages
