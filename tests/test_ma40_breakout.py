from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pandas as pd
import pytest

from quant.market_trend import MarketTrend
from quant.quant_strategy import QuantStrategy


def _make_daily_rows(ticker: str, name: str, dates, closes):
    rows = []
    for dt, close in zip(dates, closes):
        rows.append((
            ticker, name, dt.strftime("%Y%m%d"),
            float(close), float(close), float(close), float(close),
            1000, 0, 0, 0.0, 0, 0, 0, 0, "0",
        ))
    return rows


def test_quant_strategy_computes_40d_and_40w_ma():
    dates = pd.bdate_range("2025-01-02", periods=230)
    closes = [100.0 + i for i in range(len(dates))]
    df = pd.DataFrame({
        "open": closes,
        "high": closes,
        "low": closes,
        "close": closes,
        "volume": [1000] * len(dates),
    }, index=dates)

    qs = QuantStrategy("005930", "삼성전자", df)
    assert "d_40_ma" in qs.daily_data.columns
    assert "d_60_ma" in qs.daily_data.columns
    assert "w_40_ma" in qs.weekly_data.columns
    assert "w_60_ma" in qs.weekly_data.columns
    assert qs.daily_data["d_40_ma"].iloc[-1] == pytest.approx(sum(closes[-40:]) / 40)
    weekly_closes = qs.weekly_data["close"].tolist()
    assert qs.weekly_data["w_40_ma"].iloc[-1] == pytest.approx(sum(weekly_closes[-40:]) / 40)


@pytest.mark.parametrize("closes,mas,expected", [
    ([90, 95, 100, 105], [100, 100, 100, 100], True),   # bar 0 breakout (prev1 == ma)
    ([90, 95, 105, 106], [100, 100, 100, 100], True),   # bar -1 breakout & held
    ([90, 102, 105, 106], [100, 100, 100, 100], True),  # bar -2 breakout & held
    ([101, 102, 105, 106], [100, 100, 100, 100], False),  # already above 3 bars ago
    ([90, 95, 105, 100], [100, 100, 100, 100], False),  # fell back to ma (not strictly above)
    ([90, 95, 105, 99], [100, 100, 100, 100], False),   # fell below ma
    ([90, 95, 99, 105], [None, 100, 100, 100], False),  # NaN in recent 4 MA values
])
def test_is_recent_3bar_ma_breakout_cases(closes, mas, expected):
    df = pd.DataFrame({"close": closes, "ma": mas})
    assert MarketTrend._is_recent_3bar_ma_breakout(df, "ma") is expected


def test_find_40d_ma_breakout_stocks_with_dedup(monkeypatch):
    today = datetime.now().date()
    prev_bdays = list(pd.bdate_range(end=today - timedelta(days=1), periods=49))
    # Include today in DB rows to verify deduplication when live quote is appended (even on weekends)
    db_dates = prev_bdays + [pd.Timestamp(today)]

    # 000001: today breakout (49 days flat at 100, today live quote 120)
    rows_breakout = _make_daily_rows("000001", "돌파종목", db_dates, [100.0] * 50)
    # 000002: already above 40d MA for >3 days (steady uptrend)
    rows_trend = _make_daily_rows("000002", "기존상승", db_dates, [100.0 + i for i in range(50)])
    # 000003: breakout 2 trading days ago and held above
    closes_2ago = [100.0] * 47 + [120.0, 121.0, 122.0]
    rows_2ago = _make_daily_rows("000003", "그저께돌파", db_dates, closes_2ago)
    # 000004: insufficient history (30 rows)
    rows_short = _make_daily_rows("000004", "단기이력", db_dates[-30:], [100.0] * 30)

    class FakeDB:
        def get_stock_data(self, tickers, start_date, end_date):
            return rows_breakout + rows_trend + rows_2ago + rows_short

        def close(self):
            pass

    monkeypatch.setattr("quant.market_trend.StockDB", FakeDB)
    monkeypatch.setattr("quant.market_trend.time.sleep", lambda *_: None)

    market = MarketTrend.__new__(MarketTrend)
    quotes = {
        "000001": {"open": 100, "high": 120, "low": 100, "price": 120.0, "volume": 1000, "value": 100, "change": 20},
        "000002": {"open": 150, "high": 150, "low": 150, "price": 150.0, "volume": 1000, "value": 100, "change": 1},
        "000003": {"open": 122, "high": 122, "low": 122, "price": 122.0, "volume": 1000, "value": 100, "change": 1},
        "000004": {"open": 120, "high": 120, "low": 120, "price": 120.0, "volume": 1000, "value": 100, "change": 1},
    }
    market.ls_openapi = Mock()
    market.ls_openapi.get_current_stock_data.side_effect = lambda ticker: dict(quotes[ticker])

    result = market.find_40d_ma_breakout_stocks([
        ("000001", "돌파종목"),
        ("000002", "기존상승"),
        ("000003", "그저께돌파"),
        ("000004", "단기이력"),
    ])
    assert [ticker for ticker, _, _ in result] == ["000001", "000003"]


