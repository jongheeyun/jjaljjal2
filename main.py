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
        self.screener = StockScreener()
        self.t_bot = Bot(token=self.T_BOT_TOKEN)
        self.kospi_tickers = self.screener.get_kospi200_tickers()
        self.kosdaq_tickers = self.screener.get_kosdaq150_tickers()
        self.all_tickers = self.kospi_tickers + self.kosdaq_tickers
        self.amount_per_stock = 1_000_000
        self.max_num_buy_stocks = 10

    ######################################################
    # Public Methods
    ######################################################

    def update_recent_stock_data(self, recent_days: int=1):
        """
        최근 주가 데이터를 DB에 저장하는 메서드
        Args:
            recent_days (int): 최근 몇 일간의 데이터를 조회할지 결정하는 인자
        """
        for (ticker, name) in self.all_tickers:
            print(f"{ticker} - {name}")
            price_data = self.ls_openapi.get_historical_stock_data(ticker, name, recent_days)
            self.db.store_stock_data(price_data)
            print(price_data)
        self.db.close()
        print("최근 주식 정보가 업데이트되었습니다.")

    def display_account_info(self):
        """
        계좌 정보를 출력하는 함수
        """
        account_info = self.ls_openapi.get_account_balance()
        print(f"\n[계좌 정보]")
        print(f"◼︎ 계좌번호: {account_info['account_number']}")
        print(f"◼︎ 예수금: {account_info['d2_dsp_amount']:,.0f}원")
        print(f"◼︎ 현금주문가능금액: {account_info['ord_able_amount']:,.0f}원")
        print(f"◼︎ 출금가능금액: {account_info['out_able_amount']:,.0f}원")
        print(f"◼︎ 잔고평가금액: {account_info['bal_eval_amount']:,.0f}원")
        print(f"◼︎ 투자원금: {account_info['org_invest_amount']:,.0f}원")
        print(f"◼︎ 투자손익금액: {account_info['invest_profit_amount']:,.0f}원")
        print(f"◼︎ 투자손익율: {float(account_info['invest_profit_rate']):.1f}%")
        print(f"◼︎ 보유 종목")
        holdings = self.ls_openapi.get_holding_stocks()
        if not holdings:
            print("보유 종목조회에 실패 했습니다.")
            return
        for ticker, details in holdings.items():
            profit_rate = float(details['profit_rate'])
            print(f"    {ticker} {details['name']} 수익률: {profit_rate:.1f}%")

    async def check_market_trend(self):
        market_trend = MarketTrend()

        #await self._send_telegram_image(market_trend.market_pbr_trend("KOSPI200"))
        #print("KOSPI200 시장 추세 확인 완료")
        # await self._send_telegram_image(market_trend.market_pbr_trend("KOSDAQ150"))
        # print("KOSDAQ150 시장 추세 확인 완료")
        await self._send_telegram_image(market_trend.vix_vkospi_index())
        print("VIX_VKOSPI 지수 확인 완료")
        # await self._send_telegram_image(market_trend.stock_up_down_count(self.all_tickers))
        # print("주식 상승/하락 종목 확인 완료")
        # await self._send_telegram_image(market_trend.foreign_net_buying_amount())
        # print("외국인 순매수 확인 완료")
        # await self._send_telegram_image(market_trend.copper_yuan_price_trend())
        # print("구리와 위안화 가격 추이 확인 완료")
        print("시장 추세 확인 완료")

    async def execute_strategy1(self):
        func_name = inspect.currentframe().f_code.co_name
        kospi_tickers = self.screener.get_n_kospi200_tickers(50)
        kosdaq_tickers = self.screener.get_n_kosdaq150_tickers(30)
        all_tickers_and_names = kospi_tickers + kosdaq_tickers
        all_tickers = [ticker for ticker, name in all_tickers_and_names]
        print(f"{func_name} Start!")
        self.logger.info(f"{func_name} Start!")

        if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute >=31):
            print(f"{func_name} 마감 시간입니다. 종료합니다.")
            return
        
        # 8시 30분에 데이터 업데이트
        while datetime.now().hour < 8 or (datetime.now().hour == 8 and datetime.now().minute < 30):
            print(f"{func_name} Waiting for market open: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            sleep(60)

        self.ls_openapi = ls_api.LSSecurityOpenAPI() # 매매 시작 전에 토큰 발급
        end_date = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d") # 어제 날짜
        start_date = (datetime.strptime(end_date, "%Y%m%d") - timedelta(days=200)).strftime("%Y%m%d")
        db = StockDB()
        stock_data = db.get_stock_data(all_tickers, start_date, end_date)
        stock_df = db.convert_db_data_to_df(stock_data)
        # 날짜가 차이나는 만큼 데이터를 업데이트
        last_date = stock_df.index.max().strftime("%Y%m%d")
        if last_date != (datetime.now() - timedelta(days=1)).strftime("%Y%m%d"):
            print(f"{func_name} 데이터가 최신이 아닙니다. 데이터를 업데이트합니다.")
            days_diff = (datetime.now() - datetime.strptime(last_date, "%Y%m%d")).days - 1
            self.update_recent_stock_data(days_diff)
            stock_data = db.get_stock_data(all_tickers, start_date, end_date)
            stock_df = db.convert_db_data_to_df(stock_data)
        db.close()
        await self._send_telegram_message(f"종목 데이터 업데이트 완료")

        # 보유 종목 조회
        daily_total_profit_amount = 0
        holdings = self.ls_openapi.get_holding_stocks()
        print(f"{func_name} Holding Stocks")
        self.logger.info(f"{func_name} Holding Stocks")
        for ticker, details in holdings.items():
            profit_rate = float(details['profit_rate'])
            print(f"{func_name} Name: {details['name']}, "
                  f"Price: {details['price']:,.0f}원, Quantity: {details['quantity']:,.0f}주, "
                  f"Profit Rate: {profit_rate:.1f}%")
            self.logger.info(f"{func_name} Name: {details['name']}, "
                  f"Price: {details['price']:,.0f}원, Quantity: {details['quantity']:,.0f}주, "
                  f"Profit Rate: {profit_rate:.1f}%")

        def __is_sell_time__() -> bool:
            return datetime.now().hour < 15 or (datetime.now().hour >= 15 and datetime.now().minute < 15)
        def __is_buy_time__() -> bool:
            return datetime.now().hour >= 15 and datetime.now().minute >= 15

        # 9시부터 매매 시작
        while True:
            if datetime.now().hour < 9:
                print(f"{func_name} Waiting for market open: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
                sleep(60)
                continue
            else:
                break

        await self._send_telegram_message(f"Strategy1 Start!")
        while True:
            # 3시 20분에 매매 종료
            if datetime.now().hour >= 16 or (datetime.now().hour == 15 and datetime.now().minute > 20):
                break

            for ticker, name in all_tickers_and_names:
                sleep(1)
                # 9시부터 3시 15분까지는 보유주식이 있으면 매도 신호 체크
                if __is_sell_time__() and ticker not in holdings:
                    continue
                # 3시 15분부터 보유주식이 아니라면 매수 신호 체크
                if __is_buy_time__() and ticker in holdings:
                    continue
                ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
                if len(ticker_daily_data) < 60:
                    continue
                ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
                if ticker_daily_data is None:
                    print(f"{func_name} {ticker} {name} ERROR: 주가 데이터 조회 중 오류 발생하여 10초 대기")
                    self.logger.error(f"{func_name} {ticker} {name} ERROR: 주가 데이터 조회 중 오류 발생하여 10초 대기")
                    sleep(10)
                    continue

                strategy1_signal = QuantStrategy(ticker, name, ticker_daily_data).strategy1()
                print(f"{func_name} {ticker} {name} strategy1 signal: {strategy1_signal}")
                self.logger.info(f"{func_name} {ticker} {name} strategy1 signal: {strategy1_signal}")
                
                curr_price = ticker_daily_data.iloc[-1]['close']
                prev_data = ticker_daily_data.iloc[-2]
                prev_close = prev_data['close']
                if __is_sell_time__() and ticker in holdings:
                    buy_price = holdings[ticker]['price']
                    sell_signal = self._check_sell_signal(ticker, name, curr_price, buy_price, prev_close)
                    if strategy1_signal == "SELL" or sell_signal:
                        result = self._execute_sell(ticker, holdings)
                        if result is not None:
                            profit_amount, profit_rate = result
                            daily_total_profit_amount += profit_amount
                            await self._send_telegram_message(f"SELL {name} 수익금: {profit_amount:,.0f}원 수익률: {profit_rate:.1f}%")
                        else:
                            await self._send_telegram_message(f"SELL {name} ERROR 매도 실패!!")
                if __is_buy_time__() and ticker not in holdings:
                    if strategy1_signal == "BUY" and self._check_buy_signal(ticker, name, curr_price, prev_close):
                        if len(holdings) < self.max_num_buy_stocks:
                            result = self._execute_buy(ticker, name, curr_price, holdings)
                            if result is not None:
                                buy_price, buy_quantity = result
                                await self._send_telegram_message(f"BUY {name} 매수가: {buy_price:,.0f}원 수량: {buy_quantity:,.0f}주")
                            else:
                                await self._send_telegram_message(f"BUY {name} ERROR 매수 실패!!")

        print(f"{func_name} 오늘 수익금: {daily_total_profit_amount:,.0f}원")
        self.logger.info(f"{func_name} 오늘 수익금: {daily_total_profit_amount:,.0f}원")
        await self._send_telegram_message(f"💫 오늘 수익금: {daily_total_profit_amount:,.0f}원")

        # 매일 csv 포맷으로 수익률 저장 (날짜, 수익금)
        with open("daily_profit_amount.csv", "a") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d')},{daily_total_profit_amount}\n")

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

    def _check_buy_signal(self, ticker, name, curr_price, prev_close) -> bool:
        """
        매수 신호를 체크하는 메서드
            - 오늘 상승이 7% 이하일 때
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            curr_price (float): 현재 주가
            prev_close (float): 이전 종가
        Returns:
            bool: 매수 신호 여부
        """
        buy_signal = False
        if curr_price <= prev_close * 1.07:
            buy_signal = True
        return buy_signal

    def _check_sell_signal(self, ticker, name, curr_price, buy_price, prev_close):
        """
        매도 신호를 체크하는 메서드
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            curr_price (float): 현재 주가
            buy_price (float): 매입가
            prev_close (float): 이전 종가
        Returns:
            bool: 매도 신호 여부
        """
        func_name = inspect.currentframe().f_code.co_name
        sell_signal = False
        if curr_price <= buy_price * 0.98:  # 2% stop-loss
            sell_signal = True
            print(f"{func_name} {ticker} {name} 2% 손절 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 2% 손절 매도 신호")
        elif curr_price <= prev_close * 0.97:  # 3% drop from previous day's close
            sell_signal = True
            print(f"{func_name} {ticker} {name} 어제 대비 3% 하락 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 어제 대비 3% 하락 매도 신호")
        return sell_signal

    def _execute_buy(self, ticker: str, name: str, curr_price: float, holdings: dict) -> tuple:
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
            return None # Exit the function if buy_result is invalid
        print(f"{func_name} {ticker} {name} buy_result: {buy_result}")
        self.logger.info(f"{func_name} {ticker} {name} buy_result: {buy_result}")

        # 2초마다 매수가 체결되었는지 확인하고, 체결되면 holdings에 추가
        while True:
            sleep(2)
            buy_order_status = self.ls_openapi.check_order_status(ticker, chegb="0", medosu="2", sortgb="1", ord_no=buy_result['ord_no'])
            print(f"{func_name} {ticker} {name} check buy order status: {buy_order_status}")
            self.logger.info(f"{func_name} {ticker} {name} check buy order status: {buy_order_status}")
            if buy_order_status['ordrem'] == 0:
                break

        sleep(1)
        account_holdings = self.ls_openapi.get_holding_stocks()
        holdings[ticker] = {
            'name': name,
            'price': account_holdings[ticker]['price'],
            'quantity': account_holdings[ticker]['quantity']
        }
        # Print buy information
        buy_price = holdings[ticker]['price']
        buy_quantity = holdings[ticker]['quantity']
        holdings_count = len(holdings)
        print(f"{func_name} \033[92m[BUY]\033[0m {ticker} {name} 평단가: {buy_price:,.0f}원 수량: {buy_quantity:,.0f}주 보유종목 수: {holdings_count}")
        self.logger.info(f"{func_name} BUY {ticker} {name} 평단가: {buy_price:,.0f}원 수량: {buy_quantity:,.0f}주 보유종목 수: {holdings_count}")
        return buy_price, buy_quantity
        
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
        self.logger.info(f"{func_name} {ticker} {name} update current stock data: {curr_data}")
        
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
        return ticker_daily_data

async def main_menu():
    while True:
        print("\n주식 매매 프로그램")
        print("1. 계좌 정보")
        print("2. 종목 데이터 업데이트")
        print("3. 시장 추세 확인")
        print("4. 전략1 실행")
        print("9. 백테스트 실행")
        print("10. 전체 매도")
        print("99. 종료")
        
        choice = input("원하는 메뉴의 숫자를 입력하세요: ")
        if choice == '1':
            jje = JjalJjalE()
            jje.display_account_info()
        elif choice == '2':
            # 기본값은 1일치 데이터를 업데이트
            days = input("업데이트 할 일수를 입력하세요 (0: DB를 새로 업데이트): ")
            days = int(days) if days else 1
            jje = JjalJjalE()
            jje.update_recent_stock_data(days)
        elif choice == '3':
            jje = JjalJjalE()
            await jje.check_market_trend()
        elif choice == '4':
            # 임시: 금요일이 아니면 22시간 동안 대기
            if datetime.now().weekday() != 4:
                print(f"금요일이 아닙니다. 대기합니다.")
                sleep(22 * 60 * 60)
            jje = JjalJjalE()
            await jje.execute_strategy1()
        elif choice == '9':
            strategy = input("어떤 전략을 실행할지 입력하세요 (1: 전략1, 2: 전략2): ")
            default_start = "20240101"
            default_end = datetime.now().strftime("%Y%m%d")
            start_input = input(f"시작일을 입력하세요 (YYYYMMDD) [기본값: {default_start}]: ").strip()
            start_date = start_input if start_input else default_start
            end_input = input(f"종료일을 입력하세요 (YYYYMMDD) [기본값: {default_end}]: ").strip()
            end_date = end_input if end_input else default_end
            jje = JjalJjalE()
            if strategy == "1":
                jje.execute_backtesting(start_date, end_date, "strategy1")
            elif strategy == "2":
                jje.execute_backtesting(start_date, end_date, "strategy2")
            else:
                print("잘못된 전략 입력입니다. 다시 시도하세요.")
        elif choice == '10':
            jje = JjalJjalE()
            jje.execute_sell_all()
        elif choice == '99':
            print("프로그램을 종료합니다.")
            break
        else:
            print("잘못된 입력입니다. 다시 시도하세요.")

import os
from datetime import datetime
import tempfile

def test_write_daily_profit():
    # Create a temporary file
    with tempfile.NamedTemporaryFile(delete=False) as temp_file:
        temp_file_path = temp_file.name

    try:
        # Define the function to write daily profit
        def write_daily_profit(daily_total_profit_amount):
            with open(temp_file_path, "a") as f:
                f.write(f"{datetime.now().strftime('%Y-%m-%d')},{daily_total_profit_amount}\n")

        # Test data
        test_profit_amount = 1000000  # Example profit amount

        # Call the function with test data
        write_daily_profit(test_profit_amount)

        # Read the file and check the content
        with open(temp_file_path, "r") as f:
            content = f.read().strip()
            expected_content = f"{datetime.now().strftime('%Y-%m-%d')},{test_profit_amount}"
            assert content == expected_content, f"Expected: {expected_content}, but got: {content}"

        print("Test passed!")

    finally:
        # Clean up the temporary file
        os.remove(temp_file_path)

# Run the test
#test_write_daily_profit()

if __name__ == "__main__":
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_name = f"jjaljjal_{timestamp}.log"
    logging_config.setup_logging(log_name)
    asyncio.run(main_menu())
