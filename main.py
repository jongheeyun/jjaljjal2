import sys

if __name__ == "__main__" and len(sys.argv) > 1:
    from quant.foreign_flow_report import cli as foreign_flow_cli

    raise SystemExit(foreign_flow_cli(sys.argv[1:]))

from quant.strategy_executor import Strategy1
import asyncio
import time
from typing import List, Tuple
import sys_trading.ls_security_openapi as ls_api
from db.stock_db import StockDB
from screener.stock_screener import StockScreener
from quant.market_trend import MarketTrend
from sys_trading.telegram_notifier import TelegramNotifier
import json
from datetime import datetime, timedelta
from pathlib import Path
from quant.quant_strategy import QuantStrategy
from quant.strategy_executor import create_strategy
import pandas as pd
from quant.quant_backtesting import QuantBacktesting
import logging_config
import inspect
import configparser

class JjalJjalE:
    def __init__(self):
        self.logger = logging_config.get_logger("jjaljjal2")
        self.db = StockDB()
 
        config = configparser.ConfigParser()
        config.read('config.ini', encoding='utf-8')
        t_bot_token = config['telegram']['T_BOT_TOKEN']
        t_chat_id = config['telegram']['T_CHAT_ID']

        self.ls_openapi = ls_api.LSSecurityOpenAPI()
        
        # Telegram Notifier 초기화
        self.notifier = TelegramNotifier(token=t_bot_token, chat_id=t_chat_id)
        self.screener = StockScreener()
        self.kospi_tickers = self.screener.get_kospi200_tickers()
        self.kosdaq_tickers = self.screener.get_kosdaq150_tickers()
        #self.kosdaq_tickers = self.screener.get_kosdaq_over_400B_ticker()
        self.etf_tickers = self.screener.get_etf_all_tickers()
        self.all_tickers = self.kosdaq_tickers + self.kospi_tickers + self.etf_tickers
        self.amount_per_stock = 2000000 # 종목당 투자 금액
        self.max_num_buy_stocks = 15 # 최대 매수 종목 수

    ######################################################
    # Public Methods
    ######################################################

    def update_recent_all_stock_data(
        self,
        recent_days: int = 1,
        tickers: List[Tuple[str, str]] = None,
        sleep_func=time.sleep,
    ):
        """
        최근 주가 데이터를 DB에 저장하는 메서드
        Args:
            recent_days (int): 최근 몇 일간의 데이터를 조회할지 결정하는 인자
            tickers (list): 주가 정보를 업데이트 할 종목 리스트 [(ticker, name)]
            default: self.all_tickers
        """

        if tickers is None:
            tickers = self.all_tickers
        total_stocks = len(tickers)
        failed_tickers = []
        if total_stocks == 0:
            print("업데이트할 종목이 없습니다.")
            return failed_tickers
        update_db = StockDB()
        try:
            for idx, (ticker, name) in enumerate(tickers, 1):
                progress = (idx / total_stocks) * 100
                print(f"\r주가 데이터 업데이트 진행률: {progress:.1f}% ({idx}/{total_stocks}) - {name}", end="", flush=True)
                try:
                    price_data = self.ls_openapi.get_historical_stock_data(ticker, name, recent_days)
                    if not price_data or not price_data.get("data"):
                        raise ValueError("LS증권에서 일봉 데이터를 받지 못했습니다.")
                    update_db.store_stock_data(price_data)
                except Exception as e:
                    print(f"\n❌ [{ticker} {name}] 업데이트 중 오류 발생: {e}")
                    self.logger.error(f"[{ticker} {name}] 업데이트 중 오류 발생: {e}")
                    failed_tickers.append((ticker, name, str(e)))
                finally:
                    # LS API의 초당 호출 제한을 피하기 위해 성공/실패와 관계없이
                    # 다음 종목 조회 전 최소 1초의 간격을 둔다.
                    if idx < total_stocks:
                        sleep_func(1.0)
        finally:
            update_db.close()
        print("\n최근 주식 정보 업데이트가 완료되었습니다.")
        if failed_tickers:
            print(f"\n⚠️ 업데이트 실패한 종목 ({len(failed_tickers)}개):")
            for t_code, t_name, err in failed_tickers:
                print(f" - {t_code} ({t_name}): {err}")
        return failed_tickers


    async def _update_strategy2_opening_market_data(
        self,
        reference_time: datetime = None,
        sleep_func=asyncio.sleep,
        update_func=None,
    ):
        """At 08:00, store the prior completed sessions before Strategy 2 trades."""
        now = reference_time or datetime.now()
        update_time = now.replace(hour=8, minute=0, second=0, microsecond=0)
        if now < update_time:
            await self._print_logger_telegram(
                f"[전략2] 전 거래일 일봉 업데이트 시각 {update_time:%H:%M}까지 대기합니다."
            )
            await sleep_func((update_time - now).total_seconds())

        # Preserve the configured group order while preventing duplicate API calls.
        unique_tickers = {}
        for ticker_group in (
            self.kospi_tickers,
            self.kosdaq_tickers,
            self.etf_tickers,
        ):
            for ticker, name in ticker_group:
                unique_tickers.setdefault(ticker, name)
        all_tickers = list(unique_tickers.items())
        await self._print_logger_telegram(
            "[전략2] 전 거래일 일봉 전체 업데이트를 시작합니다. "
            f"(KOSPI200 {len(self.kospi_tickers)}종목, "
            f"KOSDAQ150 {len(self.kosdaq_tickers)}종목, "
            f"ETF {len(self.etf_tickers)}종목, 중복제거 {len(all_tickers)}종목)"
        )
        updater = update_func or self.update_recent_all_stock_data
        failed_tickers = await asyncio.to_thread(updater, 5, all_tickers) or []
        success_count = len(all_tickers) - len(failed_tickers)
        result_message = (
            f"✅ [전략2] 전 거래일 일봉 업데이트 완료: "
            f"성공 {success_count}종목, 실패 {len(failed_tickers)}종목"
        )
        if failed_tickers:
            result_message = "⚠️ " + result_message.removeprefix("✅ ")
        await self._print_logger_telegram(result_message)
        return failed_tickers


    def display_account_info(self):
        """
        계좌 정보를 출력하는 함수
        """
        #account_info = self.ls_openapi.get_account_balance()
        print("\n[계좌 정보]")
        #print(f"◼︎ 계좌번호: {account_info['account_number']}")
        print("◼︎ 보유 종목")
        holdings = self.ls_openapi.get_holding_stocks()
        if not holdings:
            print("보유 종목조회이 없습니다.")
            return
        for ticker, details in holdings.items():
            profit_rate = float(details['profit_rate'])
            print(f"    {ticker} {details['name']} 수익률: {profit_rate:.1f}%")


    async def check_market_trend(self):
        market_trend = MarketTrend(self.ls_openapi)
        await market_trend.display_market_trend_menu(
            self.kospi_tickers,
            self.kosdaq_tickers,
            self.notifier.send_message,
            self.notifier.send_image,
            self.notifier.send_document)


    async def evaluate_bullish_alignment(self):
        """KOSPI 200 및 KOSDAQ 150 추세 평가 및 리포트 전송"""
        market_trend = MarketTrend(self.ls_openapi)
        report_path = market_trend.evaluate_bullish_alignment(self.kospi_tickers, self.kosdaq_tickers)
        await self.notifier.send_document(report_path)


    async def check_all_market_trends(self):
        market_trend = MarketTrend(self.ls_openapi)
        await market_trend.check_all_market_trends(
            self.kospi_tickers,
            self.kosdaq_tickers,
            self.notifier.send_image,
            self.notifier.send_message,
            self.notifier.send_document)


    async def execute_strategy(self):
        func_name = inspect.currentframe().f_code.co_name

        if datetime.now().weekday() >= 5:
            await self._print_logger_telegram(
                f"{func_name} 주말은 국내 주식시장 휴장일입니다. 전략1을 종료합니다.")
            return

        if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute >= 31):
            print(f"{func_name} 마감 시간입니다. 종료합니다.")
            return

        # 1. 전략 초기화
        strategy = self._initialize_strategy(func_name)
        if not strategy:
            return

        # 2. 개장 전 데이터 로딩 및 DB 동기화
        stock_df, sel_tickers = await self._prepare_premarket_data(strategy, func_name)

        # 3. 9시 개장 대기
        await self._wait_for_market_open(func_name)

        # 4. 장중 매매 루프 실행
        holdings, daily_total_profit_amount, num_sell_stocks, num_profit_stocks, num_buy_stocks = \
            await self._run_trading_loop(strategy, stock_df, sel_tickers, func_name)

        # 5. 장 마감 후 처리
        await self._run_post_market_processing(holdings, daily_total_profit_amount, num_sell_stocks, num_profit_stocks, num_buy_stocks, func_name)

    async def execute_strategy2_live(self):
        """Run Strategy 2 with real LS Securities orders and persistent state."""
        from quant.strategy2_historical import Strategy2HistoricalBacktest
        from quant.strategy2_live import (
            Strategy2LiveError,
            Strategy2LiveExecutor,
            Strategy2OrderUncertain,
            load_strategy2_stock_histories,
        )
        from quant.strategy2_settings import load_strategy2_portfolio_config

        func_name = inspect.currentframe().f_code.co_name
        now = datetime.now()
        if now.weekday() >= 5:
            await self._print_logger_telegram(
                f"[{func_name}] 주말에는 전략2 실전매매를 실행하지 않습니다."
            )
            return

        event_loop = asyncio.get_running_loop()

        async def send_strategy2_telegram(message: str):
            try:
                await self._print_logger_telegram(message)
            except Exception as exc:
                # A Telegram outage must not affect an already-filled LS order.
                print(f"[전략2] 텔레그램 전송 실패: {exc}")
                self.logger.error(
                    "[%s] 전략2 텔레그램 전송 실패: %s",
                    func_name,
                    exc,
                    exc_info=True,
                )

        def notify_trade_immediately(message: str):
            asyncio.run_coroutine_threadsafe(
                send_strategy2_telegram(message),
                event_loop,
            )

        portfolio_config = load_strategy2_portfolio_config()
        executor = Strategy2LiveExecutor(
            self.ls_openapi,
            portfolio_config=portfolio_config,
            trade_event_callback=notify_trade_immediately,
        )
        await self._print_logger_telegram(
            "🚀 [전략2 실전매매] LS증권 실계좌 연결을 시작합니다.\n"
            + executor.status_summary(now)
        )

        async def run_and_notify(callable_, *args, **kwargs):
            messages = await asyncio.to_thread(callable_, *args, **kwargs)
            for message in messages:
                await send_strategy2_telegram(f"[전략2] {message}")
            return messages

        try:
            # Refresh the prior daily bars at 08:00 across
            # every configured market-data universe before Strategy 2 reads the DB
            # or performs any account trading logic.
            await self._update_strategy2_opening_market_data()

            now = datetime.now()
            history_start = (now - timedelta(days=550)).strftime("%Y%m%d")
            completed_end = (now - timedelta(days=1)).strftime("%Y%m%d")
            ticker_names = dict(self.kospi_tickers)
            histories = await asyncio.to_thread(
                load_strategy2_stock_histories,
                list(ticker_names),
                history_start,
                completed_end,
                StockDB,
            )
            benchmark = await asyncio.to_thread(
                Strategy2HistoricalBacktest._download_kospi,
                history_start,
                completed_end,
            )

            entries_enabled = not benchmark.empty
            if entries_enabled:
                benchmark_session = benchmark.index.max().date()
                stale_tickers = [
                    (ticker, name)
                    for ticker, name in self.kospi_tickers
                    if ticker not in histories
                    or histories[ticker].empty
                    or histories[ticker].index.max().date() != benchmark_session
                ]
                if stale_tickers:
                    await self._print_logger_telegram(
                        "[전략2] KOSPI200 전 거래일 일봉이 부족한 "
                        f"{len(stale_tickers)}종목을 다시 동기화합니다."
                    )
                    await asyncio.to_thread(
                        self.update_recent_all_stock_data,
                        5,
                        stale_tickers,
                    )
                    histories = await asyncio.to_thread(
                        load_strategy2_stock_histories,
                        list(ticker_names),
                        history_start,
                        completed_end,
                        StockDB,
                    )
            else:
                await self._print_logger_telegram(
                    "⚠️ [전략2] KOSPI 기준 데이터를 읽지 못해 신규 매수는 중단하고 "
                    "보유 종목의 매도 조건만 검사합니다."
                )

            # The earlier DB refresh must not enable premarket stop orders.
            await self._wait_for_market_open(func_name)
            executor.state.pending_entries.clear()
            executor.store.save(executor.state)
            now = datetime.now()
            if (now.hour, now.minute) < (11, 0):
                buy_start = now.replace(hour=11, minute=0, second=0, microsecond=0)
                await self._print_logger_telegram(
                    f"[전략2] KOSPI200 장중 매수검사 시작 시각 "
                    f"{buy_start:%H:%M}까지 신규 매수는 대기하고, "
                    "기존 보유 종목의 매도 조건은 계속 검사합니다."
                    if executor.live_config.buy_enabled else
                    "[전략2] 신규 매수는 일시 정지 상태입니다. "
                    "기존 보유 종목의 매도 조건은 계속 검사합니다."
                )
                while datetime.now() < buy_start:
                    if executor.state.positions:
                        await run_and_notify(
                            executor.monitor_active_stops,
                            datetime.now(),
                            pause_seconds=3.0,
                            sleep_func=time.sleep,
                        )
                    else:
                        await asyncio.sleep(3)

            now = datetime.now()
            buy_cutoff = now.replace(hour=15, minute=0, second=0, microsecond=0)
            trading_end = now.replace(hour=15, minute=20, second=0, microsecond=0)
            close_managed = executor.state.last_close_run_date == now.strftime("%Y-%m-%d")
            while datetime.now() < trading_end:
                now = datetime.now()
                if (
                    entries_enabled
                    and executor.live_config.buy_enabled
                    and now < buy_cutoff
                    and executor.state.risk_control.can_open_new_position(now)
                ):
                    await run_and_notify(
                        executor.scan_intraday_entries,
                        self.kospi_tickers,
                        histories,
                        benchmark,
                        now,
                        pause_seconds=3.0,
                        sleep_func=time.sleep,
                        now_func=datetime.now,
                        stop_at=buy_cutoff,
                    )
                await run_and_notify(
                    executor.monitor_active_stops,
                    datetime.now(),
                    pause_seconds=3.0,
                    sleep_func=time.sleep,
                )
                now = datetime.now()
                if now >= buy_cutoff and not close_managed:
                    await run_and_notify(
                        executor.manage_positions_at_close,
                        histories,
                        now,
                        pause_seconds=3.0,
                        sleep_func=time.sleep,
                    )
                    close_managed = True
                if not executor.state.positions:
                    await asyncio.sleep(3)

            await self._print_logger_telegram(
                "✅ [전략2] 오늘의 실전매매를 종료합니다.\n"
                + executor.status_summary(datetime.now())
            )
        except Strategy2OrderUncertain as exc:
            await self._print_logger_telegram(
                "🚨 [전략2] 주문 체결을 확정할 수 없어 자동주문을 중단했습니다. "
                f"LS증권 주문내역과 상태 파일을 확인하세요: {exc}"
            )
        except Strategy2LiveError as exc:
            await self._print_logger_telegram(f"❌ [전략2] 실전매매 중단: {exc}")
        except Exception as exc:
            self.logger.error("[%s] 전략2 실전매매 오류", func_name, exc_info=True)
            await self._print_logger_telegram(
                f"❌ [전략2] 예기치 않은 오류로 자동주문을 중단했습니다: {exc}"
            )

    async def execute_strategy4_live(self):
        """Run Strategy 4 (U5) with real LS Securities orders and persistent state."""
        from quant.strategy4 import Strategy4
        from quant.strategy4_historical import Strategy4HistoricalBacktest
        from quant.strategy4_live import (
            Strategy4LiveConfig,
            Strategy4LiveError,
            Strategy4LiveExecutor,
            Strategy4OrderUncertain,
            load_strategy4_stock_histories,
        )
        from quant.strategy4_settings import load_strategy4_settings

        func_name = inspect.currentframe().f_code.co_name
        now = datetime.now()
        if now.weekday() >= 5:
            await self._print_logger_telegram(
                f"[{func_name}] 주말에는 전략4 실전매매를 실행하지 않습니다."
            )
            return

        event_loop = asyncio.get_running_loop()

        async def send_strategy4_telegram(message: str):
            try:
                await self._print_logger_telegram(message)
            except Exception as exc:
                print(f"[전략4] 텔레그램 전송 실패: {exc}")
                self.logger.error(
                    "[%s] 전략4 텔레그램 전송 실패: %s",
                    func_name,
                    exc,
                    exc_info=True,
                )

        def notify_trade_immediately(message: str):
            asyncio.run_coroutine_threadsafe(
                send_strategy4_telegram(message),
                event_loop,
            )

        settings = load_strategy4_settings()
        executor = Strategy4LiveExecutor(
            self.ls_openapi,
            strategy=Strategy4(settings.strategy_config),
            portfolio_config=settings.backtest_config,
            live_config=Strategy4LiveConfig(
                buy_enabled=settings.buy_enabled,
                max_investment_amount=settings.max_investment_amount,
            ),
            trade_event_callback=notify_trade_immediately,
        )
        await self._print_logger_telegram(
            "🚀 [전략4 실전매매 — U5 듀얼 모멘텀 + 5유닛] LS증권 실계좌 연결을 시작합니다.\n"
            + executor.status_summary(now)
        )

        async def run_and_notify(callable_, *args, **kwargs):
            messages = await asyncio.to_thread(callable_, *args, **kwargs)
            for message in messages:
                await send_strategy4_telegram(f"[전략4] {message}")
            return messages

        try:
            # Keep the 08:00 full DB refresh across KOSPI200, KOSDAQ150, and ETF
            # before Strategy 4 reads KOSPI200 histories for ranking.
            await self._update_strategy2_opening_market_data()

            now = datetime.now()
            history_start = (now - timedelta(days=365)).strftime("%Y%m%d")
            completed_end = (now - timedelta(days=1)).strftime("%Y%m%d")
            ticker_names = dict(self.kospi_tickers)
            histories = await asyncio.to_thread(
                load_strategy4_stock_histories,
                list(ticker_names),
                history_start,
                completed_end,
                StockDB,
            )
            benchmark = await asyncio.to_thread(
                Strategy4HistoricalBacktest._download_kospi,
                history_start,
                completed_end,
            )

            rebalance_enabled = not benchmark.empty
            kospi_above_5w = None
            if rebalance_enabled:
                kospi_above_5w = executor.strategy.is_market_bullish(benchmark)
                benchmark_session = benchmark.index.max().date()
                stale_tickers = [
                    (ticker, name)
                    for ticker, name in self.kospi_tickers
                    if ticker not in histories
                    or histories[ticker].empty
                    or histories[ticker].index.max().date() != benchmark_session
                ]
                if stale_tickers:
                    await self._print_logger_telegram(
                        "[전략4] KOSPI200 전 거래일 일봉이 부족한 "
                        f"{len(stale_tickers)}종목을 다시 동기화합니다."
                    )
                    await asyncio.to_thread(
                        self.update_recent_all_stock_data,
                        5,
                        stale_tickers,
                    )
                    histories = await asyncio.to_thread(
                        load_strategy4_stock_histories,
                        list(ticker_names),
                        history_start,
                        completed_end,
                        StockDB,
                    )
            else:
                await self._print_logger_telegram(
                    "⚠️ [전략4] KOSPI 기준 데이터를 읽지 못해 리밸런싱·신규 매수는 중단하고 "
                    "보유 종목의 -8% 손절 조건만 검사합니다."
                )

            await self._wait_for_market_open(func_name)
            now = datetime.now()
            if rebalance_enabled:
                await run_and_notify(
                    executor.execute_rebalance,
                    histories,
                    benchmark,
                    ticker_names,
                    now,
                    pause_seconds=1.0,
                    sleep_func=time.sleep,
                )

            trading_end = now.replace(hour=15, minute=20, second=0, microsecond=0)
            while datetime.now() < trading_end:
                if executor.state.positions:
                    await run_and_notify(
                        executor.monitor_active_stops,
                        datetime.now(),
                        pause_seconds=3.0,
                        sleep_func=time.sleep,
                    )
                else:
                    await asyncio.sleep(3)

            await self._print_logger_telegram(
                "✅ [전략4] 오늘의 실전매매를 종료합니다.\n"
                + executor.status_summary(
                    datetime.now(), kospi_above_weekly_ma=kospi_above_5w
                )
            )
        except Strategy4OrderUncertain as exc:
            await self._print_logger_telegram(
                "🚨 [전략4] 주문 체결을 확정할 수 없어 자동주문을 중단했습니다. "
                f"LS증권 주문내역과 상태 파일을 확인하세요: {exc}"
            )
        except Strategy4LiveError as exc:
            await self._print_logger_telegram(f"❌ [전략4] 실전매매 중단: {exc}")
        except Exception as exc:
            self.logger.error("[%s] 전략4 실전매매 오류", func_name, exc_info=True)
            await self._print_logger_telegram(
                f"❌ [전략4] 예기치 않은 오류로 자동주문을 중단했습니다: {exc}"
            )

    async def execute_strategy_trend(self):
        """신규 트렌드 추종 전략 실시간 모니터링 및 자동 손절 매매 실행"""
        func_name = inspect.currentframe().f_code.co_name

        if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute >= 21):
            print(f"[{func_name}] 장 마감 시간(15:20)이 지났으므로 종료합니다.")
            return

        # 1. 전략 초기화
        strategy = self._initialize_strategy_trend(func_name)
        if not strategy:
            return

        # 2. 개장 전 데이터 로딩 및 DB 동기화
        stock_df, sel_tickers = await self._prepare_premarket_data_trend(strategy, func_name)

        # 3. 9시 개장 대기
        await self._wait_for_market_open(func_name)

        # 4. 장중 모니터링 루프 실행
        await self._print_logger_telegram(f"🚀 [{func_name}] 실시간 트렌드 모니터링 루프를 구동합니다!! (종료: 15:20)")

        # 스케줄러 상태 초기화 (날짜 및 전송 여부)
        sent_today = {
            "10:00": False,
            "11:00": False,
            "13:00": False,
            "14:00": False,
            "14:30": False
        }
        last_date = datetime.now().date()

        while True:
            now = datetime.now()
            if now.hour >= 16 or (now.hour == 15 and now.minute > 20):
                await self._print_logger_telegram(f"🔔 [{func_name}] 15시 20분 장 마감으로 모니터링 루프를 자동 종료합니다.")
                break

            # 날짜가 변경되면 전송 이력 초기화
            if now.date() != last_date:
                sent_today = {
                    "10:00": False,
                    "11:00": False,
                    "13:00": False,
                    "14:00": False,
                    "14:30": False
                }
                last_date = now.date()

            try:
                # 보유 종목 조회
                holdings = self.ls_openapi.get_holding_stocks()
                
                # A. 매도 조건 및 7% 즉시 손절 모니터링
                await strategy.execute_sell_monitoring(
                    holdings, stock_df,
                    self._update_ticker_daily_data,
                    self._print_logger_telegram
                )
                
                # B. 스케줄 보고서 전송 및 파일 삭제
                current_hour = now.hour
                current_minute = now.minute
                import os

                # 10:00, 13:00: 고거래량 종목 보고서
                if current_hour in [10, 13] and 0 <= current_minute < 5:
                    time_key = f"{current_hour}:00"
                    if not sent_today[time_key]:
                        await self._print_logger_telegram(f"⏰ [{func_name}] {current_hour}시 정각! 오늘의 고거래량 종목 보고서를 전송합니다.")
                        try:
                            market_trend = MarketTrend(self.ls_openapi)
                            report_path = market_trend.generate_high_volume_report(self.kospi_tickers, self.kosdaq_tickers)
                            if report_path and os.path.exists(report_path):
                                await self.notifier.send_document(report_path)
                                os.remove(report_path)
                                self.logger.info(f"[{func_name}] 고거래량 보고서 전송 및 로컬 파일 삭제 완료: {report_path}")
                            else:
                                await self._print_logger_telegram(f"⚠️ [{func_name}] 고거래량 보고서 파일이 생성되지 않았습니다.")
                            sent_today[time_key] = True
                        except Exception as ex:
                            await self._print_logger_telegram(f"❌ [{func_name}] {current_hour}시 고거래량 보고서 생성/전송 실패: {ex}")
                            self.logger.error(f"[{func_name}] 고거래량 보고서 에러: {ex}", exc_info=True)

                # 11:00, 14:00: 추세추종 매수 후보 종목 보고서
                elif current_hour in [11, 14] and 0 <= current_minute < 5:
                    time_key = f"{current_hour}:00"
                    if not sent_today[time_key]:
                        await self._print_logger_telegram(f"⏰ [{func_name}] {current_hour}시 정각! 트렌드 추종 전략 후보 종목 보고서를 전송합니다.")
                        try:
                            report_path = strategy.generate_buy_candidates_report(stock_df, self._update_ticker_daily_data)
                            if report_path and os.path.exists(report_path):
                                await self.notifier.send_document(report_path)
                                os.remove(report_path)
                                self.logger.info(f"[{func_name}] 트렌드 후보 보고서 전송 및 로컬 파일 삭제 완료: {report_path}")
                            else:
                                await self._print_logger_telegram(f"⚠️ [{func_name}] 트렌드 후보 보고서 파일이 생성되지 않았습니다.")
                            sent_today[time_key] = True
                        except Exception as ex:
                            await self._print_logger_telegram(f"❌ [{func_name}] {current_hour}시 트렌드 후보 보고서 생성/전송 실패: {ex}")
                            self.logger.error(f"[{func_name}] 트렌드 후보 보고서 에러: {ex}", exc_info=True)

                # 14:30: 시장 추세 전체 분석 (모두 확인하기)
                elif current_hour == 14 and 30 <= current_minute < 35:
                    time_key = "14:30"
                    if not sent_today[time_key]:
                        await self._print_logger_telegram(f"⏰ [{func_name}] 14시 30분! 시장 추세 전체 분석 보고서(모두 확인하기)를 전송합니다.")
                        try:
                            await self.check_all_market_trends()
                            self.logger.info(f"[{func_name}] 시장 추세 전체 분석 보고서(모두 확인하기) 전송 완료")
                            sent_today[time_key] = True
                        except Exception as ex:
                            await self._print_logger_telegram(f"❌ [{func_name}] 14시 30분 시장 추세 전체 분석 보고서 전송 실패: {ex}")
                            self.logger.error(f"[{func_name}] 14:30 시장 분석 에러: {ex}", exc_info=True)

            except Exception as e:
                await self._print_logger_telegram(f"⚠️ [{func_name}] 모니터링 중 에러 발생: {e}")
                self.logger.error(f"[{func_name}] 루프 에러: {e}", exc_info=True)

            # 1분 대기
            await asyncio.sleep(60)

    def _initialize_strategy_trend(self, func_name: str):
        """config.ini에서 설정을 분석하여 StrategyTrend 객체 생성"""
        config = configparser.ConfigParser()
        config.read('config.ini', encoding='utf-8')
        
        if 'strategy_trend' not in config:
            strategy_config = {
                'amount_per_stock': 2000000,
                'max_num_buy_stocks': 15,
                'candidated_stock_list': ''
            }
        else:
            strategy_config = {
                'amount_per_stock': int(config['strategy_trend'].get('amount_per_stock', 2000000)),
                'max_num_buy_stocks': int(config['strategy_trend'].get('max_num_buy_stocks', 15)),
                'candidated_stock_list': config['strategy_trend'].get('candidated_stock_list', '')
            }

        strategy = create_strategy(
            name='strategy_trend',
            config=strategy_config,
            ls_openapi=self.ls_openapi,
            screener=self.screener,
            logger=self.logger,
        )
        return strategy

    async def _prepare_premarket_data_trend(self, strategy, func_name: str) -> Tuple[pd.DataFrame, List[str]]:
        """트렌드 전략용 개장 전 데이터 준비 및 DB의 주가 일봉을 동기화"""
        await self._print_logger_telegram(f"🕒 [{func_name}] 트렌드 추종 전략 모니터링 준비를 시작합니다. "
            f"[최대 종목 수: {strategy.max_num_buy_stocks}, "
            f"종목당 투자금액: {strategy.amount_per_stock:,}원]")

        # 코스피 200, 코스닥 150, ETF 전체 종목 목록 로드 및 합치기
        kospi_list = self.screener.get_kospi200_tickers()
        kosdaq_list = self.screener.get_kosdaq150_tickers()
        etf_list = self.screener.get_etf_all_tickers()
        
        # 중복 제거를 위한 고유한 (ticker, name) 리스트 생성
        seen_tickers = set()
        sel_tickers_and_names = []
        for ticker, name in (kospi_list + kosdaq_list + etf_list):
            if ticker not in seen_tickers:
                seen_tickers.add(ticker)
                sel_tickers_and_names.append((ticker, name))

        sel_tickers = [ticker for ticker, _ in sel_tickers_and_names]

        while datetime.now().hour < 8:
            await asyncio.sleep(60)
        self.ls_openapi = ls_api.LSSecurityOpenAPI()  # 매매 시작 전 토큰 재발급
        strategy.ls_openapi = self.ls_openapi         # 전략 객체에도 갱신된 인스턴스 반영

        start_date = (datetime.now() - timedelta(weeks=165)).strftime("%Y%m%d")
        end_date   = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
        db = StockDB()
        stock_data = db.get_stock_data(sel_tickers, start_date, end_date)
        stock_df   = db.convert_db_data_to_df(stock_data)

        if not stock_df.empty:
            last_date = stock_df.index.max().strftime("%Y%m%d")
        else:
            last_date = "19700101"

        if last_date != (datetime.now() - timedelta(days=1)).strftime("%Y%m%d"):
            days_diff = (datetime.now() - datetime.strptime(last_date, "%Y%m%d")).days - 1
            if days_diff > 0:
                self.update_recent_all_stock_data(days_diff, sel_tickers_and_names)
                stock_data = db.get_stock_data(sel_tickers, start_date, end_date)
                stock_df   = db.convert_db_data_to_df(stock_data)
                await self._print_logger_telegram(f"[{func_name}] KOSPI/KOSDAQ/ETF 주가 데이터 업데이트 완료")
        db.close()
        return stock_df, sel_tickers

    async def execute_cup_handle_scheduler(self):
        """
        새로운 컵앤핸들 스크리너 자동 실행 스케줄러.
        지정된 시간인 오전 10시, 12시, 오후 2시(14시)가 되면 스크리너를 실행하고 결과를 전송합니다.
        """
        from run_screener import run_screener_job
        
        func_name = inspect.currentframe().f_code.co_name
        await self._print_logger_telegram(f"🕒 [{func_name}] 컵앤핸들 스크리너 스케줄러 작동 시작")
        
        target_hours = [10, 12, 14]
        sent_today = {h: False for h in target_hours}
        last_date = datetime.now().date()
        
        print("🕒 10시, 12시, 14시 스케줄 대기 중... (중단을 원하시면 Ctrl+C를 누르세요)")
        
        while True:
            now = datetime.now()
            
            # 날짜가 바뀌면 오늘 전송 상태 리셋
            if now.date() != last_date:
                sent_today = {h: False for h in target_hours}
                last_date = now.date()
                
            current_hour = now.hour
            current_minute = now.minute
            
            # 지정된 시각이 되었고, 오늘 아직 전송하지 않은 경우 스크리너 실행
            if current_hour in target_hours and current_minute == 0 and not sent_today[current_hour]:
                await self._print_logger_telegram(f"⏰ [{func_name}] {current_hour}시 정각! 스크리닝 분석을 시작합니다.")
                
                try:
                    # 스크리닝 실행
                    run_screener_job(
                        ls_openapi=self.ls_openapi,
                        db=self.db,
                        screener=self.screener,
                        notifier=self.notifier
                    )
                    sent_today[current_hour] = True
                except Exception as e:
                    await self._print_logger_telegram(f"⚠️ [{func_name}] 스크리너 실행 중 오류 발생: {e}")
                    
                # 중복 전송 방지를 위해 실행 후 60초 대기
                await asyncio.sleep(60)
                continue
                
            # 매 분 하트비트 체크 및 간략 출력
            if now.second == 0:
                print(f"\r🕒 스케줄러 대기 중 - 현재 시간: {now.strftime('%H:%M:%S')} (전송 완료 상태: {sent_today})", end="")
                
            await asyncio.sleep(1)

    async def generate_strategy2_investment_report(self, year_month: str):
        """Create and send a monthly Strategy 2 investment report."""
        from quant.strategy2_investment_report import Strategy2InvestmentReport

        func_name = inspect.currentframe().f_code.co_name
        reporter = Strategy2InvestmentReport()
        report_path, trade_count = reporter.generate(year_month)
        await self._print_logger_telegram(
            f"[{func_name}] {year_month} 전략2 투자 보고서를 생성했습니다. "
            f"(완료 거래: {trade_count}건)"
        )
        await self.notifier.send_document(report_path)
        return report_path

    async def execute_screener_backtest(self):
        """
        새로운 컵앤핸들 스크리너 백테스팅 실행 및 텔레그램 전송
        """
        from quant.screener_backtesting import ScreenerBacktester
        import os
        
        func_name = inspect.currentframe().f_code.co_name
        await self._print_logger_telegram(f"🧪 [{func_name}] 새로운 컵앤핸들 스크리너 백테스팅을 준비합니다.")
        
        default_start = "20251001"
        default_end = "20251231"
        
        start_input = input(f"시작일을 입력하세요 (YYYYMMDD) [기본값: {default_start}]: ").strip()
        start_date = start_input if start_input else default_start
        
        end_input = input(f"종료일을 입력하세요 (YYYYMMDD) [기본값: {default_end}]: ").strip()
        end_date = end_input if end_input else default_end
        
        step_input = input("검사 주기(영업일 수, 기본값: 5): ").strip()
        step_days = int(step_input) if step_input else 5
        
        await self._print_logger_telegram(f"⌛ 백테스팅 실행 시작 ({start_date} ~ {end_date}, 주기: {step_days}일)...")
        
        try:
            # 전략 주입 구조로 백테스터 생성 및 실행
            backtester = ScreenerBacktester(
                start_date=start_date,
                end_date=end_date,
                strategy_name="새로운 컵앤핸들 전략",
                candidate_check_func_name="is_new_strategy_candidate"
            )
            
            # 백테스팅 실행
            report_path = backtester.run_backtest(step_days=step_days)
            
            if report_path and os.path.exists(report_path):
                await self._print_logger_telegram(f"✅ 백테스팅 완료! 결과 리포트를 텔레그램으로 전송합니다.")
                await self.notifier.send_document(report_path)
            else:
                await self._print_logger_telegram("⚠️ 백테스팅이 완료되었으나 검출된 종목이 없어 리포트가 생성되지 않았습니다.")
        except Exception as e:
            await self._print_logger_telegram(f"❌ 백테스팅 중 예외 발생: {e}")

    def _initialize_strategy(self, func_name: str) -> Strategy1:
        """1단계: config.ini 에서 설정을 분석하고 팩토리 패턴을 사용해 전략 객체 생성"""
        config = configparser.ConfigParser()
        config.read('config.ini', encoding='utf-8')
        strategy_config = {
            'candidated_stock_list': config['strategy1']['candidated_stock_list'],
            'amount_per_stock':      int(config['strategy1']['amount_per_stock']),
            'max_num_buy_stocks':    int(config['strategy1']['max_num_buy_stocks']),
        }

        strategy: Strategy1 = create_strategy(
            name='strategy1',
            config=strategy_config,
            ls_openapi=self.ls_openapi,
            screener=self.screener,
            logger=self.logger,
        )
        return strategy

    async def _prepare_premarket_data(self, strategy: Strategy1, func_name: str) -> Tuple[pd.DataFrame, List[str]]:
        """2단계: 개장 전 데이터를 준비하고 DB의 주가 일봉을 동기화"""
        await self._print_logger_telegram(f"{func_name} Start! "
            f"[최대 종목 수: {strategy.max_num_buy_stocks}, "
            f"종목당 투자금액: {strategy.amount_per_stock:,}원]")

        sel_tickers_and_names = self.screener.get_trend_stock_candidates(strategy.candidated_stock_list_file)
        sel_tickers_and_names = [list(t) for t in set(tuple(i) for i in sel_tickers_and_names)]
        sel_tickers = [ticker for ticker, _ in sel_tickers_and_names]

        while datetime.now().hour < 8:
            await asyncio.sleep(60)
        self.ls_openapi = ls_api.LSSecurityOpenAPI()  # 매매 시작 전 토큰 재발급
        strategy.ls_openapi = self.ls_openapi         # 전략 객체에도 갱신된 인스턴스 반영

        start_date = (datetime.now() - timedelta(weeks=165)).strftime("%Y%m%d")
        end_date   = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
        db = StockDB()
        stock_data = db.get_stock_data(sel_tickers, start_date, end_date)
        stock_df   = db.convert_db_data_to_df(stock_data)

        last_date = stock_df.index.max().strftime("%Y%m%d")
        if last_date != (datetime.now() - timedelta(days=1)).strftime("%Y%m%d"):
            days_diff = (datetime.now() - datetime.strptime(last_date, "%Y%m%d")).days - 1
            if days_diff > 0:
                self.update_recent_all_stock_data(days_diff)
                stock_data = db.get_stock_data(sel_tickers, start_date, end_date)
                stock_df   = db.convert_db_data_to_df(stock_data)
                await self._print_logger_telegram(f"{func_name} 주가 데이터 업데이트 완료")
        db.close()
        return stock_df, sel_tickers

    async def _wait_for_market_open(self, func_name: str):
        """3단계: 9시 개장 시점까지 대기 제어"""
        while datetime.now().hour < 9:
            self._print_logger(f"{func_name} 9시까지 대기")
            await asyncio.sleep(60)

    async def _run_trading_loop(self, strategy: Strategy1, stock_df: pd.DataFrame, sel_tickers: List[str], func_name: str) -> Tuple[dict, float, int, int, int]:
        """4단계: 9:00 ~ 15:20 장중 매매 루프 실행 (매도/매수 위임)"""
        def __is_sell_time__() -> bool:
            now = datetime.now()
            return now.hour < 15

        def __is_buy_time__() -> bool:
            now = datetime.now()
            return now.hour >= 15 and now.minute >= 00

        holdings = self.ls_openapi.get_holding_stocks()
        if not holdings:
            await self._print_logger_telegram(f"{func_name} 보유 종목이 없습니다.")

        daily_total_profit_amount    = 0
        is_update_holdings_at_buy_time = False
        num_sell_stocks              = 0
        num_profit_stocks            = 0
        num_buy_stocks               = 0
        sent_current_high_volume_stock_list = False

        await self._print_logger_telegram(f"{func_name} 트레이딩 시작!!")

        while True:
            if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute > 20):
                await self._print_logger_telegram(f"{func_name} 트레이딩 종료!!")
                break

            if __is_sell_time__():
                profit_amount, sell_cnt, profit_cnt = await strategy.execute_sell(
                    holdings, stock_df,
                    self._update_ticker_daily_data,
                    self._print_logger_telegram,
                )
                daily_total_profit_amount += profit_amount
                num_sell_stocks           += sell_cnt
                num_profit_stocks         += profit_cnt

            if __is_buy_time__():
                if not is_update_holdings_at_buy_time:
                    holdings = self.ls_openapi.get_holding_stocks()
                    is_update_holdings_at_buy_time = True
                    await asyncio.sleep(1)

                bought_cnt = await strategy.execute_buy(
                    holdings, stock_df,
                    self._update_ticker_daily_data,
                    self._print_logger_telegram,
                )
                num_buy_stocks += bought_cnt
                holdings = self.ls_openapi.get_holding_stocks()

            now = datetime.now()
            if now.minute == 0 and 1 <= now.second <= 2:
                holdings = self.ls_openapi.get_holding_stocks()
                await self._print_logger_telegram(
                    f"💖 Heartbeat {now.strftime('%Y-%m-%d %H:%M:%S')}")

            if not sent_current_high_volume_stock_list and \
               datetime.now().hour == 14 and datetime.now().minute < 10:
                sent_current_high_volume_stock_list = True
                market_trend = MarketTrend(self.ls_openapi)
                report_path  = market_trend.generate_high_volume_report(
                    self.kospi_tickers, self.kosdaq_tickers)
                await self.notifier.send_document(report_path)

            await asyncio.sleep(1)

        return holdings, daily_total_profit_amount, num_sell_stocks, num_profit_stocks, num_buy_stocks

    async def _run_post_market_processing(self, holdings: dict, daily_total_profit_amount: float, num_sell_stocks: int, num_profit_stocks: int, num_buy_stocks: int, func_name: str):
        """5단계: 장 마감 후 수익 통계 저장 및 리포터/후보종목 갱신 가동"""
        await self._print_logger_telegram(
            f"{func_name} 오늘 수익금: {daily_total_profit_amount:,.0f}원")

        with open("daily_profit_amount.csv", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d')},{daily_total_profit_amount},"
                    f"{num_sell_stocks},{num_profit_stocks}\n")

        if len(holdings) > 0:
            tele_msg = "💰 보유 종목\n"
            for ticker, details in holdings.items():
                url = f"https://stockeasy.intellio.kr/stock-analysis/stock-info/{ticker}"
                tele_msg += f"{details['name']} {url}\n"
            await self.notifier.send_message(tele_msg)

        while datetime.now().hour < 16:
            await asyncio.sleep(600)
        await self.check_all_market_trends()
        await self._print_logger_telegram("Market trend 확인 완료")

        while datetime.now().hour < 19:
            await asyncio.sleep(600)
        market_trend = MarketTrend(self.ls_openapi)
        market_trend.save_trend_stock_candidates_to_csv(self.kospi_tickers, self.kosdaq_tickers)
        await self._print_logger_telegram("후보 종목 파일 갱신 완료")


    def execute_sell_all(self):
        # holdings에 있는 모든 종목을 매도
        func_name = inspect.currentframe().f_code.co_name
        print(f"{func_name} 전체 매도")
        holdings = self.ls_openapi.get_holding_stocks()
        holdings_copy = holdings.copy()
        for ticker, _ in holdings_copy.items():
            self._execute_sell(ticker, holdings)


    def execute_backtesting(self, start_date: str, end_date: str, strategy: str):
        """
        백테스트 실행
        """
        QuantBacktesting(start_date, end_date, strategy).run()


    def check_db_data(self, days: int = 20):
        """
        DB 점검: 주가 정보를 최근 날짜부터 days만큼 읽어온다.
        """

        ticker = "005930"
        name = "삼성전자"

        end_date = datetime.now().strftime("%Y%m%d")
        start_date = (datetime.now() - timedelta(days=days)).strftime("%Y%m%d")

        db = StockDB()
        stock_data = db.get_stock_data([ticker], start_date, end_date)
        db.close()

        if not stock_data:
            print(f"{name}({ticker}) 데이터가 없습니다.")
            return

        df = db.convert_db_data_to_df(stock_data)
        print(f"\n[{name}({ticker}) 최근 {days}일 주가 정보]")
        print(df[['close', 'open', 'high', 'low', 'volume', 'diff', 'sign']])


    def _execute_sell(self, ticker: str, holdings: dict) -> tuple:
        """
        종목 매도
        Args:
            ticker (str): 주식 티커
            holdings (dict): 보유 주식 정보
        Returns:
            float: 수익금, 수익률
        """
        func_name = inspect.currentframe().f_code.co_name
        print(f"{func_name} {ticker} {holdings[ticker]['name']} {holdings[ticker]['price']}원, {holdings[ticker]['quantity']}주 매도")
        sell_order_status = self.ls_openapi.order_stock_sync(
            ticker=ticker,
            name=holdings[ticker]['name'],
            price=holdings[ticker]['price'],
            quantity=holdings[ticker]['quantity'],
            bns_tp_code="1",
            ordprc_ptn_code="03"
        )
        if not sell_order_status:
            print(f"{func_name} ERROR {ticker} sell_result is invalid: {sell_order_status}")
            self.logger.error("%s %s sell_result is invalid: %s", func_name, ticker, sell_order_status)
            # 매도 실패 시 보유 종목 정보 업데이트
            holdings = self.ls_openapi.get_holding_stocks()
            return None

        sell_quantity = sell_order_status['cheqty']
        sell_price = sell_order_status['cheprice']
        buy_quantity = holdings[ticker]['quantity']
        buy_price = holdings[ticker]['price']
        profit_amount = (sell_price * sell_quantity) - (buy_price * buy_quantity)
        profit_rate = (profit_amount / (buy_price * buy_quantity)) * 100
        name = holdings[ticker]['name']
        del holdings[ticker]
        print(f"{func_name} \033[94m[SELL]\033[0m {ticker} {name} 수익금: {profit_amount:,.0f}원 "
              f"수익률: {profit_rate:.1f}% 보유종목 수: {len(holdings)}")
        self.logger.info("%s SELL %s %s 수익금: %.0f원 수익률: %.1f%% 보유종목 수: %d", 
                        func_name, ticker, name, profit_amount, profit_rate, len(holdings))
        return profit_amount, profit_rate


    def _update_ticker_daily_data(self, ticker: str, name: str, ticker_daily_data: pd.DataFrame):
        """
        현재 주가 정보를 구하고 ticker_daily_data에 추가하는 메서드
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            ticker_daily_data (DataFrame): 기존의 주식 데이터
        Returns:
            DataFrame: 업데이트된 ticker_daily_data
        """
        func_name = inspect.currentframe().f_code.co_name
        # 현재의 주가 정보를 구함
        curr_data = self.ls_openapi.get_current_stock_data(ticker)
        # curr_data가 {} 빈 딕셔너리일 경우 None으로 반환
        if not curr_data:
            return None
        
        # curr_data와 ticker_daily_data의 데이터 형식을 맞추기 위해 추가
        curr_data['ticker'] = ticker
        curr_data['name'] = name
        curr_data['date'] = datetime.now().strftime("%Y%m%d")
        curr_data['close'] = curr_data['price']
        del curr_data['price']
        curr_data['diff_volume'] = 0
        curr_data['market_cap'] = 0
        curr_data['foreign_investor_volume'] = 0
        curr_data['institution_volume'] = 0
        curr_data['individual_volume'] = 0
        curr_data['sign'] = '0'
        curr_data['diff'] = 0
        del curr_data['change']

        new_row = pd.DataFrame([curr_data])
        new_row.set_index('date', inplace=True)
        ticker_daily_data = pd.concat([ticker_daily_data, new_row])
        self._print_logger(f"{name}: 현재 주가 정보 업데이트")
        return ticker_daily_data

    async def _print_logger_telegram(self, message: str):
        print(message)
        self.logger.info(message)
        await self.notifier.send_message(message)

    def _print_logger(self, message: str):
        print(message)
        self.logger.info(message)


