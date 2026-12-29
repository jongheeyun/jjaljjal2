from datetime import date, datetime
from pathlib import Path
import sqlite3
from unittest.mock import AsyncMock, Mock

from bs4 import BeautifulSoup
import pytest

from quant import market_trend
from quant.annual_returns import load_annual_returns


def make_db(path, rows):
    path.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(path)
    with db:
        db.execute("""CREATE TABLE stock_price (
            ticker TEXT, date DATE, close REAL, diff REAL, PRIMARY KEY (ticker, date)
        )""")
        db.executemany("INSERT INTO stock_price VALUES (?, ?, ?, ?)", rows)
    db.close()


def test_calendar_year_includes_first_session_and_handles_price_resets(tmp_path):
    db = tmp_path / "prices.db"
    dates = [20221229, 20230102, 20230615, 20231228]
    samples = {
        "normal": [(110, 0), (120, 9.09), (150, 25), (135, -10)],
        "reverse_split": [(100, 0), (110, 10), (1100, 0), (1210, 10)],
        "split": [(100, 0), (100, 0), (55, 10), (44, -20)],
        "new": [None, (100, 0), (130, 30), (169, 30)],
        "gap": [(100, 0), None, (130, 30), (169, 30)],
        "zero": [(0, 0), (100, 0), (130, 30), (169, 30)],
        "bad_diff": [(100, 0), (100, None), (130, 30), (169, 30)],
        "missing_end": [(100, 0), (100, 0), (130, 30), None],
    }
    make_db(db, [(ticker, day, *row) for ticker, rows in samples.items()
                 for day, row in zip(dates, rows) if row is not None])
    annual = load_annual_returns(samples, datetime(2025, 1, 1), db)
    assert annual[2023].returns == pytest.approx({"normal": 135 / 110 - 1, "reverse_split": 0.21, "split": -0.12})
    assert annual[2024].returns == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("today", [datetime(2026, 6, 10, 16), datetime(2027, 1, 4, 16)])
async def test_menu_13_current_and_previous_two_years_five_per_market(tmp_path, monkeypatch, today):
    monkeypatch.chdir(tmp_path)
    clock = Mock(wraps=datetime)
    clock.now.return_value = today
    monkeypatch.setattr(market_trend, "datetime", clock)
    market = market_trend.MarketTrend.__new__(market_trend.MarketTrend)
    market.ls_openapi = None
    kospi = [(f"0{i:05}", f"코스피{i}") for i in range(6)]
    kosdaq = [(f"1{i:05}", f"코스닥{i}") for i in range(6)]
    rows = []
    for code, _ in kospi + kosdaq:
        close = 100
        rows.append((code, 20221229, close, 0))
        for year in range(2023, 2028):
            rate = int(code[-1]) * (1 if year % 2 else -1)
            close *= 1 + rate / 100
            rows.extend([(code, year * 10000 + 102, close, rate), (code, year * 10000 + 1229, close, 0)])
    make_db(Path("db/stock.db"), rows)
    options = iter(["13", "q"])
    monkeypatch.setattr("builtins.input", lambda _: next(options))
    sent = []

    async def capture(path):
        sent.append(BeautifulSoup(Path(path).read_text(encoding="utf-8"), "html.parser"))

    await market.display_market_trend_menu(kospi, kosdaq, AsyncMock(), AsyncMock(), capture)
    assert len(sent) == 1
    page = sent[0]
    years = [today.year - n for n in (0, 1, 2)]
    assert [h.text for h in page.select("h2")] == [page.title.text, *(f"{y}년" for y in years)]
    assert f"{today.year}-01-01 ~ {today.year}-01-02" in page.text
    assert f"{today.year - 1}-01-01 ~ {today.year - 1}-12-31" in page.text
    assert page.text.count("연초 대비 수익률") == 2
    assert len(page.select("table")) == 6
    for i, table in enumerate(page.select("table")):
        year = years[i // 2]
        prefix = "코스피" if i % 2 == 0 else "코스닥"
        expected = range(5, 0, -1) if year % 2 else range(5)
        assert [link.text for link in table.select("a")] == [f"{prefix}{n}" for n in expected]
        assert table.select_one("strong").text == ("+5.00%" if year % 2 else "+0.00%")
        assert table.a["href"].startswith("https://stockeasy.intellio.kr/stock-analysis/stock-info/")
    assert not list(Path("reports").glob("*.html"))


def test_ytd_cutoff_excludes_intraday_and_future_rows(tmp_path):
    db = tmp_path / "prices.db"
    make_db(db, [("A", 20251230, 100, 0), ("A", 20260102, 120, 20),
                 ("A", 20260105, 108, -10), ("A", 20260106, 135, 25)])
    broker = Mock()
    names = {"A": "테스트"}
    before = load_annual_returns(names, datetime(2026, 1, 5, 15, 29), db, broker=broker)[2026]
    after = load_annual_returns(names, datetime(2026, 1, 5, 15, 30), db, broker=broker)[2026]
    assert before.end == date(2026, 1, 2)
    assert before.returns["A"] == pytest.approx(0.20)
    assert after.end == date(2026, 1, 5)
    assert after.returns["A"] == pytest.approx(0.08)
    assert not broker.mock_calls


def test_latest_session_supplements_in_memory_and_skips_missing_stock(tmp_path):
    db = tmp_path / "prices.db"
    names = {"A": "가", "B": "나"}
    make_db(db, [(code, day, close, diff) for code in names for day, close, diff in
                 [(20251230, 100, 0), (20260102, 110, 10), (20261210, 121, 10)]])
    original = db.read_bytes()
    broker = Mock()
    broker.get_daily_kospi200.return_value = {
        "t8429OutBlock": {"shcode": "101"},
        "t8429OutBlock1": [{"date": "20261211", "close": 700}],
    }
    broker.get_historical_stock_data.side_effect = [
        {"data": [{"date": "20261211", "close": 133.1, "diff": 10}]},
        {"data": [{"date": "20261210", "close": 121, "diff": 10}]},
    ]
    period = load_annual_returns(names, datetime(2026, 12, 13, 12), db, broker=broker)[2026]
    assert period.end == date(2026, 12, 11)
    assert period.returns == pytest.approx({"A": 0.331})
    assert db.read_bytes() == original
    broker.get_historical_stock_data.side_effect = ValueError("unavailable")
    fallback = load_annual_returns(names, datetime(2026, 12, 13, 12), db, broker=broker)[2026]
    assert fallback.end == date(2026, 12, 10)
    assert fallback.returns == pytest.approx({"A": 0.21, "B": 0.21})
    assert fallback.warning


def test_new_year_no_session_yet(tmp_path):
    db = tmp_path / "prices.db"
    make_db(db, [("A", 20251230, 100, 0), ("A", 20260102, 110, 10)])
    annual = load_annual_returns({"A": "가"}, datetime(2026, 1, 1, 16), db, broker=Mock())
    assert list(annual) == [2026, 2025, 2024]
    assert annual[2026].end is None
    assert not annual[2026].returns