def test_find_40w_ma_breakout_stocks(monkeypatch):
    # 46 weeks of weekday history ending before today (so live quote forms latest week)
    today = datetime.now().date()
    end_hist = today - timedelta(days=1)
    bdays = list(pd.bdate_range(end=end_hist, periods=230))

    # 000010: flat at 100 for all history, live quote jumps to 130 -> this week breaks 40w MA
    rows_breakout = _make_daily_rows("000010", "주봉돌파", bdays, [100.0] * len(bdays))
    # 000011: steady uptrend -> already above 40w MA for >3 weeks
    rows_trend = _make_daily_rows("000011", "주봉기존상승", bdays, [100.0 + i for i in range(len(bdays))])

    class FakeDB:
        def get_stock_data(self, tickers, start_date, end_date):
            return rows_breakout + rows_trend

        def close(self):
            pass

    monkeypatch.setattr("quant.market_trend.StockDB", FakeDB)
    monkeypatch.setattr("quant.market_trend.time.sleep", lambda *_: None)

    market = MarketTrend.__new__(MarketTrend)
    quotes = {
        "000010": {"open": 130, "high": 130, "low": 130, "price": 130.0, "volume": 1000, "value": 100, "change": 30},
        "000011": {"open": 340, "high": 340, "low": 340, "price": 340.0, "volume": 1000, "value": 100, "change": 1},
    }
    market.ls_openapi = Mock()
    market.ls_openapi.get_current_stock_data.side_effect = lambda ticker: dict(quotes[ticker])

    result = market.find_40w_ma_breakout_stocks([
        ("000010", "주봉돌파"),
        ("000011", "주봉기존상승"),
    ])
    assert [ticker for ticker, _, _ in result] == ["000010"]


@pytest.mark.asyncio
async def test_menu_options_15_and_22_generate_and_send_40_ma_reports(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    market = MarketTrend.__new__(MarketTrend)
    url = market._get_naver_finance_url("005930")
    monkeypatch.setattr(market, "find_40w_ma_breakout_stocks", Mock(side_effect=[
        [("005930", "삼성전자", url)],
        [],
    ]))
    monkeypatch.setattr(market, "find_40d_ma_breakout_stocks", Mock(side_effect=[
        [],
        [("000001", "코스닥종목", market._get_naver_finance_url("000001"))],
    ]))

    sent_files = []

    async def capture_doc(path: str):
        p = Path(path)
        sent_files.append((p.name, p.read_text(encoding="utf-8")))

    send_document = AsyncMock(side_effect=capture_doc)
    options = iter(["15", "22", "q"])
    monkeypatch.setattr("builtins.input", lambda _: next(options))

    await market.display_market_trend_menu(
        [("005930", "삼성전자")],
        [("000001", "코스닥종목")],
        AsyncMock(),
        AsyncMock(),
        send_document,
    )

    assert len(sent_files) == 2
    name_40w, html_40w = sent_files[0]
    name_40d, html_40d = sent_files[1]
    assert name_40w.startswith("40w_ma_breakout_")
    assert "40주 이동평균선 돌파 종목" in html_40w
    assert "삼성전자" in html_40w
    assert name_40d.startswith("40d_ma_breakout_")
    assert "40일 이동평균선 돌파 종목" in html_40d
    assert "코스닥종목" in html_40d
    # Temporary HTML files are removed after sending
    assert not list((tmp_path / "reports").glob("*.html"))
