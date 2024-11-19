from matplotlib import pyplot as plt
import matplotlib.font_manager as fm
import pandas as pd
import yfinance as yf
from datetime import datetime, timedelta
from typing import List, Tuple

# from telegram.ext import ApplicationBuilder, ContextTypes
from telegram import Bot
import nest_asyncio
import asyncio
from collections import Counter
from db.stock_db import StockInfoDB
from screener.stock_screener import StockScreener

# from stock_updown_ratio import StockUpDownRatio
import time
import requests_cache

from macro import Macro
from quant.quant_strategy import Quant

# nest_asyncio 적용
nest_asyncio.apply()

# 텔레그램 봇 설정
BOT_TOKEN = "7395106211:AAFiyE_uKx-X1SiH9WGnM_ndOplV07Le7nc"
CHAT_ID = "67612254"


async def check_kospi200():
    '''
    stock_db = StockInfoDB()
    all_stocks = stock_db.fetch_stock_info_all()
    '''
    bot = Bot(token=BOT_TOKEN)
    kospi200_tickers = StockScreener.kospi200()
    stock_data = await fetch_stock_data_from_yf(kospi200_tickers, "2021-01-01")
    kospi_data = await fetch_kospi_index("2021-01-01")

    daily_bullish_stocks = []
    weekly_bullish_stocks = []
    over_60ma_stocks = []
    quant_strategy1_stocks = []
    num_of_stocks = 0

    for ticker, name, daily_data in stock_data:
        if daily_data.empty:
            continue

        num_of_stocks += 1
        print(f"{num_of_stocks} {ticker} {name}")

        quant= Quant(daily_data, kospi_data)

        # 일봉 정배열 종목 수집
        if quant.is_daily_bullish():
            daily_bullish_stocks.append((ticker, name, get_naver_finance_url(ticker)))
        # 주봉 정배열 종목 수집
        if quant.is_weekly_bullish():
            weekly_bullish_stocks.append((ticker, name, get_naver_finance_url(ticker)))
        # 60주선 돌파 종목 수집
        if quant.is_today_close_over_60ma():
            over_60ma_stocks.append((ticker, name, get_naver_finance_url(ticker)))
    
    # 선정된 종목을 텔레그램으로 전송
    await send_message(bot, "🔥 일봉 이평선 정배열", daily_bullish_stocks)
    await send_message(bot, "📈 주봉 이평선 정배열", weekly_bullish_stocks)
    await send_message(bot, "📈 60MA 돌파", over_60ma_stocks)
    await send_image(bot, Macro().get_vix_index())


async def fetch_stock_data_from_yf(tickers, start_date: str) -> List[Tuple[str, str, pd.DataFrame]]:
    today = datetime.now().date()
    end_date = today + timedelta(days=1)
    
    stock_data = []
    for ticker, name in tickers:
        data = yf.download(ticker, start=start_date, end=end_date.strftime("%Y-%m-%d"))
        stock_data.append((ticker, name, data))
        await asyncio.sleep(0.1)  # 요청 사이에 짧은 지연 추가
    return stock_data


async def fetch_kospi_index(start_date: str) -> pd.DataFrame:
    """KOSPI 지수 데이터를 가져오는 함수
    Returns:
        pd.DataFrame: KOSPI 지수 데이터 (시가, 고가, 저가, 종가, 거래량 포함)
    """
    today = datetime.now().date()
    end_date = today + timedelta(days=1)
    
    try:
        kospi_data = yf.download(
            "^KS11",  # KOSPI 지수의 Yahoo Finance 티커
            start=start_date,
            end=end_date.strftime("%Y-%m-%d")
        )
        await asyncio.sleep(0.1)  # API 요청 제한 고려
        return kospi_data
    except Exception as e:
        print(f"KOSPI 지수 데이터 다운로드 중 오류 발생: {e}")
        return pd.DataFrame()


def get_naver_finance_url(ticker) -> str:
    naver_finance_url = "https://finance.naver.com/item/main.naver?code="
    return f"{naver_finance_url}{ticker[0:6]}"


async def send_image(bot, image_path):
    if (image_path):
        await bot.send_photo(chat_id=CHAT_ID, photo=open(image_path, "rb"))


async def send_message(bot, title, stocks):
    if (stocks):
        message = f"{title}\n\n"
        for _, name, url in stocks:
            message = message + f"{name}: {url}\n"
        await bot.send_message(chat_id=CHAT_ID, text=message)


async def main():
    await check_kospi200()
    return


if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.run_until_complete(main())