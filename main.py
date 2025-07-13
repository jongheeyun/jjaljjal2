import asyncio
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

class JjalJjalE:
    T_BOT_TOKEN = "7395106211:AAFiyE_uKx-X1SiH9WGnM_ndOplV07Le7nc"
    T_CHAT_ID = "67612254"

    def __init__(self):
        self.logger = logging_config.get_logger("jjaljjal2")
        self.db = StockDB()
        self.ls_openapi = ls_api.LSSecurityOpenAPI()
        self.t_bot = Bot(token=self.T_BOT_TOKEN)
        self.screener = StockScreener()
        self.kospi_tickers = self.screener.get_kospi200_tickers()
        self.kosdaq_tickers = self.screener.get_kosdaq150_tickers()
        self.all_tickers = self.kosdaq_tickers + self.kospi_tickers
        self.amount_per_stock = 500000
        self.max_num_buy_stocks = 10

    ######################################################
    # Public Methods
    ######################################################

    def update_recent_all_stock_data(self, recent_days: int=1):
        """
        최근 주가 데이터를 DB에 저장하는 메서드
        Args:
            recent_days (int): 최근 몇 일간의 데이터를 조회할지 결정하는 인자
        """
        for (ticker, name) in self.all_tickers:
            price_data = self.ls_openapi.get_historical_stock_data(ticker, name, recent_days)
            self.db.store_stock_data(price_data)
        self.db.close()
        print("최근 주식 정보가 업데이트되었습니다.")

    def display_account_info(self):
        """
        계좌 정보를 출력하는 함수
        """
        account_info = self.ls_openapi.get_account_balance()
        print(f"\n[계좌 정보]")
        print(f"◼︎ 계좌번호: {account_info['account_number']}")
        print(f"◼︎ 보유 종목")
        holdings = self.ls_openapi.get_holding_stocks()
        if not holdings:
            print("보유 종목조회이 없습니다.")
            return

        for ticker, details in holdings.items():
            profit_rate = float(details['profit_rate'])
            print(f"    {ticker} {details['name']} 수익률: {profit_rate:.1f}%")

    async def check_market_trend(self):
        market_trend = MarketTrend(self.ls_openapi)
        while True:
            print("\n시장 추세 확인 옵션:")
            print("1. KOSPI/KOSDAQ 시장 추세 확인")
            print("2. 외국인 선물/현물 순매수 확인")
            print("3. KOSPI200 시가총액 상위 50개 종목 추이 확인")
            print("4. 오늘의 고거래량 종목 확인")
            print("6. 주봉 이평선 정배열 종목 확인")
            print("7. 52주 최저가 반등 종목 확인")
            print("8. 외국인과 기관의 3일 연속 순매수 종목 확인")
            print("9. KOSPI 종목중에서 52주 최저가에서 25~35% 반등 종목 수와 KOSPI200 지수 확인")
            print("a. 모두 확인하기")
            print("q. 종료")
            option = input("옵션 숫자를 입력하세요: ").strip()

            if option == '1':
                await self._send_telegram_image(market_trend.market_index_pbr_trend("KOSPI"))
                await self._send_telegram_image(market_trend.market_index_pbr_trend("KOSDAQ"))
                print("KOSPI/KOSDAQ 시장 추세 확인 완료")
            elif option == '2':
                await self._send_telegram_image(market_trend.foreign_net_buying_amount())
                await self._send_telegram_image(market_trend.future_index_trend())
                print("외국인 선현물 순매수 확인 완료")
            elif option == '3':
                end_date = datetime.now().strftime("%Y%m%d")
                start_date = (datetime.now() - timedelta(days=30)).strftime("%Y%m%d")
                await self._send_telegram_image(market_trend.plot_kospi200_top50_market_cap(start_date, end_date))
                print("KOSPI200 시가총액 상위 50개 종목 추이 확인 완료")
            elif option == '4':
                tele_msg = "🚀 오늘의 고거래량 종목 🚀\n"
                today_high_volume_stocks = market_trend.high_volume_today_stocks(self.all_tickers)
                for stock in today_high_volume_stocks:
                    ticker, name, url = stock
                    tele_msg += f"{name} {url}\n"
                await self._send_telegram_message(tele_msg)
                print("\n고거래량 종목 확인 완료")
            elif option == '6':
                tele_msg = "📈 주봉 이평선 정배열 종목 📈\n"
                bullish_alignment_stocks = market_trend.find_weekly_bullish_alignment(self.kospi_tickers)
                if bullish_alignment_stocks:
                    for name, url in bullish_alignment_stocks:
                        tele_msg += f"{name} {url}\n"
                else:
                    tele_msg += "조건에 맞는 종목이 없습니다."
                await self._send_telegram_message(tele_msg)
                print("\n주봉 이평선 정배열 종목 확인 완료")
            elif option == '7':
                tele_msg = "📈 52주 최저가 대비 25~35% 반등 종목 📈\n"
                rebounding_stocks = market_trend.find_rebounding_stocks_from_52_week_low(self.kospi_tickers)
                if rebounding_stocks:
                    for name, url in rebounding_stocks:
                        tele_msg += f"{name} {url}\n"
                else:
                    tele_msg += "조건에 맞는 종목이 없습니다."
                await self._send_telegram_message(tele_msg)
                print("\n52주 최저가 반등 종목 확인 완료")
            elif option == '8':
                tele_msg = "💰 외국인과 기관의 3일 연속 순매수 종목 💰\n"
                foreign_institution_net_flow = market_trend.get_foreign_institution_net_flow(self.kospi_tickers)
                if foreign_institution_net_flow:
                    for name, url in foreign_institution_net_flow:
                        tele_msg += f"{name} {url}\n"
                else:
                    tele_msg += "조건에 맞는 종목이 없습니다."
                await self._send_telegram_message(tele_msg)
                print("\n외국인과 기관의 3일 연속 순매수 종목 확인 완료")
            elif option == '9':
                tele_msg = "📈 KOSPI 종목중에서 52주 최저가에서 25~35% 반등 종목 수와 KOSPI200 지수 📈\n"
                img = market_trend.plot_rebounding_stocks_and_kospi200(self.kospi_tickers)
                await self._send_telegram_image(img)
                print("KOSPI 종목중에서 52주 최저가에서 25~35% 반등 종목 수와 KOSPI200 지수 확인 완료")
            elif option == 'a':
                await self._send_telegram_image(market_trend.market_index_pbr_trend("KOSPI"))
                print("KOSPI 시장 추세 확인 완료")

                await self._send_telegram_image(market_trend.market_index_pbr_trend("KOSDAQ"))
                print("KOSDAQ 시장 추세 확인 완료")

                await self._send_telegram_image(market_trend.foreign_net_buying_amount())
                print("외국인 현물 순매수 확인 완료")

                await self._send_telegram_image(market_trend.future_index_trend())
                print("외국인 선물 순매수 확인 완료")

                tele_msg = "🚀 오늘의 고거래량 종목 🚀\n"
                today_high_volume_stocks = market_trend.high_volume_today_stocks(self.all_tickers)
                for stock in today_high_volume_stocks:
                    name, url = stock
                    tele_msg += f"{name} {url}\n"
                await self._send_telegram_message(tele_msg)
                print("\n고거래량 종목 확인 완료")

                tele_msg = "📈 52주 최저가 대비 25~35% 반등 종목 📈\n"
                rebounding_stocks = market_trend.find_rebounding_stocks_from_52_week_low(self.kospi_tickers)
                if rebounding_stocks:
                    for name, url in rebounding_stocks:
                        tele_msg += f"{name} {url}\n"
                else:
                    tele_msg += "조건에 맞는 종목이 없습니다."
                await self._send_telegram_message(tele_msg)
                print("\n52주 최저가 반등 종목 확인 완료")

                img = market_trend.plot_rebounding_stocks_and_kospi200(self.kospi_tickers)
                await self._send_telegram_image(img)
                print("\nKOSPI 종목중에서 52주 최저가에서 25~35% 반등 종목 수와 KOSPI200 지수 확인 완료")

                tele_msg = "📈 주봉 이평선 정배열 종목 📈\n"
                bullish_alignment_stocks = market_trend.find_weekly_bullish_alignment(self.kospi_tickers)
                if bullish_alignment_stocks:
                    for name, url in bullish_alignment_stocks:
                        tele_msg += f"{name} {url}\n"
                else:
                    tele_msg += "조건에 맞는 종목이 없습니다."
                await self._send_telegram_message(tele_msg)
                print("\n주봉 이평선 정배열 종목 확인 완료")

                tele_msg = "💰 외국인과 기관의 3일 연속 순매수 종목 💰\n"
                foreign_institution_net_flow = market_trend.get_foreign_institution_net_flow(self.kospi_tickers)
                if foreign_institution_net_flow:
                    for name, url in foreign_institution_net_flow:
                        tele_msg += f"{name} {url}\n"
                else:
                    tele_msg += "조건에 맞는 종목이 없습니다."
                await self._send_telegram_message(tele_msg)
                print("외국인과 기관의 3일 연속 순매수 종목 확인 완료")
                print("모든 시장 추세 확인 완료")

            elif option == 'q':
                print("시장 추세 확인 종료.")
                break
            else:
                print("잘못된 입력입니다. 다시 시도하세요.")

    async def execute_strategy1(self):
        func_name = inspect.currentframe().f_code.co_name
        kospi_tickers = self.screener.get_n_kospi200_tickers(200)
        kosdaq_tickers = self.screener.get_n_kosdaq150_tickers(1)
        sel_tickers_and_names = kospi_tickers + kosdaq_tickers 
        sel_tickers = [ticker for ticker, _ in sel_tickers_and_names]

        if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute >=31):
            print(f"{func_name} 마감 시간입니다. 종료합니다.")
            return

        await self._print_logger_telegram(f"{func_name} Start!")

        # 8시 30분에 데이터 업데이트
        while datetime.now().hour < 8 or (datetime.now().hour == 8 and datetime.now().minute < 30):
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
            return datetime.now().hour >= 15 and datetime.now().minute >= 15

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
                if datetime.now().minute == 0 and datetime.now().second >= 1 and datetime.now().second <= 3:
                    holdings = self.ls_openapi.get_holding_stocks()
                    msg = f"💖 Heartbeat {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                    await self._print_logger_telegram(msg)

                # 3시 15분까지: 보유 종목이 아니면 다음 종목으로 넘어감
                if __is_sell_time__() and (len(holdings) == 0 or ticker not in holdings):
                    sell_cnt_log += 1
                    if sell_cnt_log % 1000 == 0:
                        self._print_logger(f"{func_name} 매도할 종목이 없습니다.")
                        sell_cnt_log = 0
                    continue

                # 3시 15분부터: 보유주식이라면 다음 종목으로 넘어감
                if __is_buy_time__() and (len(holdings) > 0 and ticker in holdings):
                    continue
            
                ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
                ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
                if ticker_daily_data is None:
                    await self._print_logger_telegram(f"{func_name} {name} 주가 데이터 업데이트 실패")
                    sleep(10)
                    continue
                if len(ticker_daily_data) < 300: # 60주 이평선을 고려하여 300일 이상 데이터가 필요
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
                    sell_signal, _ = quant.check_sell_signal2(ticker, name, curr_price, buy_price, prev_close)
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
                if __is_buy_time__() and is_update_holdings_at_buy_time == False:
                    holdings = self.ls_openapi.get_holding_stocks()
                    is_update_holdings_at_buy_time = True
                    sleep(1)

                # 매수 
                if __is_buy_time__() and ticker not in holdings:
                    buy_signal = quant.check_buy_signal(curr_price, prev_close, curr_high)
                    #buy_condition = strategy1_signal == "BUY" and buy_signal and len(holdings) < self.max_num_buy_stocks
                    buy_condition = strategy2_signal == "BUY" and buy_signal and len(holdings) < self.max_num_buy_stocks
                    if buy_condition:
                        result = self._execute_buy(ticker, name, curr_price)
                        if result:
                            holdings = self.ls_openapi.get_holding_stocks()
                            num_buy_stocks += 1
                            buy_price = holdings[ticker]['price']
                            await self._print_logger_telegram(f"{func_name} BUY {name} 매수가: {buy_price:,.0f}원")
                        else:
                            await self._print_logger_telegram(f"{func_name} BUY {name} ERROR 매수 실패!!")

        await self._print_logger_telegram(f"{func_name} 오늘 수익금: {daily_total_profit_amount:,.0f}원")

        # 매일 csv 포맷으로 수익률 저장 (날짜, 수익금, 매도 종목 수, 수익 종목 수)
        with open("daily_profit_amount.csv", "a") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d')},{daily_total_profit_amount},{num_sell_stocks},{num_profit_stocks}\n")
        
        # 보유 종목이 있다면 보유 종목의 네이버 증권 페이지 링크 전송
        if len(holdings) > 0:
            tele_msg = "💰 보유 종목\n"
            for ticker, details in holdings.items():
                name = details['name']
                url = f"https://finance.naver.com/item/main.nhn?code={ticker}"
                tele_msg += f"{name} {url}\n"
            await self._send_telegram_message(tele_msg)

    def execute_sell_all(self):
        # holdings에 있는 모든 종목을 매도
        func_name = inspect.currentframe().f_code.co_name
        print(f"{func_name} 전체 매도")
        holdings = self.ls_openapi.get_holding_stocks()
        holdings_copy = holdings.copy()
        for ticker, _ in holdings_copy.items():
            self._execute_sell(ticker, holdings)

    def execute_backtesting(self, start_date: str, end_date: str, strategy: str):
        QuantBacktesting(start_date, end_date, strategy).run()


    ######################################################
    # Private Methods
    ######################################################

    async def _send_telegram_message(self, message: str):
        await self.t_bot.send_message(chat_id=self.T_CHAT_ID, text=message)

    async def _send_telegram_image(self, image_path: str):
        await self.t_bot.send_photo(chat_id=self.T_CHAT_ID, photo=open(image_path, 'rb'))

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
            self.logger.error(f"{func_name} {ticker} sell_result is invalid: {sell_result}")
            # 매도 실패 시 보유 종목 정보 업데이트
            holdings = self.ls_openapi.get_holding_stocks()
            return None
        print(f"{func_name} {ticker} sell order: {sell_result}")
        self.logger.info(f"{func_name} {ticker} sell order: {sell_result}")

        # 2초마다 매도가 체결되었는지 확인하고, 체결되면 holdings에서 삭제
        sell_order_status = None
        while True:
            sleep(2)
            sell_order_status = self.ls_openapi.check_order_status(ticker, chegb="0", medosu="1", sortgb="1", ord_no="")
            print(f"{func_name} {ticker} check sell order status: {sell_order_status}")
            self.logger.info(f"{func_name} {ticker} check sell order status: {sell_order_status}")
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
        print(f"{func_name} \033[94m[SELL]\033[0m {ticker} {name} 수익금: {profit_amount:,.0f}원 수익률: {profit_rate:.1f}% 보유종목 수: {len(holdings)}")
        self.logger.info(f"{func_name} SELL {ticker} {name} 수익금: {profit_amount:,.0f}원 수익률: {profit_rate:.1f}% 보유종목 수: {len(holdings)}")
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

        # ls_openapi로 매수 체결을 요청
        quantity = int(self.amount_per_stock / curr_price)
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
            buy_order_status = self.ls_openapi.check_order_status(ticker, chegb="0", medosu="2", sortgb="1", ord_no=buy_result['ord_no'])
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
