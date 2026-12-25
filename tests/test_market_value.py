from datetime import date, datetime
from io import BytesIO
import json
import sqlite3
from unittest.mock import Mock
from zipfile import ZipFile

import pandas as pd
import pytest

from quant import market_value as mv, value_fundamentals as vf
from quant.market_trend import MarketTrend

TODAY = date(2026, 12, 25)


def master(count):
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        rows = [f"{i:06d}   KR0000000000종목 {i}   " + " " * 35 + "Y" + " " * 185 for i in range(count)]
        z.writestr("kosdaq_code.mst", "\r\n".join(rows).encode("cp949"))
    return stream.getvalue()


def test_master_flag_and_fallback(monkeypatch, tmp_path):
    result = vf.kosdaq_members(master(150))
    assert len(result["names"]) == 150 and result["names"]["000001"] == "종목 1"
    monkeypatch.setattr(vf.requests, "get", Mock(return_value=Mock(content=master(149))))
    names, meta = vf.universe([("0123A0", "테스트")], TODAY, tmp_path)
    assert names == {"0123A0": "테스트"}
    assert meta["source"] == "PROJECT_LIST" and meta["warning"]


def summary():
    price = dict(symbol="005930.KS", currency="KRW", regularMarketPrice=1750,
                 regularMarketTime=datetime(2026, 7, 1, 15, 30, tzinfo=vf.KST).timestamp())

    def forecast(period, end, current, before):
        return dict(period=period, endDate=end,
                    epsTrend=dict(current={"raw": current}, **{"30daysAgo": {"raw": before},
                                  "90daysAgo": {"raw": 0}, "epsTrendCurrency": "KRW"}))
    trends = [forecast("0y", "2026-12-31", 120, 100), forecast("+1y", "2027-12-31", 200, -20),
              forecast("0q", "2026-09-30", 999, 200)]
    return {"quoteSummary": {"result": [{"price": price, "earningsTrend": {"trend": trends}}]}}


def test_calendar_year_eps_revisions_and_blend():
    data = vf.estimates(summary(), "005930.KS")
    annual = data["eps_consensus"]
    assert annual["2026"]["revision_1m_pct"] == 20
    assert annual["2026"]["revision_3m_pct"] is None
    assert annual["2027"]["revision_1m_pct"] is None
    assert annual["2028"] is None
    assert data["forward"]["estimated_per_12m"] == pytest.approx(1750 / ((120 * 183 + 200 * 182) / 365), abs=0.0001)
    assert data["forward"]["pbr_12m"] is None
    payload = summary()
    rows = payload["quoteSummary"]["result"][0]["earningsTrend"]["trend"]
    rows[1].update(period="+2y", endDate="2028-12-31")
    data = vf.estimates(payload, "005930.KS")
    assert data["eps_consensus"]["2028"]["eps"] == 200
    assert data["forward"]["estimated_per_12m"] is None
    with pytest.raises(ValueError):
        vf.estimates(payload, "005930.KQ")


def fundamentals():
    groups = []
    for field, value in dict(OperatingRevenue=200, OperatingIncome=-25, CapitalExpenditure=-10,
                             OperatingCashFlow=60, TotalDebt=200, CashAndCashEquivalents=100).items():
        key = "quarterly" + field
        record = dict(asOfDate="2026-09-30", periodType="3M", currencyCode="KRW", reportedValue={"raw": value})
        groups.append({"meta": {"symbol": ["005930.KS"], "type": [key]}, key: [
            None, record, dict(record, asOfDate="2026-06-30", currencyCode="USD"),
            dict(record, asOfDate="2026-12-31"), dict(record, asOfDate="2026-03-31", periodType="12M"),
        ]})
    return {"timeseries": {"result": groups}}


def test_quarter_alignment_units_and_missing_capex():
    payload = fundamentals()
    row, = vf.quarterly(payload, "005930.KS", TODAY)
    assert row["operating_margin_pct"] == -12.5
    assert row["net_cash"] == -100 and row["net_debt"] == 100
    assert row["capex"] == 10 and row["fcf"] == 50 and row["fcf_calculated"]
    payload["timeseries"]["result"].pop(2)
    partial, = vf.quarterly(payload, "005930.KS", TODAY)
    assert partial["fcf"] is None and partial["capex"] is None


