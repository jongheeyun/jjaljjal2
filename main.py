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
from colorama import Fore, Style
from colorama import init as colorama_init

logging_config.setup_logging('jjaljjal.log')

class JjalJjalE:
    T_BOT_TOKEN = "7395106211:AAFiyE_uKx-X1SiH9WGnM_ndOplV07Le7nc"
    T_CHAT_ID = "67612254"

    def __init__(self):
        colorama_init(convert=True)
        self.logger = logging_config.get_logger("jjaljjal2")
        self.db = StockDB()
        self.ls_openapi = ls_api.LSSecurityOpenAPI()
        self.screener = StockScreener()
        self.t_bot = Bot(token=self.T_BOT_TOKEN)
        self.kospi_tickers = self.screener.get_kospi200_tickers()
        self.kosdaq_tickers = self.screener.get_kosdaq150_tickers()
        self.all_tickers = self.kospi_tickers + self.kosdaq_tickers
        self.amount_per_stock = 1_000_000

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
        self.db.close()
        print("최근 주식 정보가 업데이트되었습니다.")

    def display_account_info(self):
        """
        계좌 정보를 출력하는 함수
        """
        account_info = self.ls_openapi.get_account_balance()
        print("\n\033[94m[계좌 정보]\033[0m")
        print(f"◼︎ 계좌번호: {account_info['account_number']}")
        print(f"◼︎ 예수금: {account_info['available_margin']:,.0f}원")
        print(f"◼︎ 현금주문가능금액: {account_info['available_cash']:,.0f}원")
        print(f"◼︎ 출금가능금액: {account_info['available_withdrawal']:,.0f}원")
        print(f"◼︎ 잔고평가금액: {account_info['total_investment']:,.0f}원")
        print(f"◼︎ 투자원금: {account_info['total_investment']:,.0f}원")
        print(f"◼︎ 투자손익금액: {account_info['total_profit_loss']:,.0f}원")
        print(f"◼︎ 투자손익율: {float(account_info['invest_profit_rate']):.1f}%")


    async def check_market_trend(self):
        market_trend = MarketTrend()

        print("일봉 정배열 종목 조회")
        daily_bullish_stocks = market_trend.find_daily_bullish_alignment(self.all_tickers)
        daily_bullish_stocks = [f"{name} {url}" for _, name, url in daily_bullish_stocks]
        if daily_bullish_stocks:
            daily_bullish_stocks = "[일봉 정배열 종목]\n\n" + "\n".join(daily_bullish_stocks)
            await self._send_telegram_message(daily_bullish_stocks)
        else:
            await self._send_telegram_message("일봉 정배열 종목이 없습니다.")

        print("주봉 정배열 종목 조회")
        weekly_bullish_stocks = market_trend.find_weekly_bullish_alignment(self.all_tickers)
        weekly_bullish_stocks = [f"{name} {url}" for _, name, url in weekly_bullish_stocks]
        if weekly_bullish_stocks:
            weekly_bullish_stocks = "[주봉 정배열 종목]\n\n" + "\n".join(weekly_bullish_stocks)
            await self._send_telegram_message(weekly_bullish_stocks)
        else:
            await self._send_telegram_message("주봉 정배열 종목이 없습니다.")

        await self._send_telegram_image(market_trend.stock_up_down_count(self.all_tickers))
        await self._send_telegram_image(market_trend.vix_index())
        print("시장 추세가 확인되었습니다.\n")

    async def execute_strategy1(self):
        func_name = inspect.currentframe().f_code.co_name
        kospi_tickers = self.screener.get_n_kospi200_tickers(50)
        kosdaq_tickers = self.screener.get_n_kosdaq150_tickers(30)
        all_tickers_and_names = kospi_tickers + kosdaq_tickers
        all_tickers = [ticker for ticker, name in all_tickers_and_names]
        print(f"{func_name} Start! Candidates Tickers: {all_tickers} Count: {len(all_tickers)}")
        self.logger.info(f"{func_name} Start! Candidates Tickers: {all_tickers} Count: {len(all_tickers)}")
        
        end_date = datetime.now().strftime("%Y%m%d")
        start_date = (datetime.strptime(end_date, "%Y%m%d") - timedelta(days=500)).strftime("%Y%m%d")
        db = StockDB()
        stock_data = db.get_stock_data(all_tickers, start_date, end_date)
        stock_df = db.convert_db_data_to_df(stock_data)
        db.close()

        daily_total_profit = 0.0
        ls_openapi = ls_api.LSSecurityOpenAPI()
        holdings = ls_openapi.get_holding_stocks()
        print(f"{func_name} Holding List: {holdings}")
        self.logger.info(f"{func_name} Holding List: {holdings}")
        MAX_NUM_BUY_STOCKS = 10 # 최대 매수 종목 수

        while True:
            current_time = datetime.now()
            # 현재 시간이 3시 10분 이후이면 종료
            if current_time.hour >= 16 or (current_time.hour == 15 and current_time.minute >= 10):
                print(f"{func_name} Market close: {current_time.strftime('%Y-%m-%d %H:%M:%S')}")
                self.logger.info(f"{func_name} Market close: {current_time.strftime('%Y-%m-%d %H:%M:%S')}")
                break
            # 현재 시간이 9시 1분 이전이면 1분 대기
            if current_time.hour < 9 or (current_time.hour == 9 and current_time.minute < 1):
                print(f"{func_name} Waiting for market open: {current_time.strftime('%Y-%m-%d %H:%M:%S')}")
                self.logger.info(f"{func_name} Waiting for market open: {current_time.strftime('%Y-%m-%d %H:%M:%S')}")
                sleep(60)
                continue

            stock_cnt = 0
            for ticker, name in all_tickers_and_names:
                sleep(1)
                stock_cnt += 1
                
                ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
                if len(ticker_daily_data) < 60:
                    continue
                # 지금의 주가 정보를 구하고, ticker_daily_data에 추가
                ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data, ls_openapi)

                curr_price = ticker_daily_data.iloc[-1]['close']
                prev_data = ticker_daily_data.iloc[-2]
                print(f"{func_name} {ticker} {name} today price: {curr_price} yesterday close: {prev_data['close']}")
                self.logger.info(f"{func_name} {ticker} {name} today price: {curr_price} yesterday close: {prev_data['close']}")

                strategy1_signal = QuantStrategy(ticker, name, ticker_daily_data).strategy1()
                print(f"{func_name} {ticker} {name} strategy1 signal: {strategy1_signal}")
                self.logger.info(f"{func_name} {ticker} {name} signal: {strategy1_signal}")
                
                if ticker in holdings:
                    buy_price = holdings[ticker]['price']
                    prev_close = prev_data['close']
                    self.logger.info(f"{func_name} {ticker} {name} Check sell signal buy price: {buy_price} yesterday close: {prev_close}")
                    sell_signal = self._check_sell_signal(ticker, name, curr_price, buy_price, prev_close)
                    if strategy1_signal == "SELL" or sell_signal:
                        profit = self._execute_sell(ticker, holdings, ls_openapi)
                        daily_total_profit += profit
                        print(f"{func_name} {Fore.BLUE}SELL{Style.RESET_ALL} {ticker} {name} {profit:.1f}%")
                        self.logger.info(f"{func_name} SELL {ticker} {name} {profit:.1f}%")
                        await self._send_telegram_message(f"{func_name} SELL {ticker} {name} {profit:.1f}%")
                else:
                    if strategy1_signal == "BUY" and len(holdings) < MAX_NUM_BUY_STOCKS and ticker not in holdings:
                        self._execute_buy(ticker, name, curr_price, holdings, ls_openapi)
                        buy_price = holdings[ticker]['price']
                        buy_quantity = holdings[ticker]['quantity']
                        print(f"{func_name} {Fore.RED}BUY{Style.RESET_ALL} {ticker} {name} {buy_price:.0f} {buy_quantity}")
                        self.logger.info(f"{func_name} BUY {ticker} {name} {buy_price:.0f} {buy_quantity}")
                        await self._send_telegram_message(f"{func_name} BUY {ticker} {name} {buy_price:.0f} {buy_quantity}")

        self.logger.info(f"{func_name} Today Profit: {daily_total_profit:.1f}%")
        await self._send_telegram_message(f"{func_name} Today Profit: {daily_total_profit:.1f}%")
        self.display_account_info()

    def execute_backtesting(self, start_date: str, end_date: str):
        backtesting = QuantBacktesting(start_date, end_date)
        backtesting.run()


    ######################################################
    # Private Methods
    ######################################################

    async def _send_telegram_message(self, message: str):
        await self.t_bot.send_message(chat_id=self.T_CHAT_ID, text=message)

    async def _send_telegram_image(self, image_path: str):
        await self.t_bot.send_photo(chat_id=self.T_CHAT_ID, photo=open(image_path, 'rb'))

    def _execute_sell(self, ticker: str, holdings: dict, ls_openapi: ls_api.LSSecurityOpenAPI) -> float:
        """
        매도 로직을 처리하는 메서드
        Args:
            ticker (str): 주식 티커
            holdings (dict): 보유 주식 정보
            ls_openapi: API 인스턴스
        Returns:
            float: 수익률
        """
        func_name = inspect.currentframe().f_code.co_name
        sell_result = ls_openapi.order_stock(ticker, holdings[ticker]['price'], holdings[ticker]['quantity'], "1", "03")
        self.logger.info(f"{func_name} {ticker} sell_result: {sell_result}")
        
        # 2초마다 매도가 체결되었는지 확인하고, 체결되면 holdings에 추가
        while True:
            sleep(1)
            sell_order_status = ls_openapi.check_order_status(ticker, chegb="2", medosu="1", sortgb="1", cts_ordno=sell_result['ord_no'])
            self.logger.info(f"{func_name} {ticker} check sell order status: {sell_order_status}")
            sleep(1)
            if sell_order_status['ordrem'] == 0:
                break

        cheprice = sell_order_status['cheprice']
        buy_price = holdings[ticker]['price']
        profit = (cheprice - buy_price) / buy_price * 100
        name = holdings[ticker]['name']
        del holdings[ticker]
        print(f"{func_name} {ticker} {name} 매도가: {cheprice:.0f} 수익률: {profit:.1f}% 보유종목 수: {len(holdings)}")
        self.logger.info(f"{func_name} {ticker} {name} 매도가: {cheprice:.0f} 수익률: {profit:.1f}% 보유종목 수: {len(holdings)}")
        return profit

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
            curr_price = buy_price * 0.98  # it must be sold at 2% below the buy price
            sell_signal = True
            self.logger.info(f"{func_name} {ticker} {name} 2% stop-loss sell_signal: True")
        elif curr_price <= prev_close * 0.97:  # 3% drop from previous day's close
            curr_price = prev_close * 0.97
            sell_signal = True
            self.logger.info(f"{func_name} {ticker} {name} 3% drop sell_signal: True")
        return sell_signal

    def _execute_buy(self, ticker: str, name: str, curr_price: float, holdings: dict, ls_openapi: ls_api.LSSecurityOpenAPI):
        """
        매수 로직을 처리하는 메서드
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            curr_price (float): 현재 주가
            holdings (dict): 보유 주식 정보
            ls_openapi: API 인스턴스
        """
        func_name = inspect.currentframe().f_code.co_name
        # ls_openapi로 매수 체결을 요청
        price = curr_price
        quantity = self.amount_per_stock / price
        buy_result = ls_openapi.order_stock(ticker, price, quantity, "2", "03")
        self.logger.info(f"{func_name} {ticker} {name} buy_result: {buy_result}")
        
        # 2초마다 매수가 체결되었는지 확인하고, 체결되면 holdings에 추가
        while True:
            sleep(1)
            buy_order_status = ls_openapi.check_order_status(ticker, chegb="2", medosu="2", sortgb="1", cts_ordno=buy_result['ord_no'])
            self.logger.info(f"{func_name} {ticker} {name} check buy order status: {buy_order_status}")
            sleep(1)
            if buy_order_status['ordrem'] == 0:
                break

        account_holdings = ls_openapi.get_holding_stocks()
        holdings[ticker] = {
            'name': name,
            'price': account_holdings[ticker]['price'],
            'quantity': account_holdings[ticker]['quantity']
        }
        # Print buy information
        buy_price = holdings[ticker]['price']
        buy_quantity = holdings[ticker]['quantity']
        holdings_count = len(holdings)
        print(f"{func_name} {Fore.RED}BUY{Style.RESET_ALL} {ticker} {name} 평단가: {buy_price:.0f} 수량: {buy_quantity} 보유종목 수: {holdings_count}")
        self.logger.info(f"{func_name} BUY {ticker} {name} 평단가: {buy_price:.0f} 수량: {buy_quantity} 보유종목 수: {holdings_count}")
        
    def _update_ticker_daily_data(self, ticker: str, name: str, ticker_daily_data: pd.DataFrame, ls_openapi: ls_api.LSSecurityOpenAPI):
        """
        현재 주가 정보를 구하고 ticker_daily_data에 추가하는 메서드
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            ticker_daily_data (DataFrame): 기존의 주식 데이터
            ls_openapi: API 인스턴스
        Returns:
            DataFrame: 업데이트된 ticker_daily_data
        """
        func_name = inspect.currentframe().f_code.co_name
        # 현재의 주가 정보를 구함
        curr_data = ls_openapi.get_current_stock_data(ticker)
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
        ticker_daily_data = pd.concat([ticker_daily_data, new_row], ignore_index=True)
        
        return ticker_daily_data  # 업데이트된 ticker_daily_data 반환