def execute_strategy2_backtesting(start_date: str, end_date: str):
    """로컬 DB와 KOSPI 지수를 사용해 전략2 백테스트를 실행한다."""
    from quant.strategy2_historical import Strategy2HistoricalBacktest
    from quant.strategy2_settings import load_strategy2_portfolio_config

    runner = Strategy2HistoricalBacktest(
        backtest_config=load_strategy2_portfolio_config()
    )
    result = runner.run(start_date, end_date)
    print(runner.format_summary(result))
    report_path, trade_count = runner.write_trade_report(
        result, start_date, end_date
    )
    print(f"거래 상세 CSV: {report_path} ({trade_count}건)")
    return result


def execute_strategy3_backtesting(start_date: str, timeframe: str):
    """Run the offline Strategy 3 backtest through yesterday's DB closes."""
    from quant.strategy3_backtesting import (
        Strategy3HistoricalBacktest, format_summary, write_reports,
    )

    result = Strategy3HistoricalBacktest().run(start_date, timeframe)
    paths = write_reports(result)
    print(format_summary(result))
    print(f"HTML 보고서: {paths['html']}")
    print(f"거래 상세 CSV: {paths['trades']}")
    print(f"분할 매수 CSV: {paths['buys']}")
    return result


def execute_strategy4_backtesting(start_date: str, end_date: str):
    """로컬 DB와 KOSPI 지수를 사용해 전략4(U5) 백테스트를 실행한다."""
    from quant.strategy4 import Strategy4
    from quant.strategy4_historical import Strategy4HistoricalBacktest
    from quant.strategy4_settings import load_strategy4_settings

    settings = load_strategy4_settings()
    runner = Strategy4HistoricalBacktest(
        strategy=Strategy4(settings.strategy_config),
        backtest_config=settings.backtest_config,
    )
    result = runner.run(start_date, end_date)
    print(runner.format_summary(result))
    report_path, trade_count = runner.write_trade_report(
        result, start_date, end_date
    )
    print(f"거래 상세 CSV: {report_path} ({trade_count}건)")
    return result


