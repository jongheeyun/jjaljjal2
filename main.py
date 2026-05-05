from quant.strategy_executor import Strategy1
import asyncio
from typing import List, Tuple
import sys_trading.ls_security_openapi as ls_api
from db.stock_db import StockDB
from screener.stock_screener import StockScreener
from quant.market_trend import MarketTrend
from telegram import Bot
import json
from datetime import datetime, timedelta
from time import sleep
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
        self.t_chat_id = config['telegram']['T_CHAT_ID']

        self.ls_openapi = ls_api.LSSecurityOpenAPI()
        
        # Telegram Bot 초기화 (timeout 설정 포함)
        from telegram.request import HTTPXRequest
        request = HTTPXRequest(
            connection_pool_size=8,
            read_timeout=30,
            write_timeout=30,
            connect_timeout=30
        )
        self.t_bot = Bot(token=t_bot_token, request=request)
        self.screener = StockScreener()
        self.kospi_tickers = self.screener.get_kospi200_tickers()
        #self.kosdaq_tickers = self.screener.get_kosdaq150_tickers()
        self.kosdaq_tickers = self.screener.get_kosdaq_over_400B_ticker()
        self.etf_tickers = self.screener.get_etf_all_tickers()
        self.all_tickers = self.kosdaq_tickers + self.kospi_tickers + self.etf_tickers
        self.amount_per_stock = 2000000 # 종목당 투자 금액
        self.max_num_buy_stocks = 15 # 최대 매수 종목 수

    ######################################################
    # Public Methods
    ######################################################

    def update_recent_all_stock_data(self, recent_days: int=1, tickers: List[Tuple[str, str]] = None):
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
        for idx, (ticker, name) in enumerate(tickers, 1):
            progress = (idx / total_stocks) * 100
            print(f"\r주가 데이터 업데이트 진행률: {progress:.1f}% ({idx}/{total_stocks}) - {name}")
            price_data = self.ls_openapi.get_historical_stock_data(ticker, name, recent_days)
            self.db.store_stock_data(price_data)
        self.db.close()
        print("\r최근 주식 정보가 업데이트되었습니다.")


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
            self._send_telegram_message,
            self._send_telegram_image,
            self._send_telegram_document)


    async def evaluate_bullish_alignment(self):
        """KOSPI 200 및 KOSDAQ 150 추세 평가 및 리포트 전송"""
        market_trend = MarketTrend(self.ls_openapi)
        report_path = market_trend.evaluate_bullish_alignment(self.kospi_tickers, self.kosdaq_tickers)
        await self._send_telegram_document(report_path)


    async def check_all_market_trends(self):
        market_trend = MarketTrend(self.ls_openapi)
        await market_trend.check_all_market_trends(
            self.kospi_tickers,
            self.kosdaq_tickers,
            self._send_telegram_image,
            self._send_telegram_message,
            self._send_telegram_document)


    async def execute_strategy(self):
        func_name = inspect.currentframe().f_code.co_name

        if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute >= 31):
            print(f"{func_name} 마감 시간입니다. 종료합니다.")
            return

        # ── config.ini 에서 strategy1 설정 로드 ──────────────────────────────
        config = configparser.ConfigParser()
        config.read('config.ini', encoding='utf-8')
        strategy_config = {
            'candidated_stock_list': config['strategy1']['candidated_stock_list'],
            'amount_per_stock':      int(config['strategy1']['amount_per_stock']),
            'max_num_buy_stocks':    int(config['strategy1']['max_num_buy_stocks']),
        }

        # ── 팩토리 패턴으로 전략 객체 생성 ──────────────────────────────────
        strategy: Strategy1 = create_strategy(
            name='strategy1',
            config=strategy_config,
            ls_openapi=self.ls_openapi,
            screener=self.screener,
            logger=self.logger,
        )

        await self._print_logger_telegram(f"{func_name} Start! "
            f"[최대 종목 수: {strategy.max_num_buy_stocks}, "
            f"종목당 투자금액: {strategy.amount_per_stock:,}원]")

        # ── 후보 종목 리스트 로드 ─────────────────────────────────────────────
        sel_tickers_and_names = self.screener.get_trend_stock_candidates(strategy.candidated_stock_list_file)
        sel_tickers_and_names = [list(t) for t in set(tuple(i) for i in sel_tickers_and_names)]
        sel_tickers = [ticker for ticker, _ in sel_tickers_and_names]

        # ── 8시까지 대기 후 전일 주가 데이터 로드 ────────────────────────────
        while datetime.now().hour < 8:
            sleep(60)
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

        # ── 시간 조건 헬퍼 ───────────────────────────────────────────────────
        def __is_sell_time__() -> bool:
            now = datetime.now()
            # 오후 3시까지 매도
            return now.hour < 15

        def __is_buy_time__() -> bool:
            now = datetime.now()
            # 오후 3시부터 매수 시작
            return now.hour >= 15 and now.minute >= 00

        # ── 9시까지 대기 ─────────────────────────────────────────────────────
        while datetime.now().hour < 9:
            self._print_logger(f"{func_name} 9시까지 대기")
            sleep(60)

        # ── 매매 상태 변수 초기화 ─────────────────────────────────────────────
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

        # ── 메인 트레이딩 루프 ────────────────────────────────────────────────
        while True:
            if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute > 20):
                await self._print_logger_telegram(f"{func_name} 트레이딩 종료!!")
                break

            # ── 매도 시간대 (장중 ~ 14:59): Strategy 객체에 위임 ──────────────
            if __is_sell_time__():
                profit_amount, sell_cnt, profit_cnt = strategy.execute_sell(
                    holdings, stock_df,
                    self._update_ticker_daily_data,
                    self._print_logger_telegram,
                )
                daily_total_profit_amount += profit_amount
                num_sell_stocks           += sell_cnt
                num_profit_stocks         += profit_cnt

            # ── 매수 시간대 (15:00~): 보유 종목 갱신 후 Strategy 객체에 위임 ──
            if __is_buy_time__():
                if not is_update_holdings_at_buy_time:
                    holdings = self.ls_openapi.get_holding_stocks()
                    is_update_holdings_at_buy_time = True
                    sleep(1)

                bought_cnt = strategy.execute_buy(
                    holdings, stock_df,
                    self._update_ticker_daily_data,
                    self._print_logger_telegram,
                )
                num_buy_stocks += bought_cnt
                # 매수 후 보유 종목 갱신
                holdings = self.ls_openapi.get_holding_stocks()

            # ── 매시 정각 Heartbeat ───────────────────────────────────────────
            now = datetime.now()
            if now.minute == 0 and 1 <= now.second <= 2:
                holdings = self.ls_openapi.get_holding_stocks()
                await self._print_logger_telegram(
                    f"💖 Heartbeat {now.strftime('%Y-%m-%d %H:%M:%S')}")

            # ── 14시~14시10분: 거래량 급등 리포트 전송 ───────────────────────
            if not sent_current_high_volume_stock_list and \
               datetime.now().hour == 14 and datetime.now().minute < 10:
                sent_current_high_volume_stock_list = True
                market_trend = MarketTrend(self.ls_openapi)
                report_path  = market_trend.generate_high_volume_report(
                    self.kospi_tickers, self.kosdaq_tickers)
                await self._send_telegram_document(report_path)

            sleep(1)

        # ── 트레이딩 종료 후 처리 ─────────────────────────────────────────────
        await self._print_logger_telegram(
            f"{func_name} 오늘 수익금: {daily_total_profit_amount:,.0f}원")

        with open("daily_profit_amount.csv", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d')},{daily_total_profit_amount},"
                    f"{num_sell_stocks},{num_profit_stocks}\n")

        if len(holdings) > 0:
            tele_msg = "💰 보유 종목\n"
            for ticker, details in holdings.items():
                url = f"https://finance.naver.com/item/main.nhn?code={ticker}"
                tele_msg += f"{details['name']} {url}\n"
            await self._send_telegram_message(tele_msg)

        while datetime.now().hour < 16:
            sleep(600)
        await self.check_all_market_trends()
        await self._print_logger_telegram("Market trend 확인 완료")

        while datetime.now().hour < 19:
            sleep(600)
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


    ######################################################
    # Private Methods
    ######################################################

    async def _send_telegram_message(self, message: str):
        """텔레그램 메시지 전송 (재시도 로직 및 긴 메시지 분할 포함)"""
        max_length = 4090
        messages = []

        if len(message) > max_length:
            for i in range(0, len(message), max_length):
                messages.append(message[i:i + max_length])
        else:
            messages.append(message)

        for msg in messages:
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    await self.t_bot.send_message(
                        chat_id=self.t_chat_id, 
                        text=msg,
                        read_timeout=30,
                        write_timeout=30,
                        connect_timeout=30
                    )
                    break 
                except Exception as e:
                    if attempt < max_retries - 1:
                        print(f"메시지 전송 실패 (시도 {attempt + 1}/{max_retries}): {str(e)}")
                        await asyncio.sleep(2 ** attempt)  # 지수 백오프
                    else:
                        print(f"메시지 전송 최종 실패: {str(e)}")
                        return

    async def _send_telegram_image(self, image_path: str):
        """텔레그램 이미지 전송 (재시도 로직 및 최적화 포함)"""
        import os
        
        if not os.path.exists(image_path):
            print(f"이미지 파일이 존재하지 않습니다: {image_path}")
            return
            
        max_retries = 3
        for attempt in range(max_retries):
            try:
                # 파일 크기 확인
                file_size = os.path.getsize(image_path)
                print(f"이미지 전송 시도 {attempt + 1}/{max_retries}: {image_path} ({file_size/1024:.1f}KB)")
                
                # 큰 파일의 경우 더 긴 timeout 설정
                timeout_seconds = 60 if file_size > 1024*1024 else 30  # 1MB 이상이면 60초
                
                with open(image_path, 'rb') as photo_file:
                    await self.t_bot.send_photo(
                        chat_id=self.t_chat_id, 
                        photo=photo_file,
                        read_timeout=timeout_seconds,
                        write_timeout=timeout_seconds,
                        connect_timeout=30
                    )
                print(f"✅ 이미지 전송 성공: {image_path}")
                return
                
            except Exception as e:
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt  # 지수 백오프: 2초, 4초, 8초
                    print(f"❌ 이미지 전송 실패 (시도 {attempt + 1}/{max_retries}): {str(e)}")
                    print(f"⏳ {wait_time}초 후 재시도...")
                    await asyncio.sleep(wait_time)
                else:
                    print(f"💥 이미지 전송 최종 실패: {str(e)}")
                    # 최종 실패 시에도 프로그램 중단하지 않음
                    return

    async def _send_telegram_document(self, file_path: str):
        """텔레그램 파일 전송"""
        import os
        
        if not os.path.exists(file_path):
            print(f"파일이 존재하지 않습니다: {file_path}")
            return
            
        max_retries = 3
        for attempt in range(max_retries):
            try:
                file_size = os.path.getsize(file_path)
                print(f"파일 전송 시도 {attempt + 1}/{max_retries}: {file_path} ({file_size/1024:.1f}KB)")
                
                timeout_seconds = 60 if file_size > 1024*1024 else 30
                
                with open(file_path, 'rb') as doc_file:
                    await self.t_bot.send_document(
                        chat_id=self.t_chat_id, 
                        document=doc_file,
                        read_timeout=timeout_seconds,
                        write_timeout=timeout_seconds,
                        connect_timeout=30
                    )
                print(f"✅ 파일 전송 성공: {file_path}")
                return
            except Exception as e:
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt
                    print(f"❌ 파일 전송 실패 (시도 {attempt + 1}/{max_retries}): {str(e)}")
                    await asyncio.sleep(wait_time)
                else:
                    print(f"💥 파일 전송 최종 실패: {str(e)}")
                    return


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
        sell_result = self.ls_openapi.order_stock(ticker, holdings[ticker]['price'], holdings[ticker]['quantity'], "1", "03")
        if not sell_result:
            print(f"{func_name} ERROR {ticker} sell_result is invalid: {sell_result}")
            self.logger.error("%s %s sell_result is invalid: %s", func_name, ticker, sell_result)
            # 매도 실패 시 보유 종목 정보 업데이트
            holdings = self.ls_openapi.get_holding_stocks()
            return None
        print(f"{func_name} {ticker} sell order: {sell_result}")
        self.logger.info("%s %s sell order: %s", func_name, ticker, sell_result)

        # 2초마다 매도가 체결되었는지 확인하고, 체결되면 holdings에서 삭제
        sell_order_status = None
        while True:
            sleep(2)
            sell_order_status = self.ls_openapi.check_order_status(ticker, chegb="0", medosu="1", sortgb="1", ord_no="")
            print(f"{func_name} {ticker} check sell order status: {sell_order_status}")
            self.logger.info("%s %s check sell order status: %s", func_name, ticker, sell_order_status)
            if 'ordrem' in sell_order_status and sell_order_status['ordrem'] == 0:
                break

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

    def _execute_buy(self, ticker: str, name: str, curr_price: float) -> bool:
        """
        매수 로직을 처리하는 메서드
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            curr_price (float): 현재 주가
            holdings (dict): 보유 주식 정보
        """
        func_name = inspect.currentframe().f_code.co_name

        # self.amount_per_stock 보다 curr_price가 크면 1주만 매수
        if curr_price > self.amount_per_stock:
            quantity = 1
        else:
            quantity = int(self.amount_per_stock / curr_price)
        # ls_openapi로 매수 체결을 요청
        buy_result = self.ls_openapi.order_stock(ticker, curr_price, quantity, "2", "03")
        if not buy_result:
            print(f"{func_name} ERROR {ticker} {name} buy_result is invalid: {buy_result}")
            self.logger.error(f"{func_name} {ticker} {name} buy_result is invalid: {buy_result}")
            return False

        print(f"{func_name} {ticker} {name} buy_result: {buy_result}")
        self.logger.info(f"{func_name} {ticker} {name} buy_result: {buy_result}")

        # 2초마다 매수가 체결되었는지 확인하고, 체결되면 holdings에 추가
        while True:
            sleep(1)
            buy_order_status = self.ls_openapi.check_order_status(ticker, chegb="0", medosu="2", sortgb="1",
                                                                  ord_no=buy_result['ord_no'])
            print(f"{func_name} {ticker} {name} check buy order status: {buy_order_status}")
            self.logger.info(f"{func_name} {ticker} {name} check buy order status: {buy_order_status}")
            sleep(1)
            if buy_order_status['ordrem'] == 0:
                break

        return True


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
        await self._send_telegram_message(message)

    def _print_logger(self, message: str):
        print(message)
        self.logger.info(message)