async def main_menu():
    jje = JjalJjalE()
    while True:
        print("\n주식 매매 프로그램")
        print("1. 계좌 정보")
        print("2. 오늘자 주식정보 업데이트")
        print("3. 시장 추세 확인")
        print("4. 전략1 실행")
        print("5. 백테스트 실행")
        print("99. 종료")
        
        choice = input("원하는 메뉴의 숫자를 입력하세요: ")
        if choice == '1':
            jje.display_account_info()
        elif choice == '2':
            # 기본값은 1일치 데이터를 업데이트
            days = input("업데이트할 일수를 입력하세요 (기본값: 1): ")
            days = int(days) if days else 1
            jje.update_recent_stock_data(days)
        elif choice == '3':
            await jje.check_market_trend()
        elif choice == '4':
            await jje.execute_strategy1()
        elif choice == '5':
            default_start = "20240101"
            default_end = datetime.now().strftime("%Y%m%d")
            start_input = input(f"시작일을 입력하세요 (YYYYMMDD) [기본값: {default_start}]: ").strip()
            start_date = start_input if start_input else default_start
            end_input = input(f"종료일을 입력하세요 (YYYYMMDD) [기본값: {default_end}]: ").strip()
            end_date = end_input if end_input else default_end
            jje.execute_backtesting(start_date, end_date)
        elif choice == '99':
            print("프로그램을 종료합니다.")
            break
        else:
            print("잘못된 입력입니다. 다시 시도하세요.")

if __name__ == "__main__":
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_name = f"jjaljjal_{timestamp}.log"
    logging_config.setup_logging(log_name)
    asyncio.run(main_menu())