def _next_strategy2_daily_report_time(now: datetime, sent_dates=None) -> datetime:
    """Return the next 15:30 run without catching up a missed startup run."""
    sent_dates = sent_dates or set()
    target = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if now.weekday() < 5 and now.date() not in sent_dates and now <= target:
        return target

    target += timedelta(days=1)
    while target.weekday() >= 5:
        target += timedelta(days=1)
    return target


async def strategy2_daily_report_scheduler():
    """Automatically create and send the Strategy 2 report at 15:30."""
    from quant.strategy2_investment_report import Strategy2InvestmentReport
    from quant.strategy2_trade_report import Strategy2TradeReporter

    logger = logging_config.get_logger("jjaljjal2")
    config = configparser.ConfigParser()
    config.read("config.ini", encoding="utf-8")
    try:
        notifier = TelegramNotifier(
            token=config["telegram"]["T_BOT_TOKEN"],
            chat_id=config["telegram"]["T_CHAT_ID"],
        )
    except (KeyError, TypeError) as exc:
        logger.error("전략2 일일 보고서 스케줄러 설정 오류: %s", exc)
        return

    sent_log_path = Path("data/strategy2_daily_report_sent_dates.txt")
    sent_dates = set()
    if sent_log_path.exists():
        for value in sent_log_path.read_text(encoding="utf-8").splitlines():
            try:
                sent_dates.add(datetime.strptime(value, "%Y-%m-%d").date())
            except ValueError:
                logger.warning("잘못된 전략2 보고서 전송 기록을 무시합니다: %s", value)
    while True:
        now = datetime.now()
        target = _next_strategy2_daily_report_time(now, sent_dates)
        await asyncio.sleep(max(0.0, (target - now).total_seconds()))
        report_date = target.date()
        report_created = False
        try:
            csv_reporter = Strategy2TradeReporter()
            _, csv_trade_count = csv_reporter.write_daily_report(report_date)
            html_reporter = Strategy2InvestmentReport()
            report_path, trade_count = html_reporter.generate_daily(
                report_date.strftime("%Y%m%d")
            )
            if trade_count != csv_trade_count:
                logger.warning(
                    "전략2 일일 보고서 거래 수 불일치: CSV=%d HTML=%d",
                    csv_trade_count,
                    trade_count,
                )
            message = (
                f"[전략2 일일 거래 상세보고서] {report_date:%Y-%m-%d} "
                f"완료 거래 {trade_count}건"
            )
            print(message)
            logger.info(message)
            await notifier.send_message(message)
            await notifier.send_document(report_path)
            report_created = True
        except Exception as exc:
            logger.error(
                "전략2 일일 거래 상세보고서 생성/전송 실패: %s",
                exc,
                exc_info=True,
            )
        if report_created:
            sent_dates.add(report_date)
            sent_log_path.parent.mkdir(parents=True, exist_ok=True)
            with sent_log_path.open("a", encoding="utf-8") as file:
                file.write(f"{report_date:%Y-%m-%d}\n")
        else:
            await asyncio.sleep(300)


