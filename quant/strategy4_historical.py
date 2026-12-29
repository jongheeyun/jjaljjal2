"""Database-backed historical backtest runner for Strategy 4 (U5)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Optional

import pandas as pd
import yfinance as yf

from db.stock_db import StockDB
from quant.strategy4 import Strategy4
from quant.strategy4_backtesting import (
    Strategy4BacktestConfig,
    Strategy4Backtester,
    Strategy4BacktestResult,
)
from quant.strategy4_trade_report import Strategy4TradeReporter
from screener.stock_screener import StockScreener


class Strategy4HistoricalBacktest:
    """Load local OHLCV DB (KOSPI200) and KOSPI benchmark to run Strategy 4."""

    # LS Securities t8410 stores daily accumulated trading value in KRW millions.
    DB_TRADING_VALUE_UNIT = 1_000_000
    WARMUP_CALENDAR_DAYS = 365

    def __init__(
        self,
        strategy: Optional[Strategy4] = None,
        backtest_config: Optional[Strategy4BacktestConfig] = None,
        screener: Optional[StockScreener] = None,
        db_factory: Callable[[], StockDB] = StockDB,
        benchmark_loader: Optional[Callable[[str, str], pd.DataFrame]] = None,
    ):
        self.strategy = strategy or Strategy4()
        self.backtest_config = backtest_config or Strategy4BacktestConfig()
        self.screener = screener or StockScreener()
        self.db_factory = db_factory
        self.benchmark_loader = benchmark_loader or self._download_kospi
        self.ticker_names = {}

    def run(self, start_date: str, end_date: str) -> Strategy4BacktestResult:
        start_dt, _end_dt = self._validate_dates(start_date, end_date)
        warmup_start = (
            start_dt - timedelta(days=self.WARMUP_CALENDAR_DAYS)
        ).strftime("%Y%m%d")

        tickers_and_names = self.screener.get_kospi200_tickers()
        self.ticker_names = dict(tickers_and_names)
        ticker_codes = list(dict.fromkeys(ticker for ticker, _ in tickers_and_names))
        if not ticker_codes:
            raise ValueError("백테스트 대상 종목 목록이 비어 있습니다.")

        db = self.db_factory()
        try:
            rows = db.get_stock_data(ticker_codes, warmup_start, end_date)
            stock_frame = db.convert_db_data_to_df(rows)
        finally:
            db.close()
        if stock_frame.empty:
            raise ValueError("선택한 기간의 주가 데이터가 DB에 없습니다.")

        stock_frame = self._normalize_db_units(stock_frame)
        stock_data = {
            ticker: group.sort_index().copy()
            for ticker, group in stock_frame.groupby("ticker")
        }
        benchmark = self.benchmark_loader(warmup_start, end_date)
        if benchmark.empty:
            raise ValueError("KOSPI 벤치마크 데이터를 불러오지 못했습니다.")

        backtester = Strategy4Backtester(self.strategy, self.backtest_config)
        return backtester.run(
            stock_data,
            benchmark,
            start_date=start_date,
            end_date=end_date,
        )

    def write_trade_report(
        self,
        result: Strategy4BacktestResult,
        start_date: str,
        end_date: str,
        reporter: Optional[Strategy4TradeReporter] = None,
    ):
        trade_reporter = reporter or Strategy4TradeReporter()
        return trade_reporter.write_backtest_report(
            result.trades,
            start_date,
            end_date,
            self.ticker_names,
        )

    @staticmethod
    def format_summary(result: Strategy4BacktestResult) -> str:
        def ratio(value: float) -> str:
            return "∞" if value == float("inf") else f"{value:.2f}"

        average_loss = (
            "0.00%"
            if round(result.average_loss_pct, 2) == 0
            else f"-{result.average_loss_pct:.2f}%"
        )
        yearly_text = (
            ", ".join(
                f"{yr}: {ret:+.1f}%" for yr, ret in sorted(result.yearly_returns_pct.items())
            )
            if result.yearly_returns_pct
            else "없음"
        )
        return "\n".join(
            [
                "\n📊 [전략4 백테스트 결과 — U5 듀얼 모멘텀 + 5유닛 자금관리]",
                f"초기 자산: {result.initial_capital:,.0f}원",
                f"최종 자산: {result.final_equity:,.0f}원",
                f"누적 수익률: {result.total_return_pct:+.2f}%",
                f"연환산 수익률(CAGR): {result.cagr_pct:+.2f}%",
                f"최대 낙폭(MDD): {result.max_drawdown_pct:.2f}%",
                f"Calmar / Sharpe: {result.calmar_ratio:.2f} / {result.sharpe_ratio:.2f}",
                f"KOSPI 수익률: {result.benchmark_return_pct:+.2f}%",
                f"완료 거래: {len(result.trades)}건 (평균 보유 {result.average_holding_days:.1f}거래일)",
                f"승률: {result.win_rate_pct:.2f}% | 평균 이익: {result.average_win_pct:+.2f}% | 평균 손실: {average_loss}",
                f"평균 손익비: {ratio(result.payoff_ratio)} | Profit Factor: {ratio(result.profit_factor)} | 기대수익: {result.expectancy_pct:+.2f}%",
                f"평균 투자 비중: {result.average_invested_pct:.1f}% (평균 허용 유닛: {result.average_allowed_units:.2f}유닛)",
                f"연도별 수익률: {yearly_text}",
                "※ 현재 저장된 KOSPI200 목록을 사용하므로 과거 구성종목 생존편향이 남아 있습니다.",
            ]
        )

    @staticmethod
    def _validate_dates(start_date: str, end_date: str):
        try:
            start_dt = datetime.strptime(start_date, "%Y%m%d")
            end_dt = datetime.strptime(end_date, "%Y%m%d")
        except ValueError as exc:
            raise ValueError("날짜는 YYYYMMDD 형식이어야 합니다.") from exc
        if start_dt > end_dt:
            raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")
        return start_dt, end_dt

    @classmethod
    def _normalize_db_units(cls, frame: pd.DataFrame) -> pd.DataFrame:
        normalized = frame.copy()
        if "value" in normalized.columns:
            value_krw = (
                pd.to_numeric(normalized["value"], errors="coerce")
                * cls.DB_TRADING_VALUE_UNIT
            )
            if "close" in normalized.columns and "volume" in normalized.columns:
                fallback = (
                    pd.to_numeric(normalized["close"], errors="coerce")
                    * pd.to_numeric(normalized["volume"], errors="coerce")
                )
                value_krw = value_krw.fillna(fallback)
            normalized["value"] = value_krw
        return normalized

    @staticmethod
    def _download_kospi(start_date: str, end_date: str) -> pd.DataFrame:
        end_exclusive = (
            datetime.strptime(end_date, "%Y%m%d") + timedelta(days=1)
        ).strftime("%Y-%m-%d")
        frame = yf.download(
            "^KS11",
            start=datetime.strptime(start_date, "%Y%m%d").strftime("%Y-%m-%d"),
            end=end_exclusive,
            progress=False,
            auto_adjust=False,
        )
        if frame.empty:
            return pd.DataFrame()
        if isinstance(frame.columns, pd.MultiIndex):
            frame.columns = frame.columns.get_level_values(0)
        frame = frame.rename(columns={col: col.lower() for col in frame.columns})
        frame.index = pd.to_datetime(frame.index).tz_localize(None)
        return frame[["close"]].dropna().sort_index()


def cli(argv: Optional[list[str]] = None) -> int:
    """Standalone CLI entrypoint for offline Strategy 4 DB backtesting."""
    import argparse

    from quant.strategy4_settings import load_strategy4_settings

    parser = argparse.ArgumentParser(
        description="로컬 DB(db/stock.db)와 KOSPI 지수로 전략4(U5) 백테스트를 실행합니다."
    )
    parser.add_argument(
        "--start",
        default="20210101",
        help="백테스트 시작일 (YYYYMMDD, 기본값: 20210101)",
    )
    parser.add_argument(
        "--end",
        default=datetime.now().strftime("%Y%m%d"),
        help="백테스트 종료일 (YYYYMMDD, 기본값: 오늘)",
    )
    args = parser.parse_args(argv)

    settings = load_strategy4_settings()
    runner = Strategy4HistoricalBacktest(
        strategy=Strategy4(settings.strategy_config),
        backtest_config=settings.backtest_config,
    )
    result = runner.run(args.start, args.end)
    print(runner.format_summary(result))
    report_path, trade_count = runner.write_trade_report(
        result, args.start, args.end
    )
    print(f"거래 상세 CSV: {report_path} ({trade_count}건)")
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