RATIOS = """<title>Samsung Electronics (KRX:005930) Financial Ratios</title><table>
<tr><th>Fiscal Year</th><th>Current</th><th>FY 2025</th><th>FY 2024</th><th>FY 2019</th></tr>
<tr><th>Period Ending</th><td>Dec 24, 2026</td><td>Dec '25 Dec 31, 2025</td><td>Dec 31, 2024</td><td>Dec 31, 2019</td></tr>
<tr><td>PE Ratio</td><td>5</td><td>20</td><td>10</td><td>70</td></tr>
<tr><td>Forward PE</td><td>5</td><td>60</td><td>40</td><td>30</td></tr>
<tr><td>PB Ratio</td><td>3</td><td>-</td><td>0.5</td><td>8</td></tr></table>"""


CONSENSUS = """<script>consensus.init({
 cmp_cd: '005930', consol_typ:'C',
 perforTrend: {"data":[{"NAME":"EPS","UNIT":"(원)","VAL1":"10","VAL2":"201","VAL3":"150"}],
 "header":[{"YYMM":"2026/12","EP_CHK":" ","CD":"VAL1"},
           {"YYMM":"2028/02","EP_CHK":"E","CD":"VAL3"},
           {"YYMM":"2027/12","EP_CHK":"E","CD":"VAL2"}]},
 cnsTrend: {"header":[{"ID":"ACC_NM","NM":"2026/12/24"}]}
});</script>"""
MONITOR = """<input id="hd_cmp_cd" value="005930">
<p>[기준:2026.12.24]</p><table id="cTB11"></table>
<p>[기준:2026.12.04]</p><table class="gHead03">
<thead><tr><th>주요지표</th><th>Fwd. 12M(E)</th><th>2026/12(E)</th></tr></thead>
<tbody><tr><th>PBR</th><td>1.08</td><td>1.72</td></tr>
<tr><th>PER</th><td>2.55</td><td>4.06</td></tr>
<tr><th>BPS</th><td>169,329원</td><td>106,923원</td></tr></tbody></table>"""
TREND = """{"dataset":{"data":[{"ACC_NM":"EPS","UNIT":"(원)","VAL1":"150","VAL2":"100","VAL3":"200"}],
"header":[{"ID":"ACC_NM","NM":"2026/12/24"},{"ID":"VAL2","NM":"1개월전"},{"ID":"VAL3","NM":"3개월전"}]}}"""


def public_page(url, **kwargs):
    if url == vf.TREND:
        assert kwargs["params"] == dict(cmp_cd="005930", freq_typ="Y", select_gsym="202802",
                                         consol_typ="C", data_typ="1")
    pages = {vf.CONSENSUS: CONSENSUS, vf.MONITOR: MONITOR, vf.TREND: TREND,
             vf.RATIOS.format(exchange="krx", ticker="005930"): RATIOS}
    return Mock(content=pages[url].encode())


def test_fnguide_requires_matching_company_period_and_basis():
    estimates = vf.fnguide_estimates(CONSENSUS, "005930")
    assert "2026" not in estimates
    assert estimates["2028"]["period_end"] == "2028-02-29"
    assert vf.fnguide_estimates(CONSENSUS.replace("(원)", "(달러)"), "005930") == {}
    with pytest.raises(ValueError):
        vf.fnguide_estimates(CONSENSUS, "000660")
    with pytest.raises(ValueError):
        vf.fnguide_forward(MONITOR, "000660")
    with pytest.raises(ValueError):
        vf.fnguide_forward(MONITOR.replace("Fwd. 12M(E)", "2027/12(E)"), "005930")
    assert vf.fnguide_forward(MONITOR.replace("1.08", "N/A"), "005930")["pbr_12m"] is None
    for wrong in (TREND.replace("150", "125"), TREND.replace("12/24", "12/23")):
        with pytest.raises(ValueError):
            vf.fnguide_revisions(json.loads(wrong)["dataset"], estimates["2028"])


@pytest.mark.parametrize("page", [CONSENSUS.split("cnsTrend:")[0], CONSENSUS.replace("2026/12/24", "-")],
                         ids=["missing_table", "invalid_date"])
def test_annual_eps_survives_missing_revision_snapshot(page):
    item = vf.fnguide_estimates(page, "005930")["2028"]
    assert item["eps"] == 150
    assert item["as_of"] is None and item["revision_1m_pct"] is None


def test_rate_limit_survives_intervening_cache_hit(tmp_path, monkeypatch):
    symbols = ["000001", "000002", "000003"]
    vf.cached(tmp_path / "fn_forward/000002.KS.json", TODAY, 1, lambda: {"pbr_12m": 1.5})
    calls = []

    def get(url, **kwargs):
        if url == vf.MONITOR:
            calls.append(kwargs["params"]["cmp_cd"])
            raise vf.requests.HTTPError(response=Mock(status_code=429))
        raise OSError()

    monkeypatch.setattr("yfinance.data.YfData.get_raw_json", Mock(side_effect=OSError()))
    monkeypatch.setattr(vf.requests.Session, "get", Mock(side_effect=get))
    monkeypatch.setattr(vf.time, "sleep", lambda _: None)
    rows = vf.collect_public(dict.fromkeys(symbols), {}, TODAY, tmp_path)
    assert calls == ["000001"]
    assert rows["000002"]["forward"]["pbr_12m"] == 1.5
    assert "fn_forward:PAUSED" in rows["000003"]["issues"]