def _next_strategy4_daily_report_time(now: datetime, sent_dates=None) -> datetime:
    """Return the next weekday 15:30 run for Strategy 4 without catch-up."""
    sent_dates = sent_dates or set()
    target = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if now.weekday() < 5 and now.date() not in sent_dates and now <= target:
        return target

    target += timedelta(days=1)
    while target.weekday() >= 5:
        target += timedelta(days=1)
    return target


async def strategy4_daily_report_scheduler():
    """Automatically create and send the Strategy 4 daily HTML report at 15:30."""
    from quant.strategy4_daily_report import (
        Strategy4DailyReport,
        format_daily_report_telegram_message,
    )
    from quant.strategy4_live import Strategy4LiveStateStore
    from quant.strategy4_settings import load_strategy4_settings
    from quant.strategy4_trade_report import Strategy4TradeReporter

    logger = logging_config.get_logger("jjaljjal2")
    config = configparser.ConfigParser()
    config.read("config.ini", encoding="utf-8")
    try:
        notifier = TelegramNotifier(
            token=config["telegram"]["T_BOT_TOKEN"],
            chat_id=config["telegram"]["T_CHAT_ID"],
        )
    except (KeyError, TypeError) as exc:
        logger.error("전략4 일일 보고서 스케줄러 설정 오류: %s", exc)
        return

    sent_log_path = Path("data/strategy4_daily_report_sent_dates.txt")
    sent_dates = set()
    if sent_log_path.exists():
        for value in sent_log_path.read_text(encoding="utf-8").splitlines():
            try:
                sent_dates.add(datetime.strptime(value, "%Y-%m-%d").date())
            except ValueError:
                logger.warning("잘못된 전략4 보고서 전송 기록을 무시합니다: %s", value)

    def _build_report(report_date):
        settings = load_strategy4_settings()
        csv_reporter = Strategy4TradeReporter()
        csv_reporter.write_daily_report(report_date)

        quote_lookup = None
        state = Strategy4LiveStateStore("data/strategy4_live_state.json").load()
        if state.positions:
            try:
                broker = ls_api.LSSecurityOpenAPI()
                quote_lookup = broker.get_current_stock_data
            except Exception as exc:
                logger.warning(
                    "전략4 일일 보고서 종가 조회용 LS 연결 실패(매수가 기준 대체): %s",
                    exc,
                )

        html_reporter = Strategy4DailyReport(
            strategy_config=settings.strategy_config
        )
        return html_reporter.generate_daily(
            report_date,
            quote_lookup=quote_lookup,
            pause_seconds=1.0 if quote_lookup is not None else 0.0,
        )

    while True:
        now = datetime.now()
        target = _next_strategy4_daily_report_time(now, sent_dates)
        await asyncio.sleep(max(0.0, (target - now).total_seconds()))
        report_date = target.date()
        report_created = False
        try:
            summary = await asyncio.to_thread(_build_report, report_date)
            message = format_daily_report_telegram_message(summary)
            print(message)
            logger.info(message)
            await notifier.send_message(message)
            sent_doc = await notifier.send_document(summary.report_path)
            if sent_doc is False:
                raise RuntimeError("전략4 일일 HTML 보고서 문서 전송 실패")
            report_created = True
        except Exception as exc:
            logger.error(
                "전략4 일일 투자 보고서 생성/전송 실패: %s",
                exc,
                exc_info=True,
            )
        if report_created:
            sent_dates.add(report_date)
            sent_log_path.parent.mkdir(parents=True, exist_ok=True)
            with sent_log_path.open("a", encoding="utf-8") as file:
                file.write(f"{report_date:%Y-%m-%d}\n")
        else:
            await asyncio.sleep(300)


