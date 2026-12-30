"""Tests for Strategy 4 15:30 daily HTML report and scheduler."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from main import _next_strategy4_daily_report_time
from quant.strategy4 import Strategy4, Strategy4Config
from quant.strategy4_daily_report import (
    Strategy4DailyReport,
    format_daily_report_telegram_message,
)
from quant.strategy4_live import (
    Strategy4LiveConfig,
    Strategy4LiveExecutor,
)
from quant.strategy4_trade_report import Strategy4TradeReporter
from tests.test_strategy4_live import FakeBroker, _make_histories


def test_scheduler_waits_for_1530_and_skips_after_close_or_weekend():
    assert _next_strategy4_daily_report_time(datetime(2026, 12, 30, 10, 0)) == datetime(
        2026, 12, 30, 15, 30
    )
    assert _next_strategy4_daily_report_time(datetime(2026, 12, 30, 15, 30)) == datetime(
        2026, 12, 30, 15, 30
    )
    assert _next_strategy4_daily_report_time(datetime(2026, 12, 30, 15, 31)) == datetime(
        2026, 12, 31, 15, 30
    )
    assert _next_strategy4_daily_report_time(
        datetime(2026, 12, 30, 10, 0),
        sent_dates={date(2026, 12, 30)},
    ) == datetime(2026, 12, 31, 15, 30)
    # Friday after close moves to Monday 15:30
    assert _next_strategy4_daily_report_time(datetime(2026, 12, 25, 16, 0)) == datetime(
        2026, 12, 28, 15, 30
    )


def test_daily_html_report_includes_same_day_buys_sells_and_holdings(tmp_path: Path):
    histories, bull_bench, _ = _make_histories({"005930": 0.0045, "000660": 0.0040})
    broker = FakeBroker(
        cash=40_000_000.0,
        holdings={
            # Non-Strategy4 manual holding MUST NOT appear in Strategy 4 report
            "035420": {
                "name": "NAVER",
                "quantity": 10,
                "sellable_quantity": 10,
                "price": 200_000.0,
                "evaluation_amount": 2_000_000.0,
            }
        },
        quotes={
            "005930": {"price": 100_000.0, "name": "삼성전자"},
            "000660": {"price": 200_000.0, "name": "SK하이닉스"},
        },
    )
    state_path = tmp_path / "strategy4_live_state.json"
    buy_csv = tmp_path / "strategy4_buy_events.csv"
    sell_csv = tmp_path / "strategy4_completed_trades.csv"
    out_dir = tmp_path / "reports"

    reporter = Strategy4TradeReporter(
        output_dir=out_dir,
        ledger_path=sell_csv,
        buy_ledger_path=buy_csv,
    )
    executor = Strategy4LiveExecutor(
        broker=broker,
        strategy=Strategy4(Strategy4Config(unit_pct=0.20, max_positions=2)),
        live_config=Strategy4LiveConfig(
            state_path=state_path,
            max_investment_amount=10_000_000.0,
        ),
        reporter=reporter,
    )
    names = {"005930": "삼성전자", "000660": "SK하이닉스"}

    # 09:05 rebalance buys 005930 and 000660
    executor.execute_rebalance(
        histories, bull_bench, names, at=datetime(2026, 12, 30, 9, 5)
    )
    assert buy_csv.exists()

    # 11:00 000660 hits -8% hard stop and sells on the same day
    broker.quotes["000660"]["price"] = 183_000.0
    executor.monitor_active_stops(at=datetime(2026, 12, 30, 11, 0))
    assert "000660" not in executor.state.positions
    assert "005930" in executor.state.positions

    # 15:30 closing quote for remaining holding 005930 rises +5%
    broker.quotes["005930"]["price"] = 105_000.0

    html_reporter = Strategy4DailyReport(
        output_dir=out_dir,
        state_path=state_path,
        buy_ledger_path=buy_csv,
        sell_ledger_path=sell_csv,
        strategy_config=Strategy4Config(unit_pct=0.20, max_positions=2),
    )
    summary = html_reporter.generate_daily(
        "20261230",
        quote_lookup=broker.get_current_stock_data,
        generated_at=datetime(2026, 12, 30, 15, 30, 0),
    )

    assert summary.report_date == "2026-12-30"
    assert summary.buy_count == 2  # Both 005930 and 000660 were bought today
    assert summary.sell_count == 1  # 000660 stopped out today
    assert summary.holding_count == 1  # Only 005930 remains held
    assert summary.realized_pnl < 0
    assert summary.unrealized_pnl > 0
    assert summary.total_evaluation == pytest.approx(
        executor.state.positions["005930"].position.quantity * 105_000.0
    )

    html_text = Path(summary.report_path).read_text(encoding="utf-8")
    assert "전략4 일일 투자 보고서" in html_text
    assert "1. 당일 매수 내역" in html_text
    assert "2. 당일 매도(청산) 내역" in html_text
    assert "3. 현재 보유종목 현황 (전략4)" in html_text
    assert "삼성전자" in html_text
    assert "SK하이닉스" in html_text
    assert "하드 손절(-8%)" in html_text
    assert "https://stockeasy.intellio.kr/stock-analysis/stock-info/005930" in html_text
    assert "https://stockeasy.intellio.kr/stock-analysis/stock-info/000660" in html_text
    # Manual holding NAVER must never leak into Strategy 4 report
    assert "035420" not in html_text
    assert "NAVER" not in html_text

    tg_text = format_daily_report_telegram_message(summary)
    assert "전략4 일일 투자 보고서" in tg_text
    assert "당일 매수: 2건" in tg_text
    assert "당일 매도: 1건" in tg_text
    assert "현재 보유: 1종목" in tg_text


def test_daily_html_report_handles_empty_state_and_quote_fallback(tmp_path: Path):
    html_reporter = Strategy4DailyReport(
        output_dir=tmp_path / "reports",
        state_path=tmp_path / "missing_state.json",
        buy_ledger_path=tmp_path / "missing_buys.csv",
        sell_ledger_path=tmp_path / "missing_sells.csv",
    )
    summary = html_reporter.generate_daily("2026-12-30")
    assert summary.buy_count == 0
    assert summary.sell_count == 0
    assert summary.holding_count == 0
    text = Path(summary.report_path).read_text(encoding="utf-8")
    assert "당일 매수 체결 내역이 없습니다." in text
    assert "당일 매도 체결 내역이 없습니다." in text
    assert "현재 전략4가 보유 중인 종목이 없습니다." in text
    assert "정상 가동" in text
