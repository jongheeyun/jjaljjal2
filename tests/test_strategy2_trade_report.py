import csv
from datetime import datetime

from quant.strategy2_backtesting import ExitExecution, TradeRecord
from quant.strategy2_position import ExitReason
from quant.strategy2_trade_report import Strategy2TradeReporter


def make_trade(
    ticker="005930",
    entry_date=datetime(2026, 8, 1),
    exit_date=datetime(2026, 8, 21),
    winner_reached=True,
    winner_realized=True,
):
    return TradeRecord(
        ticker=ticker,
        entry_date=entry_date,
        exit_date=exit_date,
        entry_price=100.0,
        exit_price=130.0,
        quantity=10,
        entry_budget_multiplier=0.5,
        pnl_amount=300.0,
        return_pct=30.0,
        exit_reason=ExitReason.DAILY_MA60_EXIT,
        winner_reached=winner_reached,
        winner_realized=winner_realized,
        highest_price=150.0,
        exit_executions=(
            ExitExecution(
                date=datetime(2026, 8, 15),
                price=140.0,
                quantity=2,
                reason=ExitReason.DAILY_MA10_PARTIAL,
            ),
            ExitExecution(
                date=exit_date,
                price=127.5,
                quantity=8,
                reason=ExitReason.DAILY_MA60_EXIT,
            ),
        ),
    )


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def test_backtest_report_contains_requested_trade_details(tmp_path):
    reporter = Strategy2TradeReporter(
        output_dir=tmp_path / "reports",
        ledger_path=tmp_path / "ledger.csv",
    )

    path, count = reporter.write_backtest_report(
        [make_trade()],
        "20260101",
        "20260821",
        {"005930": "삼성전자"},
    )
    rows = read_rows(path)

    assert count == 1
    assert rows[0]["종목명"] == "삼성전자"
    assert rows[0]["매수일"] == "2026-08-01"
    assert rows[0]["매도일"] == "2026-08-21"
    assert rows[0]["수익률(%)"] == "30.0000"
    assert rows[0]["3R도달여부"] == "Y"
    assert rows[0]["3R이상실현승리"] == "Y"
    assert rows[0]["매도사유"] == "60일 이동평균 하회(전량 매도)"
    assert rows[0]["적용예산배율"] == "0.50"
    assert "10일 이동평균 하회" in rows[0]["분할매도내역"]


def test_daily_report_filters_exit_date_and_deduplicates_retries(tmp_path):
    reporter = Strategy2TradeReporter(
        output_dir=tmp_path / "reports",
        ledger_path=tmp_path / "ledger.csv",
    )
    todays_trade = make_trade()
    old_trade = make_trade(
        ticker="000660",
        entry_date=datetime(2026, 7, 1),
        exit_date=datetime(2026, 8, 20),
        winner_reached=False,
        winner_realized=False,
    )

    assert reporter.record_completed_trade(todays_trade, "삼성전자") is True
    assert reporter.record_completed_trade(todays_trade, "삼성전자") is False
    assert reporter.record_completed_trade(old_trade, "SK하이닉스") is True

    path, count = reporter.write_daily_report("20260821")
    rows = read_rows(path)

    assert count == 1
    assert [row["종목코드"] for row in rows] == ["005930"]


def test_daily_report_writes_headers_when_no_trade_exists(tmp_path):
    reporter = Strategy2TradeReporter(
        output_dir=tmp_path / "reports",
        ledger_path=tmp_path / "missing.csv",
    )

    path, count = reporter.write_daily_report("2026-08-21")

    assert count == 0
    assert read_rows(path) == []