def _next_market_trend_report_time(now: datetime, sent_dates=None) -> datetime:
    """Return the next 16:00 run without catching up a missed startup run."""
    sent_dates = sent_dates or set()
    target = now.replace(hour=16, minute=0, second=0, microsecond=0)
    if now.weekday() < 5 and now.date() not in sent_dates and now <= target:
        return target

    target += timedelta(days=1)
    while target.weekday() >= 5:
        target += timedelta(days=1)
    return target


async def market_trend_report_scheduler(operation_lock: asyncio.Lock):
    """Run menu 3-a automatically once per weekday at 16:00."""
    logger = logging_config.get_logger("jjaljjal2")
    sent_log_path = Path("data/market_trend_report_sent_dates.txt")
    sent_dates = set()
    if sent_log_path.exists():
        for value in sent_log_path.read_text(encoding="utf-8").splitlines():
            try:
                sent_dates.add(datetime.strptime(value, "%Y-%m-%d").date())
            except ValueError:
                logger.warning("잘못된 시장 추세 보고서 전송 기록을 무시합니다: %s", value)

    while True:
        now = datetime.now()
        target = _next_market_trend_report_time(now, sent_dates)
        await asyncio.sleep(max(0.0, (target - now).total_seconds()))
        report_date = target.date()
        report_created = False
        app = None
        try:
            async with operation_lock:
                app = await asyncio.to_thread(JjalJjalE)
                await app.check_all_market_trends()
            report_created = True
            logger.info(
                "16시 시장 추세 전체 분석 보고서 생성/전송 완료: %s",
                report_date,
            )
        except Exception as exc:
            logger.error(
                "16시 시장 추세 전체 분석 보고서 생성/전송 실패: %s",
                exc,
                exc_info=True,
            )
            if app is not None:
                try:
                    await app.notifier.send_message(
                        f"❌ [16시 시장 추세 보고서] 생성/전송 실패: {exc}"
                    )
                except Exception:
                    logger.error(
                        "16시 시장 추세 보고서 실패 알림 전송 실패",
                        exc_info=True,
                    )

        if report_created:
            sent_dates.add(report_date)
            sent_log_path.parent.mkdir(parents=True, exist_ok=True)
            with sent_log_path.open("a", encoding="utf-8") as file:
                file.write(f"{report_date:%Y-%m-%d}\n")
        else:
            await asyncio.sleep(300)


