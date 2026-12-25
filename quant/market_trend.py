import os
import configparser
import csv
import re
import sqlite3
import threading
import time
import asyncio
import requests
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
import matplotlib.dates as mdates
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from bs4 import BeautifulSoup
from typing import List, Tuple, Callable, Dict
from pykrx import stock
from db.stock_db import StockDB
from quant.foreign_flow import FlowDataError, KST, parse_ls_rows
from quant import market_value
from quant.quant_strategy import QuantStrategy
import sys_trading.ls_security_openapi
import yfinance as yf
from pykrx_openapi import KRXOpenAPI


class MarketTrend:
    def __init__(self, ls_openapi: sys_trading.ls_security_openapi.LSSecurityOpenAPI):
        self.ls_openapi = ls_openapi

        # config.ini에서 pykrx-openapi API Key 읽기
        config = configparser.ConfigParser()
        config.read('config.ini', encoding='utf-8')
        krx_api_key = config['pykrx-openapi']['API_KEY']
        self.krx_client = KRXOpenAPI(api_key=krx_api_key)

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


    def find_weekly_bullish_alignment(self, tickers: List[Tuple[str, str]]) -> List[Tuple[str, str, str]]:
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
            progress = (i + 1) / len(tickers) * 100
            # 주봉 데이터가 60주 보다 적다. (데이터 불충분)
            if len(data_df[data_df['ticker'] == ticker]) < 60:
                print(f"\r진행 상황: {progress:.1f}%", end="")
                continue
            # 현재 가격 데이터를 구하고 data_df에 추가
            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()
            updated_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
            time.sleep(0.5) # LS OpenAPI 연속 호출을 막기위한 대기 시간
            if updated_data is None:
                print(f"\r진행 상황: {progress:.1f}%", end="")
                continue
            quant = QuantStrategy(ticker, name, updated_data)
            if quant.is_weekly_bullish_alignment():
                weeks = quant.count_weekly_bullish_alignment_weeks()
                weekly_bullish_stocks.append((ticker, name, self._get_naver_finance_url(ticker), weeks))
            # 진행 상황을 퍼센트 (0% ~ 100%)로 표시
            print(f"\r진행 상황: {progress:.1f}%", end="")
        return weekly_bullish_stocks


    def find_daily_bullish_alignment(self, tickers: List[Tuple[str, str]]) -> List[Tuple[str, str, str]]:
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
        for i, (ticker, name) in enumerate(tickers):
            progress = (i + 1) / len(tickers) * 100
            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()
            updated_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
            time.sleep(0.3) # LS OpenAPI 연속 호출을 막기위한 대기 시간
            if updated_data is None:
                print(f"\r일봉 정배열 분석 진행 상황: {progress:.1f}%", end="")
                continue
            quant = QuantStrategy(ticker, name, updated_data)
            if quant.is_daily_bullish_alignment():
                daily_bullish_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))
            # 진행률
            print(f"\r일봉 정배열 분석 진행 상황: {progress:.1f}%", end="")
        return daily_bullish_stocks


    def evaluate_bullish_alignment(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]) -> str:
        """
        KOSPI 200, KOSDAQ 150 종목을 평가하여 HTML 보고서를 생성하는 함수
        Args:
            kospi_tickers: KOSPI 200 종목 리스트
            kosdaq_tickers: KOSDAQ 150 종목 리스트
        Returns:
            str: 생성된 HTML 파일 경로
        """
        # 1. Fetch Market Index Data (KOSPI & KOSDAQ) for last 6 months (approx 130 days)
        # Using yfinance to get index data
        try:
            print("Fetching Market Index Data...")
            end_date = datetime.now()
            start_date = end_date - timedelta(days=200) # 넉넉히

            # Using yfinance to get index data
            # auto_adjust=False to silence warning and use standard 'Close'.
            # If using 'Adj Close' is preferred for returns, we should change column access, but 'Close' is fine for general trend if splits aren't frequent on index (which they aren't usually).
            kospi_data = yf.download("^KS11", start=start_date.strftime("%Y-%m-%d"), end=end_date.strftime("%Y-%m-%d"), progress=False, auto_adjust=False)
            kosdaq_data = yf.download("^KQ11", start=start_date.strftime("%Y-%m-%d"), end=end_date.strftime("%Y-%m-%d"), progress=False, auto_adjust=False)
            
            # Calculate 6-month return (approx 125 trading days)
            # Check data length
            kospi_return = 0
            if len(kospi_data) >= 125:
                 # .iloc[-125] might return a Series if columns are MultiIndex. Use .iloc[0] on that series to get scalar.
                 start_val = kospi_data['Close'].iloc[-125]
                 end_val = kospi_data['Close'].iloc[-1]
                 if isinstance(start_val, pd.Series): start_val = start_val.iloc[0]
                 if isinstance(end_val, pd.Series): end_val = end_val.iloc[0]
                 
                 kospi_start_price = float(start_val)
                 kospi_end_price = float(end_val)
                 kospi_return = (kospi_end_price - kospi_start_price) / kospi_start_price

            kosdaq_return = 0
            if len(kosdaq_data) >= 125:
                 start_val = kosdaq_data['Close'].iloc[-125]
                 end_val = kosdaq_data['Close'].iloc[-1]
                 if isinstance(start_val, pd.Series): start_val = start_val.iloc[0]
                 if isinstance(end_val, pd.Series): end_val = end_val.iloc[0]

                 kosdaq_start_price = float(start_val)
                 kosdaq_end_price = float(end_val)
                 kosdaq_return = (kosdaq_end_price - kosdaq_start_price) / kosdaq_start_price
        except Exception as e:
            print(f"Error fetching market index data: {e}")
            kospi_return = 0
            kosdaq_return = 0

        print("Analyzing consecutive buy trend for KOSPI tickers...")
        kospi_strong_buy_list = self.find_foreign_institution_buy_trend(kospi_tickers, 3)
        kospi_strong_buy_set = {t[0] for t in kospi_strong_buy_list}

        print("Analyzing consecutive buy trend for KOSDAQ tickers...")
        kosdaq_strong_buy_list = self.find_foreign_institution_buy_trend(kosdaq_tickers, 3)
        kosdaq_strong_buy_set = {t[0] for t in kosdaq_strong_buy_list}

        kospi_results = self._evaluate_ticker_group(kospi_tickers, kospi_return, kospi_strong_buy_set)
        kospi_top_15 = kospi_results[:15]
        kosdaq_results = self._evaluate_ticker_group(kosdaq_tickers, kosdaq_return, kosdaq_strong_buy_set)
        kosdaq_top_15 = kosdaq_results[:15]

        # Generate HTML
        html_content = """
        <html>
        <head>
            <title>Market Bullish Alignment Evaluation</title>
            <style>
                table { border-collapse: collapse; width: 100%; font-family: Arial, sans-serif; margin-bottom: 40px; }
                th, td { border: 1px solid #ddd; padding: 12px; text-align: center; }
                th { background-color: #f2f2f2; font-weight: bold; }
                tr:nth-child(even) { background-color: #f9f9f9; }
                tr:hover { background-color: #f1f1f1; }
                a { text-decoration: none; color: #007bff; font-weight: bold; }
                a:hover { text-decoration: underline; }
                .score-high { color: #d9534f; font-weight: bold; }
                h2 { text-align: center; color: #333; margin-top: 30px; }
                p { text-align: center; color: #666; }
                .section-header { background-color: #333; color: white; padding: 10px; text-align: center; font-size: 1.2em; border-radius: 5px 5px 0 0; }
            </style>
        </head>
        <body>
            <h2>Market Bullish Alignment Evaluation</h2>
            <p>Generated at: """ + datetime.now().strftime("%Y-%m-%d %H:%M:%S") + """</p>
        """
        # KOSPI Table
        html_content += self._generate_html_table("KOSPI 200 Top 15", kospi_top_15)
        # KOSDAQ Table
        html_content += self._generate_html_table("KOSDAQ 150 Top 15", kosdaq_top_15)

        html_content += """
        </body>
        </html>
        """
        
        # Save to file
        date_str = datetime.now().strftime("%Y%m%d")
        os.makedirs("reports", exist_ok=True)
        file_path = os.path.join("reports", f"market_bullish_{date_str}.html")
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_content)
            
        return os.path.abspath(file_path)

    def _generate_html_table(self, title: str, results: List[dict]) -> str:
        table_html = f"""
            <div class='section-header'>{title}</div>
            <table>
                <tr>
                    <th>티커</th>
                    <th>종목명</th>
                    <th>일봉 (1pt)</th>
                    <th>주봉 (2pt)</th>
                    <th>거래량 (2pt)</th>
                    <th>스토캐스틱 (1pt)</th>
                    <th>MACD (2pt)</th>
                    <th>신고가 (1pt)</th>
                    <th>상대수익 (2pt)</th>
                    <th>연속매수 (1pt)</th>
                    <th>Total Score</th>
                </tr>
        """
        for item in results:
            row = f"""
                <tr>
                    <td>{item['ticker']}</td>
                    <td><a href='{item['url']}' target='_blank'>{item['name']}</a></td>
                    <td style='color: {"red" if item['daily_bullish'] == "O" else "black"}'>{item['daily_bullish']}</td>
                    <td style='color: {"red" if item['weekly_bullish'] == "O" else "black"}'>{item['weekly_bullish']}</td>
                    <td style='color: {"red" if item['volume_analysis'] == "O" else "black"}'>{item['volume_analysis']}</td>
                    <td style='color: {"red" if item['stoch_buy'] == "O" else "black"}'>{item['stoch_buy']}</td>
                    <td style='color: {"red" if item['macd_rising'] == "O" else "black"}'>{item['macd_rising']}</td>
                    <td style='color: {"red" if item['high_52w'] == "O" else "black"}'>{item['high_52w']}</td>
                    <td style='color: {"red" if item['relative_strength'] == "O" else "black"}'>{item['relative_strength']}</td>
                    <td style='color: {"red" if item['consecutive_buy'] == "O" else "black"}'>{item['consecutive_buy']}</td>
                    <td class='score-high' style='font-size: 1.2em;'>{item['total_score']}</td>
                </tr>
            """
            table_html += row
        table_html += "</table>"
        return table_html

    def _evaluate_ticker_group(self, tickers: List[Tuple[str, str]], market_return: float, strong_buy_tickers: set) -> List[dict]:
        evaluation_results = []
        
        db = StockDB()
        end_date = datetime.now().date()
        start_date = (end_date - timedelta(days=600)).strftime("%Y%m%d")
        
        # Optimize by fetching all data at once if possible, but keep existing structure for now
        ticker_list = [ticker for ticker, _ in tickers]
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        
        data_df = self._convert_db_to_df(stock_data)
        
        for i, (ticker, name) in enumerate(tickers):
            # Same logic as before
            if len(data_df[data_df['ticker'] == ticker]) < 130: # Need at least 125 days for 6-month return
                continue

            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()
            time.sleep(0.3) # API Rate Limit

            try:
                ticker_daily_data_updated = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
                if ticker_daily_data_updated is not None:
                     ticker_daily_data = ticker_daily_data_updated
                     
                quant = QuantStrategy(ticker, name, ticker_daily_data)
                
                daily_bullish = quant.is_daily_bullish_alignment()
                weekly_bullish = quant.is_weekly_bullish_alignment(weeks=1)
                
                # Volume Analysis
                volume_score = 0
                volume_analysis_str = 'X'
                if len(ticker_daily_data) >= 10:
                    last_5_days_vol = ticker_daily_data['volume'].iloc[-5:].sum()
                    prev_5_days_vol = ticker_daily_data['volume'].iloc[-10:-5].sum()
                    if prev_5_days_vol > 0 and last_5_days_vol >= prev_5_days_vol * 2:
                        volume_score = 2
                        volume_analysis_str = 'O'

                # Stochastic Slow Buy in last 5 days
                stoch_buy = quant.is_stochastic_buy_in_last_5_days()
                stoch_score = 1 if stoch_buy else 0
                
                # MACD Oscillator Rising last 3 days
                macd_rising = quant.is_macd_oscillator_rising_last_3_days()
                macd_score = 2 if macd_rising else 0

                # 52-Week High Check
                high_52w = False
                if len(ticker_daily_data) >= 250:
                    # Check last 250 days (approx 52 weeks)
                    recent_250 = ticker_daily_data['close'].iloc[-250:]
                    current_close = ticker_daily_data['close'].iloc[-1]
                    if current_close >= recent_250.max():
                        high_52w = True
                high_52w_score = 1 if high_52w else 0

                # Relative Strength Check
                # 6M Return (approx 125 trading days)
                relative_score = 0
                relative_str = 'X'
                if len(ticker_daily_data) >= 125:
                    stock_start_price = float(ticker_daily_data['close'].iloc[-125])
                    stock_end_price = float(ticker_daily_data['close'].iloc[-1])
                    stock_return = (stock_end_price - stock_start_price) / stock_start_price
                    
                    if market_return >= 0:
                        # Upward Market Rules
                        if stock_return >= market_return * 1.5:
                            relative_score = 2
                            relative_str = 'O'
                        elif stock_return > market_return:
                            relative_score = 1
                            relative_str = '△' # Triangle for 1pt? Or just 'O'? User said 1 pt. Let's use '△' for intermediate or just score.
                            # User simply asked for points. Let's stick to 'O' if it gets max points? 
                            # User didn't specify symbol. I will use 'O' (2pt) and '△' (1pt) or maybe scores in text.
                            # To be consistent with others (O/X), maybe 'O' for 2pt, '△' for 1pt?
                            # Actually previous logic was binary (0 or max).
                            # Here we have 0, 1, 2.
                            # I'll display the score value (0, 1, 2) instead of O/X for this column?
                            # Or O/X is cleaner. Maybe O=2, △=1, X=0.
                            pass
                    else:
                        # Downward Market Rules
                        if stock_return > market_return:
                             relative_score = 1
                             relative_str = '△'

                    # Let's standardize the string representation
                    if relative_score == 2:
                        relative_str = 'O' # Strong Outperformance
                    elif relative_score == 1:
                        relative_str = '△' # Moderate Outperformance
                    else:
                        relative_str = 'X'

                consecutive_buy = ticker in strong_buy_tickers
                consecutive_buy_score = 1 if consecutive_buy else 0

                daily_score = 1 if daily_bullish else 0
                weekly_score = 2 if weekly_bullish else 0
                total_score = (
                    daily_score +
                    weekly_score +
                    volume_score +
                    stoch_score +
                    macd_score +
                    high_52w_score +
                    relative_score +
                    consecutive_buy_score)
                
                evaluation_results.append({
                    'ticker': ticker,
                    'name': name,
                    'daily_bullish': 'O' if daily_bullish else 'X',
                    'weekly_bullish': 'O' if weekly_bullish else 'X',
                    'volume_analysis': volume_analysis_str,
                    'stoch_buy': 'O' if stoch_buy else 'X',
                    'macd_rising': 'O' if macd_rising else 'X',
                    'high_52w': 'O' if high_52w else 'X',
                    'relative_strength': relative_str,
                    'consecutive_buy': 'O' if consecutive_buy else 'X',
                    'total_score': total_score,
                    'url': self._get_naver_finance_url(ticker)
                })
                
            except Exception as e:
                print(f"Error evaluating {ticker} {name}: {e}")
                continue

            progress = (i + 1) / len(tickers) * 100
            print(f"\rEvaluation Progress: {progress:.1f}%", end="")
            
        # Sort by Total Score Descending
        evaluation_results.sort(key=lambda x: x['total_score'], reverse=True)
        return evaluation_results


    def stock_up_down_count(self, tickers, market: str) -> str:
        """
        tickers 종목들의 상승한 종목의 수를 하락한 종목의 수로 나누고 곱하기 100을 한다.
        100보다 크다면 상승장, 100보다 작다면 하락장이다.
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
            market (str): market type (KOSPI, KOSDAQ)
        Returns:
            image (str): 이미지 파일 경로
        """
        image_path = "stock_up_down_ratio.png"
        ticker_list = []
        for (ticker, _) in tickers:
            ticker_list.append(ticker)

        return image_path


    def market_index_pbr_trend(self, market_type: str) -> str:
        """
        코스피 또는 코스닥의 PBR 추이를 PNG로 저장하고 파일 경로를 반환하는 함수 (PyKRX 사용)
        Args:
            market_type (str): merket type (KOSPI, KOSPI200, KOSDAQ, KOSDAQ150)
        Returns:
            str: 이미지 파일 경로
        """
        image_path = "market_index_pbr_trend.png"
        # TODO : 구현 필요
        return image_path


    def rs_trend(self, kospi_tickers, kosdaq_tickers):
        """
        상대강도(RS)를 계산하고 csv 파일로 저장
            KOSPI, KOSDAQ 종목별로 상대강도를 계산.
            1개월, 3개월, 6개월, 1년 상대강도 추세를 계산.
            csv 파일 컬럼은 종목명, 1개월, 3개월, 6개월, 1년 상대강도.
        Args:
            kospi_tickers (List[Tuple[str, str]]): KOSPI 종목코드와 종목명 리스트
            kosdaq_tickers (List[Tuple[str, str]]): KOSDAQ 종목코드와 종목명 리스트
        """
        # TODO : 구현 필요

    def find_top_profit_stocks(self, tickers: List[Tuple[str, str]], begin_year: int, end_year: int) -> Dict[int, List[Dict]]:
        """
        연도별 최고 수익률 종목 데이터 조회:
            각 연도별로 최고 수익률을 기록한 종목 15개의 데이터를 반환
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
            begin_year (int): 시작 연도
            end_year (int): 종료 연도
        Returns:
            Dict[int, List[Dict]]: 연도별 상위 15개 종목 데이터 리스트 (key: year, value: list of dicts)
        """
        print(f"Analyzing top profit stocks from {begin_year} to {end_year}...")
        
        db = StockDB()
        start_date = f"{begin_year}0101"
        end_date = f"{end_year}1231"
        ticker_list = [t[0] for t in tickers]
        
        # Fetch data for all tickers and years
        print("Fetching stock data...")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date)
        db.close()
        
        if not stock_data:
            print("No data found.")
            return {}

        df = self._convert_db_to_df(stock_data)
        # Ensure 'low' and 'high' are numeric
        df['low'] = pd.to_numeric(df['low'])
        df['high'] = pd.to_numeric(df['high'])
        df['year'] = df.index.year
        
        year_results = {} # year -> list of (name, yield)
        
        total_tickers = len(tickers)
        print("Calculating max yields...")
        
        for i, (ticker, name) in enumerate(tickers):
            try:
                # Using df.loc for performance if indexed by date, but boolean mask is safer for filtering by ticker
                ticker_df = df[df['ticker'] == ticker]
                if ticker_df.empty:
                    continue
                
                # Check each year
                years_in_data = ticker_df['year'].unique()
                
                for year in years_in_data:
                    if year < begin_year or year > end_year:
                        continue
                        
                    year_df = ticker_df[ticker_df['year'] == year]
                    if year_df.empty:
                        continue
                        
                    # Calculate max yield: max((high_j - low_i) / low_i) for j >= i
                    lows = year_df['low']
                    highs = year_df['high']
                    
                    cummin_low = lows.cummin()
                    # Protect against division by zero if low is 0
                    cummin_low = cummin_low.replace(0, pd.NA)
                    
                    yields = (highs - cummin_low) / cummin_low
                    max_yield = yields.max()
                    
                    if pd.isna(max_yield):
                        continue
                        
                    if year not in year_results:
                        year_results[year] = []
                    
                    year_results[year].append({
                        'name': name,
                        'yield': max_yield,
                        'url': self._get_naver_finance_url(ticker)
                    })
            except Exception as e:
                # print(f"Error processing {ticker}: {e}") # Reduce verbosity
                continue

            if (i + 1) % 50 == 0:
                print(f"\rProgress: {(i + 1) / total_tickers * 100:.1f}%", end="")
        
        # Sort and limit to top 15 for each year
        final_results = {}
        for year, stocks in year_results.items():
            final_results[year] = sorted(stocks, key=lambda x: x['yield'], reverse=True)[:15]

        return final_results

    def generate_top_profit_stock_list_report(self, tickers: List[Tuple[str, str]], begin_year: int, end_year: int) -> str:
        """
        연도별 최고 수익률 종목 HTML 보고서 생성:
            find_top_profit_stocks 함수를 호출하여 데이터를 얻고 HTML 보고서를 생성
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
            begin_year (int): 시작 연도
            end_year (int): 종료 연도
        Returns:
            str: 생성된 HTML 파일 경로
        """
        year_results = self.find_top_profit_stocks(tickers, begin_year, end_year)
        
        print("\nGenerating HTML Report...")
        
        html_content = f"""
        <html>
        <head>
            <title>Annual Top Profit Stocks ({begin_year}-{end_year})</title>
            <style>
                body {{ font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; margin: 20px; }}
                h1 {{ text-align: center; color: #333; }}
                h2 {{ color: #555; border-bottom: 2px solid #ddd; padding-bottom: 5px; margin-top: 30px; }}
                table {{ border-collapse: collapse; width: 100%; margin-bottom: 20px; box-shadow: 0 2px 5px rgba(0,0,0,0.1); }}
                th, td {{ border: 1px solid #ddd; padding: 10px; text-align: center; }}
                th {{ background-color: #007bff; color: white; }}
                tr:nth-child(even) {{ background-color: #f9f9f9; }}
                tr:hover {{ background-color: #f1f1f1; }}
                a {{ text-decoration: none; color: #007bff; font-weight: bold; }}
                a:hover {{ text-decoration: underline; }}
                .yield {{ color: #d9534f; font-weight: bold; }}
            </style>
        </head>
        <body>
            <h1>Annual Top Profit Stocks ({begin_year} ~ {end_year})</h1>
            <p style="text-align: center; color: gray;">Generated at: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</p>
        """
        
        for year in range(begin_year, end_year + 1):
            if year not in year_results:
                html_content += f"<h2>{year} (No Data)</h2>"
                continue
            
            stocks = year_results[year]
            
            html_content += f"<h2>{year} Top 10 High Yield Stocks</h2>"
            html_content += """
            <table>
                <tr>
                    <th>종목명</th>
                    <th>수익률</th>
                </tr>
            """
            for stock in stocks:
                yield_val = stock['yield'] * 100
                html_content += f"""
                <tr>
                    <td><a href='{stock['url']}' target='_blank'>{stock['name']}</a></td>
                    <td class='yield'>{yield_val:,.2f}%</td>
                </tr>
                """
            html_content += "</table>"
            
        html_content += """
        </body>
        </html>
        """
        
        filename = f"top_profit_stocks_{begin_year}_{end_year}.html"
        full_path = os.path.abspath(filename)
        with open(full_path, "w", encoding="utf-8") as f:
            f.write(html_content)
            
        print(f"Report saved to: {full_path}")
        return full_path


    def high_volume_today_stocks(self, tickers) -> List[Tuple[str, str]]:
        """
        거래량이 높은 종목 조회:
            최근 3거래일의 거래량의 총 합이 이전 3거래일의 거래량의 총 합보다 3배 이상인 종목을 반환 
            (예를들어, 오늘이 10일 이라면, 8일, 9일, 10일의 거래량의 총 합이 5일, 6일, 7일의 거래량의 총 합보다 3배 이상인 종목을 반환)
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
        Returns:
            List[Tuple[str, str, str]]: (종목코드, 종목명, 스탁이지의 종목 페이지 URL) 튜플의 리스트.
        """
        high_volume_stocks = []
        ticker_list = [ticker for ticker, _ in tickers]

        db = StockDB()
        end_date = datetime.now().date()
        # Fetch enough data to cover holidays and weekends. 14 days is safe for 6 trading days.
        start_date = (end_date - timedelta(days=20)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        
        data_df = self._convert_db_to_df(stock_data)

        for i, (ticker, name) in enumerate(tickers):
            # Check for sufficient data
            ticker_df = data_df[data_df['ticker'] == ticker]
            if len(ticker_df) < 6:
                continue
            # Update with latest daily data
            ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_df)
            if ticker_daily_data is None:
                continue
            time.sleep(0.3) # Prevent LS OpenAPI rate limit

            # Logic:
            # Recent 3 days: iloc[-3:]
            # Previous 3 days: iloc[-6:-3]
            recent_3_days_vol = ticker_daily_data['volume'].iloc[-3:].sum()
            prev_3_days_vol = ticker_daily_data['volume'].iloc[-6:-3].sum()
            if prev_3_days_vol > 0 and recent_3_days_vol >= prev_3_days_vol * 3:
                high_volume_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))

            # Progress
            progress = (i + 1) / len(tickers) * 100
            print(f"\r고거래량 종목 분석 중: {progress:.1f}%", end="")
        return high_volume_stocks


    def generate_high_volume_report(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]) -> str:
        """
        KOSPI 200, KOSDAQ 150 종목 중 거래량이 급증한 종목을 찾아 HTML 보고서를 생성하는 함수
        Args:
            kospi_tickers: KOSPI 200 종목 리스트
            kosdaq_tickers: KOSDAQ 150 종목 리스트
        Returns:
            str: 생성된 HTML 파일 경로
        """
        print("Analyzing high volume stocks for KOSPI tickers...")
        kospi_high_volume = self.high_volume_today_stocks(kospi_tickers)

        print("Analyzing high volume stocks for KOSDAQ tickers...")
        kosdaq_high_volume = self.high_volume_today_stocks(kosdaq_tickers)

        return self._generate_html_report("High Volume Stocks Report", "high_volume_stocks",
                                          "KOSPI 200 High Volume", kospi_high_volume,
                                          "KOSDAQ 150 High Volume", kosdaq_high_volume)


    def generate_daily_bullish_alignment_report(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]) -> str:
        """
        일봉 정배열 종목 리스트를 HTML 보고서로 생성하는 함수
        Args:
            kospi_tickers: KOSPI 종목 리스트
            kosdaq_tickers: KOSDAQ 종목 리스트
        Returns:
            str: 생성된 HTML 파일 경로
        """
        print("Analyzing daily bullish alignment stocks for KOSPI tickers...")
        kospi_bullish = self.find_daily_bullish_alignment(kospi_tickers)

        print("Analyzing daily bullish alignment stocks for KOSDAQ tickers...")
        kosdaq_bullish = self.find_daily_bullish_alignment(kosdaq_tickers)

        return self._generate_html_report("일봉 정배열 종목", "daily_bullish_alignment",
                                          "KOSPI 일봉 정배열 종목", kospi_bullish,
                                          "KOSDAQ 일봉 정배열 종목", kosdaq_bullish)


    def generate_weekly_bullish_alignment_report(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]) -> str:
        """
        주봉 정배열 종목 리스트를 HTML 보고서로 생성하는 함수
        Args:
            kospi_tickers: KOSPI 종목 리스트
            kosdaq_tickers: KOSDAQ 종목 리스트
        Returns:
            str: 생성된 HTML 파일 경로
        """
        print("Analyzing weekly bullish alignment stocks for KOSPI tickers...")
        kospi_bullish = self.find_weekly_bullish_alignment(kospi_tickers)
        # 3번째 요소(url) 뒤에 week 정보가 있음. 이를 name에 합침
        kospi_bullish_formatted = [(t, f"{n} ({w}주)", u) for t, n, u, w in kospi_bullish]

        print("Analyzing weekly bullish alignment stocks for KOSDAQ tickers...")
        kosdaq_bullish = self.find_weekly_bullish_alignment(kosdaq_tickers)
        kosdaq_bullish_formatted = [(t, f"{n} ({w}주)", u) for t, n, u, w in kosdaq_bullish]

        return self._generate_html_report("주봉 정배열 종목", "weekly_bullish_alignment",
                                          "KOSPI 주봉 정배열 종목", kospi_bullish_formatted,
                                          "KOSDAQ 주봉 정배열 종목", kosdaq_bullish_formatted)


    def generate_60w_ma_breakout_report(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]) -> str:
        """
        60주 이동평균선 돌파 종목 리스트를 HTML 보고서로 생성하는 함수
        Args:
            kospi_tickers: KOSPI 종목 리스트
            kosdaq_tickers: KOSDAQ 종목 리스트
        Returns:
            str: 생성된 HTML 파일 경로
        """
        print("Analyzing 60w MA breakout stocks for KOSPI tickers...")
        kospi_breakout = self.find_60w_ma_breakout_stocks(kospi_tickers)

        print("Analyzing 60w MA breakout stocks for KOSDAQ tickers...")
        kosdaq_breakout = self.find_60w_ma_breakout_stocks(kosdaq_tickers)

        return self._generate_html_report("60주 이동평균선 돌파 종목", "60w_ma_breakout",
                                          "KOSPI 60주 이평선 돌파 종목", kospi_breakout,
                                          "KOSDAQ 60주 이평선 돌파 종목", kosdaq_breakout)



    def generate_52_week_high_report(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]) -> str:
        """
        52주 신고가 종목 리스트를 HTML 보고서로 생성하는 함수
        Args:
            kospi_tickers: KOSPI 종목 리스트
            kosdaq_tickers: KOSDAQ 종목 리스트
        Returns:
            str: 생성된 HTML 파일 경로
        """
        print("Analyzing 52-week high stocks for KOSPI tickers...")
        kospi_high = self.find_52_week_high_stocks(kospi_tickers)

        print("Analyzing 52-week high stocks for KOSDAQ tickers...")
        kosdaq_high = self.find_52_week_high_stocks(kosdaq_tickers)

        return self._generate_html_report("52주 신고가 종목", "52_week_high",
                                          "KOSPI 52주 신고가 종목", kospi_high,
                                          "KOSDAQ 52주 신고가 종목", kosdaq_high)



    def _recent_foreign_trading_days(self) -> List[date]:
        """두 시장에 공통으로 적용할 최근 10거래일을 KOSPI200 일봉에서 구한다."""
        now = datetime.now(KST)
        end = now.date()
        if (now.hour, now.minute) < (15, 30):
            end -= timedelta(days=1)
        start = end - timedelta(days=35)
        payload = self.ls_openapi.get_daily_kospi200(f"{start:%Y%m%d}", f"{end:%Y%m%d}")
        rows, invalid = parse_ls_rows(payload, "kospi200", start, end)
        if invalid or len(rows) < 10:
            raise FlowDataError("최근 10거래일 확인 실패")
        return sorted(rows)[-10:]

    def generate_top_foreign_net_buy_report(
        self, top: int, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]],
        *, flow_data=None,
    ) -> str:
        title = f"외국인 누적 순매수 상위 {top} · 최근 10거래일"
        try:
            days = self._recent_foreign_trading_days()
        except (FlowDataError, sys_trading.ls_security_openapi.LSInvestorDataError):
            message = "<p>최근 10거래일을 확인할 수 없어 순위를 산출하지 못했습니다.</p>"
            return self._write_html_report(title, "foreign_net_buy", message)

        if flow_data is not None:
            flow_data.update(dates=[day.strftime("%Y%m%d") for day in days], amounts={})
        sections = [f"<p>{days[0]} ~ {days[-1]} · KRX 외국인(등록·미등록) · 단위 억원</p>"]
        for market, tickers in (("KOSPI200", kospi_tickers), ("KOSDAQ150", kosdaq_tickers)):
            ranked, missing = self.get_investor_trade_trends_top_stocks(tickers, days, "foreign", top, flow_data)
            sections.append(f"<div class='section-header'>{market}</div>")
            if missing:
                sections.append(f"<p>조회 실패 또는 10거래일 금액 누락으로 {missing}종목 제외</p>")
            if not ranked:
                sections.append("<p>산출 불가</p>" if missing == len(tickers) else "<p>순매수 종목이 없습니다.</p>")
                continue
            sections.append("<table><tr><th>순위</th><th>종목명</th><th>누적 순매수 금액(억원)</th></tr>")
            for rank, (ticker, name, amount) in enumerate(ranked, 1):
                url = escape(self._get_naver_finance_url(ticker))
                sections.append(
                    f"<tr><td>{rank}</td><td><a href='{url}' target='_blank'>{escape(name)}</a></td>"
                    f"<td style='text-align:right'>{amount:,.2f}</td></tr>"
                )
            sections.append("</table>")
        return self._write_html_report(title, "foreign_net_buy", "".join(sections))

    def generate_consecutive_buy_report(self, days: int, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]) -> str:
        """
        외국인/기관 연속 순매수 종목 리스트를 HTML 보고서로 생성하는 함수
        Args:
            kospi_tickers: KOSPI 종목 리스트
            kosdaq_tickers: KOSDAQ 종목 리스트
        Returns:
            str: 생성된 HTML 파일 경로
        """
        print(f"Analyzing foreign/institution consecutive buy stocks ({days} days) for KOSPI tickers...")
        kospi_buy = self.find_foreign_institution_buy_trend(kospi_tickers, days)

        print(f"Analyzing foreign/institution consecutive buy stocks ({days} days) for KOSDAQ tickers...")
        kosdaq_buy = self.find_foreign_institution_buy_trend(kosdaq_tickers, days)

        return self._generate_html_report(f"외국인/기관 {days}일 연속 순매수 종목", "consecutive_buy",
                                          f"KOSPI {days}일 연속 순매수", kospi_buy,
                                          f"KOSDAQ {days}일 연속 순매수", kosdaq_buy)


    def generate_strategy3_candidates_report(self, tickers: List[Tuple[str, str]]) -> str:
        """
        QuantStrategy의 strategy3를 실행하여 "BUY" 신호가 나온 종목을 찾아 HTML 보고서로 생성하는 함수
        Args:
            tickers: (종목코드, 종목명) 리스트
        Returns:
            str: 생성된 HTML 파일 경로
        """
        weekly_buy_signal_stocks = []
        monthly_buy_signal_stocks = []
        ticker_list = [ticker for ticker, _ in tickers]

        db = StockDB()
        end_date = datetime.now().date()
        # strategy3에 필요한 데이터 기간을 고려하여 4년치 데이터를 가져옵니다.
        start_date = (end_date - timedelta(days=365 * 4)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        
        if not stock_data:
             print("데이터를 가져오는데 실패했습니다.")
             return None

        data_df = self._convert_db_to_df(stock_data)

        for i, (ticker, name) in enumerate(tickers):
            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()
            # 현재가 데이터를 추가하여 최신 데이터로 분석
            ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
            time.sleep(0.3) # LS OpenAPI 연속 호출을 막기위한 대기 시간
            if ticker_daily_data is None:
                continue
            
            # 데이터가 충분하지 않으면 건너뜀 (최소 1년 이상)
            if len(ticker_daily_data) < 250:
                 continue

            quant = QuantStrategy(ticker, name, ticker_daily_data)
            try:
                if quant.strategy3_weekly() == "BUY":
                    weekly_buy_signal_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))
                if quant.strategy3_monthly() == "BUY":
                    monthly_buy_signal_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))
            except Exception as e:
                print(f"Error analyzing {ticker}: {e}")
                continue

            progress = (i + 1) / len(tickers) * 100
            print(f"\r전략3 후보 종목 분석 중: {progress:.1f}%", end="")
        print("")

        return self._generate_html_report("Strategy 3 후보 종목", "strategy3_candidates",
                                          "주봉 기준", weekly_buy_signal_stocks,
                                          "월봉 기준", monthly_buy_signal_stocks)


    def generate_sector_stocks_profit_report(self, sector_name: str, tickers: List[Tuple[str, str]], begin_year: int, end_year: int) -> str:
        """
        산업 종목들의 수익률을 월 기준으로 분석하여 HTML 보고서 생성
        Args:
            sector_name (str): 종목이 속한 산업명
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
            begin_year (int): 시작 연도
            end_year (int): 종료 연도
        Returns:
            str: 생성된 HTML 파일 경로
        """
        print(f"Generating profit report for {sector_name} ({begin_year}-{end_year})...")
        
        # 데이터 수집 (시작 연도 전년도 12월부터 데이터 필요)
        db = StockDB()
        start_date = f"{begin_year}0101"
        end_date = f"{end_year}1231"
        
        ticker_list = [t[0] for t in tickers]
        stock_data = db.get_stock_data(ticker_list, start_date, end_date)
        db.close()
        
        if not stock_data:
            print("No data found.")
            return None
            
        data_df = self._convert_db_to_df(stock_data)

        # 최신 데이터 업데이트 (오늘 날짜가 포함된 경우)
        today = datetime.now()
        if today.year <= end_year:
            for ticker, name in tickers:
                 ticker_daily_data = data_df[data_df['ticker'] == ticker].copy() if not data_df.empty else pd.DataFrame()
                 updated_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
                 time.sleep(0.3)
                 if updated_data is not None:
                     data_df = pd.concat([data_df, updated_data.iloc[[-1]]])
                     # 중복 제거 (혹시 DB에 이미 오늘 데이터가 있을 경우)
                     data_df = data_df[~data_df.index.duplicated(keep='last')]

        # 연도별 데이터 처리
        report_data = {} # {year: [ {name, code, monthly_returns: {1:..12:..}, total_return} ]}

        for year in range(begin_year, end_year + 1):
            year_stocks = []
            
            for ticker, name in tickers:
                stock_df = data_df[data_df['ticker'] == ticker]
                
                # 월별 수익률 계산
                monthly_returns = {}
                
                # 전년도 12월 종가 (기준점)
                prev_year_end_price = 0
                try:
                    prev_year_dec = stock_df.loc[f"{year-1}-12"]
                    if not prev_year_dec.empty:
                        prev_year_end_price = prev_year_dec['close'].iloc[-1]
                except KeyError:
                    pass

                current_year_return = 0
                if prev_year_end_price > 0:
                    try:
                        curr_year_data = stock_df.loc[str(year)]
                        if not curr_year_data.empty:
                            last_price = curr_year_data['close'].iloc[-1]
                            current_year_return = ((last_price - prev_year_end_price) / prev_year_end_price) * 100
                    except KeyError:
                         pass
                else:
                    # 전년도 데이터가 없으면 계산 불가 (신규 상장 등)
                    current_year_return = None

                # 월별 수익률
                for month in range(1, 13):
                    try:
                        # 해당 월 데이터
                        curr_month_df = stock_df.loc[f"{year}-{month:02d}"]
                        # 전월 데이터 (1월이면 전년 12월)
                        if month == 1:
                            prev_month_df = stock_df.loc[f"{year-1}-12"]
                        else:
                            prev_month_df = stock_df.loc[f"{year}-{month-1:02d}"]
                        
                        if not curr_month_df.empty and not prev_month_df.empty:
                            curr_close = curr_month_df['close'].iloc[-1]
                            prev_close = prev_month_df['close'].iloc[-1]
                            
                            if prev_close > 0:
                                mon_ret = ((curr_close - prev_close) / prev_close) * 100
                                monthly_returns[month] = mon_ret
                            else:
                                monthly_returns[month] = None
                        else:
                            monthly_returns[month] = None
                    except KeyError:
                        monthly_returns[month] = None

                # 결과 저장
                year_stocks.append({
                    'name': name,
                    'code': ticker,
                    'monthly_returns': monthly_returns,
                    'total_return': current_year_return
                })
            
            # 연수익률 기준 정렬 (None은 뒤로)
            year_stocks.sort(key=lambda x: (x['total_return'] is not None, x['total_return']), reverse=True)
            report_data[year] = year_stocks

        return self._generate_sector_profit_html_report(sector_name, begin_year, end_year, report_data)


    def generate_all_sector_profit_reports(self, begin_year: int, end_year: int) -> List[str]:
        """
        screener/sector 디렉토리에 있는 모든 CSV 파일을 읽어 각 섹터별 수익률 보고서를 생성합니다.
        Args:
            begin_year (int): 시작 연도
            end_year (int): 종료 연도
        Returns:
            List[str]: 생성된 HTML 파일 경로들의 리스트
        """
        sector_dir = "screener/sector"
        if not os.path.exists(sector_dir):
            print(f"Directory not found: {sector_dir}")
            return []

        generated_reports = []
        
        # 디렉토리 내의 모든 csv 파일 확인
        for filename in os.listdir(sector_dir):
            if not filename.endswith(".csv"):
                continue
                
            sector_name = os.path.splitext(filename)[0].replace("_", " ")
            file_path = os.path.join(sector_dir, filename)
            
            print(f"Processing sector: {sector_name} from {filename}")
            
            tickers = []
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    # 헤더 확인 (ticker,name)
                    # 간단하게 줄 단위로 읽어서 처리 (csv 모듈 사용 권장)
                    reader = csv.DictReader(f)
                    for row in reader:
                        ticker = row.get('ticker')
                        name = row.get('name')
                        if ticker and name:
                            # ticker가 숫자만으로 이루어져 있는지 확인 (종목코드 형식)
                            if ticker.isdigit():
                                tickers.append((ticker, name))
            except Exception as e:
                print(f"Error reading {filename}: {e}")
                continue
                
            if not tickers:
                print(f"No valid tickers found in {filename}")
                continue
                
            report_path = self.generate_sector_stocks_profit_report(sector_name, tickers, begin_year, end_year)
            if report_path:
                generated_reports.append(report_path)
                
        return generated_reports


    def _generate_sector_profit_html_report(self, sector_name: str, begin_year: int, end_year: int, data: Dict) -> str:
        """
        섹터 수익률 보고서 HTML 생성
        """
        html_content = f"""
        <html>
        <head>
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>{sector_name} Sector Profit Report ({begin_year}-{end_year})</title>
            <style>
                body {{ font-family: 'Apple SD Gothic Neo', 'Malgun Gothic', Arial, sans-serif; margin: 0; padding: 20px; }}
                h1 {{ text-align: center; color: #333; }}
                h2 {{ color: #555; border-left: 5px solid #007bff; padding-left: 10px; margin-top: 40px; }}
                table {{ border-collapse: collapse; width: 100%; margin-bottom: 20px; font-size: 0.9em; box-shadow: 0 1px 3px rgba(0,0,0,0.2); }}
                th, td {{ border: 1px solid #ddd; padding: 8px 4px; text-align: center; }}
                th {{ background-color: #f8f9fa; color: #333; font-weight: bold; }}
                tr:nth-child(even) {{ background-color: #f9f9f9; }}
                tr:hover {{ background-color: #f1f1f1; }}
                .name-col {{ text-align: left; padding-left: 10px; font-weight: bold; min-width: 80px; }}
                .plus {{ color: #d32f2f; }}
                .minus {{ color: #1976d2; }}
                .total-col {{ font-weight: bold; background-color: #e9ecef; }}
                a {{ text-decoration: none; color: inherit; }}
                a:hover {{ text-decoration: underline; color: #007bff; }}
                
                @media (max-width: 768px) {{
                    table {{ display: block; overflow-x: auto; white-space: nowrap; }}
                    body {{ padding: 10px; }}
                    h1 {{ font-size: 1.5em; }}
                    h2 {{ font-size: 1.2em; }}
                }}
            </style>
        </head>
        <body>
            <h1>{sector_name} Sector Profit Report ({begin_year} ~ {end_year})</h1>
            <p style="text-align: center; color: #777;">Generated at: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</p>
        """

        for year in range(end_year, begin_year - 1, -1): # 최신 연도가 위로 오게
            if year not in data:
                continue
                
            stocks = data[year]
            
            html_content += f"<h2>{year}년</h2>"
            html_content += """
            <table>
                <tr>
                    <th rowspan="2">Rank</th>
                    <th rowspan="2">Name</th>
                    <th colspan="12">Monthly Return (%)</th>
                    <th rowspan="2">Total<br>(%)</th>
                </tr>
                <tr>
            """
            for m in range(1, 13):
                html_content += f"<th>{m}</th>"
            html_content += "</tr>"
            
            for rank, stock in enumerate(stocks, 1):
                name = stock['name']
                code = stock['code']
                total_ret = stock['total_return']
                monthly = stock['monthly_returns']
                
                html_content += f"<tr><td>{rank}</td>"
                html_content += f"<td class='name-col'><a href='https://stockeasy.intellio.kr/stock-analysis/stock-info/{code}' target='_blank'>{name}</a></td>"
                
                for m in range(1, 13):
                    val = monthly.get(m)
                    if val is not None:
                        color_class = "plus" if val > 0 else "minus"
                        html_content += f"<td class='{color_class}'>{val:+.1f}</td>"
                    else:
                        html_content += "<td>-</td>"
                        
                if total_ret is not None:
                    color_class = "plus" if total_ret > 0 else "minus"
                    html_content += f"<td class='total-col {color_class}'>{total_ret:+.1f}</td>"
                else:
                    html_content += "<td class='total-col'>-</td>"
                
                html_content += "</tr>"
            html_content += "</table>"

        html_content += """
        </body>
        </html>
        """
        os.makedirs("reports", exist_ok=True)
        filename = os.path.join("reports", f"sector_profit_{sector_name.replace(' ', '_')}_{begin_year}_{end_year}.html")
        full_path = os.path.abspath(filename)
        with open(full_path, "w", encoding="utf-8") as f:
            f.write(html_content)
            
        print(f"Report saved to: {full_path}")
        return full_path


    def generate_etf_profit_report(self) -> str:
        """
        주요 산업 ETF들의 수익률을 다양한 기간으로 분석하여 HTML 보고서 생성
        Returns:
            str: 생성된 HTML 파일 경로
        """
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
                        etf_list.append((etf_name, etf_code.zfill(6)))
        except Exception as e:
            print(f"ETF 목록 파일 읽기 오류: {e}")
            return None

        if not etf_list:
            print("ETF 목록이 비어있습니다.")
            return None

        print(f"{len(etf_list)}개 ETF 수익률 분석 중...")
        etf_codes = [code for _, code in etf_list]

        # DB 데이터 조회
        db = StockDB()
        db_end_date = datetime.now()
        db_start_date = (db_end_date - timedelta(days=400)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(etf_codes, db_start_date, db_end_date.strftime("%Y%m%d"))
        db.close()

        if not stock_data:
            print("ETF 데이터를 DB에서 가져올 수 없습니다.")
            return None

        data_df = self._convert_db_to_df(stock_data)

        # 최신 데이터 업데이트
        updated_dfs = []
        for name, ticker in etf_list:
            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy() if not data_df.empty else pd.DataFrame()
            updated_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
            if updated_data is not None:
                updated_dfs.append(updated_data)
            time.sleep(0.3)
        
        if updated_dfs:
            data_df = pd.concat(updated_dfs)

        # 수익률 계산: 1D는 가장 최근, 1W는 5거래일, 1M은 20거래일, 3M은 60거래일, 6M은 120거래일, 9M은 180거래일, 1Y는 240거래일
        periods = {'1D': 1, '1W': 5, '1M': 20, '3M': 60, '6M': 120, '9M': 180, '1Y': 240}
        results = []

        for name, ticker in etf_list:
            # 현재가 조회 (실시간)
            time.sleep(0.2)
            current_data = self.ls_openapi.get_current_stock_data(ticker)
            if not current_data or 'price' not in current_data:
                continue
            current_price = current_data['price']

            stock_df = data_df[data_df['ticker'] == ticker]
            
            row = {'name': name, 'code': ticker, 'returns': {}}
            
            # 정렬을 위해 1년 수익률 저장 (없으면 매우 작은 값)
            y1_return = -999999.0

            for period_name, days_ago in periods.items():
                if period_name == '1D':
                    # 1D: 실시간 현재가 대신 DB의 최근 두 거래일 종가를 비교
                    # (일요일/휴장일에도 올바른 전일 등락률을 표시하기 위함)
                    if len(stock_df) >= 2:
                        latest_price = stock_df['close'].iloc[-1]
                        prev_price = stock_df['close'].iloc[-2]
                        if prev_price != 0:
                            ret = ((latest_price - prev_price) / prev_price) * 100
                            row['returns'][period_name] = ret
                        else:
                            row['returns'][period_name] = None
                    else:
                        row['returns'][period_name] = None
                elif len(stock_df) >= days_ago:
                    past_price = stock_df['close'].iloc[-days_ago]
                    if past_price != 0:
                        ret = ((current_price - past_price) / past_price) * 100
                        row['returns'][period_name] = ret
                        if period_name == '1Y':
                            y1_return = ret
                    else:
                        row['returns'][period_name] = None
                else:
                    row['returns'][period_name] = None
            
            row['y1_return'] = y1_return
            results.append(row)

        # 1년 수익률 기준 내림차순 정렬
        results.sort(key=lambda x: x['y1_return'], reverse=True)

        return self._generate_etf_html_report("ETF 수익률 분석", "etf_profit_analysis", results)


    def _generate_etf_html_report(self, report_title: str, file_prefix: str, data: List[Dict]) -> str:
        """ETF 수익률 보고서 HTML 생성"""
        html_content = """
        <html>
        <head>
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>""" + report_title + """</title>
            <style>
                body { font-family: 'Apple SD Gothic Neo', 'Malgun Gothic', Arial, sans-serif; margin: 0; padding: 10px; }
                table { border-collapse: collapse; width: 100%; margin-bottom: 20px; font-size: 0.9em; }
                th, td { border: 1px solid #ddd; padding: 8px 4px; text-align: center; }
                th { background-color: #4472C4; color: white; font-weight: bold; cursor: pointer; }
                th:hover { background-color: #355c9c; }
                tr:nth-child(even) { background-color: #f9f9f9; }
                tr:hover { background-color: #f1f1f1; }
                .name-col { text-align: left; padding-left: 8px; font-weight: bold; }
                .plus { color: #d32f2f; font-weight: bold; }
                .minus { color: #1976d2; font-weight: bold; }
                h2 { text-align: center; color: #333; margin: 20px 0; }
                p { text-align: center; color: #666; font-size: 0.8em; }
                
                @media (max-width: 600px) {
                    table { font-size: 0.75em; }
                    th, td { padding: 6px 2px; }
                    .name-col { max-width: 100px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
                }
            </style>
            <script>
                function sortTable(n) {
                    var table, rows, switching, i, x, y, shouldSwitch, dir, switchcount = 0;
                    table = document.getElementById("etfTable");
                    switching = true;
                    // Set the sorting direction to descending:
                    dir = "desc";
                    while (switching) {
                        switching = false;
                        rows = table.rows;
                        for (i = 1; i < (rows.length - 1); i++) {
                            shouldSwitch = false;
                            x = rows[i].getElementsByTagName("TD")[n];
                            y = rows[i + 1].getElementsByTagName("TD")[n];
                            
                            var xContent = x.innerText || x.textContent;
                            var yContent = y.innerText || y.textContent;
                            
                            // Parse numbers (remove %, handle -)
                            var xValue = parseFloat(xContent.replace(/[%,]/g, ""));
                            var yValue = parseFloat(yContent.replace(/[%,]/g, ""));
                            
                            if (isNaN(xValue)) xValue = -9999999;
                            if (isNaN(yValue)) yValue = -9999999;
                            
                            if (dir == "asc") {
                                if (xValue > yValue) {
                                    shouldSwitch = true;
                                    break;
                                }
                            } else if (dir == "desc") {
                                if (xValue < yValue) {
                                    shouldSwitch = true;
                                    break;
                                }
                            }
                        }
                        if (shouldSwitch) {
                            rows[i].parentNode.insertBefore(rows[i + 1], rows[i]);
                            switching = true;
                            switchcount ++;
                        } else {
                            if (switchcount == 0 && dir == "desc") {
                                dir = "asc";
                                switching = true;
                            }
                        }
                    }
                }
            </script>
        </head>
        <body>
            <h2>""" + report_title + """</h2>
            <p>Generated at: """ + datetime.now().strftime("%Y-%m-%d %H:%M:%S") + """</p>
            <p style="text-align: center; font-size: 0.8em; color: #888;">* 컬럼 제목을 클릭하면 정렬됩니다.</p>
            <table id="etfTable">
                <tr>
                    <th onclick="sortTable(0)">종목명</th>
                    <th onclick="sortTable(1)">1D</th>
                    <th onclick="sortTable(2)">1W</th>
                    <th onclick="sortTable(3)">1M</th>
                    <th onclick="sortTable(4)">3M</th>
                    <th onclick="sortTable(5)">6M</th>
                    <th onclick="sortTable(6)">9M</th>
                    <th onclick="sortTable(7)">1Y</th>
                </tr>
        """

        periods = ['1D', '1W', '1M', '3M', '6M', '9M', '1Y']

        for item in data:
            name = item['name']
            code = item['code']
            
            row_style = ""
            if name == "KODEX 200":
                row_style = " style='background-color: #FFE4E1;'"
            elif name == "KODEX 코스닥150":
                row_style = " style='background-color: #E6E6FA;'"

            html_content += f"<tr{row_style}><td class='name-col'><a href='https://stockeasy.intellio.kr/stock-analysis/stock-info/{code}' target='_blank' style='text-decoration:none; color:inherit;'>{name}</a></td>"
            
            for p in periods:
                ret = item['returns'].get(p)
                if ret is not None:
                    color_class = "plus" if ret > 0 else "minus"
                    html_content += f"<td class='{color_class}'>{ret:+.1f}%</td>"
                else:
                    html_content += "<td>-</td>"
            html_content += "</tr>"

        html_content += """
            </table>
        </body>
        </html>
        """

        date_str = datetime.now().strftime("%Y%m%d")
        os.makedirs("reports", exist_ok=True)
        file_path = os.path.join("reports", f"{file_prefix}_{date_str}.html")
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_content)
            
        return os.path.abspath(file_path)


    def _generate_html_report(self, report_title: str, file_prefix: str,
                              kospi_title: str, kospi_items: List[Tuple[str, str, str]],
                              kosdaq_title: str, kosdaq_items: List[Tuple[str, str, str]]) -> str:
        """
        HTML 보고서를 생성하는 공통 헬퍼 메서드
        """
        tables = self._generate_simple_html_table(kospi_title, kospi_items)
        tables += self._generate_simple_html_table(kosdaq_title, kosdaq_items)
        return self._write_html_report(report_title, file_prefix, tables)

    def _write_html_report(self, report_title: str, file_prefix: str, body: str) -> str:
        html_content = """
        <html>
        <head>
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>""" + report_title + """</title>
            <style>
                body { font-family: Arial, sans-serif; margin: 0; padding: 10px; }
                table { border-collapse: collapse; width: 100%; margin-bottom: 40px; }
                th, td { border: 1px solid #ddd; padding: 10px; text-align: center; }
                th { background-color: #f2f2f2; font-weight: bold; }
                tr:nth-child(even) { background-color: #f9f9f9; }
                tr:hover { background-color: #f1f1f1; }
                a { text-decoration: none; color: #007bff; font-weight: bold; font-size: 1.1em; }
                a:hover { text-decoration: underline; }
                h2 { text-align: center; color: #333; margin-top: 20px; font-size: 1.5em; }
                p { text-align: center; color: #666; font-size: 0.9em; }
                .section-header { background-color: #333; color: white; padding: 12px; text-align: center; font-size: 1.1em; border-radius: 5px 5px 0 0; font-weight: bold; }
                
                @media (max-width: 600px) {
                    th, td { padding: 10px 5px; font-size: 1.1em; }
                    a { font-size: 1.1em; display: block; padding: 5px 0; }
                    h2 { font-size: 1.5em; margin: 20px 0 10px 0; }
                    .section-header { font-size: 1.5em; padding: 15px; }
                    body { padding: 5px; }
                }
            </style>
        </head>
        <body>
            <h2>""" + report_title + """</h2>
            <p>Generated at: """ + datetime.now().strftime("%Y-%m-%d %H:%M:%S") + """</p>
        """
        
        html_content += body
        html_content += """
        </body>
        </html>
        """
        
        # Save to file
        date_str = datetime.now().strftime("%Y%m%d")
        os.makedirs("reports", exist_ok=True)
        file_path = os.path.join("reports", f"{file_prefix}_{date_str}.html")
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_content)
            
        return os.path.abspath(file_path)


    def _generate_simple_html_table(self, title: str, items: List[Tuple[str, str, str]]) -> str:
        """
        간단한 종목 리스트 테이블 생성 (종목명)
        Args:
            title: 테이블 제목
            items: (ticker, name, url) 튜플 리스트
        """
        if not items:
            return f"<div class='section-header'>{title}</div><p style='text-align:center; padding: 20px;'>해당 종목이 없습니다.</p>"

        table_html = f"""
            <div class='section-header'>{title}</div>
            <table>
        """
        for ticker, name, url in items:
            row = f"""
                <tr>
                    <td><a href='{url}' target='_blank'>{name}</a></td>
                </tr>
            """
            table_html += row
        table_html += "</table>"
        return table_html


    def find_foreign_institution_buy_trend(self, tickers: List[Tuple[str, str]], days: int) -> List[Tuple[str, str]]:
        """
        Find stocks from the given list that have been net purchased by both foreign and institutional investors
        for the last {days} consecutive trading days.
        Args:
            tickers (List[Tuple[str, str]]): (종목코드, 종목이름)으로 구성된 튜플의 리스트
            days (int): 외국인과 기관이 모두 순매수한 종목을 찾을 기간
        Returns:
            List[Tuple[str, str, str]]: (종목코드, 종목명, 스탁이지의 종목 페이지 URL) 튜플의 리스트.
            조건에 맞는 종목이 없으면 빈 리스트를 반환합니다.
        """
        strong_buy_list = []
        
        today = datetime.now().date()
        end_date = today.strftime("%Y%m%d") # 오늘 날짜
        lookback_days = (days * 2) + 10 # 넉넉하게 조회
        start_date = (today - timedelta(days=lookback_days)).strftime("%Y%m%d") 

        for i, (ticker, name) in enumerate(tickers):
            # '1': 수량(Volume), '0': 순매수(Net Buy), '0': 일간(Daily), 'K': KRX
            trends = self.ls_openapi.get_investor_trade_trends2(ticker, start_date, end_date, "1", "0", "0", "K")
            time.sleep(0.2) # API 제한 고려 (LS OpenAPI는 초당 요청 제한이 엄격할 수 있음)
            if trends is None:
                continue
            sorted_dates = sorted(trends.keys(), reverse=True) # 날짜 내림차순 정렬
            if len(sorted_dates) < days:
                continue
            recent_dates = sorted_dates[:days] # 최근 N일
            is_strong_buy = True
            
            for date in recent_dates:
                data = trends[date]
                if not data:
                    is_strong_buy = False
                    break
                foreign_net_buy = data.get('foreign')
                institution_net_buy = data.get('institution')
                try:
                    if float(foreign_net_buy) <= 0 or float(institution_net_buy) <= 0: # 순매수 확인
                        is_strong_buy = False
                        break
                except (ValueError, TypeError):
                    is_strong_buy = False
                    break

            if is_strong_buy:
                strong_buy_list.append((ticker, name, self._get_naver_finance_url(ticker)))

            # 진행 상황 표시
            progress = (i + 1) / len(tickers) * 100
            print(f"\r외국인/기관 연속 순매수 분석 중: {progress:.1f}%", end="")
        print("") # 줄바꿈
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
            print(f"\r52주 최고가 종목 분석 진행 상황: {progress:.1f}%", end="")

        return high_52_week_stocks


    def foreign_net_buying_amount(self) -> str:
        """
        외국인 순매수 일자별 금액 추이 그래프
        Returns:
            str: 이미지 파일 경로
        """
        self._setup_korean_font()
        image_path = "foreign_net_buying_amount.png"
        
        # 데이터 가져오기 (코스피 120일)
        kospi_trends = self.ls_openapi.get_investor_trade_trends("kospi", "amnt", "day", 120)
        if not kospi_trends:
            print("외국인 순매수 데이터를 가져오는데 실패했습니다.")
            return ""

        # 날짜 정렬
        dates = sorted(list(kospi_trends.keys()))
        
        # 문자열 날짜를 datetime 리스트로 변환
        datetime_dates = [datetime.strptime(d, "%Y%m%d") for d in dates]
        start_date_str = datetime_dates[0].strftime("%Y-%m-%d") if datetime_dates else ""
        end_date_str = datetime_dates[-1].strftime("%Y-%m-%d") if datetime_dates else ""

        # KOSPI 외국인 순매수 데이터 추출 (단위: 억원)
        kospi_data = [float(kospi_trends[d].get('foreign_net_buy', 0)) for d in dates]

        # yfinance로 KOSPI 지수 데이터 가져오기 (^KS11)
        kospi_index_values = []
        try:
            if datetime_dates:
                end_date_plus_1 = (datetime_dates[-1] + timedelta(days=1)).strftime("%Y-%m-%d")
                ks11_df = yf.download("^KS11", start=start_date_str, end=end_date_plus_1, progress=False)
                
                if not ks11_df.empty:
                    # Close 컬럼 가져오기 (yfinance 버전에 따라 MultiIndex 일 수 있음)
                    close_series = ks11_df['Close']
                    if isinstance(close_series, pd.DataFrame):
                        close_series = close_series.iloc[:, 0]
                    
                    # 날짜를 key로 포맷팅
                    price_dict = {str(idx.date()): val for idx, val in close_series.items() if not pd.isna(val)}
                    
                    # datetime_dates 에 맞춰서 값 할당 (값이 없는 휴장일 등에는 전일 종가 사용)
                    last_price = None
                    for dt in datetime_dates:
                        dt_str = dt.strftime("%Y-%m-%d")
                        if dt_str in price_dict:
                            val = float(price_dict[dt_str])
                            if not pd.isna(val):
                                last_price = val
                        kospi_index_values.append(last_price)
                else:
                    kospi_index_values = [None] * len(datetime_dates)
            else:
                kospi_index_values = []
        except Exception as e:
            print(f"yfinance KOSPI 데이터 가져오기 오류: {e}")
            kospi_index_values = [None] * len(datetime_dates)

        fig, ax1 = plt.subplots(figsize=(12, 6))
        
        # 양수는 빨강(매수), 음수는 파랑(매도)으로 표시
        colors = ['red' if val > 0 else 'blue' for val in kospi_data]
        
        # 막대 그래프 그리기 (ax1)
        ax1.bar(datetime_dates, kospi_data, label='KOSPI 외국인 순매수', color=colors, alpha=0.7)
        ax1.axhline(0, color='gray', linestyle='--', linewidth=1)
        ax1.set_xlabel('날짜', fontsize=12)
        ax1.set_ylabel('순매수 금액 (억원)', fontsize=12)
        ax1.grid(True, linestyle='--', alpha=0.6, axis='y')
        
        # KOSPI 지수 선 그래프 (보조 축 ax2)
        if kospi_index_values and any(v is not None for v in kospi_index_values):
            ax2 = ax1.twinx()
            ax2.plot(datetime_dates, kospi_index_values, color='black', label='KOSPI 지수', linewidth=2.0)
            ax2.set_ylabel('KOSPI 지수', fontsize=12)
            
            # 범례 합치기
            lines_1, labels_1 = ax1.get_legend_handles_labels()
            lines_2, labels_2 = ax2.get_legend_handles_labels()
            ax1.legend(lines_1 + lines_2, labels_1 + labels_2, loc='upper left')
        else:
            ax1.legend(loc='upper left')
        
        title_str = f'최근 120거래일 KOSPI 외국인 순매수 및 지수 추이 ({start_date_str} ~ {end_date_str})' if datetime_dates else '최근 120거래일 KOSPI 외국인 순매수 및 지수 추이'
        plt.title(title_str, fontsize=15, fontweight='bold')
        
        # x축 날짜 포맷 설정
        ax1.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
        ax1.xaxis.set_major_locator(mdates.MonthLocator(interval=1))
        
        # x축 라벨 회전
        plt.setp(ax1.get_xticklabels(), rotation=45)
        
        plt.tight_layout()
        plt.savefig(image_path, dpi=300)
        plt.close()

        return os.path.abspath(image_path)


    def future_index_trend(self) -> str:
        """
        외국인 선물 순매수 그래프
        Returns:
            str: 이미지 파일 경로
        """
        self._setup_korean_font()
        image_path = "future_index_trend.png"
        
        # 데이터 가져오기 (선물 120일)
        futures_trends = self.ls_openapi.get_investor_trade_trends("futures", "amnt", "day", 120)
        if not futures_trends:
            print("외국인 선물 순매수 데이터를 가져오는데 실패했습니다.")
            return ""

        # 날짜 정렬
        dates = sorted(list(futures_trends.keys()))
        
        # 문자열 날짜를 datetime 리스트로 변환
        datetime_dates = [datetime.strptime(d, "%Y%m%d") for d in dates]
        start_date_str = datetime_dates[0].strftime("%Y-%m-%d") if datetime_dates else ""
        end_date_str = datetime_dates[-1].strftime("%Y-%m-%d") if datetime_dates else ""

        # 선물 외국인 순매수 데이터 추출 (단위: 억원)
        futures_data = [float(futures_trends[d].get('foreign_net_buy', 0)) for d in dates]

        # yfinance로 KOSPI 지수 데이터 가져오기 (^KS11)
        kospi_index_values = []
        try:
            if datetime_dates:
                end_date_plus_1 = (datetime_dates[-1] + timedelta(days=1)).strftime("%Y-%m-%d")
                ks11_df = yf.download("^KS11", start=start_date_str, end=end_date_plus_1, progress=False)
                
                if not ks11_df.empty:
                    close_series = ks11_df['Close']
                    if isinstance(close_series, pd.DataFrame):
                        close_series = close_series.iloc[:, 0]
                    
                    price_dict = {str(idx.date()): val for idx, val in close_series.items() if not pd.isna(val)}
                    
                    last_price = None
                    for dt in datetime_dates:
                        dt_str = dt.strftime("%Y-%m-%d")
                        if dt_str in price_dict:
                            val = float(price_dict[dt_str])
                            if not pd.isna(val):
                                last_price = val
                        kospi_index_values.append(last_price)
                else:
                    kospi_index_values = [None] * len(datetime_dates)
            else:
                kospi_index_values = []
        except Exception as e:
            print(f"yfinance KOSPI 데이터 가져오기 오류 (선물 그래프): {e}")
            kospi_index_values = [None] * len(datetime_dates)

        fig, ax1 = plt.subplots(figsize=(12, 6))
        
        # 기본 축(ax1)에 선물 순매수 꺾은선 그리기
        ax1.plot(datetime_dates, futures_data, label='선물 외국인 순매수', color='purple', linewidth=1.5)
        ax1.axhline(0, color='gray', linestyle='--', linewidth=1)
        ax1.set_xlabel('날짜', fontsize=12)
        ax1.set_ylabel('순매수 금액 (억원)', fontsize=12)
        ax1.grid(True, linestyle='--', alpha=0.6)
        
        # 보조 축(ax2)에 KOSPI 지수 선 그래프 그리기
        if kospi_index_values and any(v is not None for v in kospi_index_values):
            ax2 = ax1.twinx()
            ax2.plot(datetime_dates, kospi_index_values, color='black', label='KOSPI 지수', linewidth=2.0)
            ax2.set_ylabel('KOSPI 지수', fontsize=12)
            
            lines_1, labels_1 = ax1.get_legend_handles_labels()
            lines_2, labels_2 = ax2.get_legend_handles_labels()
            ax1.legend(lines_1 + lines_2, labels_1 + labels_2, loc='upper left')
        else:
            ax1.legend(loc='upper left')
        
        title_str = f'최근 120거래일 외국인 선물 순매수 및 KOSPI 추이 ({start_date_str} ~ {end_date_str})' if datetime_dates else '최근 120거래일 외국인 선물 순매수 및 KOSPI 추이'
        plt.title(title_str, fontsize=15, fontweight='bold')
        
        # x축 날짜 포맷 설정
        ax1.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
        ax1.xaxis.set_major_locator(mdates.MonthLocator(interval=1))
        
        # x축 라벨 회전
        plt.setp(ax1.get_xticklabels(), rotation=45)
        
        plt.tight_layout()
        plt.savefig(image_path, dpi=300)
        plt.close()

        return os.path.abspath(image_path)

    
    def calculate_rs_index(self, tickers: List[Tuple[str, str]], market: str) -> str:
        """
        KOSPI 지수 대비 종목의 상대강도(RS)를 계산하고 HTML 파일로 저장
        RS = ((종목현재가 / 종목과거가) / (지수현재가 / 지수과거가)) * 100
        기간: 1주, 1개월, 3개월, 6개월, 12개월
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
            market (str): "KOSPI200" 또는 "KOSDAQ150"
        Returns:
            str: HTML 파일 경로
        """
        print(f"\n[{market}] RS 지표 분석 시작 (총 {len(tickers)}개 종목)...")
        
        # 1. 지수 데이터 다운로드
        index_ticker = "^KS11" if market == "KOSPI200" else "^KQ11"
        end_date = datetime.now()
        start_date = end_date - timedelta(days=550) # 약 1년 6개월 (250 영업일 보장용)
        
        try:
            index_df = yf.download(index_ticker, start=start_date.strftime("%Y-%m-%d"), 
                                   end=(end_date + timedelta(days=1)).strftime("%Y-%m-%d"), 
                                   progress=False, auto_adjust=False)
            if index_df.empty:
                print(f"지수 데이터를 가져오는데 실패했습니다: {index_ticker}")
                return ""
            if isinstance(index_df.columns, pd.MultiIndex):
                index_df.columns = index_df.columns.get_level_values(0)
            index_df.index = pd.to_datetime(index_df.index).tz_localize(None)
        except Exception as e:
            print(f"지수 데이터 다운로드 중 오류 발생 ({index_ticker}): {e}")
            return ""

        # 2. 종목 데이터 로드
        ticker_list = [t[0] for t in tickers]
        db = StockDB()
        stock_data = db.get_stock_data(ticker_list, start_date.strftime("%Y%m%d"), end_date.strftime("%Y%m%d"))
        db.close()
        
        if not stock_data:
            print("데이터베이스에 해당 종목들의 데이터가 존재하지 않습니다.")
            return ""
            
        df = self._convert_db_to_df(stock_data)
        df['close'] = pd.to_numeric(df['close'], errors='coerce')
        
        # 3. 각 종목별 RS 및 Mansfield RS 계산
        rs_results = []
        grouped = df.groupby('ticker')
        
        for i, (ticker, name) in enumerate(tickers):
            progress = (i + 1) / len(tickers) * 100
            print(f"\r지표 분석 중: {progress:.1f}% ({name})", end="")
            
            if ticker not in grouped.groups:
                continue
                
            ticker_df = grouped.get_group(ticker).sort_index().copy()
            
            # 날짜 정합성 매칭 (inner join)
            merged = pd.merge(ticker_df[['close']], index_df[['Close']], left_index=True, right_index=True, how='inner')
            merged.rename(columns={'close': 'stock_close', 'Close': 'index_close'}, inplace=True)
            
            if len(merged) < 5:
                continue
                
            # RS 계산 헬퍼 함수
            def calc_rs(days):
                if len(merged) < days + 1:
                    return None
                s_curr = merged['stock_close'].iloc[-1]
                s_past = merged['stock_close'].iloc[-days-1]
                i_curr = merged['index_close'].iloc[-1]
                i_past = merged['index_close'].iloc[-days-1]
                
                if pd.isna(s_curr) or pd.isna(s_past) or pd.isna(i_curr) or pd.isna(i_past):
                    return None
                if s_past == 0 or i_past == 0:
                    return None
                
                return ((s_curr / s_past) / (i_curr / i_past)) * 100

            rs_1w = calc_rs(5)
            rs_1m = calc_rs(20)
            rs_3m = calc_rs(60)
            rs_6m = calc_rs(120)
            rs_12m = calc_rs(250)
            
            # Mansfield RS 계산 (250일 기준)
            mansfield_rs_val = None
            mansfield_rs_prev = None
            mansfield_trend = False
            
            n_ma = 250
            if len(merged) >= n_ma:
                rs_base = merged['stock_close'] / merged['index_close']
                rs_ma = rs_base.rolling(window=n_ma).mean()
                mansfield_rs = ((rs_base / rs_ma) - 1) * 100
                
                if not pd.isna(mansfield_rs.iloc[-1]) and not pd.isna(mansfield_rs.iloc[-2]):
                    mansfield_rs_val = float(mansfield_rs.iloc[-1])
                    mansfield_rs_prev = float(mansfield_rs.iloc[-2])
                    mansfield_trend = (mansfield_rs_val > 0) and (mansfield_rs_val > mansfield_rs_prev)
            
            curr_price = float(merged['stock_close'].iloc[-1])
            
            rs_results.append({
                'ticker': ticker,
                'name': name,
                'price': curr_price,
                'rs_1w': rs_1w,
                'rs_1m': rs_1m,
                'rs_3m': rs_3m,
                'rs_6m': rs_6m,
                'rs_12m': rs_12m,
                'mansfield_rs': mansfield_rs_val,
                'mansfield_trend': mansfield_trend
            })
            
        print("\n데이터 정렬 및 보고서 생성 중...")
        if not rs_results:
            print("분석 가능한 종목이 없습니다.")
            return ""
            
        # 1개월 RS를 기준으로 내림차순 정렬 (데이터가 없으면 뒤로 보냄)
        res_df = pd.DataFrame(rs_results)
        res_df.sort_values(by='rs_1m', ascending=False, na_position='last', inplace=True)
        
        # 4. 프리미엄 HTML 행 생성
        rows_html = ""
        rank = 1
        for _, row in res_df.iterrows():
            ticker = row['ticker']
            name = row['name']
            rs_1w = row['rs_1w']
            rs_1m = row['rs_1m']
            rs_3m = row['rs_3m']
            rs_6m = row['rs_6m']
            rs_12m = row['rs_12m']
            mansfield = row['mansfield_rs']
            trend = row['mansfield_trend']
            
            naver_url = self._get_naver_finance_url(ticker)
            
            # 포맷팅 헬퍼 함수
            def fmt_rs(val):
                if val is None or pd.isna(val):
                    return "<span class='val-neutral'>-</span>"
                val_str = f"{val:.2f}"
                if val > 100:
                    return f"<span class='val-up'>{val_str}</span>"
                elif val < 100:
                    return f"<span class='val-down'>{val_str}</span>"
                else:
                    return f"<span class='val-neutral'>{val_str}</span>"
                    
            def fmt_mansfield(val):
                if val is None or pd.isna(val):
                    return "<span class='val-neutral'>-</span>"
                val_str = f"{val:.2f}"
                if val > 0:
                    return f"<span class='val-up'>{val_str}</span>"
                elif val < 0:
                    return f"<span class='val-down'>{val_str}</span>"
                else:
                    return f"<span class='val-neutral'>{val_str}</span>"
            
            row_class = "trend-highlight" if trend else ""
            badge_html = "<span class='badge badge-green'>우상향</span>" if trend else "<span class='badge badge-gray'>-</span>"
            
            rs_1w_html = fmt_rs(rs_1w)
            rs_1m_html = fmt_rs(rs_1m)
            rs_3m_html = fmt_rs(rs_3m)
            rs_6m_html = fmt_rs(rs_6m)
            rs_12m_html = fmt_rs(rs_12m)
            mansfield_html = fmt_mansfield(mansfield)
            
            rows_html += f"""
                        <tr class='{row_class}'>
                            <td class='center'>{rank}</td>
                            <td><span class='ticker-code'>{ticker}</span></td>
                            <td><a href='{naver_url}' target='_blank' class='stock-link'>{name}</a></td>
                            <td class='num'>{rs_1w_html}</td>
                            <td class='num'>{rs_1m_html}</td>
                            <td class='num'>{rs_3m_html}</td>
                            <td class='num'>{rs_6m_html}</td>
                            <td class='num'>{rs_12m_html}</td>
                            <td class='num'>{mansfield_html}</td>
                            <td class='center'>{badge_html}</td>
                        </tr>"""
            rank += 1
            
        generation_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # HTML 템플릿 결합
        html_content = f"""<!DOCTYPE html>
<html lang="ko">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{market} RS 지표 분석 보고서</title>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
    <style>
        :root {{
            --bg-color: #0f172a;
            --card-bg: rgba(30, 41, 59, 0.7);
            --border-color: rgba(255, 255, 255, 0.08);
            --text-primary: #f8fafc;
            --text-secondary: #94a3b8;
            --accent-green: #10b981;
            --accent-red: #ef4444;
            --accent-blue: #38bdf8;
            --header-bg: #1e293b;
            --row-hover: rgba(51, 65, 85, 0.5);
            --highlight-bg: rgba(16, 185, 129, 0.1);
            --highlight-border: rgba(16, 185, 129, 0.3);
        }}
        
        * {{
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }}
        
        body {{
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            background-color: var(--bg-color);
            background-image: radial-gradient(circle at top right, rgba(99, 102, 241, 0.08), transparent 400px),
                              radial-gradient(circle at bottom left, rgba(16, 185, 129, 0.05), transparent 400px);
            color: var(--text-primary);
            min-height: 100vh;
            padding: 2rem 1.5rem;
            line-height: 1.5;
        }}
        
        .container {{
            max-width: 1200px;
            margin: 0 auto;
            animation: fadeIn 0.6s ease-out;
        }}
        
        header {{
            margin-bottom: 2rem;
            text-align: center;
        }}
        
        h1 {{
            font-size: 2.25rem;
            font-weight: 700;
            letter-spacing: -0.05em;
            background: linear-gradient(to right, #60a5fa, #c084fc);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 0.5rem;
        }}
        
        .meta-info {{
            font-size: 0.875rem;
            color: var(--text-secondary);
            font-weight: 400;
        }}
        
        .card {{
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 16px;
            backdrop-filter: blur(12px);
            -webkit-backdrop-filter: blur(12px);
            box-shadow: 0 10px 30px -10px rgba(0, 0, 0, 0.5);
            overflow: hidden;
            margin-bottom: 2rem;
        }}
        
        .table-responsive {{
            width: 100%;
            overflow-x: auto;
        }}
        
        table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 0.9375rem;
            text-align: left;
        }}
        
        th {{
            background-color: var(--header-bg);
            color: var(--text-primary);
            font-weight: 600;
            padding: 1rem 1.25rem;
            text-transform: uppercase;
            font-size: 0.75rem;
            letter-spacing: 0.05em;
            border-bottom: 2px solid var(--border-color);
        }}
        
        th.num, td.num {{
            text-align: right;
        }}
        
        th.center, td.center {{
            text-align: center;
        }}
        
        td {{
            padding: 1rem 1.25rem;
            border-bottom: 1px solid var(--border-color);
            color: var(--text-primary);
            transition: all 0.2s ease;
        }}
        
        tr:last-child td {{
            border-bottom: none;
        }}
        
        tr {{
            transition: background-color 0.2s ease;
        }}
        
        tr:hover {{
            background-color: var(--row-hover);
        }}
        
        /* Highlight row when trend is true */
        tr.trend-highlight {{
            background-color: var(--highlight-bg);
        }}
        
        tr.trend-highlight td {{
            border-bottom: 1px solid var(--highlight-border);
        }}
        
        .stock-link {{
            color: var(--accent-blue);
            text-decoration: none;
            font-weight: 500;
            transition: color 0.2s ease;
        }}
        
        .stock-link:hover {{
            color: #60a5fa;
            text-decoration: underline;
        }}
        
        .ticker-code {{
            font-family: monospace;
            font-size: 0.8rem;
            background: rgba(255, 255, 255, 0.05);
            padding: 0.15rem 0.35rem;
            border-radius: 4px;
            color: var(--text-secondary);
        }}
        
        .badge {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            padding: 0.25rem 0.75rem;
            font-size: 0.75rem;
            font-weight: 600;
            border-radius: 9999px;
        }}
        
        .badge-green {{
            background-color: rgba(16, 185, 129, 0.15);
            color: var(--accent-green);
            border: 1px solid rgba(16, 185, 129, 0.3);
        }}
        
        .badge-gray {{
            background-color: rgba(148, 163, 184, 0.1);
            color: var(--text-secondary);
            border: 1px solid rgba(148, 163, 184, 0.2);
        }}
        
        .val-up {{
            color: var(--accent-green);
            font-weight: 500;
        }}
        
        .val-down {{
            color: var(--accent-red);
            opacity: 0.85;
        }}
        
        .val-neutral {{
            color: var(--text-secondary);
        }}
        
        th.sortable {{
            cursor: pointer;
            user-select: none;
            transition: background-color 0.2s ease;
        }}
        
        th.sortable:hover {{
            background-color: rgba(255, 255, 255, 0.05);
        }}
        
        .sort-indicator {{
            margin-left: 4px;
            font-size: 0.85em;
            color: var(--text-secondary);
            display: inline-block;
        }}
        
        th.sorted-desc .sort-indicator {{
            color: var(--accent-blue);
        }}
        
        th.sorted-asc .sort-indicator {{
            color: var(--accent-blue);
        }}
        
        @keyframes fadeIn {{
            from {{
                opacity: 0;
                transform: translateY(10px);
            }}
            to {{
                opacity: 1;
                transform: translateY(0);
            }}
        }}
        
        /* Responsive tweaks */
        @media (max-width: 768px) {{
            body {{
                padding: 1rem 0.5rem;
            }}
            
            h1 {{
                font-size: 1.75rem;
            }}
            
            td, th {{
                padding: 0.75rem 0.5rem;
                font-size: 0.85rem;
            }}
        }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>{market} RS 지표 분석 보고서</h1>
            <div class="meta-info">생성 일시: {generation_time} | 기준 지수: {index_ticker}</div>
        </header>
        
        <div class="card">
            <div class="table-responsive">
                <table>
                    <thead>
                        <tr>
                            <th class="center">순위</th>
                            <th>종목코드</th>
                            <th>종목명</th>
                            <th class="num sortable" data-col="3">1주 RS <span class="sort-indicator">↕</span></th>
                            <th class="num sortable sorted-desc" data-col="4">1M RS <span class="sort-indicator">↓</span></th>
                            <th class="num sortable" data-col="5">3M RS <span class="sort-indicator">↕</span></th>
                            <th class="num sortable" data-col="6">6M RS <span class="sort-indicator">↕</span></th>
                            <th class="num sortable" data-col="7">12M RS <span class="sort-indicator">↕</span></th>
                            <th class="num sortable" data-col="8">Mansfield RS (250) <span class="sort-indicator">↕</span></th>
                            <th class="center">추세</th>
                        </tr>
                    </thead>
                    <tbody id="table-body">
                        {rows_html}
                    </tbody>
                </table>
            </div>
        </div>
    </div>

    <script>
        document.addEventListener('DOMContentLoaded', function() {{
            const tableBody = document.getElementById('table-body');
            const headers = document.querySelectorAll('th.sortable');
            
            headers.forEach(header => {{
                header.addEventListener('click', () => {{
                    const colIndex = parseInt(header.getAttribute('data-col'));
                    const isDesc = header.classList.contains('sorted-desc');
                    
                    headers.forEach(h => {{
                        h.classList.remove('sorted-asc', 'sorted-desc');
                        h.querySelector('.sort-indicator').textContent = '↕';
                    }});
                    
                    const newDirection = isDesc ? 'asc' : 'desc';
                    header.classList.add(newDirection === 'desc' ? 'sorted-desc' : 'sorted-asc');
                    header.querySelector('.sort-indicator').textContent = newDirection === 'desc' ? '↓' : '↑';
                    
                    const rows = Array.from(tableBody.querySelectorAll('tr'));
                    
                    rows.sort((a, b) => {{
                        let aValText = a.cells[colIndex].textContent.trim();
                        let bValText = b.cells[colIndex].textContent.trim();
                        
                        let aVal = aValText === '-' ? -Infinity : parseFloat(aValText.replace(/,/g, ''));
                        let bVal = bValText === '-' ? -Infinity : parseFloat(bValText.replace(/,/g, ''));
                        
                        if (isNaN(aVal)) aVal = -Infinity;
                        if (isNaN(bVal)) bVal = -Infinity;
                        
                        if (newDirection === 'desc') {{
                            return bVal - aVal;
                        }} else {{
                            if (aVal === -Infinity && bVal !== -Infinity) return 1;
                            if (bVal === -Infinity && aVal !== -Infinity) return -1;
                            return aVal - bVal;
                        }}
                    }});
                    
                    let rank = 1;
                    rows.forEach(row => {{
                        tableBody.appendChild(row);
                        row.cells[0].textContent = rank++;
                    }});
                }});
            }});
        }});
    </script>
</body>
</html>
"""
        # HTML 파일 저장
        date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_path = f"rs_analysis_{market}_{date_str}.html"
        
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_content)
            
        print(f"\n[{market}] RS 분석 리포트 완료: {file_path}")
        return os.path.abspath(file_path)

        

    def save_trend_stock_candidates_to_csv(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]):
        """
        여러 트렌드 분석을 통해 나온 종목들을 CSV 파일로 저장합니다.
        이 종목들은 트레이딩할 때 사용된다. 종목 후보 리스트를 저장하는 용도이다.
        새로운 종목이 발견되면 기존 리스트에 추가를 한다.
            - 주봉 이평선 정배열 종목
            - 외국인과 기관의 5일 연속 순매수 종목
            - 52주 신고가 종목
            - 오늘 고거래량 종목
        """

        all_tickers = kospi_tickers + kosdaq_tickers
        filename = "screener/trend_stock_candidate.csv"

        # 기존 후보 종목 리스트는 무시하고 새로운 리스트로 덮어씌웁니다.
        candidate_stocks = set()

        print("주봉 이평선 정배열 종목 분석 중...\n")
        bullish_alignment_stocks = self.find_weekly_bullish_alignment(all_tickers)
        for ticker, name, _, _ in bullish_alignment_stocks:
            candidate_stocks.add((ticker, name))
        print("주봉 이평선 정배열 종목 분석 완료.\n")

        print("외국인과 기관의 5일 연속 순매수 종목 분석 중...\n")
        strong_buy_list = self.find_foreign_institution_buy_trend(all_tickers, 5)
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

        # 삼성전자는 제외한다.
        candidate_stocks.discard(("005930", "삼성전자"))

        # 중복된 종목을 제거한다.
        candidate_stocks = set(candidate_stocks)

        # 후보 종목 리스트를 DataFrame으로 변환 후 CSV로 저장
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
                time.sleep(0.5)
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
        return matching_stocks


    def get_investor_trade_trends_top_stocks(
        self, tickers: List[Tuple[str, str]], days: List[date], who: str, top: int = 10, flow_data=None,
    ) -> Tuple[List[Tuple[str, str, float]], int]:
        """공통 거래일의 일별 순매수금액 합계 상위 종목(억원)과 자료 부족 종목 수."""
        target_key = {"foreign": "foreign_total", "institution": "institution"}[who]
        dates = [day.strftime("%Y%m%d") for day in days]
        ranked = []
        missing = 0
        for i, (ticker, name) in enumerate(tickers, 1):
            print(f"\r순매수 금액 상위 종목 분석 중 {i / len(tickers):.1%}", end="")
            trends = self.ls_openapi.get_investor_trade_trends2(
                ticker, dates[0], dates[-1], volvalgb="0", msmdgb="0", nujukgb="0", marketgb="K",
            )
            time.sleep(0.3)
            amounts = market_value.flow_amounts(trends, dates)
            if flow_data is not None:
                flow_data["amounts"][ticker] = amounts
            total = amounts[target_key]
            if total is None:
                missing += 1
                continue
            if total > 0:
                ranked.append((ticker, name, total / 100))
        print()
        ranked.sort(key=lambda item: (-item[2], item[0]))
        return ranked[:top], missing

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
                                        send_image_func: Callable[[str], asyncio.Future],
                                        send_document_func: Callable[[str], asyncio.Future] = None):
        async def send_document_and_cleanup(file_path: str):
            if not file_path:
                return
            await send_document_func(file_path)
            try:
                if os.path.exists(file_path):
                    os.remove(file_path)
                    print(f"임시 파일 삭제 완료: {file_path}")
            except Exception as e:
                print(f"임시 파일 삭제 오류 ({file_path}): {str(e)}")

        while True:
            print("\n시장 추세 확인 옵션:")
            print("1. 코스피 시장 폭 추세 보고서 생성")
            print("2. 외국인 선물/현물 순매수")
            print("4. 오늘의 고거래량 종목")
            print("5. 일봉 이평선 정배열 종목")
            print("6. 주봉 이평선 정배열 종목")
            print("7. 환율과 KOSPI 그래프")
            print("8. 외국인과 기관의 연속 순매수 종목")
            print("10. 오늘 52주 신고가 종목")
            print("12. 섹터 내 종목별 수익률 분석")
            print("13. 연도별 최고 수익률 종목")
            print("14. 주요 산업 ETF 수익률 분석")
            print("15. 60주 이동평균선 돌파 종목")
            print("16. 외국인 누적 순매수 상위 10 (최근 10거래일, 억원)")
            print("17. KOSPI/KOSDAQ 시총 하위 30 수익률")
            print("18. RS 지표 분석")
            print("19. 나스닥 vs 코스피 vs 비트코인")
            print("20. 코스피 지수 vs 스티브 지수 비교")
            print("21. 쿨라매기 종목 추천 (KOSPI200)")
            print("a. 모두 확인하기")
            print("b. 종목 후보 리스트 CSV 저장")
            print("c. 전략3 후보 종목")
            print("q. 종료")
            option = input("옵션 숫자를 입력하세요: ").strip()

            all_tickers = kospi_tickers + kosdaq_tickers

            # TODO: 오늘의 주가 정보와 최근 600 거래일의 주가 정보를 담은 데이터프레임을 미리 생성해 놓고 각 함수에서 사용한다.

            if option == '1':
                from quant.market_breadth import calculate_market_breadth
                print("코스피 시장 폭 분석 시작...")
                report_path = calculate_market_breadth()
                if report_path:
                    await send_document_and_cleanup(report_path)
                print("시장 폭 추세 보고서 전송 완료\n")
            elif option == '2':
                await send_image_func(self.foreign_net_buying_amount())
                await send_image_func(self.future_index_trend())
                print("외국인 선물/현물 순매수 확인 완료\n")
            elif option == '4':
                await send_document_and_cleanup(self.generate_high_volume_report(kospi_tickers, kosdaq_tickers))
                print("고거래량 종목 확인 완료")
            elif option == '5':
                await send_document_and_cleanup(self.generate_daily_bullish_alignment_report(kospi_tickers, kosdaq_tickers))
                print("일봉 이평선 정배열 종목 확인 완료\n")
            elif option == '6':
                await send_document_and_cleanup(self.generate_weekly_bullish_alignment_report(kospi_tickers, kosdaq_tickers))
                print("주봉 이평선 정배열 종목 확인 완료\n")
            elif option == '7':
                await send_image_func(self.krw_usd_kospi_trend())
                time.sleep(1)
                await send_image_func(self.krw_yen_kospi_trend())
                print("환율과 KOSPI 그래프 확인 완료\n")
            elif option == '8':
                await send_document_and_cleanup(self.generate_consecutive_buy_report(5, kospi_tickers, kosdaq_tickers))
                print("외국인/기관 연속 순매수 종목 확인 완료\n")
            elif option == '10':
                await send_document_and_cleanup(self.generate_52_week_high_report(kospi_tickers, kosdaq_tickers))
                print("52주 신고가 종목 확인 완료\n")
            elif option == '12':
                report_paths = self.generate_all_sector_profit_reports(2025, 2026)
                for path in report_paths:
                    await send_document_and_cleanup(path)
                    time.sleep(1)
                print("섹터 내 종목별 수익률 분석 확인 완료\n") 
            elif option == '13':
                await send_document_and_cleanup(self.generate_top_profit_stock_list_report(kospi_tickers, 2020, 2025))
                print("연도별 최고 수익률 종목 확인 완료\n")
            elif option == '14':
                print("주요 산업 ETF 수익률 분석을 시작합니다...\n")
                html_path = self.generate_etf_profit_report()
                if html_path:
                    await send_document_and_cleanup(html_path)
                    print("ETF 수익률 분석 완료.\n")
                else:
                    print("ETF 수익률 분석 실패.\n")
            elif option == '15':
                await send_document_and_cleanup(self.generate_60w_ma_breakout_report(kospi_tickers, kosdaq_tickers))
                print("60주 이동 평균선 돌파 종목 전송 완료.\n")
            elif option == '16':
                await send_document_and_cleanup(self.generate_top_foreign_net_buy_report(10, kospi_tickers, kosdaq_tickers))
                print("외국인 누적 순매수 상위 종목 확인 완료.\n")
            elif option == '18':
                print("KOSPI 200 종목 RS 지표 분석 시작...")
                file_path = self.calculate_rs_index(kospi_tickers, "KOSPI200")
                if file_path:
                    await send_document_and_cleanup(file_path)
                print("KOSDAQ 150 종목 RS 지표 분석 시작...")
                file_path = self.calculate_rs_index(kosdaq_tickers, "KOSDAQ150")
                if file_path:
                    await send_document_and_cleanup(file_path)
                print("RS 지표 분석 완료.\n")
            elif option == '19':
                print("나스닥 vs 코스피 vs 비트코인 추세 비교 시작...")
                img = self.compare_btc_nasdaq_kospi_trend()
                if img:
                    await send_image_func(img)
                    print("추세 비교 완료.\n")
            elif option == '20':
                print("코스피 지수 vs 스티브 지수 비교 시작...")
                img = self.compare_steve_kospi_index()
                if img:
                    await send_image_func(img)
                    print("비교 완료.\n")
            elif option == '21':
                from quant.qullamaggie_report import generate_qullamaggie_report
                report_path = generate_qullamaggie_report(kospi_tickers)
                if send_document_func is not None:
                    await send_document_func(report_path)
                print(f"쿨라매기 종목 추천 보고서 저장 완료: {report_path}\n")
            elif option == 'a':
                await self.check_all_market_trends(kospi_tickers, kosdaq_tickers, send_image_func, send_message_func, send_document_func)
                print("모든 시장 추세 확인 완료.\n")
            elif option == 'b':
                csv_file = self.save_trend_stock_candidates_to_csv(kospi_tickers, kosdaq_tickers)
                print(f"종목 후보 리스트가 {csv_file}에 저장되었습니다.\n")
            elif option == 'c':
                await send_document_and_cleanup(self.generate_strategy3_candidates_report(all_tickers))
                print("전략3 후보 리스트가 전송 되었습니다.\n")
            elif option == 'q':
                print("시장 추세 확인 종료.\n")
                break
            else:
                print("잘못된 입력입니다. 다시 시도하세요.\n")

    async def check_all_market_trends(self,
                                     kospi_tickers: List[Tuple[str, str]],
                                     kosdaq_tickers: List[Tuple[str, str]],
                                     send_image_func: Callable[[str], asyncio.Future],
                                     send_message_func: Callable[[str], asyncio.Future],
                                     send_document_func: Callable[[str], asyncio.Future]):
        # Overlap public research with the existing scan. Only the main scan uses the LS session.
        stop = threading.Event()
        public = asyncio.get_running_loop().run_in_executor(
            None, market_value.prepare_public, kospi_tickers, kosdaq_tickers, stop,
        )
        try:
            await self._full_dashboard(kospi_tickers, kosdaq_tickers, send_document_func, public)
        finally:
            stop.set()

    async def _full_dashboard(self, kospi_tickers, kosdaq_tickers, send_document_func, public):
        import zipfile

        print("고거래량 종목 확인 중...\n")
        file1 = self.generate_high_volume_report(kospi_tickers, kosdaq_tickers)
        await asyncio.sleep(1)

        print("오늘 52주 신고가 종목 확인 중...\n")
        file2 = self.generate_52_week_high_report(kospi_tickers, kosdaq_tickers)
        await asyncio.sleep(1)

        print("60주 이동 평균선 돌파 종목 확인 중...\n")
        file3 = self.generate_60w_ma_breakout_report(kospi_tickers, kosdaq_tickers)
        await asyncio.sleep(1)

        print("일봉 이평선 정배열 종목 확인 중...\n")
        file4 = self.generate_daily_bullish_alignment_report(kospi_tickers, kosdaq_tickers)
        await asyncio.sleep(1)

        print("주봉 이평선 정배열 종목 확인 중...\n")
        file5 = self.generate_weekly_bullish_alignment_report(kospi_tickers, kosdaq_tickers)
        await asyncio.sleep(1)

        print("ETF 수익률 분석 중...\n")
        file6 = self.generate_etf_profit_report()
        await asyncio.sleep(1)

        print("외국인/기관 연속 순매수 종목 확인 중...\n")
        file7 = self.generate_consecutive_buy_report(5, kospi_tickers, kosdaq_tickers)
        await asyncio.sleep(1)

        print("외국인 누적 순매수 상위 종목 확인 중...\n")
        flow_data_10d = {}
        file8 = self.generate_top_foreign_net_buy_report(10, kospi_tickers, kosdaq_tickers, flow_data=flow_data_10d)
        await asyncio.sleep(1)

        print("전략3 후보 종목 확인 중...\n")
        file9 = self.generate_strategy3_candidates_report(kospi_tickers + kosdaq_tickers)
        await asyncio.sleep(1)

        print("코스피 시장 폭 추세 보고서 생성 중...\n")
        from quant.market_breadth import calculate_market_breadth
        breadth_data = {}
        file_breadth = calculate_market_breadth(export=breadth_data)
        await asyncio.sleep(1)

        print("쿨라매기 종목 추천 보고서 생성 중...\n")
        from quant.qullamaggie_report import generate_qullamaggie_report
        file_qullamaggie = generate_qullamaggie_report(kospi_tickers)
        await asyncio.sleep(1)

        print("KOSPI/KOSDAQ 종목별 점수화 보고서 생성 중...\n")
        html_report = self.evaluate_bullish_alignment(kospi_tickers, kosdaq_tickers)
        await asyncio.sleep(1)

        from quant.foreign_flow_report import (
            FlowDataError, KOSPI200_SPOT_TITLE, generate_foreign_flow_report, generate_kospi200_spot_report,
        )

        async def collect_chart(title, generate, data):
            print(f"{title} 차트 생성 중...\n")
            try:
                return await asyncio.to_thread(generate, "reports", broker=self.ls_openapi, export=data)
            except (FlowDataError, ImportError, OSError, sqlite3.Error) as exc:
                print(f"{title} 차트 생성 실패 ({type(exc).__name__})")
                return None

        flow_data, spot_data = {}, {}
        file_foreign_flow = await collect_chart("외국인 선현물 동향", generate_foreign_flow_report, flow_data)
        file_kospi200_spot = await collect_chart(KOSPI200_SPOT_TITLE, generate_kospi200_spot_report, spot_data)

        print("AI 보고서용 가치 분석 및 코스닥150 상세 진단 수집 중...")
        try:
            prepared = await public
            value_analysis = await asyncio.to_thread(
                market_value.collect_value, kospi_tickers, prepared, flow_data_10d,
                breadth_data.pop("benchmark", None), self.ls_openapi,
            )
            print(f"가치 분석 {value_analysis['stock_count']}종목, 코스닥 상세 진단 {value_analysis['diagnosed_count']}종목")
        except Exception as exc:
            print(f"가치 분석 수집 실패 ({type(exc).__name__}) · 기존 보고서 생성을 계속합니다.")
            value_analysis = {"status": "error", "errors": [type(exc).__name__], "stocks": []}

        # 1. index.html 파일 생성
        generated_at = datetime.now().astimezone()
        date_str = generated_at.strftime("%Y%m%d")
        generated_time = generated_at.strftime("%Y-%m-%d %H:%M:%S")

        reports_data = [
            {
                "id": "breadth",
                "data": breadth_data,
                "title": "코스피 시장 폭 추세 보고서",
                "desc": "KOSPI200 시장 폭 추세와 MA200·상대수익률·수급 조건 기반 최대 10종목 추천",
                "filename": os.path.basename(file_breadth) if file_breadth else None
            },
            {
                "id": "qullamaggie",
                "title": "쿨라매기 종목 추천 (KOSPI200)",
                "desc": "선행 상승 후 첫 조정과 가격·거래량 수렴 조건을 충족한 관찰 후보 및 돌파 후보",
                "filename": os.path.basename(file_qullamaggie) if file_qullamaggie else None
            },
            {
                "id": "kospi200_spot",
                "data": spot_data,
                "title": KOSPI200_SPOT_TITLE,
                "desc": "일별·5거래일·20거래일 순매수 합계와 삼성전자·SK하이닉스 제외 수급 비교",
                "filename": os.path.basename(file_kospi200_spot) if file_kospi200_spot else None,
            },
            {
                "id": "high_volume",
                "title": "오늘의 고거래량 종목",
                "desc": "KOSPI 200, KOSDAQ 150 종목 중 당일 거래량이 급증한 종목 목록",
                "filename": os.path.basename(file1) if file1 else None
            },
            {
                "id": "high_52w",
                "title": "오늘 52주 신고가 종목",
                "desc": "최근 52주(1년) 내에 최고가를 경신한 강세 종목 목록",
                "filename": os.path.basename(file2) if file2 else None
            },
            {
                "id": "breakout_60w",
                "title": "60주 이동 평균선 돌파 종목",
                "desc": "중장기 상승 추세 전환 시그널인 60주 이평선을 돌파한 종목 목록",
                "filename": os.path.basename(file3) if file3 else None
            },
            {
                "id": "daily_alignment",
                "title": "일봉 이평선 정배열 종목",
                "desc": "단기/중기 상승 추세를 보여주는 일봉 이평선 정배열(5/20/60/120) 종목 목록",
                "filename": os.path.basename(file4) if file4 else None
            },
            {
                "id": "weekly_alignment",
                "title": "주봉 이평선 정배열 종목",
                "desc": "장기적인 우상향 추세가 확립된 주봉 이평선 정배열 종목 목록",
                "filename": os.path.basename(file5) if file5 else None
            },
            {
                "id": "etf_returns",
                "title": "주요 산업 ETF 수익률 분석",
                "desc": "국내 주요 산업 섹터별 ETF의 기간별(1D~1Y) 수익률 비교 분석",
                "filename": os.path.basename(file6) if file6 else None
            },
            {
                "id": "consecutive_buy",
                "title": "외국인/기관 연속 순매수 종목",
                "desc": "최근 5거래일 연속으로 메이저 수급(외국인, 기관)이 유입된 종목 목록",
                "filename": os.path.basename(file7) if file7 else None
            },
            {
                "id": "foreign_net_buy",
                "title": "외국인 누적 순매수 상위 10",
                "desc": "최근 10거래일 외국인 누적 순매수 금액(억원) 기준 KOSPI200·KOSDAQ150 각각 상위 10개 종목",
                "filename": os.path.basename(file8) if file8 else None
            },
            {
                "id": "strategy3",
                "title": "전략3 후보 종목",
                "desc": "QuantStrategy의 전략3(주봉/월봉 BUY 시그널) 조건에 부합하는 종목 목록",
                "filename": os.path.basename(file9) if file9 else None
            },
            {
                "id": "bullish_score",
                "title": "KOSPI/KOSDAQ 종목별 점수화 보고서",
                "desc": "이평선, 거래량, 수급, 스토캐스틱 등 다각도 지표로 점수화한 종합 분석 보고서",
                "filename": os.path.basename(html_report) if html_report else None
            },
            {
                "id": "foreign_flow",
                "data": flow_data,
                "title": "외국인 선현물 동향",
                "desc": "외국인 현물·선물 순매수 추이와 KOSPI200 종가 · 기본 최근 3개월",
                "filename": os.path.basename(file_foreign_flow) if file_foreign_flow else None,
                "embed": True,
            }
        ]

        from quant.market_report_export import export_reports

        archive_dir = Path("data/market_reports") / generated_at.strftime("%Y%m%d_%H%M%S")
        try:
            text_files = await asyncio.to_thread(
                export_reports, reports_data, generated_at.isoformat(timespec="seconds"), archive_dir, value_analysis,
            )
        except Exception as exc:
            print(f"AI 보고서 생성 실패 ({type(exc).__name__}) · HTML 전송을 계속합니다.")
            text_files = {}
        text_links = ""
        if text_files:
            text_links = (
                '<p><a class="btn" href="./market_report.json" download>AI용 전체 데이터 (JSON)</a> '
                '<a class="btn" href="./market_report.md" download>주요 표와 최근 추이 (Markdown)</a></p>'
            )

        cards_html = ""
        total_reports = 0
        for r in reports_data:
            if r["filename"]:
                total_reports += 1
                link_btn = f'<a href="./{r["filename"]}" class="btn" target="_blank">보고서 열기</a>'
            else:
                link_btn = '<a class="btn btn-disabled">데이터 없음</a>'

            embed = ""
            card_class = "card"
            if r.get("embed") and r["filename"]:
                card_class += " chart-card"
                embed = (
                    f'<iframe class="report-chart" src="./{r["filename"]}" '
                    f'title="{r["title"]}" loading="lazy"></iframe>'
                )
            cards_html += f"""
            <div class="{card_class}">
                <div class="card-content">
                    <h2>{r["title"]}</h2>
                    <p>{r["desc"]}</p>
                </div>
                {embed}
                {link_btn}
            </div>
            """

        index_template = """<!DOCTYPE html>
<html lang="ko">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>주식 시장 분석 대시보드</title>
    <!-- Google Fonts -->
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;500;600;700&family=Noto+Sans+KR:wght@300;400;500;700&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg-color: #0b0f19;
            --card-bg: #151b2c;
            --card-hover: #1e263d;
            --text-primary: #f3f4f6;
            --text-secondary: #9ca3af;
            --accent-glow: #10b981;
            --accent-glow-sub: #3b82f6;
            --border-color: #243049;
            --transition-speed: 0.3s;
        }

        body {
            font-family: 'Outfit', 'Noto Sans KR', sans-serif;
            background-color: var(--bg-color);
            color: var(--text-primary);
            margin: 0;
            padding: 40px 20px;
            display: flex;
            flex-direction: column;
            align-items: center;
            min-height: 100vh;
        }

        .container {
            width: 100%;
            max-width: 1200px;
        }

        header {
            text-align: center;
            margin-bottom: 50px;
        }

        header h1 {
            font-size: 2.8rem;
            font-weight: 700;
            margin: 0 0 10px 0;
            background: linear-gradient(135deg, #10b981 0%, #3b82f6 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            letter-spacing: -0.05em;
        }

        header p {
            color: var(--text-secondary);
            font-size: 1.1rem;
            margin: 0;
            font-weight: 300;
        }

        .stats-container {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 20px;
            margin-bottom: 40px;
        }

        .stat-card {
            background-color: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            padding: 20px;
            text-align: center;
            box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1), 0 2px 4px -1px rgba(0, 0, 0, 0.06);
        }

        .stat-card .label {
            font-size: 0.875rem;
            color: var(--text-secondary);
            text-transform: uppercase;
            letter-spacing: 0.05em;
            margin-bottom: 5px;
        }

        .stat-card .value {
            font-size: 1.8rem;
            font-weight: 700;
            color: #10b981;
        }

        .grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
            gap: 24px;
        }

        .card {
            background-color: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 16px;
            padding: 24px;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            position: relative;
            overflow: hidden;
            transition: all var(--transition-speed) cubic-bezier(0.4, 0, 0.2, 1);
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.15);
        }

        .card::before {
            content: '';
            position: absolute;
            top: 0;
            left: 0;
            width: 100%;
            height: 4px;
            background: linear-gradient(90deg, var(--accent-glow-sub), var(--accent-glow));
            opacity: 0.3;
            transition: opacity var(--transition-speed);
        }

        .card:hover {
            transform: translateY(-5px);
            background-color: var(--card-hover);
            border-color: #3b82f6;
            box-shadow: 0 10px 30px rgba(59, 130, 246, 0.2);
        }

        .card:hover::before {
            opacity: 1;
        }

        .card-content {
            margin-bottom: 20px;
        }

        .card h2 {
            font-size: 1.4rem;
            font-weight: 600;
            margin: 0 0 10px 0;
            color: var(--text-primary);
        }

        .chart-card {
            grid-column: 1 / -1;
        }

        .report-chart {
            width: 100%;
            height: 880px;
            border: 0;
            border-radius: 12px;
            background-color: #f3f6fa;
            margin-bottom: 16px;
        }

        .card p {
            font-size: 0.95rem;
            color: var(--text-secondary);
            line-height: 1.5;
            margin: 0;
            font-weight: 300;
        }

        .btn {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            padding: 10px 16px;
            border-radius: 8px;
            background: linear-gradient(135deg, #10b981 0%, #059669 100%);
            color: #ffffff;
            text-decoration: none;
            font-weight: 500;
            font-size: 0.9rem;
            transition: opacity var(--transition-speed), transform var(--transition-speed);
            cursor: pointer;
            border: none;
            box-shadow: 0 4px 12px rgba(16, 185, 129, 0.3);
        }

        .btn:hover {
            opacity: 0.9;
            transform: scale(1.02);
        }

        .btn-disabled {
            background: #273043;
            color: #4b5563;
            box-shadow: none;
            cursor: not-allowed;
            pointer-events: none;
        }

        footer {
            margin-top: 60px;
            text-align: center;
            color: var(--text-secondary);
            font-size: 0.85rem;
            font-weight: 300;
        }

        @media (max-width: 640px) {
            body {
                padding: 20px 10px;
            }
            header h1 {
                font-size: 2rem;
            }
            .grid {
                grid-template-columns: 1fr;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>STOCK MARKET DASHBOARD</h1>
            <p>오늘의 시장 분석 보고서 포털</p>
            """ + text_links + """
        </header>

        <div class="stats-container">
            <div class="stat-card">
                <div class="label">생성 일시</div>
                <div class="value" style="font-size: 1.3rem; margin-top: 5px;">""" + generated_time + """</div>
            </div>
            <div class="stat-card">
                <div class="label">총 보고서</div>
                <div class="value">""" + str(total_reports) + """</div>
            </div>
            <div class="stat-card">
                <div class="label">대상 시장</div>
                <div class="value" style="color: #3b82f6;">KOSPI / KOSDAQ</div>
            </div>
        </div>

        <div class="grid">
            """ + cards_html + """
        </div>

        <footer>
            <p>© 2026 Antigravity Trading System. All rights reserved.</p>
        </footer>
    </div>
</body>
</html>"""

        os.makedirs("reports", exist_ok=True)
        index_path = os.path.join("reports", "index.html")
        with open(index_path, "w", encoding="utf-8") as f:
            f.write(index_template)
        print(f"인덱스 페이지 생성 완료: {index_path}")

        # 2. reports 폴더 압축
        zip_filename = f"reports_{date_str}.zip"
        try:
            with zipfile.ZipFile(zip_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
                for name, content in text_files.items():
                    zipf.writestr(f"reports/{name}", content)
                for root, dirs, files in os.walk("reports"):
                    for file in files:
                        file_path = os.path.join(root, file)
                        # 압축 파일 내부 구조 유지 (reports/로 시작되도록)
                        arcname = os.path.relpath(file_path, start=os.path.dirname("reports"))
                        if arcname not in ("reports/market_report.json", "reports/market_report.md"):
                            zipf.write(file_path, arcname)
            print(f"보고서 압축 완료: {zip_filename}")
        except Exception as e:
            print(f"압축 오류: {str(e)}")
            zip_filename = None

        # 3. 텔레그램 전송
        if zip_filename and os.path.exists(zip_filename):
            print("텔레그램으로 압축 보고서 전송 시도...")
            await send_document_func(zip_filename)
            try:
                os.remove(zip_filename)
                print(f"전송용 임시 압축 파일 삭제 완료: {zip_filename}")
            except Exception as e:
                print(f"임시 압축 파일 삭제 실패: {str(e)}")

        # 4. reports 폴더 및 하위 HTML 파일 삭제
        if os.path.exists("reports"):
            try:
                import shutil
                shutil.rmtree("reports")
                print("임시 reports 디렉토리 및 HTML 보고서 삭제 완료")
            except Exception as e:
                print(f"reports 디렉토리 삭제 실패: {str(e)}")


    def find_60w_ma_breakout_stocks(self, tickers: List[Tuple[str, str]]) -> List[Tuple[str, str, str]]:
        """
        주봉 60주 이동평균선을 돌파한 종목을 찾는다.
        조건:
        1. 이번주 돌파: 현재가 > 60주선 and 지난주 <= 60주선
        2. 지난주 돌파: 현재가 > 60주선 and 지난주 > 60주선 and 2주전 <= 60주선
        3. 지지난주 돌파: 현재가 > 60주선 and 지난주 > 60주선 and 지지난주 > 60주선 and 3주전 <= 60주선
        """
        breakout_stocks = []
        ticker_list = [ticker for ticker, _ in tickers]

        db = StockDB()
        end_date = datetime.now().date()
        # 주봉 60주 계산을 위해 넉넉히 2년치 데이터 가져옴
        start_date = (end_date - timedelta(days=730)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        data_df = self._convert_db_to_df(stock_data)

        for i, (ticker, name) in enumerate(tickers):
            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()
            # 데이터가 너무 적으면 패스 (60주 계산 불가)
            if len(ticker_daily_data) < 300: # 대략적인 일봉 수
                continue
            # 현재가 업데이트 (장중 실시간 반영을 위해)
            ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
            time.sleep(0.5)
            if ticker_daily_data is None:
                continue
            quant = QuantStrategy(ticker, name, ticker_daily_data)
            w_data = quant.weekly_data
            if len(w_data) < 4:
                continue
            if w_data['w_60_ma'].iloc[-4:].isnull().any():
                continue

            current_close = w_data['close'].iloc[-1]
            current_ma60 = w_data['w_60_ma'].iloc[-1]
            prev1_close = w_data['close'].iloc[-2]
            prev1_ma60 = w_data['w_60_ma'].iloc[-2]
            prev2_close = w_data['close'].iloc[-3]
            prev2_ma60 = w_data['w_60_ma'].iloc[-3]
            prev3_close = w_data['close'].iloc[-4]
            prev3_ma60 = w_data['w_60_ma'].iloc[-4]

            # 조건 1: 이번주 돌파
            # 지난주 종가가 60주 이평선 이하이고, 현재가가 60주 이평선을 돌파
            cond1 = (current_close > current_ma60) and (prev1_close <= prev1_ma60)
            
            # 조건 2: 지난주 돌파 (현재도 유지)
            # 2주전 종가가 60주 이평선 이하이고, 지난주에 돌파했으며, 현재도 60주 이평선 위에 있는 경우
            cond2 = (current_close > current_ma60) and (prev1_close > prev1_ma60) and (prev2_close <= prev2_ma60)

            # 조건 3: 지지난주 돌파 (현재도 유지)
            # 3주전 종가가 60주 이평선 이하이고, 지지난주에 돌파했으며, 지난주와 현재도 60주 이평선 위에 있는 경우
            cond3 = (current_close > current_ma60) and (prev1_close > prev1_ma60) and (prev2_close > prev2_ma60) and (prev3_close <= prev3_ma60)
            
            if cond1 or cond2 or cond3:
                naver_url = self._get_naver_finance_url(ticker)
                breakout_stocks.append((ticker, name, naver_url))
            progress = (i + 1) / len(tickers) * 100
            print(f"\r60주 이평선 돌파 분석 진행 상황: {progress:.1f}%", end="")
        print("\n")
        return breakout_stocks


    def krw_usd_kospi_trend(self) -> str:
        """
        원/달러 환율과 KOSPI 지수를 그래프로 그린다.
        - 왼쪽 축: 원/달러 환율 (파란색)
        - 오른쪽 축: KOSPI 지수 (빨간색)
        - 기간: 오늘 포함 3년 전부터
        Returns:
            str: 이미지 파일 경로
        """
        image_path = "krw_usd_kospi_trend.png"

        # 날짜 설정 (오늘부터 3년 전)
        end_date = datetime.now()
        start_date = end_date - timedelta(days=365*3)

        start_date_str = start_date.strftime("%Y%m%d")
        end_date_str = end_date.strftime("%Y%m%d")

        # KOSPI 데이터 가져오기 (yfinance)
        # ^KS11
        kospi_df = yf.download("^KS11", start=start_date, end=end_date, progress=False, auto_adjust=False)

        # 원/달러 환율 데이터 가져오기 (yfinance)
        # KRW=X
        krw_usd_df = yf.download("KRW=X", start=start_date, end=end_date, progress=False, auto_adjust=False)

        # 데이터프레임 인덱스 timezone 정리 (yfinance 데이터가 timezone-aware일 수 있음)
        if krw_usd_df.index.tz is not None:
            krw_usd_df.index = krw_usd_df.index.tz_localize(None)
        if kospi_df.index.tz is not None:
            kospi_df.index = kospi_df.index.tz_localize(None)
        
        # yfinance scalar warning fix if needed, but plotting uses Series so it's fine.
        # However, check if 'Close' is a Series or DataFrame if columns are MultiIndex?
        # Usually yf.download for single ticker returns simple columns if not using multi-ticker.
        # But auto_adjust=False often simplifies it. 
        # Actually latest yfinance might return MultiIndex columns even for single ticker if updated recently.
        # But 'Close' usually works as key.
        # Let's clean up accessing 'Close' just in case.
        try:
             kospi_close = kospi_df['Close']
             if isinstance(kospi_close, pd.DataFrame):
                 kospi_close = kospi_close.iloc[:, 0]
             
             usd_close = krw_usd_df['Close']
             if isinstance(usd_close, pd.DataFrame):
                 usd_close = usd_close.iloc[:, 0]
        except Exception:
             # Fallback
             kospi_close = kospi_df['Close']
             usd_close = krw_usd_df['Close']

        # 그래프 그리기
        fig, ax1 = plt.subplots(figsize=(14, 7))
        self._setup_korean_font()

        # 왼쪽 축: 원/달러 환율 (파란색)
        ax1.plot(krw_usd_df.index, usd_close, label='원/달러 환율', color='blue')
        ax1.set_xlabel('Date')
        ax1.set_ylabel('원/달러 환율', color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')

        # 오른쪽 축: KOSPI 지수 (빨간색)
        ax2 = ax1.twinx()
        ax2.plot(kospi_df.index, kospi_close, label='KOSPI 지수', color='red')
        ax2.set_ylabel('KOSPI 지수', color='red')
        ax2.tick_params(axis='y', labelcolor='red')

        # 제목 설정
        title_start = start_date.strftime("%Y-%m-%d")
        title_end = end_date.strftime("%Y-%m-%d")
        plt.title(f'원달러 매매지수 & KOSPI ({title_start} ~ {title_end})', fontsize=16)

        # 범례 설정 (왼쪽에 넣기)
        lines1, labels1 = ax1.get_legend_handles_labels()
        lines2, labels2 = ax2.get_legend_handles_labels()
        ax1.legend(lines1 + lines2, labels1 + labels2, loc='upper left')

        plt.grid(True)
        fig.tight_layout()

        plt.savefig(image_path, dpi=300)
        plt.close()

        return image_path


    def compare_steve_kospi_index(self, start_date_str: str = "2025-01-01", end_date_str: str = None) -> str:
        """
        코스피 지수(^KS11)와 코스피200 종목 중 특정 4대 종목(삼성전자, SK하이닉스, 삼성전기, SK스퀘어)을
        제외한 '스티브 지수'의 상승률을 비교하는 그래프를 생성한다.
        - 기간: start_date_str ~ end_date_str (지정하지 않을 경우 오늘 날짜까지)
        - 기준: 2025-01-02 (첫 거래일) = 100
        Returns:
            str: 생성된 이미지 파일 경로
        """
        import numpy as np

        if end_date_str is None:
            end_date_str = datetime.now().strftime("%Y-%m-%d")

        image_path = "steve_kospi_comparison.png"

        # 1. 코스피 200 종목 로드 및 특정 종목 제외
        csv_path = 'screener/kospi200_2025.csv'
        if not os.path.exists(csv_path):
            raise FileNotFoundError(f"{csv_path} 파일을 찾을 수 없습니다.")

        tickers_info = []
        with open(csv_path, 'r', encoding='utf-8') as f:
            reader = csv.reader(f)
            next(reader)
            for row in reader:
                tickers_info.append((row[0].zfill(6), row[1]))

        tickers = [t[0] for t in tickers_info]

        exclude_names = ['삼성전자', '하이닉스', '삼성전기', 'SK스퀘어']
        exclude_tickers = []
        for ticker, name in tickers_info:
            for ex in exclude_names:
                if ex in name:
                    exclude_tickers.append(ticker)
                    break
        exclude_tickers = list(set(exclude_tickers))
        steve_tickers = [t for t in tickers if t not in exclude_tickers]

        # 2. 로컬 DB에서 데이터 가져오기 (YYYYMMDD 형식 날짜 변환)
        db_start = datetime.strptime(start_date_str, "%Y-%m-%d").strftime("%Y%m%d")
        db_end = datetime.strptime(end_date_str, "%Y-%m-%d").strftime("%Y%m%d")

        db = StockDB()
        try:
            stock_data = db.get_stock_data(tickers, db_start, db_end)
            db_df = db.convert_db_data_to_df(stock_data)
        finally:
            db.close()

        if db_df.empty:
            raise ValueError("데이터베이스에서 주가 데이터를 가져오지 못했습니다.")

        # date 컬럼을 datetime으로 변환했으므로 tz-localize
        if db_df.index.tz is not None:
            db_df.index = db_df.index.tz_localize(None)

        db_df = db_df.reset_index()
        latest_db_date = db_df['date'].max()

        # 3. KOSPI 지수 (^KS11) yfinance 다운로드
        kospi_df = yf.download("^KS11", start=start_date_str, end=(datetime.strptime(end_date_str, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d"), progress=False)
        if isinstance(kospi_df.columns, pd.MultiIndex):
            kospi_df.columns = kospi_df.columns.get_level_values(0)
        kospi_df.index = pd.to_datetime(kospi_df.index).tz_localize(None)

        # 4. DB에 없는 영업일 처리
        trading_dates = kospi_df.index
        missing_dates = [d for d in trading_dates if d > latest_db_date]

        if len(missing_dates) > 0:
            yf_tickers = [t + ".KS" for t in tickers]
            start_yf = missing_dates[0].strftime("%Y-%m-%d")
            end_yf = (missing_dates[-1] + timedelta(days=1)).strftime("%Y-%m-%d")

            yf_data = yf.download(yf_tickers, start=start_yf, end=end_yf, progress=False)
            if isinstance(yf_data.columns, pd.MultiIndex):
                yf_close = yf_data['Close']
            else:
                yf_close = yf_data
            yf_close.index = pd.to_datetime(yf_close.index).tz_localize(None)

            # latest DB 일자 기준 상장주식수 계산
            latest_db_data = db_df[db_df['date'] == latest_db_date]
            shares_outstanding = {}
            for _, row in latest_db_data.iterrows():
                t = row['ticker']
                c = row['close']
                mc = row['market_cap']
                if c > 0:
                    shares_outstanding[t] = mc / c
                else:
                    shares_outstanding[t] = 0

            missing_rows = []
            for d in missing_dates:
                if d not in yf_close.index:
                    continue
                for t in tickers:
                    yf_col = t + ".KS"
                    if yf_col in yf_close.columns:
                        close_price = float(yf_close.loc[d, yf_col])
                    else:
                        close_price = float(latest_db_data[latest_db_data['ticker'] == t]['close'].values[0])

                    if np.isnan(close_price):
                        close_price = float(latest_db_data[latest_db_data['ticker'] == t]['close'].values[0])

                    sh = shares_outstanding.get(t, 0)
                    mc = close_price * sh
                    missing_rows.append({
                        'ticker': t,
                        'date': d,
                        'close': close_price,
                        'market_cap': int(mc)
                    })
            if missing_rows:
                missing_df = pd.DataFrame(missing_rows)
                db_df = pd.concat([db_df[['ticker', 'date', 'close', 'market_cap']], missing_df], ignore_index=True)

        # 5. 피벗 후 누적 시가총액 계산
        market_cap_pivot = db_df.pivot(index='date', columns='ticker', values='market_cap').sort_index()

        # 6. 스티브 지수 계산 (steve_tickers 시가총액 합)
        steve_market_cap = market_cap_pivot[steve_tickers].sum(axis=1)

        # 기준일(2025-01-02) 찾기
        valid_base_dates = trading_dates[trading_dates >= '2025-01-02']
        if len(valid_base_dates) == 0:
            raise ValueError("2025년 1월 2일 이후의 기준일을 찾을 수 없습니다.")
        base_date = valid_base_dates[0]

        # 지수 표준화 (2025-01-02 = 100)
        steve_base_val = steve_market_cap.loc[base_date]
        steve_index = (steve_market_cap / steve_base_val) * 100

        kospi_base_val = float(kospi_df.loc[base_date, 'Close'])
        kospi_index = (kospi_df['Close'] / kospi_base_val) * 100

        comparison_df = pd.DataFrame({
            'KOSPI': kospi_index,
            'Steve_Index': steve_index
        }).dropna()

        # 7. 그래프 시각화
        fig, ax = plt.subplots(figsize=(14, 8), dpi=300)
        self._setup_korean_font()

        kospi_return = comparison_df['KOSPI'].iloc[-1] - 100
        steve_return = comparison_df['Steve_Index'].iloc[-1] - 100

        ax.plot(comparison_df.index, comparison_df['KOSPI'], label=f'코스피 지수 ({kospi_return:+.2f}%)', color='#3b82f6', linewidth=2.5)
        ax.plot(comparison_df.index, comparison_df['Steve_Index'], label=f'스티브 지수 (4대형주 제외) ({steve_return:+.2f}%)', color='#ef4444', linewidth=2.5)

        base_date_str = base_date.strftime("%Y.%m.%d")
        last_date_str = comparison_df.index[-1].strftime("%Y.%m.%d")

        ax.set_title(f'코스피 지수 vs 스티브 지수 비교 ({base_date_str} ~ {last_date_str})', fontsize=16, fontweight='bold', pad=20)
        ax.set_xlabel('날짜', fontsize=12, labelpad=10)
        ax.set_ylabel(f'지수 ({base_date_str} = 100)', fontsize=12, labelpad=10)
        ax.grid(True, linestyle='--', alpha=0.5)

        ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
        fig.autofmt_xdate()

        ax.legend(fontsize=12, loc='upper left', frameon=True, facecolor='white', edgecolor='#e2e8f0')

        fig.tight_layout()
        plt.savefig(image_path, dpi=300)
        plt.close()

        return image_path


    def krw_yen_kospi_trend(self) -> str:
        """
        원/엔 환율과 KOSPI 지수를 그래프로 그린다.
        - 왼쪽 축: 원/엔 환율 (파란색)
        - 오른쪽 축: KOSPI 지수 (빨간색)
        - 기간: 오늘 포함 2년 전부터
        Returns:
            str: 이미지 파일 경로
        """
        image_path = "krw_yen_kospi_trend.png"

        # 날짜 설정 (오늘부터 2년 전)
        end_date = datetime.now()
        start_date = end_date - timedelta(days=365*2)

        start_date_str = start_date.strftime("%Y%m%d")
        end_date_str = end_date.strftime("%Y%m%d")

        # KOSPI 데이터 가져오기 (yfinance)
        # ^KS11
        kospi_df = yf.download("^KS11", start=start_date, end=end_date, progress=False, auto_adjust=False)

        # 원/엔 환율 데이터 가져오기 (yfinance)
        # JPYKRW=X
        yen_krw_df = yf.download("JPYKRW=X", start=start_date, end=end_date, progress=False, auto_adjust=False)

        # 데이터프레임 인덱스 timezone 정리
        if yen_krw_df.index.tz is not None:
            yen_krw_df.index = yen_krw_df.index.tz_localize(None)
        if kospi_df.index.tz is not None:
            kospi_df.index = kospi_df.index.tz_localize(None)

        # Handle potential DataFrame vs Series for 'Close' (just in case)
        try:
             kospi_close = kospi_df['Close']
             if isinstance(kospi_close, pd.DataFrame):
                 kospi_close = kospi_close.iloc[:, 0]
             
             yen_close = yen_krw_df['Close']
             if isinstance(yen_close, pd.DataFrame):
                 yen_close = yen_close.iloc[:, 0]
        except Exception:
             kospi_close = kospi_df['Close']
             yen_close = yen_krw_df['Close']

        # 그래프 그리기
        fig, ax1 = plt.subplots(figsize=(14, 7))
        self._setup_korean_font()

        # 왼쪽 축: 원/엔 환율 (파란색)
        ax1.plot(yen_krw_df.index, yen_close, label='원/엔 환율', color='blue')
        ax1.set_xlabel('Date')
        ax1.set_ylabel('원/엔 환율', color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')

        # 오른쪽 축: KOSPI 지수 (빨간색)
        ax2 = ax1.twinx()
        ax2.plot(kospi_df.index, kospi_close, label='KOSPI 지수', color='red')
        ax2.set_ylabel('KOSPI 지수', color='red')
        ax2.tick_params(axis='y', labelcolor='red')

        # 제목 설정
        # User requested: "2023년 1월 1일 ~ 2025년 1월 1일" format
        t_start_str = start_date.strftime("%Y년 %-m월 %-d일")
        t_end_str = end_date.strftime("%Y년 %-m월 %-d일")
        
        plt.title(f'원/엔 환율 & KOSPI ({t_start_str} ~ {t_end_str})', fontsize=16)

        # 범례 설정 (왼쪽에 넣기)
        lines1, labels1 = ax1.get_legend_handles_labels()
        lines2, labels2 = ax2.get_legend_handles_labels()
        ax1.legend(lines1 + lines2, labels1 + labels2, loc='upper left')

        plt.grid(True)
        fig.tight_layout()

        plt.savefig(image_path, dpi=300)
        plt.close()

        return image_path
        print(f"\n분석 완료: {len(results)}개 종목")
        print(f"이미지 저장: {image_path}")

    def compare_btc_nasdaq_kospi_trend(self) -> str:
        """
        나스닥, 코스피, 비트코인의 2년치 추세를 비교하는 그래프를 그립니다.
        각 자산의 시작일 가격을 100으로 기준잡아 상대수익률을 비교합니다.
        Returns:
            str: 이미지 파일 경로
        """
        image_path = "btc_nasdaq_kospi_trend.png"

        end_date = datetime.now()
        start_date = end_date - timedelta(days=365*2)
        start_str = start_date.strftime('%Y-%m-%d')
        end_str = end_date.strftime('%Y-%m-%d')
        print(f"데이터 다운로드 중... ({start_str} ~ {end_str})")

        try:
            # 데이터 다운로드 (yfinance)
            nasdaq = yf.download('^IXIC', start=start_str, end=end_str)
            kospi = yf.download('^KS11', start=start_str, end=end_str)
            btc = yf.download('BTC-USD', start=start_str, end=end_str)

            if nasdaq.empty or kospi.empty or btc.empty:
                print("데이터를 가져오는데 실패했습니다.")
                return None

            # 데이터 정규화 (시작일 기준 100)
            # yfinance 최신 버전에서는 'Close'가 아닐 수도 있으므로 확인 필요하지만 통상 'Close' 사용
            # MultiIndex 컬럼일 경우 처리를 위해 xs 혹은 단순 접근
            def normalize(df):
                if isinstance(df.columns, pd.MultiIndex):
                    s = df['Close'].iloc[:, 0]
                else:
                    s = df['Close']
                return (s / s.iloc[0]) * 100

            nasdaq_norm = normalize(nasdaq)
            kospi_norm = normalize(kospi)
            btc_norm = normalize(btc)

            # 그래프 그리기
            plt.figure(figsize=(14, 7))
            self._setup_korean_font()

            plt.plot(nasdaq_norm.index, nasdaq_norm, label='NASDAQ (Blue)', color='blue')
            plt.plot(kospi_norm.index, kospi_norm, label='KOSPI (Red)', color='red')
            plt.plot(btc_norm.index, btc_norm, label='Bitcoin (Black)', color='black')

            title = f"BTC/NASDAQ/KOSPI Trend Comparison ({start_str} ~ {end_str})"
            plt.title(title, fontsize=16)
            plt.xlabel('Date')
            plt.ylabel('Normalized Price (Start=100)')
            plt.legend()
            
            # X축 월별 눈금 설정
            ax = plt.gca()
            ax.xaxis.set_major_locator(mdates.MonthLocator())
            ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
            plt.xticks(rotation=45)
            
            plt.grid(True)

            plt.tight_layout()
            plt.savefig(image_path, dpi=300)
            plt.close()

            return image_path
        except Exception as e:
            print(f"Error executing compare_market_trend: {e}")
            return None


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


    def _get_high_volume_stocks_report(self, tickers: List[Tuple[str, str]], market_title: str) -> str:
        """티커 목록에 대해 고거래량 종목을 찾아 HTML 페이지 경로를 반환한다."""
        high_volume_stocks = self.generate_high_volume_report(tickers)
        return high_volume_stocks

    def _get_naver_finance_chart_url(self, ticker) -> str:
        naver_finance_url = "https://finance.naver.com/item/fchart.naver?code="
        return f"{naver_finance_url}{ticker[0:6]}"

    def _get_naver_finance_url(self, ticker) -> str:
        naver_finance_url = "https://stockeasy.intellio.kr/stock-analysis/stock-info/"
        return f"{naver_finance_url}{ticker[0:6]}"

    def _convert_db_to_df(self, stock_data) -> pd.DataFrame:
        columns = ['ticker', 'name', 'date', 'close', 'open', 'high', 'low', 'volume',
                   'diff_volume', 'value', 'diff', 'market_cap', 'foreign_investor_volume',
                   'institution_volume', 'individual_volume', 'sign']
        data_df = pd.DataFrame(stock_data, columns=columns)
        data_df['date'] = pd.to_datetime(data_df['date'], format='%Y%m%d')
        data_df.set_index('date', inplace=True)
        return data_df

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
        new_row['date'] = pd.to_datetime(new_row['date'], format='%Y%m%d')
        new_row.set_index('date', inplace=True)
        ticker_daily_data = pd.concat([ticker_daily_data, new_row])

        return ticker_daily_data
