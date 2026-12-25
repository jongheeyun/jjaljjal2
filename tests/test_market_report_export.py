import json
from pathlib import Path

import pytest

from quant.market_breadth import assess_breadth
from quant.market_report_export import export_reports
from quant.market_trend import MarketTrend


def card(key, path):
    return dict(id=key, title=key, desc="설명", filename=Path(path).name)


def test_stock_sections_etf_returns_and_scores(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    market = MarketTrend.__new__(MarketTrend)
    url = market._get_naver_finance_url("005930")
    stocks = market._generate_html_report(
        "주봉 정배열", "weekly", "KOSPI", [("005930", "삼성전자 (4주)", url)], "KOSDAQ", [],
    )
    etf = market._generate_etf_html_report(
        "ETF", "etf", [{"name": "A | B", "code": "0001A0", "returns": {"1D": -1.25, "1W": 2, "1Y": 0}}],
    )
    score = market._generate_html_table("KOSPI 200 Top 15", [dict(
        ticker="005930", name="삼성전자", url=url, daily_bullish="O", weekly_bullish="O",
        volume_analysis="X", stoch_buy="X", macd_rising="X", high_52w="X", relative_strength="X",
        consecutive_buy="O", total_score=4,
    )])
    scores = market._write_html_report("종합 점수", "scores", score)
    cards = [card("weekly", stocks), card("etf", etf), card("scores", scores)]
    files = export_reports(cards, "2026-12-24T16:00:00+09:00", tmp_path / "archive")
    reports = json.loads(files["market_report.json"])["reports"]
    weekly = reports["weekly"]["blocks"]
    assert weekly[-4:] == [
        {"heading": "KOSPI"}, {"columns": ["종목코드", "종목명"], "rows": [["005930", "삼성전자 (4주)"]]},
        {"heading": "KOSDAQ"}, {"text": "해당 종목이 없습니다."},
    ]
    assert reports["etf"]["blocks"][-1]["rows"] == [
        ["0001A0", "A | B", "-1.2%", "+2.0%", "-", "-", "-", "-", "+0.0%"]
    ]
    table = reports["scores"]["blocks"][-1]
    assert table["columns"][0] == "티커" and len(table["columns"]) == 11
    assert table["rows"][0] == ["005930", "삼성전자", "O", "O", "X", "X", "X", "X", "X", "O", "4"]
    assert r"A \| B" in files["market_report.md"]
    assert "sortTable" not in files["market_report.json"]


def test_missing_source_isolated_from_empty_result_and_archive_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("reports").mkdir()
    Path("reports/empty.html").write_text("<p>해당 종목이 없습니다.</p>")
    Path("blocked").write_text("existing")
    cards = [card("missing", "missing.html"), card("empty", "empty.html")]
    files = export_reports(cards, "2026-12-24", Path("blocked"))
    reports = json.loads(files["market_report.json"])["reports"]
    assert reports["missing"]["status"] == "export_error"
    assert reports["empty"]["status"] == "ok"
    assert "변환 실패" in files["market_report.md"]
    assert Path("blocked").read_text() == "existing"


@pytest.mark.parametrize("ewi,ratio,badge,market", [
    (100, 51, "safe", "safe"), (100, 50, "warn", "warn"), (100, 40, "danger", "warn"),
    (99, 51, "safe", "warn"), (99, 40, "danger", "danger"),
])
def test_breadth_matches_dashboard_thresholds(ewi, ratio, badge, market):
    latest = dict(kospi=102, ewi_norm=ewi, ewi_ma200_norm=100, breadth_ratio=ratio)
    metrics = assess_breadth([{"kospi": 100}, latest])
    assert metrics["ratio"]["level"] == badge
    assert metrics["assessment"]["level"] == market
    assert metrics["kospi_change_pct"] == 2
    assert assess_breadth([latest])["kospi_change_pct"] is None


def test_foreign_ranking_preserves_units_order_and_exclusions(tmp_path, monkeypatch):
    from datetime import date
    from quant.market_report_export import build_report

    monkeypatch.chdir(tmp_path)
    market = MarketTrend.__new__(MarketTrend)
    days = [date(2026, 11, 2), date(2026, 11, 13)]
    monkeypatch.setattr(market, "_recent_foreign_trading_days", lambda: days)
    results = iter([([("000660", "SK하이닉스", 1234.56)], 1), ([], 0)])
    monkeypatch.setattr(market, "get_investor_trade_trends_top_stocks", lambda *args: next(results))
    path = market.generate_top_foreign_net_buy_report(10, [("000660", "SK하이닉스"), ("005930", "삼성전자")],
                                                      [("000001", "테스트")])
    blocks = build_report([card("foreign_net_buy", path)], "2026-11-13")["reports"]["foreign_net_buy"]["blocks"]
    assert "2026-11-02 ~ 2026-11-13" in blocks[2]["text"]
    assert blocks[3] == {"heading": "KOSPI200"}
    assert "1종목 제외" in blocks[4]["text"]
    assert blocks[5]["columns"][-1] == "누적 순매수 금액(억원)"
    assert blocks[5]["rows"] == [["000660", "1", "SK하이닉스", "1,234.56"]]
    assert blocks[6:] == [{"heading": "KOSDAQ150"}, {"text": "순매수 종목이 없습니다."}]