async def main_menu():
    while True:
        print("\n주식 매매 프로그램")
        print("1. 계좌 정보")
        print("2. 종목 데이터 업데이트")
        print("3. 시장 추세 확인")
        print("4. 전략1 실행")
        print("8. DB 점검")
        print("9. 백테스트 실행")
        print("10. 전체 매도")
        print("q. 종료")

        choice = input("원하는 메뉴의 숫자를 입력하세요: ")
        if choice == '1':
            jje = JjalJjalE()
            jje.display_account_info()
        elif choice == '2':
            # 기본값은 1일치 데이터를 업데이트
            days = input("업데이트 할 일수를 입력하세요 (0: DB를 새로 업데이트): ")
            days = int(days) if days else 1
            jje = JjalJjalE()
            jje.update_recent_all_stock_data(days)
        elif choice == '3':
            jje = JjalJjalE()
            await jje.check_market_trend()
        elif choice == '4':
            jje = JjalJjalE()
            await jje.execute_strategy()
        elif choice == '8':
            jje = JjalJjalE()
            days = input("점검할 일수를 입력하세요: ")
            days = int(days) if days else 20
            jje.check_db_data(days)
        elif choice == '9':
            default_start = "20250101"
            default_end = datetime.now().strftime("%Y%m%d")
            start_input = input(f"시작일을 입력하세요 (YYYYMMDD) [기본값: {default_start}]: ").strip()
            start_date = start_input if start_input else default_start
            end_input = input(f"종료일을 입력하세요 (YYYYMMDD) [기본값: {default_end}]: ").strip()
            end_date = end_input if end_input else default_end
            jje = JjalJjalE()
            jje.execute_backtesting(start_date, end_date, "strategy1")
        elif choice == '10':
            jje = JjalJjalE()
            jje.execute_sell_all()
        elif choice == 'q':
            print("프로그램을 종료합니다.")
            break
        else:
            print("잘못된 입력입니다. 다시 시도하세요.")


if __name__ == "__main__":
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_name = f"jjaljjal_{timestamp}.log"
    logging_config.setup_logging(log_name)
    asyncio.run(main_menu())