def test_partial_sources_keep_current_forecast_and_forward(tmp_path, monkeypatch):
    def get(url, **kwargs):
        if url == vf.TREND:
            return Mock(content=TREND.replace("150", "120").encode())
        return public_page(url, **kwargs)

    monkeypatch.setattr("yfinance.data.YfData.get_raw_json", Mock(side_effect=[OSError(), fundamentals()]))
    monkeypatch.setattr(vf.requests.Session, "get", Mock(side_effect=get))
    monkeypatch.setattr(vf.time, "sleep", lambda _: None)
    result = vf.collect_public({"005930": "삼성전자"}, {}, TODAY, tmp_path)["005930"]
    assert result["issues"] == ["estimates:OSError", "fn_trend_2028:INCONSISTENT_SNAPSHOT"]
    assert result["eps_consensus"]["2028"]["eps"] == 150
    assert result["eps_consensus"]["2028"]["revision_1m_pct"] is None
    assert result["eps_consensus"]["2027"]["source"] == "FnGuide"
    assert result["forward"]["pbr_12m"] == 1.08
    assert result["forward"]["estimated_per_12m"] is None


def test_ratio_history_and_date_cache(tmp_path, monkeypatch):
    yahoo = Mock(side_effect=[summary(), fundamentals()])
    web = Mock(side_effect=public_page)
    monkeypatch.setattr("yfinance.data.YfData.get_raw_json", yahoo)
    monkeypatch.setattr(vf.requests.Session, "get", web)
    monkeypatch.setattr(vf.time, "sleep", lambda _: None)
    for _ in range(2):
        result = vf.collect_public({"005930": "삼성전자"}, {}, TODAY, tmp_path)["005930"]
        assert result["issues"] == []
        assert result["ratios"]["per"] == {"n": 2, "min": 10, "median": 15, "max": 20}
        assert result["ratios"]["pbr"]["n"] == 1
        assert result["quarters"][0]["fcf"] == 50
        assert result["eps_consensus"]["2027"]["eps"] == 200
        item = result["eps_consensus"]["2028"]
        assert item["eps"] == 150 and item["source"] == "FnGuide"
        assert item["revision_1m_pct"] == 50 and item["revision_3m_pct"] == -25
        forward = result["forward"]
        assert forward["pbr_12m"] == 1.08 and forward["bps_12m"] == 169329
        assert forward["quote_date"] == "2026-12-24" and "pbr_reason" not in forward
        assert forward["per_12m"] == 2.55 and forward["estimated_per_12m"] != 2.55
    assert yahoo.call_count == 2 and web.call_count == 4
    with pytest.raises(ValueError):
        vf.valuation_history(RATIOS, "kosdaq", "005930", TODAY)


def test_value_flows_history_and_kosdaq_diagnostics(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mv.time, "sleep", lambda _: None)
    index = pd.bdate_range(end="2026-12-24", periods=420)
    dates = index.strftime("%Y%m%d").tolist()
    bars = [dict(date=d, open=80, high=100, low=60, close=75, value=10000, volume=1000,
                 market_cap=50000, foreign_investor_volume=100, institution_volume=30) for d in dates]
    # Today's prices must not leak into the previous session's valuation.
    bars.append(dict(bars[-1], date="20261225", close=990, high=1000))
    db_path = tmp_path / "prices.db"
    with sqlite3.connect(db_path) as db:
        pd.DataFrame(bars[:-1]).assign(ticker="005930").to_sql("stock_price", db)
    before = db_path.read_bytes()
    broker = Mock()
    broker.get_historical_stock_data.return_value = {"ticker": "0009K0", "data": bars}
    broker.get_investor_trade_trends2.return_value = {
        day: dict(foreign_total=100, institution=-50) for day in dates[-10:]}
    market = MarketTrend.__new__(MarketTrend)
    market.ls_openapi = broker
    monkeypatch.setattr(market, "_recent_foreign_trading_days", lambda: list(index[-10:].date))
    flow = {}
    kospi = [("005930", "삼성전자")]
    market.generate_top_foreign_net_buy_report(10, kospi, [], flow_data=flow)
    expected = {"foreign_total": 1000, "institution": -500}
    assert flow["amounts"]["005930"] == expected
    prepared = ({"0009K0": "테스트"}, {"source": "KIS"}, {})
    for _ in range(2):
        doc = mv.collect_value(kospi, prepared, flow, pd.Series(100, index=index), broker,
                               db_path=db_path, cache=tmp_path / "cache", now=TODAY)
        json.dumps(doc, allow_nan=False)
        assert doc["diagnosed_count"] == 1 and doc["stock_count"] == 2
        assert doc["coverage"]["foreign_net_pct_cap"] == 2
        for row in doc["stocks"]:
            assert row["market"]["foreign_net_pct_cap"] == 2
            assert row["market"]["institution_net_pct_cap"] == -1
            assert row["market"]["drawdown_52w_pct"] == -25
        diagnostic = doc["stocks"][1]["diagnostics"]
        assert diagnostic["ma200"]["metrics"]["foreign_flow_20d"] == 2000
        assert diagnostic["first_base"]["conditions"][0][4] == "KIS"
        assert diagnostic["first_base"]["order_eligible"] is False
    assert db_path.read_bytes() == before
    assert broker.get_historical_stock_data.call_count == 1
    assert [c.args[0] for c in broker.get_investor_trade_trends2.call_args_list] == ["005930", "0009K0", "0009K0"]


