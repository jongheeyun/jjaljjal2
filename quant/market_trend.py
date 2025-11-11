import os
import csv
import re
import time
import asyncio
import requests
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
from datetime import datetime, timedelta
from bs4 import BeautifulSoup
from typing import List, Tuple, Callable
from pykrx import stock
from db.stock_db import StockDB
from quant.quant_strategy import QuantStrategy
from screener.stock_screener import StockScreener
import sys_trading.ls_security_openapi
import yfinance as yf


class MarketTrend:
    def __init__(self, ls_openapi: sys_trading.ls_security_openapi.LSSecurityOpenAPI):
        self.ls_openapi = ls_openapi

    def _setup_korean_font(self):
        """한글 폰트 설정을 위한 공통 메서드"""
        import platform

        try:
            # 운영체제별 한글 폰트 우선순위 설정
            if platform.system() == 'Windows':
                # Windows 환경에서 사용 가능한 한글 폰트
                font_list = [
                    'Malgun Gothic',  # 맑은 고딕 (Windows 기본)
                    'Gulim',          # 굴림
                    'Dotum',          # 돋움
                    'Batang',         # 바탕
                    'Cascadia Mono',  # Cascadia Mono
                    'Consolas',       # Consolas
                    'Arial Unicode MS' # Arial Unicode MS
                ]
            elif platform.system() == 'Darwin':  # macOS
                # macOS 환경에서 사용 가능한 한글 폰트
                font_list = [
                    'Apple SD Gothic Neo',  # Apple SD Gothic Neo
                    'AppleGothic',          # AppleGothic
                    'Cascadia Mono',        # Cascadia Mono
                    'DotumChe'              # DotumChe
                ]
            else:  # Linux 및 기타
                # Linux 환경에서 사용 가능한 한글 폰트
                font_list = [
                    'DejaVu Sans',
                    'Liberation Sans',
                    'Noto Sans CJK KR',
                    'NanumGothic',
                    'Cascadia Mono'
                ]

            # 사용 가능한 폰트 확인 및 설정
            available_fonts = [f.name for f in fm.fontManager.ttflist]
            selected_font = None

            for font in font_list:
                if font in available_fonts:
                    selected_font = font
                    break

            if selected_font:
                plt.rcParams['font.family'] = selected_font
            else:
                # 사용 가능한 폰트 중 한글을 지원하는 폰트 찾기
                korean_fonts = [f.name for f in fm.fontManager.ttflist
                              if any(keyword in f.name.lower() for keyword in
                                    ['gothic', 'gulim', 'dotum', 'malgun', 'apple', 'nanum', 'noto'])]
                if korean_fonts:
                    plt.rcParams['font.family'] = korean_fonts[0]
                else:
                    # 마지막 수단으로 기본 폰트 사용
                    plt.rcParams['font.family'] = 'DejaVu Sans'

            # 음수 기호 깨짐 방지
            plt.rcParams['axes.unicode_minus'] = False

        except Exception:  # pylint: disable=broad-except
            # 폰트 설정 실패 시 기본 폰트 사용 (경고 출력 없이)
            plt.rcParams['font.family'] = 'DejaVu Sans'
            plt.rcParams['axes.unicode_minus'] = False


    def vix_vkospi_index(self, start="2024-01-01"):
        # VIX 지수 데이터 가져오기 (yfinance 사용)
        today = (datetime.today() + timedelta(days=1)).strftime('%Y-%m-%d')
        vix = yf.download('^VIX', start, end=today)

        # VKOSPI 지수 데이터 가져오기 (yfinance 사용)
        vkospi = yf.download('^VKOSPI', start, end=today)

        image_path = "vix_vkospi.png"

        # VIX 및 VKOSPI 지수 시각화
        plt.figure(figsize=(12, 6))
        plt.plot(vix['Close'], label='VIX', color='blue')
        plt.plot(vkospi['Close'], label='VKOSPI', color='red')
        plt.title('VIX and VKOSPI Index')
        plt.xlabel('Date')
        plt.ylabel('Index Value')
        plt.legend()
        plt.grid(True)
        plt.savefig(image_path, dpi=300)  # 해상도를 300으로 설정
        plt.close()
        return image_path


    def find_weekly_bullish_alignment(self, tickers) -> List[Tuple[str, str, str]]:
        """
        주봉 정배열 종목 조회
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
        Returns:
            List[Tuple[str, str, str]]: 종목코드, 종목명, 종목 페이지 URL 리스트
        """
        weekly_bullish_stocks = []
        ticker_list = []
        for (ticker, _) in tickers:
            ticker_list.append(ticker)

        db = StockDB()
        end_date = datetime.now().date()
        start_date = (end_date - timedelta(days=600)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        data_df = self._convert_db_to_df(stock_data)

        for i, (ticker, name) in enumerate(tickers):
            time.sleep(0.5)
            # 주봉 데이터가 60주 보다 적다. (데이터 불충분)
            if len(data_df[data_df['ticker'] == ticker]) < 60:
                continue
            # 현재 가격 데이터를 구하고 data_df에 추가
            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()
            ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
            quant = QuantStrategy(ticker, name, ticker_daily_data)
            if quant.is_weekly_bullish_alignment():
                weeks = quant.count_weekly_bullish_alignment_weeks()
                weekly_bullish_stocks.append((ticker, name, self._get_naver_finance_url(ticker), weeks))
            # 진행 상황을 퍼센트 (0% ~ 100%)로 표시
            progress = (i + 1) / len(tickers) * 100
            print(f"\r진행 상황: {progress:.1f}%", end="")
        return weekly_bullish_stocks


    def find_daily_bullish_alignment(self, tickers) -> List[Tuple[str, str, str]]:
        """
        일봉 정배열 종목 조회
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
        Returns:
            List[Tuple[str, str]]: 종목명, 종목 페이지 URL 리스트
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
                daily_bullish_stocks.append((name, self._get_naver_finance_url(ticker)))
        return daily_bullish_stocks


    def market_credit_trend(self) -> str:
        """
        시장 신용융자 추이를 PNG로 저장하고 파일 경로를 반환하는 함수
        KOSPI, KOSDAQ 신용융자 추이를 그래프로 그립니다. (왼쪽 y축: 코스피와 코스닥 융자금액)
        KOSPI 지수를 오른쪽 y축에 그립니다.
        """
        image_path = "market_credit_trend.png"

        try:
            # credit_trend.csv 파일 읽기
            credit_df = pd.read_csv('credit_trend.csv')
            credit_df['날짜'] = pd.to_datetime(credit_df['날짜'], format='%Y/%m/%d')
            credit_df.set_index('날짜', inplace=True)

            # 쉼표 제거 및 숫자형으로 변환 (백만원 -> 억원)
            credit_df['전체'] = credit_df['전체'].str.replace(',', '').astype(float) / 100
            credit_df['코스피'] = credit_df['코스피'].str.replace(',', '').astype(float) / 100
            credit_df['코스닥'] = credit_df['코스닥'].str.replace(',', '').astype(float) / 100
            credit_df.sort_index(inplace=True)

            # start_date와 end_date를 credit_df의 최소/최대 날짜로 설정
            start_date = credit_df.index.min().strftime('%Y%m%d')
            end_date = credit_df.index.max().strftime('%Y%m%d')
        except FileNotFoundError:
            print("credit_trend.csv 파일을 찾을 수 없습니다.")
            return None

        # KOSPI 지수 데이터 가져오기
        kospi_index = stock.get_index_ohlcv_by_date(start_date, end_date, "1001") # 1001 for KOSPI

        # 그래프 생성
        fig, ax1 = plt.subplots(figsize=(14, 7))

        # 한글 폰트 설정
        self._setup_korean_font()

        # 왼쪽 y축 (신용융자)
        ax1.plot(credit_df.index, credit_df['코스피'], label='KOSPI 신용융자 (억원)', color='blue')
        ax1.plot(credit_df.index, credit_df['코스닥'], label='KOSDAQ 신용융자 (억원)', color='orange')
        ax1.set_xlabel('Date')
        ax1.set_ylabel('신용융자 잔고 (억원)', color='black')
        ax1.tick_params(axis='y', labelcolor='black')

        # 오른쪽 y축 (KOSPI 지수)
        ax2 = ax1.twinx()
        ax2.plot(kospi_index.index, kospi_index['종가'], label='KOSPI 지수', color='red')
        ax2.set_ylabel('KOSPI 지수', color='red')
        ax2.tick_params(axis='y', labelcolor='red')

        # 그래프 제목 및 레이아웃
        start_date_str = pd.to_datetime(start_date, format='%Y%m%d').strftime('%Y.%m.%d')
        end_date_str = pd.to_datetime(end_date, format='%Y%m%d').strftime('%Y.%m.%d')
        plt.title(f'시장 신용융자 추이와 KOSPI 지수 ({start_date_str} ~ {end_date_str})', fontsize=16)

        # 범례 합치기
        lines, labels = ax1.get_legend_handles_labels()
        lines2, labels2 = ax2.get_legend_handles_labels()
        ax1.legend(lines + lines2, labels + labels2, loc='upper left')

        fig.tight_layout()
        plt.grid(True)

        # 이미지 파일로 저장
        plt.savefig(image_path, dpi=300)
        plt.close()

        return image_path


    def stock_up_down_count(self, tickers) -> str:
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
        start_date = (end_date - timedelta(days=365)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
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
        start_date = pd.to_datetime(start_date, format='%Y%m%d').strftime('%Y-%m-%d')
        today = datetime.today().strftime('%Y-%m-%d')
        kospi200 = yf.download("^KS11", start=start_date, end=today)

        # 그래프 그리기
        image_path = "stock_up_down_ratio.png"
        plt.figure(figsize=(20, 7))

        # 왼쪽 y축: 종목 수
        ax1 = plt.gca()  # 현재 축 가져오기
        ax1.plot(up_down_ratio.index, up_down_ratio, label="Up/Down Ratio", color="blue")
        ax1.set_ylabel("Up/Down Ratio")  # 왼쪽 y축 레이블
        ax1.legend(loc='upper right', bbox_to_anchor=(1, 1))  # 왼쪽 y축의 범례

        # 오른쪽 y축: Kospi200 지수
        ax2 = ax1.twinx()  # 오른쪽 y축 생성
        ax2.plot(kospi200.index, kospi200['Close'], label="Kospi200", color="green")
        ax2.set_ylabel("Kospi200 Index")  # 오른쪽 y축 레이블
        ax2.legend(loc='upper right', bbox_to_anchor=(1, 0.9))  # 오른쪽 y축의 범례를 약간 아래로 이동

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


    def market_index_pbr_trend(self, market_type: str) -> str:
        """
        코스피 또는 코스닥의 PBR 추이를 PNG로 저장하고 파일 경로를 반환하는 함수 (PyKRX 사용)
        Args:
            market_type (str): merket type (KOSPI, KOSPI200, KOSDAQ, KOSDAQ150)
        Returns:
            str: 이미지 파일 경로
        """
        if market_type == "KOSPI":
            MARKET_CODE = "1001"
        elif market_type == "KOSPI200":
            MARKET_CODE = "1028"
        elif market_type == "KOSDAQ":
            MARKET_CODE = "2001"
        elif market_type == "KOSDAQ150":
            MARKET_CODE = "2203"
        else:
            print(f"Invalid market type: {market_type}")
            return None

        image_path = f"{market_type}_pbr.png"
        # 오늘로부터 2년전
        start_date = (datetime.now() - timedelta(days=365*2)).strftime("%Y%m%d")
        end_date = datetime.now().strftime("%Y%m%d")
        '''
        ohlvc is DataFrame:
                    시가      고가       저가      종가      거래량        거래대금
        날짜
        2021-01-04  2874.50  2946.54  2869.11  2944.45  1026510465  25011393960858
        2021-01-05  2943.67  2990.57  2921.84  2990.57  1519911750  26548380179493
        2021-01-06  2993.34  3027.16  2961.37  2968.21  1793418534  29909396443430
        '''
        jisu_ohlcv = stock.get_index_ohlcv_by_date(start_date, end_date, MARKET_CODE)

        '''
        fundamentals is DataFrame:
                    종가            등락률       PER          선행PER       PBR       배당수익률
        날짜
        2021-01-04  2944.45        2.47       30.200001    0.0          1.19      1.44
        2021-01-05  2990.57        1.57       30.680000    0.0          1.20      1.42
        2021-01-06  2968.21       -0.75       30.450001    0.0          1.20      1.43
        '''
        fundamentals = stock.get_index_fundamental_by_date(start_date, end_date, MARKET_CODE)
        fundamentals = fundamentals[fundamentals['PBR'] > 0]

        data = jisu_ohlcv.drop(columns=['종가']).merge(fundamentals, left_index=True, right_index=True)
        data.reset_index(inplace=True)

        # 그래프 그리기
        plt.figure(figsize=(12, 5))  # 그래프 크기 조정

        fig, ax1 = plt.subplots(figsize=(14, 5))
        ax1.set_ylabel('PBR', color='green', fontsize=9)
        ax1.tick_params(axis='y', labelcolor='green', labelsize=9)

        # PBR 그래프 (왼쪽 y축)
        ax1.plot(data['날짜'], data['PBR'], label='PBR', color='green')
        # 마지막 PBR 값 표시 (겹침 방지를 위해 위로 살짝 이동)
        ax1.annotate(f" {data['PBR'].iloc[-1]:.2f}",
                     xy=(data['날짜'].iloc[-1], data['PBR'].iloc[-1]),
                     xytext=(5, 2), textcoords='offset points',
                     fontsize=9, color='green', ha='left', va='bottom')

        # KOSPI, KOSDAQ 지수 그래프 (오른쪽 y축)
        ax2 = ax1.twinx()
        ax2.plot(data['날짜'], data['종가'], label='Close', color='red')
        ax2.set_ylabel(f'{market_type} Close', color='red', fontsize=9)
        ax2.tick_params(axis='y', labelcolor='red', labelsize=9)
        # 마지막 지수 값 표시 (겹침 방지를 위해 아래로 살짝 이동)
        ax2.annotate(f" {int(data['종가'].iloc[-1])}",
                     xy=(data['날짜'].iloc[-1], data['종가'].iloc[-1]),
                     xytext=(5, -5), textcoords='offset points',
                     fontsize=9, color='red', ha='left', va='top')
        fig.tight_layout()

        title = f'{market_type} PBR Trends ({data["날짜"].iloc[0].strftime("%Y.%m.%d")} - {data["날짜"].iloc[-1].strftime("%Y.%m.%d")})'
        plt.title(title, fontsize=9)
        plt.xlabel('Date', fontsize=9)
        plt.grid(True)

        # 타이틀이 짤리지 않도록 여백 조정
        plt.subplots_adjust(top=0.9)

        plt.savefig(image_path, dpi=300)
        plt.close()
        return image_path

    def rs_trend(self, kospi_tickers, kosdaq_tickers):
        """
        상대강도(RS)를 계산하고 csv 파일로 저장 (PyKRX 사용)
            KOSPI, KOSDAQ 종목별로 상대강도를 계산.
            1개월, 3개월, 6개월, 1년 상대강도 추세를 계산.
            csv 파일 컬럼은 종목명, 1개월, 3개월, 6개월, 1년 상대강도.
        Args:
            kospi_tickers (List[Tuple[str, str]]): KOSPI 종목코드와 종목명 리스트
            kosdaq_tickers (List[Tuple[str, str]]): KOSDAQ 종목코드와 종목명 리스트
        """
        '''
        ohlvc is DataFrame:
                    시가      고가       저가      종가      거래량        거래대금
        날짜
        2021-01-04  2874.50  2946.54  2869.11  2944.45  1026510465  25011393960858
        2021-01-05  2943.67  2990.57  2921.84  2990.57  1519911750  26548380179493
        2021-01-06  2993.34  3027.16  2961.37  2968.21  1793418534  29909396443430
        '''

        rs_all = [('종목명', 'ticker', '1개월', '3개월', '6개월', '1년')]

        # KOSPI/KOSDAQ 종목별 상대강도 계산
        KOSPI_MARKET_CODE = "1001"
        KOSDAQ_MARKET_CODE = "2001"
        today = datetime.now().strftime("%Y%m%d")
        # today가 주말인 경우 오늘 날짜를 금요일로 변경
        if datetime.today().weekday() == 5:  # 토요일
            today = (datetime.today() - timedelta(days=1)).strftime("%Y%m%d")
        elif datetime.today().weekday() == 6:  # 일요일
            today = (datetime.today() - timedelta(days=2)).strftime("%Y%m%d")
        kospi_today = stock.get_index_ohlcv(today, today, KOSPI_MARKET_CODE)['종가'].iloc[-1]
        kosdaq_today = stock.get_index_ohlcv(today, today, KOSDAQ_MARKET_CODE)['종가'].iloc[-1]
        for i in range(2):
            market_code = KOSPI_MARKET_CODE if i == 0 else KOSDAQ_MARKET_CODE
            tickers = kospi_tickers if i == 0 else kosdaq_tickers
            index_today = kospi_today if i == 0 else kosdaq_today
            for (ticker, name) in tickers:
                # ticker의 종가 데이터 가져오기
                ticker_today = stock.get_market_ohlcv_by_date(today, today, ticker)['종가'].iloc[-1]

                def calculate_rs_score(period_days):
                    period_ago = (datetime.now() - timedelta(days=period_days)).strftime("%Y%m%d")
                    # period_ago가 주말인 경우 금요일로 변경
                    period_ago_date = datetime.strptime(period_ago, "%Y%m%d")
                    if period_ago_date.weekday() == 5:  # 토요일
                        period_ago = (period_ago_date - timedelta(days=1)).strftime("%Y%m%d")
                    elif period_ago_date.weekday() == 6:  # 일요일
                        period_ago = (period_ago_date - timedelta(days=2)).strftime("%Y%m%d")
                    index_period_ago = stock.get_index_ohlcv(period_ago, period_ago, market_code)['종가'].iloc[-1]
                    ticker_period_ago = stock.get_market_ohlcv_by_date(period_ago, period_ago, ticker)['종가'].iloc[-1]

                    # ticker의 상승률
                    ticker_return = ((ticker_today - ticker_period_ago) / ticker_period_ago) * 100
                    # index의 상승률
                    index_return = ((index_today - index_period_ago) / index_period_ago) * 100

                    # rs는 ticker의 종가가 index 보다 얼마나 강한지 상대 강도를 나타낸다.
                    rs = 0
                    if ticker_return > 0:
                        rs = ticker_return - index_return
                    # 기간별로 rs에 가중치를 부여한다.
                    if period_days == 30:
                        rs = rs * 1.4
                    elif period_days == 90:
                        rs = rs * 1.3
                    elif period_days == 180:
                        rs = rs * 1.2
                    elif period_days == 365:
                        rs = rs * 1.1
                    return round(rs, 1)

                rs_1month = calculate_rs_score(30)
                rs_3month = calculate_rs_score(90)
                rs_6month = calculate_rs_score(180)
                rs_1year = calculate_rs_score(365)

                rs_all.append((name, ticker, rs_1month, rs_3month, rs_6month, rs_1year))

        # csv 파일로 저장 (Excel에서 한글이 깨지지 않도록 utf-8-sig로 인코딩)
        with open('rs_trend.csv', 'w', encoding='utf-8-sig') as f:
            for rs in rs_all:
                f.write(','.join(map(str, rs)) + '\n')

    def high_volume_today_stocks(self, tickers, target_vsr=4.0, target_rvpr=0.90) -> List[Tuple[str, str]]:
        """
        거래량이 높은 종목 조회:
            Volume Surge Ratio (VSR)와 Relative Volume Percent Rank (RVpR)를 사용하여 거래량이 높은 종목을 찾는다.
            VSR = (오늘의 거래량 / 지난 20일 평균 거래량)이 2 배 이상이고,
            RVpR = (오늘의 거래량 / 지난 20일 평균 거래량)의 순위가 상위 90% 이하인 종목을 찾는다.
            VSR과 RVpR 모두 만족하는 종목을 찾는다.
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
        Returns:
            (str, str, str): 종목코드, 종목명, 네이버증권의 종목 페이지 URL
        """
        ticker_list = []
        for (ticker, _) in tickers:
            ticker_list.append(ticker)

        db = StockDB()
        end_date = datetime.now().date()
        start_date = (end_date - timedelta(days=40)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        data_df = self._convert_db_to_df(stock_data)

        high_volume_stocks = []

        for i, (ticker, name) in enumerate(tickers):
            ticker_data = data_df[data_df['ticker'] == ticker]
            if len(ticker_data) < 21: # VSR 계산(20일 평균) 및 RVpR 계산(20일 + 오늘)을 위해 최소 21일 데이터 필요
                continue
            time.sleep(0.5)

            # VSR 계산 지난 20일의 평균 거래량
            volume_mean_20days = ticker_data.iloc[-20:]['volume'].mean()
            # 오늘의 거래량은 ls_security_openapi.py의 get_current_stock_data 함수를 사용하여 가져온다.
            current_stock_data = self.ls_openapi.get_current_stock_data(ticker)
            # 종가가 하락이면 다음 종목을 확인 (상승 종목만 거래량 확인)
            if float(current_stock_data['diff']) < 0:
                continue
            if not current_stock_data or 'volume' not in current_stock_data:
                continue
            today_volume = current_stock_data['volume']

            vsr = 0
            if volume_mean_20days > 0: # 0으로 나누는 것을 방지
                vsr = today_volume / volume_mean_20days

            # RVpR 계산
            # 지난 20일 거래량과 오늘의 거래량을 합친 리스트 (총 21일)
            last_20_days_volume = ticker_data.iloc[-20:]['volume'].tolist()

            # 오늘의 거래량이 지난 20일 중 몇 번째로 높은지 백분위로 계산
            # rankdata는 기본적으로 오름차순 순위이므로, 오늘의 거래량 순위를 전체 개수로 나누어 백분위 계산
            # 예를 들어, [10, 20, 30, 40, 100] 에서 100의 순위는 5.  5/5 = 1.0 (상위 100%)
            # [10, 20, 30, 100, 40] 에서 40의 순위는 4. (정렬 후) [10,20,30,40,100] -> 40은 4번째
            # scipy.stats.rankdata를 사용하면 더 직관적일 수 있으나, numpy로 구현
            sorted_volumes = np.sort(np.array(last_20_days_volume))
            # today_volume이 sorted_volumes에서 몇 번째 인덱스에 위치하는지 확인 (0-indexed)
            # np.searchsorted는 정렬된 배열에서 값이 들어갈 위치를 반환
            # 같은 값이 여러 개 있을 경우, 가장 오른쪽 위치를 반환하도록 side='right' 사용
            rank = np.searchsorted(sorted_volumes, today_volume, side='right')
            rvpr = rank / len(sorted_volumes) # 백분위 (0.0 ~ 1.0)

            # VSR 조건과 RVpR 조건을 모두 만족하는 종목 필터링
            if vsr >= target_vsr and rvpr >= target_rvpr:
                high_volume_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))

            # 진행 상황을 퍼센트 (0% ~ 100%)로 표시
            progress = (i + 1) / len(tickers) * 100
            print(f"\r진행 상황: {progress:.1f}%", end="")

        if tickers: # tickers 리스트가 비어있지 않은 경우에만 print 실행
            print() # 루프 완료 후 줄바꿈
        return high_volume_stocks

    def plot_rebounding_stocks_and_kospi200(self, tickers: List[Tuple[str, str]]) -> str:
        """
        오늘 종가가 52주 최저가에서 30% 이상 반등한 종목 수를 막대그래프로 그리고, KOSPI200 지수를 선 그래프로 그린다.
        그래프는 올해 1월 2일부터 오늘까지 52주 최저가에서 30% 이상 반등한 종목 수와 KOSPI200 지수를 그래프로 그린다.
        """

        ticker_list = [ticker for ticker, _ in tickers]
        # 데이터 조회 기간 설정 (작년 1월 1일부터 오늘까지)
        today = datetime.now()
        start_of_year = datetime(today.year - 1, 1, 1)
        db = StockDB()
        stock_data = db.get_stock_data(ticker_list, start_of_year.strftime("%Y%m%d"), today.strftime("%Y%m%d"))
        db.close()
        if not stock_data:
            return "데이터가 없습니다."
        data_df = self._convert_db_to_df(stock_data)
        # KOSPI200 지수 데이터 가져오기
        kospi200_df = stock.get_index_ohlcv_by_date(start_of_year.strftime("%Y%m%d"), today.strftime("%Y%m%d"), "1028")
        kospi200_df.index = pd.to_datetime(kospi200_df.index)
        # 올해 1월 2일부터 오늘까지의 날짜 범위 생성
        start_of_this_year = datetime(today.year, 1, 2)
        date_range = pd.date_range(start=start_of_this_year, end=today)
        rebounding_counts = []

        for date in date_range:
            count = 0
            # 해당 날짜의 데이터만 필터링
            if date not in data_df.index.unique():
                rebounding_counts.append(0)
                continue
            daily_df = data_df.loc[data_df.index <= date]
            for ticker in ticker_list:
                ticker_df = daily_df[daily_df['ticker'] == ticker]
                if ticker_df.empty:
                    continue
                # 52주 (365일) 최저가 계산
                one_year_ago = date - timedelta(days=365)
                period_df = ticker_df.loc[one_year_ago:date]
                if period_df.empty:
                    continue
                low_52_week = period_df['low'].min()
                current_close = period_df['close'].iloc[-1]
                if current_close >= low_52_week * 1.3:
                    count += 1
            rebounding_counts.append(count)

        # 그래프 생성
        image_path = 'rebounding_stocks_from_52_week_low_and_kospi200.png'
        fig, ax1 = plt.subplots(figsize=(18, 7))

        # 한글 폰트 설정
        self._setup_korean_font()

        # 막대 그래프 (반등 종목 수)
        ax1.bar(date_range, rebounding_counts, color='blue', alpha=0.6, label='52주 최저가 대비 30% 이상 반등 종목 수')
        ax1.set_xlabel('날짜')
        ax1.set_ylabel('종목 수', color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')
        # 선 그래프 (KOSPI200 지수)
        ax2 = ax1.twinx()
        ax2.plot(kospi200_df.loc[start_of_this_year:today].index, kospi200_df.loc[start_of_this_year:today]['종가'], color='red', label='KOSPI200 지수')
        ax2.set_ylabel('KOSPI200 지수 종가', color='red')
        ax2.tick_params(axis='y', labelcolor='red')
        plt.title('52주 최저가에서 30% 이상 반등한 종목 수와 KOSPI200 지수 확인')
        fig.tight_layout()
        plt.savefig(image_path)
        plt.close()

        return image_path


    def plot_stocks_price_under_n_month_average(self, tickers: List[Tuple[str, str]], start_date: str = "20250102", months: int = 6) -> str:
        """
        KOSPI200 종목 중 지정한 개월수(months)의 평균 가격보다 마지막날 종가가 낮은 종목의 수를 일별로 막대 그래프로 그리고,
        KOSPI200 지수를 선 그래프로 그린다.
            - 데이터베이스에서 N+1 개월 주가 데이터를 일괄 조회
            - 각 종목에 대해 현재가 추가 (오늘의 종가 포함)
            - 지정한 개월수 평균 가격보다 마지막날 종가가 낮은 종목의 수를 일별로 계산
            - KOSPI200 지수를 함께 그래프로 그림

        Args:
            tickers (List[Tuple[str, str]]): (종목코드, 종목이름)으로 구성된 튜플의 리스트
            start_date (str): 차트 시작 날짜 (YYYYMMDD 형식, 기본값: "20250102")
            months (int): 평균 계산할 과거 개월수 (기본값: 6개월)

        Returns:
            str: 저장된 이미지 파일의 경로
        """
        # 날짜 계산
        chart_start_date = datetime.strptime(start_date, "%Y%m%d")
        end_date = datetime.now()
        # 요구사항 반영: DB 조회는 어제까지의 데이터를 사용
        db_query_end_date = end_date.date() - timedelta(days=1)

        # 데이터베이스에서 N+1 개월 주가 데이터 일괄 조회
        days_back = (months + 1) * 30
        db_start_date = chart_start_date - timedelta(days=days_back)
        ticker_list = [ticker for ticker, _ in tickers]
        db = StockDB()
        # DB 조회 종료일을 어제로 수정
        stock_data = db.get_stock_data(ticker_list, db_start_date.strftime("%Y%m%d"), db_query_end_date.strftime("%Y%m%d"))
        db.close()

        if not stock_data:
            return "데이터가 없습니다."

        # 1. Historical data DataFrame (MultiIndex: date, ticker)
        historical_df = self._convert_db_to_df(stock_data)

        # 2. Get today's data and create a DataFrame for it
        print("각 종목의 현재가 조회 및 추가 중...")
        all_updated_ticker_dfs = [] # Collect all updated ticker_dfs (simple date index)
        success_count = 0
        # current_date_no_time = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) # 이 변수는 _update_ticker_daily_data 내부에서 사용

        for i, (ticker, name) in enumerate(tickers):
            # 해당 종목의 데이터 추출
            # historical_df (MultiIndex: date, ticker)에서 특정 종목의 데이터를 추출
            # droplevel('ticker')를 통해 date를 단일 인덱스로 만듦
            ticker_specific_df = historical_df.loc[pd.IndexSlice[:, ticker], :].droplevel(level='ticker')

            # _update_ticker_daily_data는 date 인덱스를 가진 DataFrame을 기대하므로, 복사본을 전달
            if not ticker_specific_df.empty:
                time.sleep(0.4)  # API 호출 간격 제한 고려하여 sleep 추가
                try:
                    # _update_ticker_daily_data는 date 인덱스를 가진 DataFrame을 반환
                    updated_ticker_df = self._update_ticker_daily_data(ticker, name, ticker_specific_df.copy())
                    if updated_ticker_df is not None and not updated_ticker_df.empty:
                        all_updated_ticker_dfs.append(updated_ticker_df)
                        success_count += 1
                    else:
                        print(f"\n{name}({ticker}) 현재가 추가 실패 (업데이트 함수가 None 반환).")
                except Exception as e:
                    # 오류 발생 시 기존 데이터 사용
                    print(f"\n{name}({ticker}) 현재가 추가 실패: {str(e)}")
            print(f"\r현재가 추가 진행률: {i+1}/{len(tickers)} ({(i+1)/len(tickers)*100:.1f}%) [성공: {success_count}]", end="")

        # 3. Combine historical and current data, ensuring uniqueness and MultiIndex
        if all_updated_ticker_dfs:
            # 모든 업데이트된 ticker_df (각각 date 인덱스, ticker/name 컬럼)를 연결
            combined_updated_df = pd.concat(all_updated_ticker_dfs)
            # MultiIndex (date, ticker)를 다시 생성
            # 'ticker'는 이미 combined_updated_df의 컬럼이므로, 이를 활용하여 인덱스에 추가
            combined_updated_df.set_index(['ticker'], append=True, inplace=True)
            combined_updated_df.index.names = ['date', 'ticker'] # 인덱스 이름 설정
            # 'name'은 컬럼으로 유지되며, historical_df와 일관성 유지
        else:
            # 업데이트된 데이터가 없는 경우, historical_df와 동일한 컬럼을 가진 빈 DataFrame 생성
            combined_updated_df = pd.DataFrame(columns=historical_df.columns, index=pd.MultiIndex.from_tuples([], names=['date', 'ticker']))

        # historical_df와 combined_updated_df를 결합
        # concat 후 중복된 인덱스(date, ticker)가 있다면 최신(last) 데이터를 유지
        data_df = pd.concat([historical_df, combined_updated_df])
        data_df = data_df.loc[~data_df.index.duplicated(keep='last')]
        data_df.sort_index(inplace=True) # 효율적인 슬라이싱을 위해 정렬

        # KOSPI200 지수 데이터 가져오기 (pykrx 사용 - 지수는 별도 API 필요)
        print("KOSPI200 지수 조회 중...")
        kospi200_data = stock.get_index_ohlcv_by_date(
            db_start_date.strftime('%Y%m%d'),
            end_date.strftime('%Y%m%d'),
            "1028"  # KOSPI200 지수 코드
        )
        kospi200_data.index = pd.to_datetime(kospi200_data.index)

        # 날짜 범위 생성 (start_date부터 현재까지, 주말 제외)
        date_range = pd.date_range(start=chart_start_date, end=end_date, freq='D')
        weekdays = [date for date in date_range if date.weekday() < 5]

        daily_counts = []
        valid_dates = []

        for i, date in enumerate(weekdays):
            count = 0
            # 해당 날짜까지의 데이터 필터링
            # MultiIndex 슬라이싱을 위해 pd.IndexSlice 사용
            date_filtered_df = data_df.loc[pd.IndexSlice[:date, :], :]

            if date_filtered_df.empty:
                continue
            for ticker in ticker_list:
                try:
                    # 특정 종목의 데이터 필터링
                    # date_filtered_df (MultiIndex)에서 특정 종목의 데이터를 선택하고,
                    # droplevel('ticker')를 통해 date를 단일 인덱스로 만듦
                    ticker_df = date_filtered_df.loc[pd.IndexSlice[:, ticker], :].droplevel(level='ticker')

                    if ticker_df.empty:
                        continue
                    # QuantStrategy에 전달하기 전에 ticker_df의 인덱스가 고유하고 정렬되어 있는지 확인
                    ticker_df = ticker_df.loc[~ticker_df.index.duplicated(keep='last')]
                    ticker_df.sort_index(inplace=True)

                    # 지정한 개월수 전 날짜 계산
                    months_ago = date - timedelta(days=months * 30)
                    # 지정한 개월수간의 데이터 필터링
                    period_df = ticker_df.loc[months_ago:date]
                    # 충분한 데이터가 있는지 확인 (개월당 약 20거래일 기준)
                    min_required_days = months * 20
                    if len(period_df) < min_required_days:
                        continue

                    quant = QuantStrategy(ticker, name, ticker_df) # ticker_df는 date 인덱스를 가짐
                    # 지정한 개월수 평균 계산
                    month_avg = period_df['close'].mean()

                    # 해당 날짜의 종가 확인
                    current_price_for_ticker = ticker_df.loc[date, 'close'] if date in ticker_df.index else np.nan
                    if not pd.isna(current_price_for_ticker) and current_price_for_ticker < month_avg:
                            count += 1
                except Exception as e:
                    print(f"Error: {e}")
                    continue
            if count > 0:  # 유효한 데이터가 있는 경우만 추가
                daily_counts.append(count)
                valid_dates.append(date)

            # 진행률 표시
            print(f"\r진행률: {i+1}/{len(weekdays)} ({(i+1)/len(weekdays)*100:.1f}%)", end="")

        print("\n그래프 생성 중...")

        # 그래프 생성
        fig, ax1 = plt.subplots(figsize=(14, 8))

        # 한글 폰트 설정
        self._setup_korean_font()

        # 막대 그래프 (지정한 개월수 평균 대비 낮은 종목 수)
        last_date_str = valid_dates[-1].strftime('%Y.%m.%d') if valid_dates else ''
        ax1.bar(valid_dates, daily_counts, alpha=0.6, color='skyblue',
                      label=f'{months}개월 평균 대비 현재가가 낮은 종목 수 ({last_date_str})')
        ax1.set_xlabel('날짜')
        ax1.set_ylabel('종목 수', color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')
        ax1.grid(True, alpha=0.3)

        # 두 번째 y축 생성 (KOSPI200 지수)
        ax2 = ax1.twinx()

        # KOSPI200 지수 데이터 필터링 (차트 날짜 범위에 맞춤)
        kospi_filtered = kospi200_data[kospi200_data.index >= chart_start_date]

        # 선 그래프 (KOSPI200 지수)
        ax2.plot(kospi_filtered.index, kospi_filtered['종가'], color='red', linewidth=2,
                       label='KOSPI200 지수')
        ax2.set_ylabel('KOSPI200 지수', color='red')
        ax2.tick_params(axis='y', labelcolor='red')

        # 제목 및 범례
        plt.title(f'KOSPI200 종목 중 {months}개월 평균 대비 낮은 종목 수와 KOSPI200 지수', fontsize=14, pad=20)

        # 범례 통합
        lines1, labels1 = ax1.get_legend_handles_labels()
        lines2, labels2 = ax2.get_legend_handles_labels()
        ax1.legend(lines1 + lines2, labels1 + labels2, loc='upper left')

        # x축 날짜 포맷 조정
        plt.xticks(rotation=45)
        fig.tight_layout()

        # 이미지 저장
        image_path = f"stocks_under_{months}month_avg.png"
        plt.savefig(image_path, dpi=300, bbox_inches='tight')
        plt.close()

        print(f"\n그래프가 {image_path}에 저장되었습니다.")
        return image_path


    def find_foreign_institution_buy_trend(self, tickers: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """
        주어진 종목 리스트에서 최근 3일간 외국인과 기관이 모두 순매수한 종목을 찾습니다.

        Args:
            tickers (List[Tuple[str, str]]): (종목코드, 종목이름)으로 구성된 튜플의 리스트

        Returns:
            List[str]: "종목명: URL" 형식의 문자열 리스트.
                    조건에 맞는 종목이 없으면 빈 리스트를 반환합니다.
        """
        strong_buy_list = []

        for i, (code, name) in enumerate(tickers):
            try:
                # 퍼센트로 현재 진행 상태를 표시한다.
                progress = (i + 1) / len(tickers) * 100
                print(f"\r진행 상황: {progress:.1f}%", end="")

                # 1. 웹 페이지 요청
                stock_url = f"https://finance.naver.com/item/main.naver?code={code}"
                headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.36'}
                response = requests.get(stock_url, headers=headers, timeout=5)
                response.raise_for_status()

                # 2. HTML 파싱 및 데이터 추출
                soup = BeautifulSoup(response.text, 'html.parser')
                trading_trend_table = soup.select_one('div.sub_section.right table.tb_type1')

                if not trading_trend_table:
                    print(f"{name}: 매매 동향 테이블을 찾을 수 없습니다.")
                    continue

                rows = trading_trend_table.select('tbody tr')

                daily_data = []
                data_rows = [row for row in rows if row.find('th') and len(row.find_all('td')) >= 4]

                # 3일치 데이터만 추출
                for i in range(min(3, len(data_rows))):
                    row = data_rows[i]
                    cols = row.find_all('td')
                    try:
                        # 데이터가 비어있거나, 예상치 못한 형식일 경우를 대비
                        foreigner_text = cols[2].get_text(strip=True).replace(',', '')
                        institution_text = cols[3].get_text(strip=True).replace(',', '')
                        foreigner_volume = int(foreigner_text) if foreigner_text else 0
                        institution_volume = int(institution_text) if institution_text else 0
                        daily_data.append({'foreigner': foreigner_volume, 'institution': institution_volume})
                    except (ValueError, IndexError):
                        daily_data.append({'foreigner': 0, 'institution': 0})

                # 3일치 데이터가 있고, 모두 순매수인지 확인
                if len(daily_data) == 3:
                    is_strong_buy = all(d['foreigner'] > 0 and d['institution'] > 0 for d in daily_data)

                    if is_strong_buy:
                        strong_buy_list.append((code, name, stock_url))

            except requests.exceptions.RequestException as e:
                print(f"{name} ({code}) 요청 오류: {e}")
            except Exception as e:
                print(f"{name} ({code}) 처리 중 오류 발생: {e}")
        return strong_buy_list

    def find_52_week_high_stocks(self, tickers: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """
        오늘 종가가 52주 신고가인 종목을 찾아 반환합니다.
        """

        high_52_week_stocks = []
        ticker_list = [ticker for ticker, _ in tickers]

        db = StockDB()
        today = datetime.now().date()
        # 52주 최고가 계산을 위해 어제까지의 데이터를 조회합니다.
        end_date_dt = today - timedelta(days=1)
        start_date_dt = end_date_dt - timedelta(days=365) # 1년 전 데이터
        stock_data = db.get_stock_data(ticker_list, start_date_dt.strftime("%Y%m%d"), end_date_dt.strftime("%Y%m%d"))
        db.close()
        data_df = self._convert_db_to_df(stock_data)
        if data_df.empty:
            return []

        for i, (ticker, name) in enumerate(tickers):
            ticker_df = data_df[data_df['ticker'] == ticker]
            if ticker_df.empty:
                continue

            # 어제까지의 종가 중에서 52주 최고가 계산
            high_52wk = ticker_df['close'].dropna().max()
            if pd.isna(high_52wk): # 모든 'close' 값이 NaN인 경우
                continue

            # 현재가
            time.sleep(0.4)
            current_stock_data = self.ls_openapi.get_current_stock_data(ticker)
            if not current_stock_data or 'price' not in current_stock_data:
                print(f"Warning: {name}({ticker}) 현재 주가 정보를 가져올 수 없습니다.")
                continue
            current_price = current_stock_data['price']

            if current_price >= high_52wk:
                high_52_week_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))

            # 진행 상황을 퍼센트 (0% ~ 100%)로 표시
            progress = (i + 1) / len(tickers) * 100
            print(f"\r진행 상황: {progress:.1f}%", end="")

        return high_52_week_stocks


    def find_rebounding_stocks_from_52_week_low(self, tickers: List[Tuple[str, str]]) -> List[str]:
        """
        52주 최저가에서 25% ~ 35% 반등한 종목을 찾아 반환합니다.
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트 (코스피200)
        Returns:
            List[str]: "종목명: 네이버 증권 URL" 형식의 문자열 리스트
        """

        rebounding_stocks_messages = []

        ticker_list = [ticker for ticker, _ in tickers]

        db = StockDB()
        end_date_dt = datetime.now().date()
        # 52주 전 데이터 (거래일 기준이 아니므로 365일로 설정)
        start_date_dt = end_date_dt - timedelta(days=465)

        stock_data = db.get_stock_data(ticker_list, start_date_dt.strftime("%Y%m%d"), end_date_dt.strftime("%Y%m%d"))
        db.close()

        if not stock_data:
            return []

        data_df = self._convert_db_to_df(stock_data)

        for i, (ticker, name) in enumerate(tickers):
            ticker_specific_data = data_df[data_df['ticker'] == ticker].copy()

            if ticker_specific_data.empty or len(ticker_specific_data) < 200:
                continue

            # 종가 중에서 52주 최저가 계산
            low_52wk = ticker_specific_data['close'].dropna().min()
            if pd.isna(low_52wk): # 모든 'close' 값이 NaN인 경우
                continue

            # 현재가
            time.sleep(0.5)
            current_stock_data = self.ls_openapi.get_current_stock_data(ticker)
            if not current_stock_data or 'price' not in current_stock_data:
                print(f"Warning: {name}({ticker}) 현재 주가 정보를 가져올 수 없습니다.")
                continue
            current_price = current_stock_data['price']

            # 반등률 계산
            rebound_percentage = 0
            if low_52wk > 0: # 0으로 나누는 것 방지
                rebound_percentage = ((current_price - low_52wk) / low_52wk) * 100
            if 25 <= rebound_percentage <= 35:
                naver_url = self._get_naver_finance_url(ticker)
                rebounding_stocks_messages.append((ticker, name, naver_url))

            # 진행 상황을 퍼센트 (0% ~ 100%)로 표시
            progress = (i + 1) / len(tickers) * 100
            print(f"\r진행 상황: {progress:.1f}%", end="")

        return rebounding_stocks_messages


    def foreign_net_buying_amount(self) -> str:
        """
        외국인 순매수 금액 추이 그래프
        Returns:
            str: 이미지 파일 경로
        """
        image_path = "foreign_net_buying_amount.png"
        end_date = datetime.today().strftime("%Y%m%d")
        start_date = (datetime.today() - timedelta(days=365)).strftime("%Y%m%d")
        def __get_foreign_net_buying__(market):
            # 1년 전부터 오늘까지 외국인 순매수 데이터 수집.
            data = stock.get_market_trading_value_by_date(start_date, end_date, market)
            data['외국인합계'] = data['외국인합계'] / 100_000_000  # 억 단위로 변경
            return data

        # KOSPI와 KOSDAQ 시장의 순매수 데이터 수집
        kospi_df = __get_foreign_net_buying__("KOSPI")
        kosdaq_df = __get_foreign_net_buying__("KOSDAQ")

        # 그래프 그리기
        _, axes = plt.subplots(nrows=2, ncols=1, figsize=(17, 12))

        # 첫 번째 그래프: KOSPI 외국인 순매수

        KOSPI_MARKET_CODE = "1001"
        KOSPI200_MARKET_CODE = "1028"
        KOSDAQ_MARKET_CODE = "2001"
        KOSDAQ150_MARKET_CODE = "2203"

        # ohlvc는 DataFrame입니다:
        #         시가      고가       저가      종가      거래량        거래대금
        # 날짜
        # 2021-01-04  2874.50  2946.54  2869.11  2944.45  1026510465  25011393960858
        # 2021-01-05  2943.67  2990.57  2921.84  2990.57  1519911750  26548380179493
        # 2021-01-06  2993.34  3027.16  2961.37  2968.21  1793418534  29909396443430
        kospi_ohlcv = stock.get_index_ohlcv_by_date(start_date, end_date, KOSPI_MARKET_CODE)


        # 첫 번째 그래프: KOSPI 외국인 순매수
        kospi_end_date = kospi_ohlcv.index[-1].strftime("%Y%m%d")
        axes[0].bar(kospi_df.index, kospi_df['외국인합계'], label='KOSPI 외국인 순매수 (억)',
                color=['red' if x > 0 else 'blue' for x in kospi_df['외국인합계']])
        ax1_twin = axes[0].twinx()
        ax1_twin.plot(kospi_ohlcv.index, kospi_ohlcv['종가'], label='KOSPI 종가', color='green')
        axes[0].set_title(f'KOSPI 외국인 순매수 추이 ({start_date} ~ {kospi_end_date})')
        axes[0].set_ylabel('KOSPI 순매수 금액 (억)')
        axes[0].set_xlabel('Date')
        axes[0].grid(True)

        # 두 번째 그래프: KOSDAQ 외국인 순매수
        kosdaq_ohlcv = stock.get_index_ohlcv_by_date(start_date, end_date, KOSDAQ_MARKET_CODE)
        kosdaq_end_date = kosdaq_ohlcv.index[-1].strftime("%Y%m%d")
        axes[1].bar(kosdaq_df.index, kosdaq_df['외국인합계'], label='KOSDAQ 외국인 순매수 (억)',
                color=['red' if x > 0 else 'blue' for x in kosdaq_df['외국인합계']])
        ax2_twin = axes[1].twinx()
        ax2_twin.plot(kosdaq_ohlcv.index, kosdaq_ohlcv['종가'], label='KOSDAQ 종가', color='green')
        axes[1].set_title(f'KOSDAQ 외국인 순매수 추이 ({start_date} ~ {kosdaq_end_date})')
        axes[1].set_ylabel('KOSDAQ 순매수 금액 (억)')
        axes[1].set_xlabel('Date')
        axes[1].grid(True)

        plt.tight_layout()
        plt.savefig(image_path, dpi=300)
        plt.close()
        return image_path


    def future_index_trend(self) -> str:
        """
        외국인 선물 순매수 그래프
        Returns:
            str: 이미지 파일 경로
        """
        image_path = "future_index_trend.png"

        future_index_data = self.ls_openapi.get_investor_trade_trends("futures", "amnt", "day", 90)

        data = pd.DataFrame.from_dict(future_index_data, orient='index')
        data.index = pd.to_datetime(data.index, format='%Y%m%d')
        data.sort_index(inplace=True)

        market_code = "1028" # KOSPI200

        #kospi200 is DataFrame:
        #        시가      고가       저가      종가
        # 날짜
        # 2021-01-04  2874.50  2946.54  2869.11  2944.45
        # 2021-01-05  2943.67  2990.57  2921.84  2990.57
        # 2021-01-06  2993.34  3027.16  2961.37  2968.21
        start = data.index[0].strftime('%Y%m%d')
        end = data.index[-1].strftime('%Y%m%d')
        kospi200 = stock.get_index_ohlcv_by_date(start, end, market_code)

        # KOSPI200 그래프 그리기
        fig, ax1 = plt.subplots(figsize=(15, 6))

        # 한글 폰트 설정
        self._setup_korean_font()

        data['foreign_net_buy'] = data['foreign_net_buy'].astype(int)
        ax1.plot(kospi200.index, kospi200['종가'], label='KOSPI200', color='green')
        ax1.set_ylabel('KOSPI200', color='green')
        ax1.tick_params(axis='y', labelcolor='green')
        ax1.grid(True)

        # 외국인 순매수 금액과 누적 금액 (오른쪽 Y축)
        ax2 = ax1.twinx()
        # 순매수 금액 막대 그래프
        ax2.bar(data.index, data['foreign_net_buy'], label='외국인 순매수',
            color=['red' if x > 0 else 'blue' for x in data['foreign_net_buy']], alpha=0.2)
        # 순매수 누적 금액 선 그래프
        ax2.plot(data.index, data['foreign_net_buy'].cumsum(), label='외국인 선물 순매수 누적', color='purple')

        ax2.set_ylabel('외국인 순매수/누적 금액(억)', color='blue')
        ax2.tick_params(axis='y', labelcolor='blue')
        ax2.axhline(0, color='black', linestyle='-', linewidth=2)  # 0원에 굵은 가로줄 추가

        plt.title(f'외국인 선물 순매수와 KOSPI200 지수 ({start} ~ {end})')
        plt.xlabel('Date')
        fig.tight_layout()
        plt.savefig(image_path, dpi=300)
        plt.close()
        return image_path

    
    def get_investor_trade_trends_top_stocks_by_ticker(self, tickers: List[Tuple[str, str]],
                                                  fromdate: str, todate: str, who: str, top: int = 20) -> List[Tuple[str, str, str]]:
        """
        주어진 기간 동안 외국인과 기관의 누적 순매수 금액이 가장 큰 상위 20개 종목을 찾습니다.
        - Args:
            tickers: 종목코드 리스트
            fromdate: 조회시작일자 (YYYYMMDD)
            todate: 조회종료일자 (YYYYMMDD)
            who: 'foreign' 또는 'institution' (외국인 또는 기관)
            top: 상위 몇 개 종목을 반환할지 지정 (기본값: 20)
        - Note:
            PyKRX의 get_market_trading_value_by_date()를 사용하여 조회
            get_market_trading_value_by_date()는 지정된 기간 동안의 일자별로 정렬된 (순매수) 거래량을 얻어옵니다.
            1초 간격으로 호출되어야 한다. (연속해서 호출 시 오류 발생 가능성 있음)
            당일자 최종 매매내역은 오후 6시 이후에 제공됩니다.
            다음은 삼성전자 (005930)의 2021-01-15부터 2021-01-22까지의 거래대금을 얻어옵니다.
              df = stock.get_market_trading_value_by_date("20210115", "20210122", "005930")
              print(df.head()) 의 출력결과는 다음과 같습니다.

                              기관합계     기타법인          개인    외국인합계  전체
              날짜
              2021-01-15 -440769209300  25442287800  661609085600 -246282164100     0
              2021-01-18   42323535000  22682344800   14829121700  -79835001500     0
              2021-01-19   95523053500  -3250422500 -173484213300   81211582300     0
              2021-01-20 -364476214000  22980632900  430115581000  -88619999900     0
              2021-01-21  -60637506300 -27880854000  250285510000 -161767149700     0
        - Returns:
            List[Tuple[str, str, str]]: (종목명, 종목코드, 네이버 증권 URL) 튜플의 리스트
        """
        cumulative_buys = []

        for i, (ticker, name) in enumerate(tickers):
            try:
                # pykrx를 사용하여 기간별 거래대금 조회
                trading_data = stock.get_market_trading_value_by_date(fromdate, todate, ticker)
                if not trading_data.empty:
                    if who == 'foreign':
                        total_net_buy = trading_data['외국인합계'].sum()
                    elif who == 'institution':
                        total_net_buy = trading_data['기관합계'].sum()
                    else:
                        total_net_buy = trading_data['기관합계'].sum() + trading_data['외국인합계'].sum()
                    cumulative_buys.append((name, ticker, total_net_buy))
            except Exception as e:
                print(f"\nError processing {name}({ticker}): {e}\n")
            # 진행 상황 출력
            progress = (i + 1) / len(tickers) * 100
            print(f"\r투자자별 매매동향 분석 중: {progress:.1f}% ({i+1}/{len(tickers)})", end="")
            time.sleep(1) # 서버 부하를 줄이기 위해 1초 대기
        print("\n투자자별 매매동향 분석 완료.\n")

        # 누적 순매수 금액 기준으로 내림차순 정렬
        cumulative_buys.sort(key=lambda x: x[2], reverse=True)

        # 상위 종목의 (종목명, URL) 리스트 생성
        top_stocks = []
        for name, ticker, _ in cumulative_buys[:top]: # _는 누적순매수 금액
            url = self._get_naver_finance_url(ticker)
            top_stocks.append((name, ticker, url))

        return top_stocks


    def get_foreign_net_buy_last_5days(self) -> str:
        """
        최근 5일간 KOSPI와 KOSDAQ의 외국인 순매수 금액을 조회하여 문자열로 반환합니다.
        LS증권 OpenAPI(t1664)를 사용합니다.
        Returns:
            str: KOSPI와 KOSDAQ의 최근 5일간 외국인 순매수 금액을 포함한 문자열
        """

        message = "📈 최근 5일 외국인 순매수 동향 (단위: 백만원)\n"
        for market in ["kospi", "kosdaq"]:
            market_name = "KOSPI" if market == "kospi" else "KOSDAQ"
            message += f"\n[{market_name}]\n"
            try:
                # LS증권 OpenAPI를 통해 투자자별 매매 동향 조회
                # get_investor_trade_trends(market, qty_amnt, time_day, cnt)
                # market: "kospi", "kosdaq"
                # qty_amnt: "amnt" (금액)
                # time_day: "day" (일별)
                # cnt: 5 (조회 건수)
                trends = self.ls_openapi.get_investor_trade_trends(market, "amnt", "day", 5)
                if not trends:
                    message += "  데이터를 가져올 수 없습니다.\n"
                    continue
                for date, data in sorted(trends.items()):
                    net_buy = data.get('foreign_net_buy', 0)
                    message += f"  - {date}: {net_buy:,.0f}백만원\n"
            except Exception as e:
                message += f"  데이터 조회 중 오류 발생: {e}\n"
        return message


    def calculate_roce_for_stocks(self, tickers: List[Tuple[str, str]]) -> str:
        """
        종목 리스트의 ROCE(Return on Capital Employed)를 계산하고 CSV 파일로 저장
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
        Returns:
            str: 생성된 CSV 파일 경로
        """
        roce_data = [('종목명', '종목코드', 'ROCE-22', 'ROCE-23', 'ROCE-24')]

        for i, (ticker, name) in enumerate(tickers):
            print(f"\r진행 상황: {i+1}/{len(tickers)} - {name}({ticker})", end="")

            try:
                roce_values = self._get_roce_from_fnguide(ticker)
                if roce_values:
                    roce_data.append((name, ticker, roce_values[0], roce_values[1], roce_values[2]))
                else:
                    roce_data.append((name, ticker, 'N/A', 'N/A', 'N/A'))

                # FnGuide 서버에 과부하를 주지 않기 위해 딜레이
                time.sleep(1)

            except Exception as e:
                print(f"\n오류 발생: {name}({ticker}) - {str(e)}")
                roce_data.append((name, ticker, 'N/A', 'N/A', 'N/A'))

        print()  # 줄바꿈

        # CSV 파일로 저장
        csv_filename = f"roce_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        with open(csv_filename, 'w', encoding='utf-8-sig') as f:
            for row in roce_data:
                f.write(','.join(map(str, row)) + '\n')

        print(f"ROCE 데이터가 {csv_filename} 파일로 저장되었습니다.")
        return csv_filename


    def save_trend_stock_candidates_to_csv(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]):
        """
        여러 트렌드 분석을 통해 나온 종목들을 CSV 파일로 저장합니다.
        이 종목들은 트레이딩할 때 사용된다. 종목 후보 리스트를 저장하는 용도이다.
        새로운 종목이 발견되면 기존 리스트에 추가를 한다.
            - 주봉 이평선 정배열 종목
            - 외국인과 기관의 3일 연속 순매수 종목
            - 52주 신고가 종목
            - 고거래량 종목
            - TODO: 더 없는지 검토할 것
        """

        all_tickers = kospi_tickers + kosdaq_tickers
        filename = "screener/trend_stock_candidate.csv"

        # 1. 기존 후보 종목 리스트를 읽어온다.
        try:
            candidate_df = pd.read_csv(filename, dtype={'ticker': str})
            candidate_stocks = set(map(tuple, candidate_df.to_records(index=False)))
        except FileNotFoundError:
            candidate_stocks = set()

        print("주봉 이평선 정배열 종목 분석 중...\n")
        bullish_alignment_stocks = self.find_weekly_bullish_alignment(all_tickers)
        for ticker, name, _, _ in bullish_alignment_stocks:
            candidate_stocks.add((ticker, name))
        print("주봉 이평선 정배열 종목 분석 완료.\n")

        print("외국인과 기관의 3일 연속 순매수 종목 분석 중...\n")
        strong_buy_list = self.find_foreign_institution_buy_trend(all_tickers)
        for ticker, name, _ in strong_buy_list:
            candidate_stocks.add((ticker, name))
        print("외국인/기관 순매수 종목 분석 완료.\n")

        print("오늘 52주 신고가 종목 분석 중...\n")
        high_52_week_stocks = self.find_52_week_high_stocks(all_tickers)
        for ticker, name, _ in high_52_week_stocks:
            candidate_stocks.add((ticker, name))
        print("오늘 52주 신고가 종목 분석 완료.\n")

        print("고거래량 종목 분석 중...\n")
        high_volume_stocks = self.high_volume_today_stocks(all_tickers)
        for ticker, name, _ in high_volume_stocks:
            candidate_stocks.add((ticker, name))
        print("고거래량 종목 분석 완료.\n")

        # 2. 새로운 후보 종목 리스트를 DataFrame으로 변환 후 CSV로 저장
        df = pd.DataFrame(list(candidate_stocks), columns=['ticker', 'name'])
        df.sort_values(by=['ticker'], inplace=True)
        df.to_csv(filename, index=False, encoding='utf-8-sig')

        print(f"총 {len(candidate_stocks)}개의 후보 종목을 {filename} 파일에 저장했습니다.\n")
        return filename


    def monitor_stock_conditions(self) -> List[Tuple[str, str, str]]:
        """
        종목의 조건을 모니터링하고 조건이 만족되면 종목명과 naver 증권 링크를 리스트에 저장하고 반환한다.
        - monitor_stock_conditions.csv 파일에서 종목명과 조건을 읽어온다.
            . screener/monitor_stock_conditions.csv
        - monitor_stock_conditions.csv는 '종목코드,종목명,조건1,조건2,조건3,조건4' 로 구성되어 있다.
        - 종목이 조건을 모두 만족하면 텔레그램으로 메시지를 보낸다.
            . 조건을 만족하는 종목명, naver 증권 링크를 리스트에 저장하고 한번에 메시지를 보낸다.
        - 조건은 최소 한 개에서 최대 네 개까지 주어진다.
        - 조건에서 부등호를 파싱해야 한다.
        - 조건에서 D_5MA, D_10MA,D_20MA, D_60MA 는 일봉 5일, 10일, 20일, 60일 이평선이다.
        - 조건에서 W_5MA, W_10MA,W_20MA, W_60MA 는 주봉 5주, 10주, 20주, 60주 이평선이다.
        - 조건에서 price는 현재 가격이다.
        - 예를들어, 조건은 다음과 같은 형태로 주어진다.
            - price < 10000 : 종목의 현재가가 10000원 미만인 경우
            - price > 10000 : 종목의 현재가가 10000원 초과인 경우
            - price > D_20MA : 종목의 현재가가 일봉 20일 이평선 위에 있는 경우
            - price < D_20MA : 종목의 현재가가 주봉 20일 이평선 아래에 있는 경우
            - price > W_60MA : 종목의 현재가가 일봉 60일 이평선 위에 있는 경우
            - price < W_60MA : 종목의 현재가가 주봉 60일 이평선 아래에 있는 경우
            - D_5MA > D_20MA : 종목의 일봉 5일 이평선이 일봉 20일 이평선 위에 있는 경우
            - D_5MA < D_20MA : 종목의 일봉 5일 이평선이 일봉 20일 이평선 아래에 있는 경우
            - W_5MA > W_60MA : 종목의 주봉 5일 이평선이 주봉 60일 이평선 위에 있는 경우
            - W_5MA < W_60MA : 종목의 주봉 5일 이평선이 주봉 60일 이평선 위에 있는 경우
        - TODO
            . 코멘트 컬럼을 추가해서 조건을 만족하는 이유를 추가 한다. (종목코드,종목명,코멘트,조건1,조건2,조건3,조건4)
            . 조건에 스토캐스틱, MACD, RSI 등의 지표도 추가 한다.
        """
        csv_file_path = "screener/monitor_stock_conditions.csv"
        if not os.path.exists(csv_file_path):
            print(f"파일이 존재하지 않습니다: {csv_file_path}")
            return []

        matching_stocks = []
        tickers_to_monitor = []
        conditions_map = {}

        try:
            with open(csv_file_path, 'r', encoding='utf-8-sig') as file:
                csv_reader = csv.DictReader(file)
                for row in csv_reader:
                    ticker = (row.get('ticker', '') or '').strip()
                    name = (row.get('name', '') or '').strip()

                    if not ticker or not name:
                        continue

                    tickers_to_monitor.append((ticker, name))

                    conditions = []
                    for i in range(1, 5):
                        condition_key = f'condition{i}'
                        if condition_key in row and row[condition_key]:
                            condition_value = row[condition_key]
                            if condition_value is not None:
                                if not isinstance(condition_value, str):
                                    condition_value = str(condition_value)
                                condition_value = condition_value.strip()
                                if condition_value:
                                    if ',' in condition_value:
                                        split_conditions = [cond.strip() for cond in condition_value.split(',')]
                                        conditions.extend([cond for cond in split_conditions if cond])
                                    else:
                                        conditions.append(condition_value)
                    conditions_map[ticker] = conditions
        except Exception as e:
            print(f"CSV 파일 읽기 오류: {str(e)}")
            return []

        if not tickers_to_monitor:
            return []

        # 모든 종목의 데이터를 한번에 가져오기
        db = StockDB()
        end_date = datetime.now().date()
        # 모든 종목의 첫 날짜를 조회해서 가장 오래된 날짜를 start_date로 설정
        first_dates = [db.get_stock_first_date(ticker) for ticker, _ in tickers_to_monitor]
        start_date = min(d for d in first_dates if d is not None).strftime("%Y%m%d")

        all_stock_data = db.get_stock_data([ticker for ticker, _ in tickers_to_monitor], start_date, end_date.strftime("%Y%m%d"))
        db.close()

        if not all_stock_data:
            print("DB에서 주식 데이터를 가져올 수 없습니다.")
            return []

        data_df = self._convert_db_to_df(all_stock_data)

        for ticker, name in tickers_to_monitor:
            print(f"\n{name}({ticker}) 조건 확인 중...")
            conditions = conditions_map.get(ticker, [])
            if not conditions:
                print(f"  - {name}: 조건이 없습니다.")
                continue

            try:
                ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()

                if len(ticker_daily_data) < 60:
                    print(f"  - {name}: 데이터가 부족합니다. ({len(ticker_daily_data)}일)")
                    continue

                # 현재 데이터를 추가하여 최신 상태로 업데이트
                ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
                if ticker_daily_data is None:
                    print(f"  - {name}: 현재 데이터 업데이트 실패")
                    continue

                current_price = ticker_daily_data['close'].iloc[-1]
                quant = QuantStrategy(ticker, name, ticker_daily_data)

                all_conditions_met = True
                for condition in conditions:
                    if not self._check_condition(condition, current_price, quant):
                        all_conditions_met = False
                        print(f"  - 조건 불만족: {condition}")
                        break
                    else:
                        print(f"  - 조건 만족: {condition}")

                if all_conditions_met:
                    naver_url = self._get_naver_finance_url(ticker)
                    matching_stocks.append((ticker, name, naver_url))
                    print(f"  ✅ {name}: 모든 조건 만족!")

            except Exception as e:
                print(f"  - {name}: 데이터 처리 중 오류 발생 - {str(e)}")
                continue

            time.sleep(0.5)

        return matching_stocks

    def _get_top_stocks_investor_trend_message(self, tickers: List[Tuple[str, str]],
                                          start_date: str, end_date: str,
                                          who: str, market_title: str, top: int = 20) -> str:
        """지정된 기간 동안 투자자(외국인/기관)별 누적 순매수 상위 10개 종목을 찾아 포맷된 메시지를 반환합니다."""
        message = f"\n[{market_title}]\n"
        top_stocks = self.get_investor_trade_trends_top_stocks_by_ticker(tickers, start_date, end_date, who, top)
        if top_stocks:
            for i, (name, ticker, url) in enumerate(top_stocks):
                message += f"{ticker} {name} {url}\n"
        else:
            message += "  - 해당 종목 없음\n"
        return message

    def _check_condition(self, condition: str, current_price: float, quant: QuantStrategy) -> bool:
        """
        개별 조건을 검사하는 헬퍼 함수
        """
        condition = condition.strip()

        # 부등호 파싱
        if ' > ' in condition:
            operator = '>'
            left, right = condition.split(' > ')
        elif ' < ' in condition:
            operator = '<'
            left, right = condition.split(' < ')
        elif ' >= ' in condition:
            operator = '>='
            left, right = condition.split(' >= ')
        elif ' <= ' in condition:
            operator = '<='
            left, right = condition.split(' <= ')
        else:
            print(f"지원하지 않는 조건 형식: {condition}")
            return False

        left = left.strip()
        right = right.strip()

        # 좌변 값 계산
        left_value = self._get_condition_value(left, current_price, quant)
        if left_value is None:
            return False

        # 우변 값 계산
        right_value = self._get_condition_value(right, current_price, quant)
        if right_value is None:
            return False

        # 조건 평가
        if operator == '>':
            return left_value > right_value
        elif operator == '<':
            return left_value < right_value
        elif operator == '>=':
            return left_value >= right_value
        elif operator == '<=':
            return left_value <= right_value

        return False

    def _get_condition_value(self, value_str: str, current_price: float, quant: QuantStrategy) -> float:
        """
        조건 문자열을 실제 값으로 변환하는 헬퍼 함수
        """
        value_str = value_str.strip()

        # 현재 가격
        if value_str == 'price':
            return current_price

        # 일봉 이평선
        elif value_str == 'D_5MA':
            return quant.daily_data['close'].rolling(window=5).mean().iloc[-1]
        elif value_str == 'D_10MA':
            return quant.daily_data['close'].rolling(window=10).mean().iloc[-1]
        elif value_str == 'D_20MA':
            return quant.daily_data['close'].rolling(window=20).mean().iloc[-1]
        elif value_str == 'D_60MA':
            return quant.daily_data['close'].rolling(window=60).mean().iloc[-1]

        # 주봉 이평선
        elif value_str == 'W_5MA':
            if hasattr(quant, 'weekly_data') and 'w_5_ma' in quant.weekly_data.columns:
                return quant.weekly_data['w_5_ma'].iloc[-1]
            return None
        elif value_str == 'W_10MA':
            if hasattr(quant, 'weekly_data') and 'w_10_ma' in quant.weekly_data.columns:
                return quant.weekly_data['w_10_ma'].iloc[-1]
            return None
        elif value_str == 'W_20MA':
            if hasattr(quant, 'weekly_data') and 'w_20_ma' in quant.weekly_data.columns:
                return quant.weekly_data['w_20_ma'].iloc[-1]
            return None
        elif value_str == 'W_60MA':
            if hasattr(quant, 'weekly_data') and 'w_60_ma' in quant.weekly_data.columns:
                return quant.weekly_data['w_60_ma'].iloc[-1]
            return None

        # 숫자 값
        else:
            try:
                return float(value_str)
            except ValueError:
                print(f"알 수 없는 값: {value_str}")
                return None


    async def display_market_trend_menu(self,
                                        kospi_tickers: List[Tuple[str, str]],
                                        kosdaq_tickers: List[Tuple[str, str]],
                                        send_message_func: Callable[[str], asyncio.Future],
                                        send_image_func: Callable[[str], asyncio.Future]):
        while True:
            print("\n시장 추세 확인 옵션:")
            print("1. KOSPI/KOSDAQ 시장 추세")
            print("2. 외국인 선물/현물 순매수")
            print("4. 오늘의 고거래량 종목")
            print("5. ROCE 계산")
            print("6. 주봉 이평선 정배열 종목")
            print("7. 52주 최저가 반등 종목")
            print("8. 외국인과 기관의 3일 연속 순매수 종목")
            print("9. KOSPI: 52주 최저가에서 30% 이상 반등 종목")
            print("10. 오늘 52주 신고가 종목")
            print("11. 시장 신용융자 추이")
            print("12. 종목 조건 모니터링")
            print("13. 6개월 평균 가격보다 낮은 종목 수와 KOSPI200 지수 확인")
            print("14. 주요 산업 ETF 수익률 분석")
            print("15. 최근 5일 외국인 순매수")
            print("16. 외국인 누적 순매수 상위 10")
            print("17. KOSPI200 시총 하위 30 수익률")
            print("a. 모두 확인하기")
            print("b. 종목 후보 리스트 CSV 저장")
            print("q. 종료")
            option = input("옵션 숫자를 입력하세요: ").strip()

            all_tickers = kospi_tickers + kosdaq_tickers

            if option == '1':
                await send_image_func(self.market_index_pbr_trend("KOSPI"))
                await send_image_func(self.market_index_pbr_trend("KOSDAQ"))
                print("KOSPI/KOSDAQ 시장 추세 확인 완료\n")
            elif option == '2':
                await send_image_func(self.foreign_net_buying_amount())
                await send_image_func(self.future_index_trend())
                print("외국인 선현물 순매수 확인 완료\n")
            elif option == '4':
                tele_msg = "🚀 오늘의 고거래량 종목 🚀\n"
                tele_msg += self._get_high_volume_stocks_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_high_volume_stocks_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("고거래량 종목 확인 완료")
            elif option == '5': # TODO
                csv_file = self.calculate_roce_for_stocks(all_tickers)
                print(f"ROCE 데이터가 {csv_file}에 저장되었습니다.\n")
            elif option == '6':
                tele_msg = "📈 주봉 이평선 정배열 종목 📈\n"
                tele_msg += self._get_weekly_bullish_alignment_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_weekly_bullish_alignment_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("주봉 이평선 정배열 종목 확인 완료\n")
            elif option == '8':
                tele_msg = "💰 외국인과 기관의 3일 연속 순매수 종목 💰\n"
                tele_msg += self._get_foreign_institution_buy_trend_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_foreign_institution_buy_trend_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("외국인과 기관의 3일 연속 순매수 종목 확인 완료\n")
            elif option == '9':
                img = self.plot_rebounding_stocks_and_kospi200(kospi_tickers)
                await send_image_func(img)
                print("KOSPI 종목중에서 52주 최저가에서 30% 이상 반등 종목 수와 KOSPI200 지수 확인 완료\n")
            elif option == '10':
                tele_msg = "💰 오늘 52주 신고가 종목 💰\n"
                tele_msg += self._get_52_week_high_stocks_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_52_week_high_stocks_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("\n오늘 52주 신고가 종목 확인 완료\n")
            elif option == '11':
                await send_image_func(self.market_credit_trend())
                print("\n시장 신용융자 추이 확인 완료\n")
            elif option == '12':
                print("종목 조건 모니터링을 시작합니다.\n")
                matching_stocks = self.monitor_stock_conditions()
                if matching_stocks:
                    tele_msg = "🎯 조건을 만족하는 종목 🎯\n"
                    for ticker, name, url in matching_stocks:
                        tele_msg += f"{name}({ticker}) {url}\n"
                    await send_message_func(tele_msg)
                    print(f"조건을 만족하는 {len(matching_stocks)}개 종목을 텔레그램으로 전송했습니다.\n")
                else:
                    print("조건을 만족하는 종목이 없습니다.\n")
                    await send_message_func("🎯 조건을 만족하는 종목이 없습니다.\n")
            elif option == '13':
                months = 3
                img = self.plot_stocks_price_under_n_month_average(kospi_tickers, months=months)
                await send_image_func(img)
                print(f"KOSPI200 종목중에서 {months}개월 평균 가격보다 낮은 종목 수와 KOSPI200 지수 확인 완료\n")
            elif option == '14':
                print("주요 산업 ETF 수익률 분석을 시작합니다...\n")
                img = self.analyze_etf_profit_trend()
                if img:
                    await send_image_func(img)
                    print("ETF 수익률 분석 완료.\n")
                else:
                    print("ETF 수익률 분석 실패.\n")
            elif option == '15':
                message = self.get_foreign_net_buy_last_5days()
                await send_message_func(message)
                print("최근 5일 외국인 순매수 동향 확인 완료\n")
            elif option == '16':
                print("최근 외국인 누적 순매수 상위 종목 분석 중...\n")
                end_date_dt = datetime.now()
                start_date_dt = end_date_dt - timedelta(days=10)
                start_date, end_date = start_date_dt.strftime("%Y%m%d"), end_date_dt.strftime("%Y%m%d")
                tele_msg = f"💰 외국인 누적 순매수 상위 종목 ({start_date[4:]}~{end_date[4:]})\n"
                tele_msg += self._get_top_stocks_investor_trend_message(kospi_tickers, start_date, end_date, 'foreign', 'KOSPI')
                tele_msg += self._get_top_stocks_investor_trend_message(kosdaq_tickers, start_date, end_date, 'foreign', 'KOSDAQ')
                await send_message_func(tele_msg)
                print("외국인 누적 순매수 상위 종목 확인 완료.\n")
            elif option == '17':
                print("KOSPI200/KOSDAQ150 시총 하위 종목 수익률 분석을 시작합니다.\n")
                img = self.analyze_marketcap_bottom30_profit_trend(kospi_tickers, "KOSPI200")
                if img:
                    await send_image_func(img)
                    print("\rKOSPI200 시총 하위 30 수익률 분석 완료.\n")
                img = self.analyze_marketcap_bottom30_profit_trend(kosdaq_tickers, "KOSDAQ150")
                if img:
                    await send_image_func(img)
                    print("\rKOSDAQ150 시총 하위 30 수익률 분석 완료.\n")
            elif option == 'b':
                csv_file = self.save_trend_stock_candidates_to_csv(kospi_tickers, kosdaq_tickers)
                print(f"종목 후보 리스트가 {csv_file}에 저장되었습니다.\n")
            elif option == 'a':
                await self.check_all_market_trends(kospi_tickers, kosdaq_tickers, send_image_func, send_message_func)
                print("모든 시장 추세 확인 완료.\n")

            elif option == 'q':
                print("시장 추세 확인 종료.\n")
                break
            else:
                print("잘못된 입력입니다. 다시 시도하세요.\n")

    async def check_all_market_trends(self,
                                     kospi_tickers: List[Tuple[str, str]],
                                     kosdaq_tickers: List[Tuple[str, str]],
                                     send_image_func: Callable[[str], asyncio.Future],
                                     send_message_func: Callable[[str], asyncio.Future]):
        await send_image_func(self.market_index_pbr_trend("KOSPI"))
        print("KOSPI 시장 추세 확인 완료.\n")

        await send_image_func(self.market_index_pbr_trend("KOSDAQ"))
        print("KOSDAQ 시장 추세 확인 완료.\n")

        await send_image_func(self.foreign_net_buying_amount())
        print("외국인 현물 순매수 확인 완료.\n")

        await send_image_func(self.future_index_trend())
        print("외국인 선물 순매수 확인 완료\n")

        tele_msg = "🚀 오늘의 고거래량 종목 🚀\n"
        tele_msg += self._get_high_volume_stocks_message(kospi_tickers, "KOSPI")
        tele_msg += "\n"
        tele_msg += self._get_high_volume_stocks_message(kosdaq_tickers, "KOSDAQ")
        await send_message_func(tele_msg)
        await asyncio.sleep(1)
        print("고거래량 종목 확인 완료.\n")

        img = self.plot_rebounding_stocks_and_kospi200(kospi_tickers)
        await send_image_func(img)
        await asyncio.sleep(1)
        print("\nKOSPI 종목중에서 52주 최저가에서 30% 이상 반등 종목 수와 KOSPI200 지수 확인 완료\n")

        tele_msg = "📈 주봉 이평선 정배열 종목 📈\n"
        tele_msg += self._get_weekly_bullish_alignment_message(kospi_tickers, "KOSPI")
        tele_msg += "\n"
        tele_msg += self._get_weekly_bullish_alignment_message(kosdaq_tickers, "KOSDAQ")
        await send_message_func(tele_msg)
        await asyncio.sleep(1)
        print("\n주봉 이평선 정배열 종목 확인 완료")

        tele_msg = "💰 오늘 52주 신고가 종목 💰\n"
        tele_msg += self._get_52_week_high_stocks_message(kospi_tickers, "KOSPI")
        tele_msg += "\n"
        tele_msg += self._get_52_week_high_stocks_message(kosdaq_tickers, "KOSDAQ")
        await send_message_func(tele_msg)
        await asyncio.sleep(1)
        print("오늘 52주 신고가 종목 확인 완료.\n")

        tele_msg = "💰 시장 신용융자 추이 💰\n"
        await send_image_func(self.market_credit_trend())
        await asyncio.sleep(1)
        print("시장 신용융자 추이 확인 완료.\n")

        tele_msg = "💰 외국인과 기관의 3일 연속 순매수 종목 💰\n"
        tele_msg += self._get_foreign_institution_buy_trend_message(kospi_tickers, "KOSPI")
        tele_msg += "\n"
        tele_msg += self._get_foreign_institution_buy_trend_message(kosdaq_tickers, "KOSDAQ")
        await send_message_func(tele_msg)
        await asyncio.sleep(1)
        print("외국인과 기관의 3일 연속 순매수 종목 확인 완료.\n")

        months = 3
        img = self.plot_stocks_price_under_n_month_average(kospi_tickers, months=months)
        await send_image_func(img)
        await asyncio.sleep(1)
        print("KOSPI200 종목중에서 {months}개월 평균 가격보다 낮은 종목 수와 KOSPI200 지수 확인 완료.\n")

        print("주요 산업 ETF 수익률 분석을 시작합니다.\n")
        etf_img = self.analyze_etf_profit_trend()
        if etf_img:
            await send_image_func(etf_img)
            await asyncio.sleep(1)
            print("ETF 수익률 분석 완료\n")

        print("최근 외국인 누적 순매수 상위 종목 분석 중...\n")
        end_date_dt = datetime.now()
        start_date_dt = end_date_dt - timedelta(days=10)
        start_date, end_date = start_date_dt.strftime("%Y%m%d"), end_date_dt.strftime("%Y%m%d")
        tele_msg = f"💰 외국인 누적 순매수 상위 종목 ({start_date[4:]}~{end_date[4:]})\n"
        tele_msg += self._get_top_stocks_investor_trend_message(kospi_tickers, start_date, end_date, 'foreign', 'KOSPI')
        tele_msg += self._get_top_stocks_investor_trend_message(kosdaq_tickers, start_date, end_date, 'foreign', 'KOSDAQ')
        await send_message_func(tele_msg)
        print("외국인 누적 순매수 상위 종목 확인 완료\n")

        print("KOSPI200 시총 하위 종목 수익률 분석을 시작합니다.\n")
        bottom30_img = self.analyze_marketcap_bottom30_profit_trend(kospi_tickers, "KOSPI200")
        if bottom30_img:
            await send_image_func(bottom30_img)
            print("KOSPI200 시총 하위 30 수익률 분석 완료.\n")

        print("KOSDAQ150 시총 하위 종목 수익률 분석을 시작합니다.\n")
        bottom30_img = self.analyze_marketcap_bottom30_profit_trend(kosdaq_tickers, "KOSDAQ150")
        if bottom30_img:
            await send_image_func(bottom30_img)
            print("KOSDAQ150 시총 하위 30 수익률 분석 완료.\n")


    def _plot_profit_trend_table(self, stock_list: List[Tuple[str, str]], data_df: pd.DataFrame, image_path: str, table_title: str):
        """
        주어진 종목 리스트와 데이터프레임을 사용하여 기간별 수익률을 테이블 이미지로 생성합니다.

        Args:
            stock_list (List[Tuple[str, str]]): (종목명, 종목코드) 튜플의 리스트
            data_df (pd.DataFrame): 종목들의 시세 데이터가 포함된 데이터프레임
            image_path (str): 생성된 이미지를 저장할 경로
            table_title (str): 테이블 상단에 표시될 제목
        """
        # 기간별 계산 (거래일 기준)
        periods = {
            '1D': 1, '1W': 5, '1M': 20, '3M': 60, '6M': 120, '9M': 180, '1Y': 240
        }
        results = []  # 수익률 데이터 수집

        for i, (stock_name, stock_code) in enumerate(stock_list):
            # 현재가를 조회
            time.sleep(0.3)
            current_stock_data = self.ls_openapi.get_current_stock_data(stock_code)
            if not current_stock_data or 'price' not in current_stock_data:
                print(f"Warning: {stock_name}({stock_code}) 현재 주가 정보를 가져올 수 없습니다.")
                continue
            current_price = current_stock_data['price']

            # 종목별 데이터 필터링
            stock_df = data_df[data_df['ticker'] == stock_code]

            # 각 기간별 수익률 계산
            stock_display_name = f"{stock_name} ({stock_code})"
            row_data = [stock_display_name]

            for _, days_ago in periods.items():
                if len(stock_df) >= days_ago:
                    past_price = stock_df['close'].iloc[-days_ago]
                    return_rate = ((current_price - past_price) / past_price) * 100
                    row_data.append(f"{return_rate:.1f}%")
                else:
                    row_data.append("N/A")
            results.append(row_data)
            progress = (i + 1) / len(stock_list) * 100
            print(f"\r진행 상황: {progress:.1f}%", end="")

        # 테이블 이미지 생성
        today_date = datetime.now()
        if today_date.weekday() >= 5:  # 주말이면 금요일로
            today_date -= timedelta(days=today_date.weekday() - 4)
        analysis_time = today_date.strftime('%Y-%m-%d')

        unique_dates = sorted(data_df.index.unique())
        period_labels = []
        for period_name, days_ago in periods.items():
            if len(unique_dates) >= days_ago:
                past_date = unique_dates[-days_ago].strftime('%Y-%m-%d')
                period_labels.append(f'{period_name}\n({past_date})')
            else:
                period_labels.append(f'{period_name}\n(N/A)')

        headers = [f'{table_title}\n({analysis_time})'] + period_labels

        height_per_row = 0.22 # 행의 높이

        # 테이블 그리기
        _, ax = plt.subplots(figsize=(12, len(results) * height_per_row + 2))
        ax.axis('tight')
        ax.axis('off')

        def get_1y_return_value(row):
            try:
                return_str = row[-1]
                return float(return_str.replace('%', '')) if return_str != 'N/A' else -999999
            except (ValueError, IndexError):
                return -999999

        sorted_data = sorted(results, key=get_1y_return_value, reverse=True)

        table_data = [headers] + sorted_data
        header_color = '#4472C4'
        row_colors = ['#F2F2F2', '#FFFFFF']
        col_widths = [0.38] + [0.115] * len(periods)

        table = ax.table(cellText=table_data, cellLoc='center', loc='center', colWidths=col_widths)

        for i in range(len(table_data)):
            table[(i, 0)].set_text_props(ha='left')

        for i in range(len(headers)):
            table[(0, i)].set_facecolor(header_color)
            table[(0, i)].set_text_props(weight='bold', color='white')
            table[(0, i)].set_height(0.06)

        for row_index in range(1, len(table_data)):
            alternating_row_color = row_colors[(row_index - 1) % 2]
            for column_index in range(len(headers)):
                table_cell = table[(row_index, column_index)]
                table_cell.set_facecolor(alternating_row_color)
                table_cell.set_height(0.04)
                if 1 <= column_index < len(headers) and table_data[row_index][column_index] != 'N/A':
                    try:
                        return_rate_value = float(table_data[row_index][column_index].replace('%', ''))
                        color = 'red' if return_rate_value > 0 else 'blue'
                        table_cell.set_text_props(color=color, weight='bold')
                    except (ValueError, TypeError):
                        pass
        plt.savefig(image_path, dpi=300, bbox_inches='tight', facecolor='white')
        plt.close()

        print(f"\n분석 완료: {len(results)}개 종목")
        print(f"이미지 저장: {image_path}")


    def analyze_etf_profit_trend(self) -> str:
        """
        주요 산업 ETF들의 수익률을 다양한 기간으로 분석하여 테이블 이미지 생성
        etf_profit_trend.csv에서 ETF 목록을 읽어와서 pykrx로 데이터를 수집하고
        matplotlib로 테이블을 그려서 PNG 이미지로 저장

        Returns:
            str: 생성된 이미지 파일 경로
        """

        # 한글 폰트 설정
        self._setup_korean_font()

        csv_path = "screener/etf_profit_trend.csv"
        if not os.path.exists(csv_path):
            print(f"ETF 목록 파일이 없습니다: {csv_path}")
            return None

        # ETF 목록 읽기
        etf_list = []
        try:
            with open(csv_path, 'r', encoding='utf-8-sig') as file:
                reader = csv.DictReader(file)
                for row in reader:
                    etf_name = row.get('종목명', '').strip()
                    etf_code = row.get('종목코드', '').strip()
                    if etf_name and etf_code:
                        etf_list.append((etf_name, etf_code.zfill(6)))  # 6자리로 맞춤
        except FileNotFoundError as e:
            print(f"ETF 목록 파일을 찾을 수 없습니다: {e}")
            return None
        except UnicodeDecodeError as e:
            print(f"ETF 목록 파일 인코딩 오류: {e}")
            return None
        except csv.Error as e:
            print(f"CSV 파일 파싱 오류: {e}")
            return None
        if not etf_list:
            print("ETF 목록이 비어있습니다.")
            return None

        print(f"{len(etf_list)}개 ETF 수익률 분석 중...")

        etf_codes = [etf_code for _, etf_code in etf_list]

        # DB에서 ETF 종목 데이터를 조회하고 DataFrame으로 변환
        db = StockDB()
        db_end_date = datetime.now()
        db_start_date = (db_end_date - timedelta(days=400)).strftime("%Y%m%d") # 2년치 데이터 조회
        stock_data = db.get_stock_data(etf_codes, db_start_date, db_end_date.strftime("%Y%m%d"))
        db.close()

        if not stock_data:
            print("ETF 데이터를 DB에서 가져올 수 없습니다.")
            return None

        data_df = self._convert_db_to_df(stock_data)
        image_path = "etf_profit_trend_analysis.png"
        self._plot_profit_trend_table(etf_list, data_df, image_path, "ETF 기간별 수익률")
        return image_path


    def analyze_marketcap_bottom30_profit_trend(self, tickers: List[Tuple[str, str]], market_type: str) -> str:
        """
        tickers 리스트의 종목 중 시가총액 하위 30개 종목의 기간별 수익률을 테이블로 작성합니다.
        Args:
            tickers (List[Tuple[str, str]]): (종목코드, 종목명) 튜플의 리스트
            market_type (str): "KOSPI200" 또는 "KOSDAQ150" 등 시장 구분용 문자열
        Returns:
            str: 생성된 이미지 파일 경로
        """

        # 한글 폰트 설정
        self._setup_korean_font()

        ticker_list = [ticker for ticker, _ in tickers]

        # DB에서 데이터 조회
        db = StockDB()
        db_end_date = datetime.now()
        db_start_date = (db_end_date - timedelta(days=400)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, db_start_date, db_end_date.strftime("%Y%m%d"))
        db.close()

        if not stock_data:
            print("데이터를 DB에서 가져올 수 없습니다.")
            return None

        data_df = self._convert_db_to_df(stock_data)

        # 가장 최근 날짜의 데이터로 시가총액 정렬
        latest_date = data_df.index.max()
        latest_df = data_df[data_df.index == latest_date]

        # 시가총액(market_cap) 기준으로 내림차순 정렬 후 하위 30개 선택
        bottom_30_df = latest_df.sort_values(by='market_cap', ascending=True).head(30)

        # (종목명, 종목코드) 형태의 리스트 생성
        bottom_30_list = list(zip(bottom_30_df['name'], bottom_30_df['ticker']))

        image_path = ""
        table_title = ""
        if market_type == "KOSDAQ150":
            image_path = "kosdaq150_bottom30_profit_trend.png"
            table_title = "KOSDAQ150 시총 하위 30"
        else:
            image_path = "kospi200_bottom30_profit_trend.png"
            table_title = "KOSPI200 시총 하위 30"
        self._plot_profit_trend_table(bottom_30_list, data_df, image_path, table_title)

        return image_path

    ############################################################################
    # PRIVATE METHODS - 내부에서 호출하는 함수를 여기에서부터 구현
    ############################################################################

    def _get_roce_from_fnguide(self, ticker: str) -> List[float]:
        """
        FnGuide 웹사이트에서 특정 종목의 ROCE 데이터를 스크래핑 (연간 손익계산서/재무상태표 구조 반영)
        Args:
            ticker (str): 종목코드 (예: '005930')
        Returns:
            List[float]: 2022, 2023, 2024년 ROCE 값 리스트
        """
        url = f"https://comp.fnguide.com/SVO2/ASP/SVD_Finance.asp?pGB=1&gicode=A{ticker}&cID=&MenuYn=Y&ReportGB=&NewMenuID=103&stkGb=701"
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        try:
            response = requests.get(url, headers=headers, timeout=10)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')

            # 연간 손익계산서 (영업이익)
            operating_income = []
            sonik_div = soup.find('div', id='divSonikY')
            if sonik_div:
                table = sonik_div.find('table', class_='us_table_ty1 h_fix zigbg_no')
                if table:
                    rows = table.find_all('tr', class_='rwf rowBold')
                    for row in rows:
                        th = row.find('th', class_='l clf')
                        if th and '영업이익' in th.get_text(strip=True):
                            tds = row.find_all('td')
                            for i in range(3):
                                if i < len(tds):
                                    value = self._extract_number(tds[i].get_text(strip=True))
                                    operating_income.append(value)
                            break

            # 연간 재무상태표 (유동자산, 비유동자산, 유동부채)
            current_assets = []
            non_current_assets = []
            current_liabilities = []
            daecha_div = soup.find('div', class_='um_table', id='divDaechaY')
            if daecha_div:
                table = daecha_div.find('table', class_='us_table_ty1 h_fix zigbg_no')
                if table:
                    rows = table.find_all('tr', id='p_grid2_2')
                    for row in rows:
                        th = row.find('th', class_='l clf')
                        if not th:
                            continue
                        th_text = th.get_text(strip=True)
                        tds = row.find_all('td')
                        if '유동자산' in th_text and not current_assets:
                            for i in range(3):
                                if i < len(tds):
                                    value = self._extract_number(tds[i].get_text(strip=True))
                                    current_assets.append(value)
                    rows = table.find_all('tr', id='p_grid2_3')
                    for row in rows:
                        th = row.find('th', class_='l clf')
                        if not th:
                            continue
                        th_text = th.get_text(strip=True)
                        tds = row.find_all('td')
                        if '비유동자산' in th_text and not non_current_assets:
                            for i in range(3):
                                if i < len(tds):
                                    value = self._extract_number(tds[i].get_text(strip=True))
                                    non_current_assets.append(value)
                    rows = table.find_all('tr', id='p_grid2_6')
                    for row in rows:
                        th = row.find('th', class_='l clf')
                        if not th:
                            continue
                        th_text = th.get_text(strip=True)
                        tds = row.find_all('td')
                        if '유동부채' in th_text and not current_liabilities:
                            for i in range(3):
                                if i < len(tds):
                                    value = self._extract_number(tds[i].get_text(strip=True))
                                    current_liabilities.append(value)

            # ROCE 계산
            if (len(operating_income) == 3 and len(current_assets) == 3 and
                len(non_current_assets) == 3 and len(current_liabilities) == 3):
                roce_values = []
                for i in range(3):
                    capital_employed = current_assets[i] + non_current_assets[i] - current_liabilities[i]
                    if capital_employed > 0:
                        roce = (operating_income[i] / capital_employed) * 100
                        roce_values.append(round(roce, 2))
                    else:
                        roce_values.append(0.0)
                return roce_values
            return None
        except Exception as e:
            print(f"\nFnGuide 데이터 가져오기 실패: {ticker} - {str(e)}")
            return None


    def _extract_number(self, text: str) -> float:
        """
        텍스트에서 숫자 추출 (단위: 억원, 백만원 등 처리)
        Args:
            text (str): 숫자가 포함된 텍스트
        Returns:
            float: 추출된 숫자
        """
        if not text or text == '-':
            return 0.0

        # 쉼표 제거
        text = text.replace(',', '')

        # 숫자 추출
        number_match = re.search(r'([-]?\d+\.?\d*)', text)
        if not number_match:
            return 0.0

        number = float(number_match.group(1))

        # 단위 변환
        if '억' in text:
            number *= 100000000  # 억원을 원으로 변환
        elif '백만' in text:
            number *= 1000000    # 백만원을 원으로 변환
        elif '천만' in text:
            number *= 10000000   # 천만원을 원으로 변환

        return number


    def _get_high_volume_stocks_message(self, tickers: List[Tuple[str, str]], market_title: str) -> str:
        """지정된 티커 목록에 대해 고거래량 종목을 찾아 포맷된 메시지를 반환합니다."""
        message = f"[{market_title}]\n"
        high_volume_stocks = self.high_volume_today_stocks(tickers)
        if high_volume_stocks:
            for ticker, name, url in high_volume_stocks:
                message += f"{ticker} {name} {url}\n"
        return message


    def _get_weekly_bullish_alignment_message(self, tickers: List[Tuple[str, str]], market_title: str) -> str:
        message = f"[{market_title}]\n"
        bullish_alignment_stocks = self.find_weekly_bullish_alignment(tickers)
        if bullish_alignment_stocks:
            for ticker, name, url, weeks in bullish_alignment_stocks:
                message += f"{ticker} {name} ({weeks}주 연속) {url}\n"
        return message


    def _get_52_week_high_stocks_message(self, tickers: List[Tuple[str, str]], market_title: str) -> str:
        message = f"[{market_title}]\n"
        high_52_week_stocks = self.find_52_week_high_stocks(tickers)
        if high_52_week_stocks:
            for ticker, name, url in high_52_week_stocks:
                message += f"{ticker} {name} {url}\n"
        return message


    def _get_foreign_institution_buy_trend_message(self, tickers: List[Tuple[str, str]], market_title: str) -> str:
        message = f"[{market_title}]\n"
        strong_buy_list = self.find_foreign_institution_buy_trend(tickers)
        if strong_buy_list:
            for ticker, name, url in strong_buy_list:
                message += f"{ticker} {name} {url}\n"
        return message


    def _get_naver_finance_chart_url(self, ticker) -> str:
        naver_finance_url = "https://finance.naver.com/item/fchart.naver?code="
        return f"{naver_finance_url}{ticker[0:6]}"

    def _get_naver_finance_url(self, ticker) -> str:
        naver_finance_url = "https://finance.naver.com/item/main.naver?code="
        return f"{naver_finance_url}{ticker[0:6]}"

    def _convert_db_to_df(self, stock_data) -> pd.DataFrame:
        columns = ['ticker', 'name', 'date', 'close', 'open', 'high', 'low', 'volume',
                   'diff_volume', 'value', 'diff', 'market_cap', 'foreign_investor_volume',
                   'institution_volume', 'individual_volume', 'sign']
        data_df = pd.DataFrame(stock_data, columns=columns) # 모든 컬럼을 포함하여 DataFrame 생성
        data_df['date'] = pd.to_datetime(data_df['date'], format='%Y%m%d')
        # MultiIndex (date, ticker)를 사용하여 인덱스의 고유성 보장
        data_df.set_index(['date', 'ticker'], inplace=True)
        data_df.sort_index(inplace=True) # 효율적인 슬라이싱을 위해 정렬
        return data_df

    def _update_ticker_daily_data(self, ticker: str, name: str, ticker_daily_data: pd.DataFrame):
        """
        현재 주가 정보를 구하고 ticker_daily_data에 추가/업데이트하는 메서드
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            ticker_daily_data (DataFrame): 기존의 주식 데이터 (date를 인덱스로 가짐)
        Returns:
            DataFrame: 업데이트된 ticker_daily_data
        """
        # 현재의 주가 정보를 구함
        curr_data = self.ls_openapi.get_current_stock_data(ticker)
        # curr_data가 {} 빈 딕셔너리일 경우 None 반환
        if not curr_data:
            return None

        # 현재 날짜를 datetime 객체로 생성 (시간 정보 제거하여 일 단위로 통일)
        current_date = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

        # 새로운 데이터 행을 딕셔너리 형태로 준비
        new_data_dict = {
            'ticker': ticker, # ticker와 name은 컬럼으로 유지
            'name': name,
            'close': curr_data.get('price'),
            'open': curr_data.get('open'),
            'high': curr_data.get('high'),
            'low': curr_data.get('low'),
            'volume': curr_data.get('volume'),
            'value': curr_data.get('value'),
            'diff': curr_data.get('diff'),
            'sign': curr_data.get('sign'),
            'diff_volume': 0, # get_current_stock_data에서 제공되지 않으므로 기본값 설정
            'market_cap': 0,
            'foreign_investor_volume': 0,
            'institution_volume': 0,
            'individual_volume': 0,
        }

        # 현재 날짜의 데이터를 담은 새로운 DataFrame 생성
        new_row_df = pd.DataFrame([new_data_dict], index=[current_date])

        # ticker_daily_data의 인덱스가 datetime인지 확인 및 변환
        if not pd.api.types.is_datetime64_any_dtype(ticker_daily_data.index):
            ticker_daily_data.index = pd.to_datetime(ticker_daily_data.index)

        # 현재 날짜가 이미 인덱스에 존재하면 해당 행을 삭제하여 중복 방지
        if current_date in ticker_daily_data.index:
            ticker_daily_data = ticker_daily_data.drop(current_date)

        # 기존 데이터와 새로운 데이터를 연결하고 날짜 순으로 정렬
        ticker_daily_data = pd.concat([ticker_daily_data, new_row_df])
        ticker_daily_data.sort_index(inplace=True)

        return ticker_daily_data


if __name__ == '__main__':
    # get_investor_trade_trends_by_ticker 함수 테스트를 위한 main 함수
    
    # 1. LSSecurityOpenAPI 및 MarketTrend 클래스 인스턴스 생성
    # ls_security_openapi.py가 sys_trading 폴더에 있으므로 경로 추가
    import sys
    sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
    
    from sys_trading.ls_security_openapi import LSSecurityOpenAPI
    from datetime import datetime, timedelta
    import pandas as pd

    ls_openapi = LSSecurityOpenAPI()
    market_trend = MarketTrend(ls_openapi)

    # 2. 테스트 파라미터 설정 (삼성전자, 최근 10일)
    ticker = "005930"
    todate = datetime.now().strftime("%Y%m%d")
    fromdate = (datetime.now() - timedelta(days=10)).strftime("%Y%m%d")

    print(f"--- 종목별 투자자 매매 동향 테스트 ({ticker}) ---")
    print(f"조회 기간: {fromdate} ~ {todate}\n")

    # 3. 함수 호출
    trade_trends = market_trend.get_investor_trade_trends_by_ticker(
        ticker=ticker, fromdate=fromdate, todate=todate
    )

    # 4. 결과 출력
    if trade_trends:
        df = pd.DataFrame.from_dict(trade_trends, orient='index')
        # 금액을 억원 단위로 변환하여 가독성 향상
        df['institution_net_buy'] = (df['institution_net_buy'] / 100_000_000).round(1)
        df['foreigner_net_buy'] = (df['foreigner_net_buy'] / 100_000_000).round(1)
        df.rename(columns={
            'institution_net_buy': '기관 순매수(억원)',
            'foreigner_net_buy': '외국인 순매수(억원)'
        }, inplace=True)
        print(df)
    else:
        print("데이터를 가져오지 못했습니다.")

    