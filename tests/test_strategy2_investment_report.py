from datetime import datetime

import pytest

from quant.strategy2_backtesting import ExitExecution, TradeRecord
from quant.strategy2_investment_report import Strategy2InvestmentReport
from quant.strategy2_position import ExitReason
from quant.strategy2_trade_report import Strategy2TradeReporter


def make_trade(
    ticker,
    exit_date,
    pnl_amount,
    return_pct,
    budget_multiplier,
    winner_realized,
):
    return TradeRecord(
        ticker=ticker,
        entry_date=datetime(2026, 7, 1),
        exit_date=exit_date,
        entry_price=100.0,
        exit_price=100.0 * (1 + return_pct / 100.0),
        quantity=10,
        entry_budget_multiplier=budget_multiplier,
        pnl_amount=pnl_amount,
        return_pct=return_pct,
        exit_reason=(
            ExitReason.DAILY_MA60_EXIT
            if winner_realized
            else ExitReason.INITIAL_STOP
        ),
        winner_reached=winner_realized,
        winner_realized=winner_realized,
        highest_price=135.0 if winner_realized else 102.0,
        exit_executions=(
            ExitExecution(
                date=exit_date,
                price=100.0 * (1 + return_pct / 100.0),
                quantity=10,
                reason=(
                    ExitReason.DAILY_MA60_EXIT
                    if winner_realized
                    else ExitReason.INITIAL_STOP
                ),
            ),
        ),
    )


def test_monthly_report_reads_daily_csv_and_renders_analysis(tmp_path):
    report_dir = tmp_path / "daily"
    ledger_path = tmp_path / "ledger.csv"
    daily_reporter = Strategy2TradeReporter(report_dir, ledger_path)
    trades = [
        make_trade("005930", datetime(2026, 8, 5), 300.0, 30.0, 1.0, True),
        make_trade("000660", datetime(2026, 8, 20), -70.0, -7.0, 0.5, False),
        make_trade("035420", datetime(2026, 7, 31), 100.0, 10.0, 1.0, False),
    ]
    names = {"005930": "삼성전자", "000660": "SK하이닉스", "035420": "NAVER"}
    for trade in trades:
        daily_reporter.record_completed_trade(trade, names[trade.ticker])
        daily_reporter.write_daily_report(trade.exit_date)

    reporter = Strategy2InvestmentReport(report_dir, tmp_path / "output")
    path, count = reporter.generate("202608")
    rendered = open(path, encoding="utf-8").read()

    assert count == 2
    assert "전략2 투자 보고서" in rendered
    assert "2026년 08월" in rendered
    assert "삼성전자 (005930)" in rendered
    assert "SK하이닉스 (000660)" in rendered
    assert "NAVER" not in rendered
    assert "Profit Factor" in rendered
    assert "적용 예산 배율별 성과" in rendered
    assert "분석 결과와 다음 실험 제안" in rendered
    assert "완료 거래 2건" in rendered

    daily_path, daily_count = reporter.generate_daily("20260805")
    daily_rendered = open(daily_path, encoding="utf-8").read()
    assert daily_count == 1
    assert "전략2 일일 거래 상세보고서" in daily_rendered
    assert "2026년 08월 05일" in daily_rendered
    assert "삼성전자 (005930)" in daily_rendered
    assert "SK하이닉스" not in daily_rendered


def test_monthly_report_handles_empty_month(tmp_path):
    reporter = Strategy2InvestmentReport(
        tmp_path / "missing",
        tmp_path / "output",
    )

    path, count = reporter.generate("202608")
    rendered = open(path, encoding="utf-8").read()

    assert count == 0
    assert "선택한 달에 완료된 거래가 없어" in rendered
    assert "표시할 거래가 없습니다" in rendered


def test_monthly_report_rejects_invalid_month(tmp_path):
    reporter = Strategy2InvestmentReport(tmp_path, tmp_path)

    with pytest.raises(ValueError, match="YYYYMM"):
        reporter.generate("2026-08")
