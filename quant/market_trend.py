import yfinance as yf
import matplotlib.pyplot as plt
from datetime import datetime, timedelta
import pandas as pd
import matplotlib.font_manager as fm
from db.stock_db import StockDB
from datetime import datetime
import numpy as np
from quant.quant_strategy import QuantStrategy
from typing import List, Tuple

class MarketTrend:
    def __init__(self):
        pass

    def vix_index(self, start="2024-01-01"):
        # VIX 지수 데이터 가져오기 (yfinance 사용)
        today = datetime.today().strftime('%Y-%m-%d')
        vix = yf.download('^VIX', start, end=today)

        image_path = "vix.png"

        # VIX 지수 시각화
        plt.figure(figsize=(12, 6))
        plt.plot(vix['Close'], label='VIX')
        plt.title('VIX Index')
        plt.xlabel('Date')
        plt.ylabel('VIX Value')
        plt.legend()
        plt.grid(True)
        plt.savefig(image_path, dpi=300)  # 해상도를 300으로 설정
        return image_path


    def find_weekly_bullish_alignment(self, tickers) -> List[Tuple[str, str, str]]:
        """
        주봉 정배열 종목 조회
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
        Returns:
            List[Tuple[str, str, str]]: 종목코드, 종목명, 종목 페이지 URL 리스트
        """
        ticker_list = []
        for (ticker, _) in tickers:
            ticker_list.append(ticker)

        db = StockDB()
        end_date = datetime.now().date()
        start_date = (end_date - timedelta(days=350)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        data_df = self._convert_db_to_df(stock_data)

        weekly_bullish_stocks = []
        for ticker, name in tickers:
            quant = QuantStrategy(ticker, name, data_df[data_df['ticker'] == ticker])
            if quant.is_weekly_bullish_alignment():
                weekly_bullish_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))
        return weekly_bullish_stocks


    def find_daily_bullish_alignment(self, tickers) -> List[Tuple[str, str, str]]:
        """
        일봉 정배열 종목 조회
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
        Returns:
            List[Tuple[str, str, str]]: 종목코드, 종목명, 종목 페이지 URL 리스트
        """
        ticker_list = []
        for (ticker, _) in tickers:
            ticker_list.append(ticker)

        db = StockDB()
        end_date = datetime.now().date()
        start_date = (end_date - timedelta(days=120)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        data_df = self._convert_db_to_df(stock_data)

        daily_bullish_stocks = []
        for ticker, name in tickers:
            quant = QuantStrategy(ticker, name, data_df[data_df['ticker'] == ticker])
            if quant.is_daily_bullish_alignment():
                daily_bullish_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))
        return daily_bullish_stocks


    def stock_up_down_count(self, tickers, start="20240101") -> str:
        """
        일봉 상승/하락 종목 수 조회
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
        Returns:
            str: 이미지 파일 경로
        """
        ticker_list = []
        for (ticker, _) in tickers:
            ticker_list.append(ticker)

        db = StockDB()
        end_date = datetime.now().date()
        stock_data = db.get_stock_data(ticker_list, start, end_date.strftime("%Y%m%d"))
        db.close()

        columns = ['ticker', 'name', 'date', 'open', 'high', 'low', 'close', 'volume', 'value',
                   'diff_volume', 'market_cap', 'foreign_investor_volume', 
                   'institution_volume', 'individual_volume', 'sign', 'diff']
        data_df = pd.DataFrame(stock_data, columns=columns)
        data_df['date'] = pd.to_datetime(data_df['date'], format='%Y%m%d')
        data_df.set_index('date', inplace=True)

        # 전일 대비 등락 계산
        daily_changes = data_df['close'].pct_change()
        data_df['daily_change'] = daily_changes  # 날짜별 등락률 저장
        
        # 일별 상승/하락 비율 계산
        up_counts = (daily_changes > 0).groupby(data_df.index).sum()  # 날짜별 상승 종목 수
        down_counts = (daily_changes < 0).groupby(data_df.index).sum()  # 날짜별 하락 종목 수
        up_down_ratio = up_counts / down_counts
        
        # Kospi200 지수 조회
        start_date = pd.to_datetime(start, format='%Y%m%d').strftime('%Y-%m-%d')
        today = datetime.today().strftime('%Y-%m-%d')
        kospi200 = yf.download("^KS11", start=start_date, end=today)

        # 그래프 그리기
        image_path = "stock_up_down_ratio.png"
        plt.figure(figsize=(20, 7))
        
        # 왼쪽 y축: 종목 수
        ax1 = plt.gca()  # 현재 축 가져오기
        ax1.plot(up_down_ratio.index, up_down_ratio, label="Up/Down Ratio", color="blue")
        ax1.set_ylabel("Up/Down Ratio")  # 왼쪽 y축 레이블
        ax1.legend(loc='upper left')

        # 오른쪽 y축: Kospi200 지수
        ax2 = ax1.twinx()  # 오른쪽 y축 생성
        ax2.plot(kospi200.index, kospi200['Close'], label="Kospi200", color="green")
        ax2.set_ylabel("Kospi200 Index")  # 오른쪽 y축 레이블
        ax2.legend(loc='upper right')

        plt.title("Up/Down Ratio")
        plt.xlabel("Date")
        plt.tight_layout()  # 레이블이 잘리지 않도록 여백 조정
        
        # 왼쪽 y축에 0에 가로줄 추가
        ax1.axhline(0, color='blue', linestyle='--', linewidth=1)  # 0에 가로줄 추가
        
        # 오른쪽 y축에 2600에 가로줄 추가
        ax2.axhline(2600, color='green', linestyle='--', linewidth=1)  # 2600에 가로줄 추가
        
        plt.savefig(image_path, dpi=300)  # 해상도를 300으로 설정
        plt.close()

        return image_path


    ######################################################
    # Private Methods
    ######################################################

    def _get_naver_finance_url(self, ticker) -> str:
        naver_finance_url = "https://finance.naver.com/item/main.naver?code="
        return f"{naver_finance_url}{ticker[0:6]}"

    def _convert_db_to_df(self, stock_data) -> pd.DataFrame:
        columns = ['ticker', 'name', 'date', 'open', 'high', 'low', 'close', 'volume', 'value',
                   'diff_volume', 'market_cap', 'foreign_investor_volume', 
                   'institution_volume', 'individual_volume', 'sign', 'diff']
        data_df = pd.DataFrame(stock_data, columns=columns)
        data_df['date'] = pd.to_datetime(data_df['date'], format='%Y%m%d')
        data_df.set_index('date', inplace=True)
        return data_df
