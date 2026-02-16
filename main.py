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
        config.read('config.ini')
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
        account_info = self.ls_openapi.get_account_balance()
        print("\n[계좌 정보]")
        print(f"◼︎ 계좌번호: {account_info['account_number']}")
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
            self._send_telegram_message)


    async def execute_strategy1(self):
        func_name = inspect.currentframe().f_code.co_name
        trend_stock_candidates = self.screener.get_trend_stock_candidates()
        sel_tickers_and_names = trend_stock_candidates
        sel_tickers_and_names = [list(t) for t in set(tuple(item) for item in sel_tickers_and_names)] # 중복 제거
        sel_tickers = [ticker for ticker, _ in sel_tickers_and_names]

        if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute >=31):
            print(f"{func_name} 마감 시간입니다. 종료합니다.")
            return

        await self._print_logger_telegram(f"{func_name} Start!")

        # 투자할 최대 종목수와 종목당 금액을 출력한다.
        print(f"최대 종목 수: {self.max_num_buy_stocks}, 종목당 투자금액: {self.amount_per_stock}")

        # 8시에 전일 주가 데이터 업데이트
        while datetime.now().hour < 8:
            sleep(60)
        self.ls_openapi = ls_api.LSSecurityOpenAPI() # 매매 시작 전에 토큰 발급
        start_date = (datetime.now() - timedelta(weeks=65)).strftime("%Y%m%d") # 60주이평선 고려
        end_date = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d") # 어제 날짜
        db = StockDB()
        stock_data = db.get_stock_data(sel_tickers, start_date, end_date)
        stock_df = db.convert_db_data_to_df(stock_data)

        # 날짜가 차이나는 만큼 데이터를 업데이트
        last_date = stock_df.index.max().strftime("%Y%m%d")
        if last_date != (datetime.now() - timedelta(days=1)).strftime("%Y%m%d"):
            days_diff = (datetime.now() - datetime.strptime(last_date, "%Y%m%d")).days - 1
            if days_diff > 0:
                self.update_recent_all_stock_data(days_diff)
                stock_data = db.get_stock_data(sel_tickers, start_date, end_date)
                stock_df = db.convert_db_data_to_df(stock_data)
                await self._print_logger_telegram(f"{func_name} 주가 데이터 업데이트 완료")
        db.close()

        # 보유 종목 조회
        holdings = self.ls_openapi.get_holding_stocks()
        if not holdings:
            await self._print_logger_telegram(f"{func_name} 보유 종목이 없습니다.")

        def __is_sell_time__() -> bool:
            return datetime.now().hour < 15 or (datetime.now().hour >= 15 and datetime.now().minute < 15)

        def __is_buy_time__() -> bool:
            return datetime.now().hour >= 15 and datetime.now().minute >= 10

        sent_current_high_volume_stock_list: bool = False

        # 9시부터 매매 시작
        while datetime.now().hour < 9:
            self._print_logger(f"{func_name} 9시까지 대기")
            sleep(60)

        daily_total_profit_amount = 0
        is_update_holdings_at_buy_time = False
        num_sell_stocks = 0
        num_profit_stocks = 0
        num_buy_stocks = 0
        sell_cnt_log = 0
        await self._print_logger_telegram(f"{func_name} 트레이딩 시작!!")
        while True:
            # 3시 20분에 매매 종료
            if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute > 20):
                await self._print_logger_telegram(f"{func_name} 트레이딩 종료!!")
                break

            for ticker, name in sel_tickers_and_names:
                sleep(1)
                # 매시 정각이 되면 보유종목 정보를 업데이트하고 heartbeat 메시지 전송
                if datetime.now().minute == 0 and datetime.now().second >= 1 and datetime.now().second <= 2:
                    holdings = self.ls_openapi.get_holding_stocks()
                    msg = f"💖 Heartbeat {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                    await self._print_logger_telegram(msg)

                # 3시 10분까지: 보유 종목이 아니면 다음 종목으로 넘어감
                if __is_sell_time__() and (len(holdings) == 0 or ticker not in holdings):
                    sell_cnt_log += 1
                    if sell_cnt_log % 1000 == 0:
                        self._print_logger(f"{func_name} 매도할 종목이 없습니다.")
                        sell_cnt_log = 0
                    continue

                # 3시 10분부터: 보유주식이라면 다음 종목으로 넘어감
                if __is_buy_time__() and (len(holdings) > 0 and ticker in holdings):
                    continue

                # 기존 주가 데이터에 현재 주가를 추가해서 실시간 주가 데이터 업데이트
                ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
                ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
                if ticker_daily_data is None:
                    await self._print_logger_telegram(f"{func_name} {name} 주가 데이터 업데이트 실패")
                    sleep(10)
                    continue
                if len(ticker_daily_data) < 300: # 60주 이평선을 고려하여 영업일 기준 300일 이상 데이터가 필요
                    await self._print_logger_telegram(f"{func_name} {name} 주가 데이터 부족 (300일)")
                    continue

                quant = QuantStrategy(ticker, name, ticker_daily_data)
                #strategy1_signal = quant.strategy1()
                #self._print_logger(f"{func_name} {name} 전략1: {strategy1_signal}")
                strategy2_signal = quant.strategy2()

                current_time = datetime.now().strftime("%H:%M:%S")
                self._print_logger(f"{func_name} [{current_time}] {name} 전략2: {strategy2_signal}")

                curr_price = ticker_daily_data.iloc[-1]['close']
                curr_high = ticker_daily_data.iloc[-1]['high']
                prev_data = ticker_daily_data.iloc[-2]
                prev_close = prev_data['close']

                # 매도
                if __is_sell_time__() and ticker in holdings:
                    buy_price = holdings[ticker]['price']
                    #sell_signal, _ = quant.check_sell_signal(ticker, name, curr_price, buy_price, prev_close)
                    #sell_signal, _ = quant.check_sell_signal2(ticker, name, curr_price, buy_price, prev_close)
                    sell_signal, _ = quant.check_sell_signal3(ticker, name, curr_price, buy_price, prev_close)
                    if sell_signal:
                        result = self._execute_sell(ticker, holdings)
                        if result is not None:
                            profit_amount, profit_rate = result
                            daily_total_profit_amount += profit_amount
                            num_sell_stocks += 1
                            if profit_rate > 0:
                                num_profit_stocks += 1
                            await self._print_logger_telegram(f"{func_name} 매도 {name} 수익률: {profit_rate:.1f}%")
                        else:
                            await self._print_logger_telegram(f"{func_name} 매도 {name} ERROR 매도 실패!")

                # 매수 시작하기 전에 보유 종목 업데이트
                if __is_buy_time__() and not is_update_holdings_at_buy_time:
                    holdings = self.ls_openapi.get_holding_stocks()
                    is_update_holdings_at_buy_time = True
                    sleep(1)

                # 매수
                if __is_buy_time__() and ticker not in holdings:
                    buy_signal = quant.check_buy_signal(curr_price, prev_close, curr_high)
                    #buy_condition = (strategy1_signal == "BUY" and buy_signal and
                    #                len(holdings) < self.max_num_buy_stocks)
                    buy_condition = (strategy2_signal == "BUY" and buy_signal and
                                     len(holdings) < self.max_num_buy_stocks)
                    if buy_condition:
                        result = self._execute_buy(ticker, name, curr_price)
                        if result:
                            holdings = self.ls_openapi.get_holding_stocks()
                            num_buy_stocks += 1
                            buy_price = holdings[ticker]['price']
                            await self._print_logger_telegram(f"{func_name} BUY {name} 매수가: {buy_price:,.0f}원")
                        else:
                            await self._print_logger_telegram(f"{func_name} BUY {name} ERROR 매수 실패!!")
            
            # 2시 ~ 2시10분 사이에 거래량이 많이 발생한 종목 리스트를 전송
            if not sent_current_high_volume_stock_list and \
               datetime.now().hour == 14 and datetime.now().minute >= 0 and datetime.now().minute < 10:
                sent_current_high_volume_stock_list = True
                market_trend = MarketTrend(self.ls_openapi)
                report_path = market_trend.generate_high_volume_report(self.kospi_tickers, self.kosdaq_tickers)
                await self._send_telegram_document(report_path)

        await self._print_logger_telegram(f"{func_name} 오늘 수익금: {daily_total_profit_amount:,.0f}원")

        # 매일 csv 포맷으로 수익률 저장 (날짜, 수익금, 매도 종목 수, 수익 종목 수)
        with open("daily_profit_amount.csv", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d')},{daily_total_profit_amount},"
                    f"{num_sell_stocks},{num_profit_stocks}\n")

        # 보유 종목이 있다면 보유 종목의 네이버 증권 페이지 링크 전송
        if len(holdings) > 0:
            tele_msg = "💰 보유 종목\n"
            for ticker, details in holdings.items():
                name = details['name']
                url = f"https://finance.naver.com/item/main.nhn?code={ticker}"
                tele_msg += f"{name} {url}\n"
            await self._send_telegram_message(tele_msg)
        # 16시가 아니면 10분씩 sleep 하고 16시가 되면 시장 추세 확인
        while datetime.now().hour < 16:
            sleep(600)
        if datetime.now().hour >= 16:
            await self.check_all_market_trends()
            sleep(600)
            await self.evaluate_bullish_alignment()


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
                        raise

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
        print("5. 시장 정배열 평가 (KOSPI/KOSDAQ)")
        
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
            await jje.execute_strategy1()
        elif choice == '5':
            jje = JjalJjalE()
            await jje.evaluate_bullish_alignment()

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