async def strategy2_high_volume_report_scheduler():
    """Run KOSPI200 volume reports independently of the trading/menu lock."""
    from quant.strategy2_high_volume_report import generate_report, run_scheduler
    from quant.strategy2_report_logging import ReportDiagnostics

    diagnostics = ReportDiagnostics()
    diagnostics.emit('service_started', working_directory=str(Path.cwd()),
                     log_file=str(diagnostics.path))
    try:
        config = configparser.ConfigParser()
        config.read("config.ini", encoding="utf-8")
        try:
            notifier = TelegramNotifier(
                token=config["telegram"]["T_BOT_TOKEN"],
                chat_id=config["telegram"]["T_CHAT_ID"],
            )
        except Exception as exc:
            diagnostics.emit('configuration_failed', error_type=type(exc).__name__)
            return

        async def send_report(scheduled_at):
            key = scheduled_at.isoformat(timespec='minutes')

            def emit(event, **fields):
                diagnostics.emit(event, scheduled_at=key, **fields)

            stage = 'broker_initialization'
            try:
                emit('broker_initializing')
                broker = await asyncio.to_thread(ls_api.LSSecurityOpenAPI)
                stage = 'load_universe'
                tickers = StockScreener().get_kospi200_tickers()
                stage = 'generate_report'
                path = await generate_report(
                    tickers, broker.get_current_stock_data, scheduled_at, event_callback=emit,
                )
                stage = 'send_document'
                emit('upload_started', report_file=Path(path).name)
                return await notifier.send_document(str(path), event_callback=emit)
            except Exception as exc:
                emit('report_step_failed', stage=stage, error_type=type(exc).__name__)
                raise

        await run_scheduler(send_report, diagnostics=diagnostics)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        diagnostics.emit('service_failed', error_type=type(exc).__name__)
    finally:
        diagnostics.emit('service_stopped')
        diagnostics.close()


