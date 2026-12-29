from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from bs4 import BeautifulSoup

from quant import market_trend
from sys_trading import ls_security_openapi as ls


# 주말과 10월 5일·9일 휴장일을 건너뛴 지수 관측일
DAYS = "20260928 20260929 20260930 20261001 20261002 20261006 20261007 20261008 20261012 20261013 20261014".split()


@pytest.fixture
def market(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(market_trend, "datetime", Mock(wraps=datetime))
    market_trend.datetime.now.return_value = datetime(2026, 10, 14, 16)
    monkeypatch.setattr(market_trend.time, "sleep", lambda _: None)
    trend = market_trend.MarketTrend.__new__(market_trend.MarketTrend)
    trend.ls_openapi = Mock()
    trend.ls_openapi.get_daily_kospi200.return_value = {
        "t8429OutBlock": {"shcode": "101"},
        "t8429OutBlock1": [{"date": day, "close": 700} for day in reversed(DAYS)],
    }
    return trend


def test_report_uses_daily_net_amount_and_combined_foreign_field(market, monkeypatch):
    broker = ls.LSSecurityOpenAPI.__new__(ls.LSSecurityOpenAPI)
    broker.config = {"base_url": "https://ls.invalid"}
    broker.token_info = {"access_token": "dummy"}
    market.ls_openapi.get_investor_trade_trends2 = broker.get_investor_trade_trends2
    amounts = {
        "000001": [100] * 10,
        "000002": ["125,000", -1544] + [0] * 8,
        "000003": [-100] * 10,
        "000004": [1] * 10,
    }
    requests = []

    def post(url, json, **kwargs):
        inputs = json["t1702InBlock"]
        requests.append(inputs)
        ticker = inputs["shcode"]
        rows = [
            {"date": day, "tjj0016": value, "tjj0009": 999999 if ticker == "000001" else 0,
             "volume": 999999 if ticker == "000001" else 1}
            for day, value in zip(DAYS, [900000] + amounts[ticker])
        ]
        response = Mock(status_code=200)
        response.json.return_value = {"rsp_cd": "00000", "t1702OutBlock1": rows[::-1]}
        return response

    monkeypatch.setattr(ls.requests, "post", post)
    path = market.generate_top_foreign_net_buy_report(
        10, [("000001", "수량상위"), ("000002", "금액상위"), ("000003", "순매도")], [("000004", "코스닥")],
    )
    assert requests == [
        {"shcode": ticker, "fromdt": DAYS[1], "todt": DAYS[-1],
         "volvalgb": "0", "msmdgb": "0", "gubun": "0", "exchgubun": "K"}
        for ticker in amounts
    ]
    page = BeautifulSoup(Path(path).read_text(encoding="utf-8"), "html.parser")
    assert "최근 10거래일" in page.title.text
    assert "2026-09-29 ~ 2026-10-14" in page.text
    assert "누적 순매수 금액(억원)" in page.text
    assert [row.text for row in page.select("tr:has(td)")] == ["1금액상위1,234.56", "2수량상위10.00", "1코스닥0.10"]
    assert page.a["href"].endswith("/stock-info/000002")


def test_intraday_uses_previous_session_and_rejects_partial_windows(market):
    market_trend.datetime.now.return_value = datetime(2026, 10, 14, 15, 29)
    days = market._recent_foreign_trading_days()
    assert [d.strftime("%Y%m%d") for d in days] == DAYS[:-1]
    values = {d: {"foreign_total": 1} for d in DAYS}
    market.ls_openapi.get_investor_trade_trends2.side_effect = [
        {d: row for d, row in values.items() if d != DAYS[2]},
        {**values, DAYS[3]: {"foreign_total": "NaN"}},
        {**values, DAYS[4]: {"foreign_total": None}},
        {**values, DAYS[5]: {"foreign_total": -9}},
        values, values, values,
    ]
    ranked, missing = market.get_investor_trade_trends_top_stocks(
        [(str(i), "종목") for i in reversed(range(7))], days, "foreign", top=2,
    )
    assert ranked == [("0", "종목", 0.1), ("1", "종목", 0.1)]
    assert missing == 3


def test_no_ranking_when_index_history_is_short(market):
    market.ls_openapi.get_daily_kospi200.return_value["t8429OutBlock1"] = [
        {"date": day, "close": 700} for day in DAYS[-9:]
    ]
    path = market.generate_top_foreign_net_buy_report(10, [("005930", "삼성전자")], [])
    assert "순위를 산출하지 못했습니다" in Path(path).read_text(encoding="utf-8")
    market.ls_openapi.get_investor_trade_trends2.assert_not_called()


def test_rate_limit_then_first_page_includes_latest_close(market, monkeypatch):
    broker = ls.LSSecurityOpenAPI.__new__(ls.LSSecurityOpenAPI)
    broker.config = {"base_url": "https://ls.invalid"}
    broker.token_info = dict(access_token="dummy")
    bar = dict(date=DAYS[-1], shcode="005930", open=90, high=110, low=80, close=100,
               marketcap=10000, volume=123, value=321)
    replies = iter([
        (500, {"rsp_cd": "IGW00201"}),
        (200, {"rsp_cd": "00000", "t1702OutBlock1": [
            {"date": d, "tjj0016": -3, "tjj0018": 10} for d in DAYS[-10:]]}),
        (200, {"rsp_cd": "00000", "t1305OutBlock1": [bar]}),
    ])
    waits = []
    monkeypatch.setattr(ls.time, "sleep", waits.append)

    def post(url, json, **kwargs):
        if "t1305InBlock" in json:
            assert kwargs["headers"]["tr_cont"] == "N"
            assert json["t1305InBlock"]["exchgubun"] == "K"
            assert url == "https://ls.invalid/stock/market-data"
        status, payload = next(replies)
        response = Mock(status_code=status)
        response.json.return_value = payload
        return response

    monkeypatch.setattr(ls.requests, "post", post)
    trends = broker.get_investor_trade_trends2("005930", DAYS[1], DAYS[-1], "0", "0", "0", "K")
    assert len(trends) == 10 and trends[DAYS[-1]]["foreign_total"] == -3
    latest, = broker.get_report_daily_bars("005930", 5)
    assert latest["date"] == DAYS[-1] and latest["market_cap"] == 10000
    assert len(waits) >= 2 and max(waits) >= 1


def test_daily_pagination_uses_returned_cursor_only_after_first_page():
    broker = ls.LSSecurityOpenAPI.__new__(ls.LSSecurityOpenAPI)
    bar = dict(shcode="005930", open=90, high=110, low=80, close=100, marketcap=10000, volume=123, value=321)
    days = pd.bdate_range(end="2026-12-28", periods=420).strftime("%Y%m%d")[::-1]
    broker._request_investor_data = Mock(side_effect=[
        {"t1305OutBlock": {"date": days[299]}, "t1305OutBlock1": [dict(bar, date=d) for d in days[:300]]},
        {"t1305OutBlock1": [dict(bar, date=d) for d in days[300:]]},
    ])
    assert [b["date"] for b in broker.get_report_daily_bars("005930", 420)] == list(days)
    first, second = broker._request_investor_data.call_args_list
    assert not first.kwargs["continuation"] and first.args[2]["date"] == ""
    assert second.kwargs["continuation"] and second.args[2]["date"] == days[299]
    assert second.args[2]["cnt"] == 120
