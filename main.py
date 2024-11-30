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

class JjalJjalE:
    T_BOT_TOKEN = "7395106211:AAFiyE_uKx-X1SiH9WGnM_ndOplV07Le7nc"
    T_CHAT_ID = "67612254"

    def __init__(self):
        self.db = StockDB()
        self.ls_openapi = ls_api.LSSecurityOpenAPI()
        self.screener = StockScreener()
        self.t_bot = Bot(token=self.T_BOT_TOKEN)
        self.kospi_tickers = self.screener.get_kospi200_tickers()
        self.kosdaq_tickers = self.screener.get_kosdaq150_tickers()
        self.all_tickers = self.kospi_tickers + self.kosdaq_tickers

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

        print("주봉 정배열 종목 조회")
        weekly_bullish_stocks = market_trend.find_weekly_bullish_alignment(self.all_tickers)
        weekly_bullish_stocks = [f"{name} {url}" for _, name, url in weekly_bullish_stocks]
        if weekly_bullish_stocks:
            weekly_bullish_stocks = "[주봉 정배열 종목]\n\n" + "\n".join(weekly_bullish_stocks)
            await self._send_telegram_message(weekly_bullish_stocks)

        await self._send_telegram_image(market_trend.stock_up_down_count(self.all_tickers))
        await self._send_telegram_image(market_trend.vix_index())
        print("시장 추세가 확인되었습니다.\n")

    def execute_strategy1(self):
        kospi_tickers = self.screener.get_n_kospi200_tickers(50)
        kosdaq_tickers = self.screener.get_n_kosdaq150_tickers(20)
        all_tickers_and_names = kospi_tickers + kosdaq_tickers
        all_tickers = [ticker for ticker, name in all_tickers_and_names]
        
        end_date = datetime.now().strftime("%Y%m%d")
        start_date = (datetime.strptime(end_date, "%Y%m%d") - timedelta(days=500)).strftime("%Y%m%d")
        db = StockDB()
        stock_data = db.get_stock_data(all_tickers, start_date, end_date)
        stock_df = db.convert_db_data_to_df(stock_data)
        db.close()

        stock_cnt = 0
        ls_openapi = ls_api.LSSecurityOpenAPI()

        daily_total_profit = 0.0
        holdings = ls_openapi.get_holding_stocks() # TODO: 보유 종목 목록 조회
        MAX_NUM_BUY_STOCKS = 10 # 최대 매수 종목 수

        while True:
            # 현재 시간이 3시 10분 이후이면 종료
            if datetime.now().hour == 15 and datetime.now().minute >= 10:
                break
            # 현재 시간이 9시 1분 이전이면 1분 대기
            current_time = datetime.now()
            if current_time.hour < 9 or (current_time.hour == 9 and current_time.minute < 1):
                sleep(60)
                continue

            for ticker, name in all_tickers_and_names:
                sleep(1)
                stock_cnt += 1
                
                ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
                if len(ticker_daily_data) < 60:
                    continue
                # 지금의 주가 정보를 구하고, ticker_daily_data에 추가
                curr_data = ls_openapi.get_current_stock_data(ticker)
                # curr_data와 ticker_daily_data의 데이터 형식을 맞추기 위해 추가
                '''
                    curr_data = {
                        'open': data['t1102OutBlock']['open'],
                        'high': data['t1102OutBlock']['high'],
                        'low': data['t1102OutBlock']['low'],
                        'price': data['t1102OutBlock']['price'],
                        'volume': data['t1102OutBlock']['volume'],
                        'value': data['t1102OutBlock']['value'],
                        'diff': data['t1102OutBlock']['diff'],
                        'sign': data['t1102OutBlock']['sign'],
                        'change': data['t1102OutBlock']['change'],
                    }
                    ticker_daily_data = pd.DataFrame(db_data, columns=[
                        'ticker', 'name', 'date', 'close', 'open', 'high', 'low', 
                        'volume', 'value', 'diff_volume', 'market_cap', 
                        'foreign_investor_volume', 'institution_volume', 
                        'individual_volume', 'sign', 'diff'
                    ])
                '''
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
                
                curr_price = curr_data['close']
                prev_data = ticker_daily_data.iloc[-2]

                print(f"전략1 실행: {ticker} {name}")
                quant = QuantStrategy(ticker, ticker_daily_data)
                strategy1_signal = quant.strategy1()
                
                if ticker in holdings:
                    buy_price = holdings[ticker]['buy_price']
                    prev_close = prev_data['close']
                    
                    sell_signal = False
                    if curr_price <= buy_price * 0.98:  # 2% stop-loss
                        curr_price = buy_price * 0.98  # it must be sold at 2% below the buy price
                        sell_signal = True
                    elif curr_price <= prev_close * 0.97:  # 3% drop from previous day's close
                        curr_price = prev_close * 0.97
                        sell_signal = True
                    elif strategy1_signal == "SELL":
                        sell_signal = True
                    if sell_signal:
                        profit = (curr_price - buy_price) / buy_price * 100
                        daily_total_profit += profit
                        del holdings[ticker]
                        print(f"\033[94m[SELL]\033[0m {ticker} Price: {curr_price:.0f} Profit: {profit:.1f}% Holdings: {len(holdings)}")
                else:
                    if strategy1_signal == "BUY" and len(holdings) < MAX_NUM_BUY_STOCKS:
                        holdings[ticker] = {
                            'buy_price': curr_price,
                            'buy_date': datetime.now().strftime("%Y%m%d")
                        }
                        print(f"\033[91m[BUY]\033[0m {ticker} Price: {curr_price:.0f} Holdings: {len(holdings)}")
            break
        print(f"전략1 오늘 수익률: {daily_total_profit:.1f}%")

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
            jje.update_recent_stock_data(recent_days=5)
        elif choice == '3':
            await jje.check_market_trend()
        elif choice == '4':
            jje.execute_strategy1()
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
    asyncio.run(main_menu())