async def _execute_menu_choice(choice: str, async_input):
    """Execute one menu action while the report scheduler stays responsive."""
    if choice == '1':
        await asyncio.to_thread(lambda: JjalJjalE().display_account_info())
    elif choice == '2':
        days = await async_input("업데이트 할 일수를 입력하세요 (0: DB를 새로 업데이트): ")
        days = int(days) if days else 1
        await asyncio.to_thread(
            lambda: JjalJjalE().update_recent_all_stock_data(days)
        )
    elif choice == '3':
        jje = JjalJjalE()
        await jje.check_market_trend()
    elif choice == '4':
        jje = JjalJjalE()
        await jje.execute_strategy()
    elif choice == '5':
        jje = JjalJjalE()
        await jje.execute_strategy_trend()
    elif choice == '8':
        days = await async_input("점검할 일수를 입력하세요: ")
        days = int(days) if days else 20
        await asyncio.to_thread(lambda: JjalJjalE().check_db_data(days))
    elif choice == '9':
        default_start = "20250101"
        default_end = datetime.now().strftime("%Y%m%d")
        start_input = (
            await async_input(
                f"시작일을 입력하세요 (YYYYMMDD) [기본값: {default_start}]: "
            )
        ).strip()
        end_input = (
            await async_input(
                f"종료일을 입력하세요 (YYYYMMDD) [기본값: {default_end}]: "
            )
        ).strip()
        start_date = start_input if start_input else default_start
        end_date = end_input if end_input else default_end
        await asyncio.to_thread(
            lambda: JjalJjalE().execute_backtesting(
                start_date, end_date, "strategy1"
            )
        )
    elif choice == '10':
        await asyncio.to_thread(lambda: JjalJjalE().execute_sell_all())
    elif choice == '11':
        default_start = "20250101"
        default_end = datetime.now().strftime("%Y%m%d")
        start_input = (
            await async_input(
                f"시작일을 입력하세요 (YYYYMMDD) [기본값: {default_start}]: "
            )
        ).strip()
        end_input = (
            await async_input(
                f"종료일을 입력하세요 (YYYYMMDD) [기본값: {default_end}]: "
            )
        ).strip()
        start_date = start_input if start_input else default_start
        end_date = end_input if end_input else default_end
        try:
            print(f"전략2 백테스트를 시작합니다. ({start_date} ~ {end_date})")
            await asyncio.to_thread(
                execute_strategy2_backtesting, start_date, end_date
            )
        except Exception as exc:
            print(f"전략2 백테스트 실행 실패: {exc}")
    elif choice == '12':
        default_month = datetime.now().strftime("%Y%m")
        month_input = (
            await async_input(
                f"분석할 월을 입력하세요 (YYYYMM) [기본값: {default_month}]: "
            )
        ).strip()
        year_month = month_input if month_input else default_month
        try:
            jje = JjalJjalE()
            await jje.generate_strategy2_investment_report(year_month)
        except Exception as exc:
            print(f"전략2 투자 보고서 생성 실패: {exc}")
    elif choice == '13':
        confirmation = (
            await async_input(
                "LS증권 실계좌에 실제 주문이 전송됩니다. 계속하려면 LIVE를 입력하세요: "
            )
        ).strip()
        if confirmation != "LIVE":
            print("전략2 실전매매를 취소했습니다.")
            return
        jje = JjalJjalE()
        await jje.execute_strategy2_live()
    elif choice == '14':
        start_date = (await async_input("시작일을 입력하세요 (YYYYMMDD): ")).strip()
        period = (await async_input("주기를 선택하세요 (1: 주봉, 2: 월봉) [1]: ")).strip() or "1"
        timeframe = {"1": "weekly", "2": "monthly"}.get(period)
        if timeframe is None:
            print("주기는 1 또는 2를 입력하세요.")
            return
        try:
            await asyncio.to_thread(execute_strategy3_backtesting, start_date, timeframe)
        except Exception as exc:
            print(f"전략3 백테스트 실행 실패: {exc}")
    elif choice == '15':
        from quant.foreign_flow_report import cli as foreign_flow_cli

        print("외국인 선현물 동향 데이터를 갱신하고 차트를 엽니다.")
        await asyncio.to_thread(foreign_flow_cli, ["update", "--open"])
    elif choice == '16':
        default_start = "20250101"
        default_end = datetime.now().strftime("%Y%m%d")
        start_input = (
            await async_input(
                f"시작일을 입력하세요 (YYYYMMDD) [기본값: {default_start}]: "
            )
        ).strip()
        end_input = (
            await async_input(
                f"종료일을 입력하세요 (YYYYMMDD) [기본값: {default_end}]: "
            )
        ).strip()
        start_date = start_input if start_input else default_start
        end_date = end_input if end_input else default_end
        try:
            print(f"전략4 백테스트를 시작합니다. ({start_date} ~ {end_date})")
            await asyncio.to_thread(
                execute_strategy4_backtesting, start_date, end_date
            )
        except Exception as exc:
            print(f"전략4 백테스트 실행 실패: {exc}")
    elif choice == '17':
        confirmation = (
            await async_input(
                "LS증권 실계좌에 전략4 실제 주문이 전송됩니다. 계속하려면 LIVE를 입력하세요: "
            )
        ).strip()
        if confirmation != "LIVE":
            print("전략4 실전매매를 취소했습니다.")
            return
        jje = JjalJjalE()
        await jje.execute_strategy4_live()
    else:
        print("잘못된 입력입니다. 다시 시도하세요.")