def test_no_stale_market_cap_or_incomplete_window():
    dates = pd.bdate_range(end="2026-12-24", periods=270)
    keys = dates[-10:].strftime("%Y%m%d").tolist()
    trends = {k: dict(foreign_total=-30, institution=10) for k in keys}
    trends[keys[2]]["institution"] = "nan"
    amounts = mv.flow_amounts(trends, keys)
    assert amounts == {"foreign_total": -300, "institution": None}
    frame = pd.DataFrame(dict(close=80, high=100, market_cap=10000), index=dates)
    assert mv._price_metrics(frame.iloc[:-1], dates, dates[-1], amounts)["foreign_net_pct_cap"] is None
    frame.loc[dates[-8], "high"] = None
    result = mv._price_metrics(frame, dates, dates[-1], amounts)
    assert result["drawdown_52w_pct"] is None and result["foreign_net_pct_cap"] == -3


def test_interior_gap_requests_long_history_and_keeps_latest_close(tmp_path):
    index = pd.bdate_range(end="2026-12-24", periods=300)
    dates = index.strftime("%Y%m%d").tolist()
    bars = [dict.fromkeys(mv.PRICE_COLUMNS, 100) | {"date": day, "close": 80} for day in dates]
    bars[-150]["high"] = 200
    db_path = tmp_path / "prices.db"
    with sqlite3.connect(db_path) as db:
        pd.DataFrame(bars).drop(index=150).assign(ticker="005930").to_sql("stock_price", db)
    broker = Mock()
    broker.get_historical_stock_data.return_value = {"ticker": "005930", "data": bars}
    flow = {"dates": dates[-10:], "amounts": {"005930": {}}}
    result = mv.collect_value([("005930", "삼성전자")], ({}, {"source": "KIS"}, {}), flow,
                              pd.Series(100, index=index), broker, now=TODAY,
                              db_path=db_path, cache=tmp_path / "cache")
    broker.get_historical_stock_data.assert_called_once_with("005930", "삼성전자", 420)
    assert result["stocks"][0]["market"]["drawdown_52w_pct"] == -60


def test_annual_fallback_when_ratio_page_is_unavailable(tmp_path, monkeypatch):
    source = fundamentals()
    for metric in ["annualPeRatio", "annualPbRatio"]:
        source["timeseries"]["result"].append({
            "meta": {"symbol": ["005930.KS"], "type": [metric]},
            metric: [dict(asOfDate=f"{year}-12-31", periodType="12M", reportedValue={"raw": value})
                     for year, value in [(2020, 200), (2024, 11), (2025, 15)]],
        })
    monkeypatch.setattr("yfinance.data.YfData.get_raw_json", Mock(side_effect=[summary(), source]))
    monkeypatch.setattr(vf.requests.Session, "get", Mock(side_effect=OSError("offline")))
    monkeypatch.setattr(vf.time, "sleep", lambda _: None)
    row = vf.collect_public({"005930": "삼성전자"}, {}, TODAY, tmp_path)["005930"]
    assert row["ratios"]["source"] == "Yahoo"
    assert row["ratios"]["pbr"]["n"] == 2 and row["ratios"]["per"]["median"] == 13
    assert row["issues"] == ["ratios:OSError", "fn_consensus:OSError", "fn_forward:OSError"]
    assert row["forward"]["pbr_12m"] is None and row["eps_consensus"]["2028"] is None
