"""CSV trade journal and backtest/live reports for Strategy 4."""

from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Mapping, Optional, Tuple

from quant.strategy4 import Strategy4ExitReason
from quant.strategy4_backtesting import Strategy4TradeRecord


class Strategy4TradeReporter:
    """Persist completed Strategy 4 trades and write Excel-friendly CSV reports."""

    FIELDNAMES = (
        "종목코드",
        "종목명",
        "매수일",
        "매도일",
        "매수가",
        "매도가",
        "수량",
        "매수비용",
        "순매도금액",
        "손익금액",
        "수익률(%)",
        "보유일수",
        "매도사유",
        "보유중최고가",
        "거래후종목유닛",
    )

    EXIT_REASON_LABELS = {
        Strategy4ExitReason.STOP_LOSS: "하드 손절(-8%)",
        Strategy4ExitReason.RANK_EXIT: "모멘텀 순위 이탈(Top 12 밖)",
        Strategy4ExitReason.UNIT_TRIM: "허용 유닛 축소(최하위 매도)",
        Strategy4ExitReason.END_OF_TEST: "백테스트 종료일 청산",
    }

    def __init__(
        self,
        output_dir: str | Path = "reports/strategy4",
        ledger_path: str | Path = "data/strategy4_completed_trades.csv",
    ):
        self.output_dir = Path(output_dir)
        self.ledger_path = Path(ledger_path)

    def write_backtest_report(
        self,
        trades: Iterable[Strategy4TradeRecord],
        start_date: str,
        end_date: str,
        ticker_names: Optional[Mapping[str, str]] = None,
    ) -> Tuple[str, int]:
        rows = [
            self._trade_to_row(trade, ticker_names or {})
            for trade in trades
        ]
        path = self.output_dir / (
            f"strategy4_backtest_trades_{start_date}_{end_date}.csv"
        )
        self._write_rows(path, rows)
        return str(path.resolve()), len(rows)

    def record_completed_trade(
        self,
        trade: Strategy4TradeRecord,
        ticker_name: str = "",
    ) -> bool:
        """Append one completed live trade unless already recorded."""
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
        write_header = (
            not self.ledger_path.exists() or self.ledger_path.stat().st_size == 0
        )
        with self.ledger_path.open("a", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=self.FIELDNAMES)
            if write_header:
                writer.writeheader()
            writer.writerow(row)
        return True

    def write_daily_report(
        self, report_date: date | datetime | str
    ) -> Tuple[str, int]:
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
        path = self.output_dir / f"strategy4_daily_trades_{compact_date}.csv"
        self._write_rows(path, rows)
        return str(path.resolve()), len(rows)

    @classmethod
    def _trade_to_row(
        cls,
        trade: Strategy4TradeRecord,
        ticker_names: Mapping[str, str],
    ) -> dict:
        return {
            "종목코드": trade.ticker,
            "종목명": ticker_names.get(trade.ticker, ""),
            "매수일": trade.entry_date.strftime("%Y-%m-%d"),
            "매도일": trade.exit_date.strftime("%Y-%m-%d"),
            "매수가": f"{trade.entry_price:.2f}",
            "매도가": f"{trade.exit_price:.2f}",
            "수량": str(trade.quantity),
            "매수비용": f"{trade.entry_cost:.2f}",
            "순매도금액": f"{trade.net_proceeds:.2f}",
            "손익금액": f"{trade.pnl_amount:.2f}",
            "수익률(%)": f"{trade.return_pct:.4f}",
            "보유일수": str(trade.holding_days),
            "매도사유": cls.EXIT_REASON_LABELS.get(
                trade.exit_reason, trade.exit_reason.value
            ),
            "보유중최고가": f"{trade.highest_price:.2f}",
            "거래후종목유닛": str(trade.perf_units_after),
        }

    @classmethod
    def _write_rows(cls, path: Path, rows: Iterable[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=cls.FIELDNAMES)
            writer.writeheader()
            writer.writerows(rows)

    @staticmethod
    def _normalize_date(value: date | datetime | str) -> str:
        if isinstance(value, (datetime, date)):
            return value.strftime("%Y-%m-%d")
        for fmt in ("%Y-%m-%d", "%Y%m%d"):
            try:
                return datetime.strptime(value, fmt).strftime("%Y-%m-%d")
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
            row.get("매도가", ""),
        )
