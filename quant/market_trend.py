import os
import csv
import re
import time
import asyncio
import requests
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
import matplotlib.dates as mdates
from datetime import datetime, timedelta
from bs4 import BeautifulSoup
from typing import List, Tuple, Callable
from pykrx import stock
from db.stock_db import StockDB
from quant.quant_strategy import QuantStrategy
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
            # 주봉 데이터가 60주 보다 적다. (데이터 불충분)
            if len(data_df[data_df['ticker'] == ticker]) < 60:
                continue
            # 현재 가격 데이터를 구하고 data_df에 추가
            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()
            ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
            time.sleep(0.5) # LS OpenAPI 연속 호출을 막기위한 대기 시간
            quant = QuantStrategy(ticker, name, ticker_daily_data)
            if quant.is_weekly_bullish_alignment():
                weeks = quant.count_weekly_bullish_alignment_weeks()
                weekly_bullish_stocks.append((ticker, name, self._get_naver_finance_url(ticker), weeks))
            # 진행 상황을 퍼센트 (0% ~ 100%)로 표시
            progress = (i + 1) / len(tickers) * 100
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
        for ticker, name in tickers:
            quant = QuantStrategy(ticker, name, data_df[data_df['ticker'] == ticker])
            if quant.is_daily_bullish_alignment():
                daily_bullish_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))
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

        kospi_results = self._evaluate_ticker_group(kospi_tickers, kospi_return)
        kospi_top_30 = kospi_results[:30]
        kosdaq_results = self._evaluate_ticker_group(kosdaq_tickers, kosdaq_return)
        kosdaq_top_30 = kosdaq_results[:30]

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
        html_content += self._generate_html_table("KOSPI 200 Top 30", kospi_top_30)
        # KOSDAQ Table
        html_content += self._generate_html_table("KOSDAQ 150 Top 30", kosdaq_top_30)

        html_content += """
        </body>
        </html>
        """
        
        # Save to file
        date_str = datetime.now().strftime("%Y%m%d")
        file_path = f"market_bullish_{date_str}.html"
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
                    <td class='score-high' style='font-size: 1.2em;'>{item['total_score']}</td>
                </tr>
            """
            table_html += row
        table_html += "</table>"
        return table_html

    def _evaluate_ticker_group(self, tickers: List[Tuple[str, str]], market_return: float) -> List[dict]:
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

                daily_score = 1 if daily_bullish else 0
                weekly_score = 2 if weekly_bullish else 0
                total_score = daily_score + weekly_score + volume_score + stoch_score + macd_score + high_52w_score + relative_score
                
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
        time.sleep(1)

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

        # get_index_ohlcv_by_date() returns DataFrame:
        #             시가      고가       저가      종가      거래량        거래대금
        # 날짜
        # 2021-01-04  2874.50  2946.54  2869.11  2944.45  1026510465  25011393960858
        # 2021-01-05  2943.67  2990.57  2921.84  2990.57  1519911750  26548380179493
        # 2021-01-06  2993.34  3027.16  2961.37  2968.21  1793418534  29909396443430
        jisu_ohlcv = stock.get_index_ohlcv_by_date(start_date, end_date, MARKET_CODE)
        time.sleep(1)

        # fundamentals is DataFrame:
        #             종가            등락률       PER          선행PER       PBR       배당수익률
        # 날짜
        # 2021-01-04  2944.45        2.47       30.200001    0.0          1.19      1.44
        # 2021-01-05  2990.57        1.57       30.680000    0.0          1.20      1.42
        # 2021-01-06  2968.21       -0.75       30.450001    0.0          1.20      1.43
        fundamentals = stock.get_index_fundamental_by_date(start_date, end_date, MARKET_CODE)
        fundamentals = fundamentals[fundamentals['PBR'] > 0]
        time.sleep(1)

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
        # '''
        # ohlvc is DataFrame:
        #             시가      고가       저가      종가      거래량        거래대금
        # 날짜
        # 2021-01-04  2874.50  2946.54  2869.11  2944.45  1026510465  25011393960858
        # 2021-01-05  2943.67  2990.57  2921.84  2990.57  1519911750  26548380179493
        # 2021-01-06  2993.34  3027.16  2961.37  2968.21  1793418534  29909396443430
        # '''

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
        time.sleep(1)
        kosdaq_today = stock.get_index_ohlcv(today, today, KOSDAQ_MARKET_CODE)['종가'].iloc[-1]
        time.sleep(1)
        for i in range(2):
            market_code = KOSPI_MARKET_CODE if i == 0 else KOSDAQ_MARKET_CODE
            tickers = kospi_tickers if i == 0 else kosdaq_tickers
            index_today = kospi_today if i == 0 else kosdaq_today
            for (ticker, name) in tickers:
                # ticker의 종가 데이터 가져오기
                ticker_today = stock.get_market_ohlcv_by_date(today, today, ticker)['종가'].iloc[-1]
                time.sleep(1)

                def calculate_rs_score(period_days):
                    period_ago = (datetime.now() - timedelta(days=period_days)).strftime("%Y%m%d")
                    # period_ago가 주말인 경우 금요일로 변경
                    period_ago_date = datetime.strptime(period_ago, "%Y%m%d")
                    if period_ago_date.weekday() == 5:  # 토요일
                        period_ago = (period_ago_date - timedelta(days=1)).strftime("%Y%m%d")
                    elif period_ago_date.weekday() == 6:  # 일요일
                        period_ago = (period_ago_date - timedelta(days=2)).strftime("%Y%m%d")
                    index_period_ago = stock.get_index_ohlcv(period_ago, period_ago, market_code)['종가'].iloc[-1]
                    time.sleep(1)
                    ticker_period_ago = stock.get_market_ohlcv_by_date(period_ago, period_ago, ticker)['종가'].iloc[-1]
                    time.sleep(1)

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

    def high_volume_today_stocks(self, tickers, target_vsr=4.0, top=20) -> List[Tuple[str, str]]:
        """
        거래량이 높은 종목 조회:
            Volume Surge Ratio (VSR)와 Relative Volume Percent Rank (RVpR)를 사용하여 거래량이 높은 종목을 찾는다.
            순위가 높은 종목을 섹터별로 구분하면 어떤 섹터가 주목을 받고 있는지 파악할 수 있다.
            VSR = 오늘의 거래량 / 지난 20일 평균 거래량
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
            vsr (float): VSR (기본값 4.0)
            top (int): 상위 몇 개의 종목을 반환할지 갯수를 지정 (기본값 20)
        Returns:
            (str, str, str): 종목코드, 종목명, 네이버증권의 종목 페이지 URL
        """
        ticker_list = []
        for (ticker, _) in tickers:
            ticker_list.append(ticker)

        db = StockDB()
        today_dt = datetime.now().date()
        # 주말인 경우 가장 최근의 영업일(금요일)로 조정
        if today_dt.weekday() == 5:  # 토요일
            today_dt -= timedelta(days=1)
        elif today_dt.weekday() == 6:  # 일요일
            today_dt -= timedelta(days=2)
        today_str = today_dt.strftime("%Y%m%d")
        end_date_dt = today_dt - timedelta(days=1)
        start_date_dt = end_date_dt - timedelta(days=40)
        stock_data = db.get_stock_data(ticker_list, start_date_dt.strftime("%Y%m%d"), end_date_dt.strftime("%Y%m%d"))
        db.close()
        data_df = self._convert_db_to_df(stock_data)

        high_volume_stocks = []

        for i, (ticker, name) in enumerate(tickers):
            ticker_data = data_df[data_df['ticker'] == ticker]
            if len(ticker_data) < 20: # VSR 계산(20일 평균) 데이터 필요
                continue
            time.sleep(0.3)

            # VSR 계산: 오늘의 거래량 / 20일의 평균 거래량
            volume_mean_20days = ticker_data.iloc[-20:]['volume'].mean()
            today_ohlcv = stock.get_market_ohlcv_by_date(today_str, today_str, ticker)
            time.sleep(1)
            if today_ohlcv.empty:
                # 오늘이 거래일이 아니거나 데이터가 없는 경우 건너뜁니다.
                continue
            today_volume = today_ohlcv['거래량'].iloc[-1]
            # 20일 평균 거래량이 0인 경우 VSR 계산을 건너뜁니다.
            today_vsr = round(today_volume / volume_mean_20days, 2) if volume_mean_20days > 0 else 0
            if today_vsr >= target_vsr:
                high_volume_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))

            # 진행 상황을 퍼센트 (0% ~ 100%)로 표시
            progress = (i + 1) / len(tickers) * 100
            print(f"\r진행 상황: {progress:.1f}%", end="")

        # 내림차순으로 정렬하고 상위 종목만 리스트에 남긴다.
        high_volume_stocks.sort(key=lambda x: x[0], reverse=True)
        high_volume_stocks = high_volume_stocks[:top]
        return high_volume_stocks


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

        today_dt = datetime.now().date()
        # 오늘이 주말이면 가장 최근 영업일(금요일)로 설정
        if today_dt.weekday() == 5:  # 토요일
            today_dt -= timedelta(days=1)
        elif today_dt.weekday() == 6:  # 일요일
            today_dt -= timedelta(days=2)

        today = today_dt.strftime("%Y%m%d")
        start_date = (today_dt - timedelta(days=3)).strftime("%Y%m%d")

        for i, (ticker, name) in enumerate(tickers):
            # pykrx는 연속 호출 시 오류가 발생할 수 있으므로 약간의 지연시간을 둡니다.
            time.sleep(0.3)

            # get_market_trading_value_by_date()
            #             기관합계        기타법인          개인      외국인합계          전체
            # 날짜
            # 2021-01-15 -440769209300  25442287800  661609085600 -246282164100     0
            # 2021-01-18   42323535000  22682344800   14829121700  -79835001500     0
            # 2021-01-19   95523053500  -3250422500 -173484213300   81211582300     0
            # 2021-01-20 -364476214000  22980632900  430115581000  -88619999900     0
            # 2021-01-21  -60637506300 -27880854000  250285510000 -161767149700     0

            try:
                stock_df = stock.get_market_trading_value_by_date(start_date, today, ticker)
                time.sleep(1)
            except ValueError as e:
                # pykrx에서 데이터를 가져오지 못하는 경우 (예: 상장 폐지, 거래 정지 등)
                print(f"\nError processing {name}({ticker}): {e}")
                continue
            # 데이터가 3일치 미만이면 건너뜁니다.
            if len(stock_df) < 3:
                continue
            # 가장 최근 3일 데이터 선택
            recent_3_days = stock_df.tail(3)

            # 3일 모두 기관과 외국인이 순매수했는지 확인
            if (recent_3_days['기관합계'] > 0).all() and (recent_3_days['외국인합계'] > 0).all():
                stock_url = self._get_naver_finance_url(ticker)
                strong_buy_list.append((ticker, name, stock_url))

            # 퍼센트로 현재 진행 상태를 표시한다.
            progress = (i + 1) / len(tickers) * 100
            print(f"\r진행 상황: {progress:.1f}%", end="")
        print()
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
        time.sleep(1)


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
        time.sleep(1)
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
        time.sleep(1)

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
        주어진 기간 동안 외국인과 기관의 누적 순매수 금액이 가장 큰 상위 종목을 찾습니다.
        - Args:
            tickers: 종목코드 리스트
            fromdate: 조회시작일자 (YYYYMMDD)
            todate: 조회종료일자 (YYYYMMDD)
            who: 'foreign' 또는 'institution' (외국인 또는 기관)
            top: 상위 몇 개 종목을 반환할지 지정 (기본값: 20)
        - Note:
            PyKRX의 get_market_trading_value_by_date()를 사용하여 조회
            get_market_trading_value_by_date()는 지정된 기간 동안의 일자별로 정렬된 순매수 금액을 얻어옵니다.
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
                time.sleep(1) # 서버 부하를 줄이기 위해 1초 대기
                if not trading_data.empty:
                    if who == 'foreign':
                        total_net_buy = trading_data['외국인합계'].sum()
                    elif who == 'institution':
                        total_net_buy = trading_data['기관합계'].sum()
                    else:
                        total_net_buy = trading_data['기관합계'].sum() + trading_data['외국인합계'].sum()
                    cumulative_buys.append((ticker, name, total_net_buy))
            except Exception as e:
                print(f"\nError processing {name}({ticker}): {e}\n")
            # 진행 상황 출력
            progress = (i + 1) / len(tickers) * 100
            print(f"\r투자자별 매매동향 분석 중: {progress:.1f}% ({i+1}/{len(tickers)})", end="")
        print("\n투자자별 매매동향 분석 완료.\n")

        # 누적 순매수 금액 기준으로 내림차순 정렬
        cumulative_buys.sort(key=lambda x: x[2], reverse=True)

        # 상위 종목의 (종목명, URL) 리스트 생성
        top_stocks = []
        for ticker, name, _ in cumulative_buys[:top]: # _는 누적순매수 금액
            url = self._get_naver_finance_url(ticker)
            top_stocks.append((ticker, name, url))

        return top_stocks


    def calculate_rs_index(self, tickers: List[Tuple[str, str]], market: str) -> str:
        """
        KOSPI 지수 대비 종목의 상대강도(RS)를 계산하고 엑셀 파일로 저장
        RS = ((종목현재가 / 종목과거가) / (지수현재가 / 지수과거가)) * 100
        기간: 1주, 1개월, 3개월, 6개월, 12개월
        Args:
            tickers (List[Tuple[str, str]]): 종목코드와 종목명 리스트
            market (str): "KOSPI200" 또는 "KOSDAQ150"
        Returns:
            str: 엑셀 파일 경로
        """
        print(f"RS 지표 계산 시작... ({market})")

        # KOSPI 지수 데이터 가져오기
        KOSPI_CODE = "1001"
        KOSDAQ_CODE = "1002"
        today = datetime.now()
        # 주말 처리
        if today.weekday() == 5: today -= timedelta(days=1)
        elif today.weekday() == 6: today -= timedelta(days=2)

        end_date = today.strftime("%Y%m%d")
        start_date = (today - timedelta(days=370)).strftime("%Y%m%d") # 1년 조금 넘게 여유있게

        if  market == "KOSPI200":
            jisu_ohlcv = stock.get_index_ohlcv_by_date(start_date, end_date, KOSPI_CODE)
        elif market == "KOSDAQ150":
            jisu_ohlcv = stock.get_index_ohlcv_by_date(start_date, end_date, KOSDAQ_CODE)
        else:
            raise ValueError(f"Invalid market: {market}")

        # 영업일 기준 offset
        periods = {
            '1주': 5,
            '1개월': 20,
            '3개월': 60,
            '6개월': 120,
            '12개월': 240
        }

        results = []

        total_tickers = len(tickers)
        for i, (ticker, name) in enumerate(tickers):
            try:
                # 종목 데이터 가져오기
                stock_ohlcv = stock.get_market_ohlcv_by_date(start_date, end_date, ticker)
                if stock_ohlcv.empty:
                    continue
                current_price = stock_ohlcv['종가'].iloc[-1]
                jisu_current = jisu_ohlcv['종가'].iloc[-1]

                rs_data = {'종목이름': name, '종목코드': ticker}
                is_stronger = False
                for period_name, offset in periods.items():
                    # 영업일 기준 과거 데이터 가져오기
                    jisu_past = jisu_ohlcv['종가'].iloc[-(1 + offset)]
                    if len(stock_ohlcv) > offset:
                        stock_past = stock_ohlcv['종가'].iloc[-(1 + offset)]
                    else:
                        continue
                    # Ratio Method: ((Stock_Current / Stock_Past) / (Index_Current / Index_Past)) * 100
                    stock_ratio = current_price / stock_past
                    jisu_ratio = jisu_current / jisu_past
                    rs = (stock_ratio / jisu_ratio) * 100
                    rs_data[period_name] = round(rs, 1)
                    if rs > 100:
                        is_stronger = True

                if is_stronger:
                    results.append(rs_data)
            except Exception as e:
                print(f"Error processing {name} ({ticker}): {e}")
                continue

            # Progress
            if (i + 1) % 10 == 0:
                print(f"\r진행률: {(i + 1) / total_tickers * 100:.1f}%", end="")
        print(f"\n계산 완료. {market} 엑셀 저장 중...\n")

        if not results:
            print("\n조건을 만족하는 종목이 없습니다.\n")
            return None

        df = pd.DataFrame(results)
        columns = ['종목이름', '종목코드', '1주', '1개월', '3개월', '6개월', '12개월']
        df = df[columns]
        file_path = f"rs_index_{market}_{today.strftime('%Y%m%d')}.xlsx"
        df.to_excel(file_path, index=False)
        print(f"저장 완료: {file_path}\n")

        return file_path


    def save_trend_stock_candidates_to_csv(self, kospi_tickers: List[Tuple[str, str]], kosdaq_tickers: List[Tuple[str, str]]):
        """
        여러 트렌드 분석을 통해 나온 종목들을 CSV 파일로 저장합니다.
        이 종목들은 트레이딩할 때 사용된다. 종목 후보 리스트를 저장하는 용도이다.
        새로운 종목이 발견되면 기존 리스트에 추가를 한다.
            - 주봉 이평선 정배열 종목
            - 외국인과 기관의 3일 연속 순매수 종목
            - 52주 신고가 종목
            - 오늘 고거래량 종목
            - 외국인 순매수 금액 상위 종목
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

        print("외국인 순매수 금액 상위 종목 분석 중...\n")
        end_date_dt = datetime.now()
        start_date_dt = end_date_dt - timedelta(days=10)
        start_date, end_date = start_date_dt.strftime("%Y%m%d"), end_date_dt.strftime("%Y%m%d")
        foriegner_net_buying_stocks = self.get_investor_trade_trends_top_stocks_by_ticker(kospi_tickers, start_date, end_date, "foreign", 10)
        for ticker, name, _ in foriegner_net_buying_stocks:
            candidate_stocks.add((ticker, name))
        print("외국인 순매수 금액 상위 종목 분석 완료.\n")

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


    def _get_top_stocks_investor_trend_message(self, tickers: List[Tuple[str, str]],
                                          start_date: str, end_date: str,
                                          who: str, market_title: str, top: int = 20) -> str:
        """지정된 기간 동안 투자자(외국인/기관)별 누적 순매수 금액 상위 종목을 찾아 포맷된 메시지를 반환합니다."""
        message = f"\n[{market_title}]\n"
        top_stocks = self.get_investor_trade_trends_top_stocks_by_ticker(tickers, start_date, end_date, who, top)
        if top_stocks:
            for i, (name, ticker, url) in enumerate(top_stocks):
                message += f"{ticker} {name} {url}\n"
        else:
            message += "  - 해당 종목 없음\n"
        return message

    def _get_stratagy3_stock_candidates(self, tickers: List[Tuple[str, str]]) -> str:
        """
        QuantStrategy의 strategy3를 실행하여 "BUY" 신호가 나온 종목을 찾아 메시지로 반환합니다.
        """
        weekly_buy_signal_stocks = []
        monthly_buy_signal_stocks = []
        ticker_list = [ticker for ticker, _ in tickers]

        db = StockDB()
        end_date = datetime.now().date()
        # strategy3에 필요한 데이터 기간을 고려하여 3년치 데이터를 가져옵니다.
        start_date = (end_date - timedelta(days=365 * 4)).strftime("%Y%m%d")
        stock_data = db.get_stock_data(ticker_list, start_date, end_date.strftime("%Y%m%d"))
        db.close()
        data_df = self._convert_db_to_df(stock_data)

        for i, (ticker, name) in enumerate(tickers):
            ticker_daily_data = data_df[data_df['ticker'] == ticker].copy()
            # 현재가 데이터를 추가하여 최신 데이터로 분석
            ticker_daily_data = self._update_ticker_daily_data(ticker, name, ticker_daily_data)
            time.sleep(0.5) # LS OpenAPI 연속 호출을 막기위한 대기 시간
            if ticker_daily_data is None:
                continue
            quant = QuantStrategy(ticker, name, ticker_daily_data)
            if quant.strategy3_weekly() == "BUY":
                weekly_buy_signal_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))
            if quant.strategy3_monthly() == "BUY":
                monthly_buy_signal_stocks.append((ticker, name, self._get_naver_finance_url(ticker)))
            progress = (i + 1) / len(tickers) * 100
            print(f"\r전략3 후보 종목 분석 중: {progress:.1f}%", end="")

        weekly_msg = "[주봉 기준]\n"
        weekly_msg += "\n".join([f"{ticker} {name} {url}\n" for ticker, name, url in weekly_buy_signal_stocks])
        monthly_msg = "[월봉 기준]\n"
        monthly_msg += "\n".join([f"{ticker} {name} {url}\n" for ticker, name, url in monthly_buy_signal_stocks])
        return weekly_msg + "\n" + monthly_msg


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
        while True:
            print("\n시장 추세 확인 옵션:")
            print("1. KOSPI/KOSDAQ 시장 추세")
            print("2. 외국인 선물/현물 순매수")
            print("4. 오늘의 고거래량 종목")
            print("5. 일봉 이평선 정배열 종목")
            print("6. 주봉 이평선 정배열 종목")
            print("7. 환율과 KOSPI 그래프")
            print("8. 외국인과 기관의 3일 연속 순매수 종목")
            print("10. 오늘 52주 신고가 종목")
            print("14. 주요 산업 ETF 수익률 분석")
            print("15. 60주 이동평균선 돌파 종목")
            print("16. 외국인 누적 순매수 상위 10")
            print("17. KOSPI/KOSDAQ 시총 하위 30 수익률")
            print("18. RS 지표 분석")
            print("19. 나스닥 vs 코스피 vs 비트코인")
            print("a. 모두 확인하기")
            print("b. 종목 후보 리스트 CSV 저장")
            print("c. 전략3 후보 종목")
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
            elif option == '5':
                tele_msg = "📈 일봉 이평선 정배열 종목 📈\n"
                tele_msg += self._get_daily_bullish_alignment_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_daily_bullish_alignment_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("일봉 이평선 정배열 종목 확인 완료\n")
            elif option == '6':
                tele_msg = "📈 주봉 이평선 정배열 종목 📈\n"
                tele_msg += self._get_weekly_bullish_alignment_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_weekly_bullish_alignment_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("주봉 이평선 정배열 종목 확인 완료\n")
            elif option == '7':
                await send_image_func(self.krw_usd_kospi_trend())
                time.sleep(1)
                await send_image_func(self.krw_yen_kospi_trend())
                print("환율과 KOSPI 그래프 확인 완료\n")
            elif option == '8':
                tele_msg = "💰 외국인과 기관의 3일 연속 순매수 종목 💰\n"
                tele_msg += self._get_foreign_institution_buy_trend_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_foreign_institution_buy_trend_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("외국인과 기관의 3일 연속 순매수 종목 확인 완료\n")
            elif option == '10':
                tele_msg = "💰 오늘 52주 신고가 종목 💰\n"
                tele_msg += self._get_52_week_high_stocks_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_52_week_high_stocks_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("\n오늘 52주 신고가 종목 확인 완료\n")
            elif option == '14':
                print("주요 산업 ETF 수익률 분석을 시작합니다...\n")
                img = self.analyze_etf_profit_trend()
                if img:
                    await send_image_func(img)
                    print("ETF 수익률 분석 완료.\n")
                else:
                    print("ETF 수익률 분석 실패.\n")
            elif option == '15':
                tele_msg = "🚀 60주 이동평균선 돌파 종목 🚀\n"
                tele_msg += self._get_60w_ma_breakout_stocks_message(kospi_tickers, "KOSPI")
                tele_msg += "\n"
                tele_msg += self._get_60w_ma_breakout_stocks_message(kosdaq_tickers, "KOSDAQ")
                await send_message_func(tele_msg)
                print("60주 이동 평균선 돌파 종목 전송 완료.\n")
            elif option == '16':
                print("최근 외국인 누적 순매수 상위 종목 분석 중...\n")
                end_date_dt = datetime.now()
                start_date_dt = end_date_dt - timedelta(days=10)
                start_date, end_date = start_date_dt.strftime("%Y%m%d"), end_date_dt.strftime("%Y%m%d")
                tele_msg = f"💰 외국인 누적 순매수 금액 상위 종목 ({start_date[4:]}~{end_date[4:]})\n"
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
            elif option == '18':
                print("KOSPI 200 종목 RS 지표 분석 시작...")
                file_path = self.calculate_rs_index(kospi_tickers, "KOSPI200")
                if file_path:
                    await send_document_func(file_path)
                print("KOSDAQ 150 종목 RS 지표 분석 시작...")
                file_path = self.calculate_rs_index(kosdaq_tickers, "KOSDAQ150")
                if file_path:
                    await send_document_func(file_path)
                print("RS 지표 분석 완료.\n")
            elif option == '19':
                print("나스닥 vs 코스피 vs 비트코인 추세 비교 시작...")
                img = self.compare_btc_nasdaq_kospi_trend()
                if img:
                    await send_image_func(img)
                    print("추세 비교 완료.\n")
            elif option == 'a':
                await self.check_all_market_trends(kospi_tickers, kosdaq_tickers, send_image_func, send_message_func)
                print("모든 시장 추세 확인 완료.\n")
            elif option == 'b':
                csv_file = self.save_trend_stock_candidates_to_csv(kospi_tickers, kosdaq_tickers)
                print(f"종목 후보 리스트가 {csv_file}에 저장되었습니다.\n")
            elif option == 'c':
                tele_msg = "[전략3 후보 종목]\n"
                tele_msg += self._get_stratagy3_stock_candidates(all_tickers)
                await send_message_func(tele_msg)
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
                                     send_message_func: Callable[[str], asyncio.Future]):
        #await send_image_func(self.market_index_pbr_trend("KOSPI"))
        #print("KOSPI 시장 추세 확인 완료.\n")

        #await send_image_func(self.market_index_pbr_trend("KOSDAQ"))
        #print("KOSDAQ 시장 추세 확인 완료.\n")

        #await send_image_func(self.foreign_net_buying_amount())
        #print("외국인 현물 순매수 확인 완료.\n")

        #await send_image_func(self.future_index_trend())
        #print("외국인 선물 순매수 확인 완료\n")

        tele_msg = "🚀 오늘의 고거래량 종목 🚀\n"
        tele_msg += self._get_high_volume_stocks_message(kospi_tickers, "KOSPI")
        tele_msg += "\n"
        tele_msg += self._get_high_volume_stocks_message(kosdaq_tickers, "KOSDAQ")
        await send_message_func(tele_msg)
        await asyncio.sleep(1)
        print("고거래량 종목 확인 완료.\n")

        tele_msg = "📈 일봉 이평선 정배열 종목 📈\n"
        tele_msg += self._get_daily_bullish_alignment_message(kospi_tickers, "KOSPI")
        tele_msg += "\n"
        tele_msg += self._get_daily_bullish_alignment_message(kosdaq_tickers, "KOSDAQ")
        await send_message_func(tele_msg)
        await asyncio.sleep(1)
        print("일봉 이평선 정배열 종목 확인 완료.\n")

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

        tele_msg = "🚀 60주 이동평균선 돌파 종목 🚀\n"
        tele_msg += self._get_60w_ma_breakout_stocks_message(kospi_tickers, "KOSPI")
        tele_msg += "\n"
        tele_msg += self._get_60w_ma_breakout_stocks_message(kosdaq_tickers, "KOSDAQ")
        await send_message_func(tele_msg)
        print("60주 이동 평균선 돌파 종목 전송 완료.\n")

        tele_msg = "💰 외국인과 기관의 3일 연속 순매수 종목 💰\n"
        tele_msg += self._get_foreign_institution_buy_trend_message(kospi_tickers, "KOSPI")
        tele_msg += "\n"
        tele_msg += self._get_foreign_institution_buy_trend_message(kosdaq_tickers, "KOSDAQ")
        await send_message_func(tele_msg)
        await asyncio.sleep(1)
        print("외국인과 기관의 3일 연속 순매수 종목 확인 완료.\n")

        print("주요 산업 ETF 수익률 분석을 시작합니다.\n")
        etf_img = self.analyze_etf_profit_trend()
        if etf_img:
            await send_image_func(etf_img)
            await asyncio.sleep(1)
            print("ETF 수익률 분석 완료\n")

        #print("최근 외국인 누적 순매수 상위 종목 분석 중...\n")
        #end_date_dt = datetime.now()
        #start_date_dt = end_date_dt - timedelta(days=10)
        #start_date, end_date = start_date_dt.strftime("%Y%m%d"), end_date_dt.strftime("%Y%m%d")
        #tele_msg = f"💰 외국인 누적 순매수 상위 종목 ({start_date[4:]}~{end_date[4:]})\n"
        #tele_msg += self._get_top_stocks_investor_trend_message(kospi_tickers, start_date, end_date, 'foreign', 'KOSPI')
        #tele_msg += self._get_top_stocks_investor_trend_message(kosdaq_tickers, start_date, end_date, 'foreign', 'KOSDAQ')
        #await send_message_func(tele_msg)
        #print("외국인 누적 순매수 상위 종목 확인 완료\n")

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



    def find_60w_ma_breakout_stocks(self, tickers: List[Tuple[str, str]]) -> List[Tuple[str, str, str]]:
        """
        주봉 60주 이동평균선을 돌파한 종목을 찾는다.
        조건:
        1. 이번주 돌파: 현재가 > 60주선 and 지난주 < 60주선
        2. 지난주 돌파: 현재가 > 60주선 and 지난주 > 60주선 and 지지난주 < 60주선
        3. 지지난주 돌파: 현재가 > 60주선 and 지난주 > 60주선 and 지지난주 > 60주선 and 3주전 < 60주선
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
            cond1 = (current_close > current_ma60) and (prev1_close < prev1_ma60)
            # 조건 2: 지난주 돌파 (현재도 유지)
            cond2 = (current_close > current_ma60) and (prev1_close > prev1_ma60) and (prev2_close < prev2_ma60)
            # 조건 3: 지지난주 돌파 (현재도 유지)
            cond3 = (current_close > current_ma60) and (prev1_close > prev1_ma60) and (prev2_close > prev2_ma60) and (prev3_close < prev3_ma60)
            if cond1 or cond2 or cond3:
                naver_url = self._get_naver_finance_url(ticker)
                breakout_stocks.append((ticker, name, naver_url))
            progress = (i + 1) / len(tickers) * 100
            print(f"\r60주 이평선 돌파 분석 중: {progress:.1f}%", end="")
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

        # KOSPI 데이터 가져오기 (pykrx)
        # KOSPI code: 1001
        kospi_df = stock.get_index_ohlcv_by_date(start_date_str, end_date_str, "1001")

        # 원/달러 환율 데이터 가져오기 (yfinance)
        # KRW=X
        krw_usd_df = yf.download("KRW=X", start=start_date, end=end_date)

        # 데이터프레임 인덱스 timezone 정리 (yfinance 데이터가 timezone-aware일 수 있음)
        if krw_usd_df.index.tz is not None:
            krw_usd_df.index = krw_usd_df.index.tz_localize(None)

        # 그래프 그리기
        fig, ax1 = plt.subplots(figsize=(14, 7))
        self._setup_korean_font()

        # 왼쪽 축: 원/달러 환율 (파란색)
        ax1.plot(krw_usd_df.index, krw_usd_df['Close'], label='원/달러 환율', color='blue')
        ax1.set_xlabel('Date')
        ax1.set_ylabel('원/달러 환율', color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')

        # 오른쪽 축: KOSPI 지수 (빨간색)
        ax2 = ax1.twinx()
        ax2.plot(kospi_df.index, kospi_df['종가'], label='KOSPI 지수', color='red')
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

        # KOSPI 데이터 가져오기 (pykrx)
        # KOSPI code: 1001
        kospi_df = stock.get_index_ohlcv_by_date(start_date_str, end_date_str, "1001")

        # 원/엔 환율 데이터 가져오기 (yfinance)
        # JPYKRW=X
        yen_krw_df = yf.download("JPYKRW=X", start=start_date, end=end_date)

        # 데이터프레임 인덱스 timezone 정리
        if yen_krw_df.index.tz is not None:
            yen_krw_df.index = yen_krw_df.index.tz_localize(None)

        # 그래프 그리기
        fig, ax1 = plt.subplots(figsize=(14, 7))
        self._setup_korean_font()

        # 왼쪽 축: 원/엔 환율 (파란색)
        ax1.plot(yen_krw_df.index, yen_krw_df['Close'], label='원/엔 환율', color='blue')
        ax1.set_xlabel('Date')
        ax1.set_ylabel('원/엔 환율', color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')

        # 오른쪽 축: KOSPI 지수 (빨간색)
        ax2 = ax1.twinx()
        ax2.plot(kospi_df.index, kospi_df['종가'], label='KOSPI 지수', color='red')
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


    def _plot_profit_trend_table(self, stock_list: List[Tuple[str, str]],

                                 data_df: pd.DataFrame,
                                 image_path: str,
                                 table_title: str):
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

    def _get_daily_bullish_alignment_message(self, tickers: List[Tuple[str, str]], market_title: str) -> str:
        message = f"[{market_title}]\n"
        bullish_alignment_stocks = self.find_daily_bullish_alignment(tickers)
        if bullish_alignment_stocks:
            for ticker, name, url in bullish_alignment_stocks:
                message += f"{ticker} {name} {url}\n"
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


    def _get_60w_ma_breakout_stocks_message(self, tickers: List[Tuple[str, str]], market_title: str) -> str:
        message = f"[{market_title}]\n"
        print(f"{market_title} 60주 이동평균선 돌파 종목 분석 중...\n")
        breakout_stocks = self.find_60w_ma_breakout_stocks(tickers)
        if breakout_stocks:
            for ticker, name, url in breakout_stocks:
                message += f"{ticker} {name} {url}\n"
        else:
            message += "  - 없음\n"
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
