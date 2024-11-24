import asyncio
import sys_trading.ls_security_openapi as ls_api
from db.stock_db import StockDB
from screener.stock_screener import StockScreener
from quant.market_trend import MarketTrend
from telegram import Bot
import json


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

        daily_bullish_stocks = market_trend.find_daily_bullish_alignment(self.all_tickers)
        daily_bullish_stocks = [f"{name} {url}" for _, name, url in daily_bullish_stocks]
        if daily_bullish_stocks:
            daily_bullish_stocks = "[일봉 정배열 종목]\n\n" + "\n".join(daily_bullish_stocks)
            await self._send_telegram_message(daily_bullish_stocks)

        weekly_bullish_stocks = market_trend.find_weekly_bullish_alignment(self.all_tickers)
        weekly_bullish_stocks = [f"{name} {url}" for _, name, url in weekly_bullish_stocks]
        if weekly_bullish_stocks:
            weekly_bullish_stocks = "[주봉 정배열 종목]\n\n" + "\n".join(weekly_bullish_stocks)
            await self._send_telegram_message(weekly_bullish_stocks)

        await self._send_telegram_image(market_trend.stock_up_down_count(self.all_tickers))
        await self._send_telegram_image(market_trend.vix_index())
        print("시장 추세가 확인되었습니다.\n")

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
        print("99. 종료")
        
        choice = input("원하는 메뉴의 숫자를 입력하세요: ")
        
        if choice == '1':
            jje.display_account_info()
        elif choice == '2':
            jje.update_recent_stock_data()
        elif choice == '3':
            await jje.check_market_trend()
        elif choice == '99':
            print("프로그램을 종료합니다.")
            break
        else:
            print("잘못된 입력입니다. 다시 시도하세요.")

if __name__ == "__main__":
    asyncio.run(main_menu())