async def main_menu():
    async def async_input(prompt: str) -> str:
        return await asyncio.to_thread(input, prompt)

    operation_lock = asyncio.Lock()
    daily_report_task = asyncio.create_task(strategy2_daily_report_scheduler())
    strategy4_daily_report_task = asyncio.create_task(
        strategy4_daily_report_scheduler()
    )
    high_volume_task = asyncio.create_task(strategy2_high_volume_report_scheduler())
    market_trend_task = asyncio.create_task(
        market_trend_report_scheduler(operation_lock)
    )
    try:
        while True:
            print("\n주식 매매 프로그램")
            print("1. 계좌 정보")
            print("2. 종목 데이터 업데이트")
            print("3. 시장 추세 확인")
            print("4. 전략1 실행")
            print("5. 전략: 추세추종 #1")
            print("8. DB 점검")
            print("9. 백테스트 실행")
            print("10. 전체 매도")
            print("11. 전략2 백테스트")
            print("12. 전략2 투자 보고서 (월간 HTML)")
            print("13. 전략2 실전매매 (LS증권 실계좌)")
            print("14. 전략3 백테스트 (주봉/월봉, 어제까지)")
            print("15. 외국인 선현물 동향")
            print("16. 전략4 백테스트 (듀얼 모멘텀 + 5유닛)")
            print("17. 전략4 실전매매 (LS증권 실계좌)")
            print("q. 종료")

            choice = (await async_input("원하는 메뉴의 숫자를 입력하세요: ")).strip()
            if choice == 'q':
                print("프로그램을 종료합니다.")
                break
            async with operation_lock:
                await _execute_menu_choice(choice, async_input)
    finally:
        for task in (
            daily_report_task,
            strategy4_daily_report_task,
            market_trend_task,
            high_volume_task,
        ):
            task.cancel()
        for task in (
            daily_report_task,
            strategy4_daily_report_task,
            market_trend_task,
            high_volume_task,
        ):
            try:
                await task
            except asyncio.CancelledError:
                pass


if __name__ == "__main__":
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_name = f"jjaljjal_{timestamp}.log"
    logging_config.setup_logging(log_name)
    asyncio.run(main_menu())
