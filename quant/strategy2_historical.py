"""Database-backed historical runner for Strategy 2."""

from datetime import datetime, timedelta
from typing import Callable, Optional

import pandas as pd
import yfinance as yf

from db.stock_db import StockDB
from quant.strategy2 import Strategy2
from quant.strategy2_backtesting import BacktestConfig, BacktestResult, Strategy2Backtester
from quant.strategy2_trade_report import Strategy2TradeReporter
from screener.stock_screener import StockScreener


class Strategy2HistoricalBacktest:
    """Load the local OHLCV database and run Strategy 2 without broker access."""

    # LS Securities t8410 stores the daily accumulated trading value in
    # KRW millions, while Strategy2Config.min_average_trading_value is in KRW.
    DB_TRADING_VALUE_UNIT = 1_000_000
    WARMUP_CALENDAR_DAYS = 550

    def __init__(
        self,
        strategy: Optional[Strategy2] = None,
        backtest_config: Optional[BacktestConfig] = None,
        screener: Optional[StockScreener] = None,
        db_factory: Callable[[], StockDB] = StockDB,
        benchmark_loader: Optional[Callable[[str, str], pd.DataFrame]] = None,
    ):
        self.strategy = strategy or Strategy2()
        self.backtest_config = backtest_config or BacktestConfig()
        self.screener = screener or StockScreener()
        self.db_factory = db_factory
        self.benchmark_loader = benchmark_loader or self._download_kospi
        self.ticker_names = {}

    def run(self, start_date: str, end_date: str) -> BacktestResult:
        start_dt, end_dt = self._validate_dates(start_date, end_date)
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

        backtester = Strategy2Backtester(self.strategy, self.backtest_config)
        return backtester.run(
            stock_data,
            benchmark,
            start_date=start_date,
            end_date=end_date,
        )

    def write_trade_report(
        self,
        result: BacktestResult,
        start_date: str,
        end_date: str,
        reporter: Optional[Strategy2TradeReporter] = None,
    ):
        """Save the completed-trade ledger using the live-report schema."""
        trade_reporter = reporter or Strategy2TradeReporter()
        return trade_reporter.write_backtest_report(
            result.trades,
            start_date,
            end_date,
            self.ticker_names,
        )

    @staticmethod
    def format_summary(result: BacktestResult) -> str:
        def ratio(value: float) -> str:
            return "∞" if value == float("inf") else f"{value:.2f}"

        average_loss = (
            "0.00%"
            if round(result.average_loss_pct, 2) == 0
            else f"-{result.average_loss_pct:.2f}%"
        )

        return "\n".join(
            [
                "\n📊 [전략2 백테스트 결과]",
                f"초기 자산: {result.initial_capital:,.0f}원",
                f"최종 자산: {result.final_equity:,.0f}원",
                f"누적 수익률: {result.total_return_pct:+.2f}%",
                f"연환산 수익률(CAGR): {result.cagr_pct:+.2f}%",
                f"최대 낙폭(MDD): {result.max_drawdown_pct:.2f}%",
                f"KOSPI 수익률: {result.benchmark_return_pct:+.2f}%",
                f"완료 거래: {len(result.trades)}건",
                f"승률(3R 이상 실현): {result.win_rate_pct:.2f}% (목표: 30.00% 이상)",
                f"수익 거래 비율: {result.positive_trade_rate_pct:.2f}%",
                f"+21% 목표 도달률: {result.winner_target_rate_pct:.2f}%",
                f"평균 이익: {result.average_win_pct:+.2f}%",
                f"평균 손실: {average_loss}",
                f"평균 손익비: {ratio(result.payoff_ratio)}",
                f"Profit Factor: {ratio(result.profit_factor)}",
                f"거래당 기대수익: {result.expectancy_pct:+.2f}%",
                f"하락추세 매매 중단: {len(result.cooldown_periods)}회 "
                "(초기 손절 3회 연속 시 7일 휴식)",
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
        """Convert LS historical-data units to Strategy 2's canonical units."""
        normalized = frame.copy()
        if "value" in normalized.columns:
            normalized["value"] = (
                pd.to_numeric(normalized["value"], errors="coerce")
                * cls.DB_TRADING_VALUE_UNIT
            )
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
        frame = frame.rename(columns={column: column.lower() for column in frame.columns})
        frame.index = pd.to_datetime(frame.index).tz_localize(None)
        return frame[["close"]].dropna().sort_index()
