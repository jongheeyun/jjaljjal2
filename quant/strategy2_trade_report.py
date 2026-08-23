"""CSV trade journal and reports for Strategy 2.

The backtester and a future live executor share the same report schema.  Live
execution should call :meth:`record_completed_trade` whenever a position is fully
closed; the 15:30 scheduler can then create a report without trying to infer
Strategy 2 state from the broker's generic order history.
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Mapping, Optional, Tuple

from quant.strategy2_backtesting import TradeRecord
from quant.strategy2_position import ExitReason


class Strategy2TradeReporter:
    """Persist completed trades and create Excel-friendly CSV reports."""

    FIELDNAMES = (
        "종목코드",
        "종목명",
        "매수일",
        "매도일",
        "매수가",
        "평균매도가",
        "수량",
        "손익금액",
        "수익률(%)",
        "3R도달여부",
        "3R이상실현승리",
        "매도사유",
        "적용예산배율",
        "보유중최고가",
        "분할매도내역",
    )

    EXIT_REASON_LABELS = {
        ExitReason.INITIAL_STOP: "초기 손절(-1R)",
        ExitReason.BREAKEVEN_STOP: "본전 손절(2R 도달 후)",
        ExitReason.DAILY_MA10_PARTIAL: "10일 이동평균 하회(20% 매도)",
        ExitReason.DAILY_MA20_PARTIAL: "20일 이동평균 하회(30% 추가 매도)",
        ExitReason.DAILY_MA60_EXIT: "60일 이동평균 하회(전량 매도)",
        ExitReason.END_OF_TEST: "백테스트 종료일 청산",
    }

    def __init__(
        self,
        output_dir: str | Path = "reports/strategy2",
        ledger_path: str | Path = "data/strategy2_completed_trades.csv",
    ):
        self.output_dir = Path(output_dir)
        self.ledger_path = Path(ledger_path)

    def write_backtest_report(
        self,
        trades: Iterable[TradeRecord],
        start_date: str,
        end_date: str,
        ticker_names: Optional[Mapping[str, str]] = None,
    ) -> Tuple[str, int]:
        """Write every completed backtest trade to one detailed CSV."""
        rows = [
            self._trade_to_row(trade, ticker_names or {})
            for trade in trades
        ]
        path = self.output_dir / (
            f"strategy2_backtest_trades_{start_date}_{end_date}.csv"
        )
        self._write_rows(path, rows)
        return str(path.resolve()), len(rows)

    def record_completed_trade(
        self,
        trade: TradeRecord,
        ticker_name: str = "",
    ) -> bool:
        """Append one fully closed live trade unless it is already recorded.

        Returns ``True`` when a new row was appended and ``False`` for a duplicate.
        A stable key prevents a retry after a process/network error from duplicating
        the same trade in the daily report.
        """
        row = self._trade_to_row(trade, {trade.ticker: ticker_name})
        existing_keys = set()
        if self.ledger_path.exists():
            with self.ledger_path.open("r", encoding="utf-8-sig", newline="") as file:
                existing_keys = {
                    self._row_key(existing)
                    for existing in csv.DictReader(file)
                }
        if self._row_key(row) in existing_keys:
            return False

        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        write_header = not self.ledger_path.exists() or self.ledger_path.stat().st_size == 0
        with self.ledger_path.open("a", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=self.FIELDNAMES)
            if write_header:
                writer.writeheader()
            writer.writerow(row)
        return True

    def write_daily_report(self, report_date: date | datetime | str) -> Tuple[str, int]:
        """Write trades fully closed on ``report_date`` to the 15:30 report."""
        normalized_date = self._normalize_date(report_date)
        rows = []
        if self.ledger_path.exists():
            with self.ledger_path.open("r", encoding="utf-8-sig", newline="") as file:
                rows = [
                    row
                    for row in csv.DictReader(file)
                    if row.get("매도일") == normalized_date
                ]

        compact_date = normalized_date.replace("-", "")
        path = self.output_dir / f"strategy2_daily_trades_{compact_date}.csv"
        self._write_rows(path, rows)
        return str(path.resolve()), len(rows)

    @classmethod
    def _trade_to_row(
        cls,
        trade: TradeRecord,
        ticker_names: Mapping[str, str],
    ) -> dict:
        executions = " | ".join(
            f"{execution.date:%Y-%m-%d} "
            f"{cls.EXIT_REASON_LABELS.get(execution.reason, execution.reason.value)} "
            f"{execution.quantity}주@{execution.price:.2f}원"
            for execution in trade.exit_executions
        )
        return {
            "종목코드": trade.ticker,
            "종목명": ticker_names.get(trade.ticker, ""),
            "매수일": trade.entry_date.strftime("%Y-%m-%d"),
            "매도일": trade.exit_date.strftime("%Y-%m-%d"),
            "매수가": f"{trade.entry_price:.2f}",
            "평균매도가": f"{trade.exit_price:.2f}",
            "수량": str(trade.quantity),
            "손익금액": f"{trade.pnl_amount:.2f}",
            "수익률(%)": f"{trade.return_pct:.4f}",
            "3R도달여부": "Y" if trade.winner_reached else "N",
            "3R이상실현승리": "Y" if trade.winner_realized else "N",
            "매도사유": cls.EXIT_REASON_LABELS.get(
                trade.exit_reason, trade.exit_reason.value
            ),
            "적용예산배율": f"{trade.entry_budget_multiplier:.2f}",
            "보유중최고가": f"{trade.highest_price:.2f}",
            "분할매도내역": executions,
        }

    @classmethod
    def _write_rows(cls, path: Path, rows: Iterable[dict]):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=cls.FIELDNAMES)
            writer.writeheader()
            writer.writerows(rows)

    @staticmethod
    def _normalize_date(value: date | datetime | str) -> str:
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, date):
            return value.strftime("%Y-%m-%d")
        for date_format in ("%Y-%m-%d", "%Y%m%d"):
            try:
                return datetime.strptime(value, date_format).strftime("%Y-%m-%d")
            except ValueError:
                continue
        raise ValueError("report_date must be YYYY-MM-DD or YYYYMMDD")

    @staticmethod
    def _row_key(row: Mapping[str, str]) -> tuple:
        return (
            row.get("종목코드", ""),
            row.get("매수일", ""),
            row.get("매도일", ""),
            row.get("수량", ""),
            row.get("평균매도가", ""),
        )
