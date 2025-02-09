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
from pykrx import stock

class MarketTrend:
    def __init__(self):
        pass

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


    def market_pbr_trend(self, market_type: str) -> str:
        """
        코스피 또는 코스닥의 PBR 추이를 PNG로 저장하고 파일 경로를 반환하는 함수 (PyKRX 사용)
        Args:
            market_type (str): "KOSPI200" 또는 "KOSDAQ150"
        Returns:
            str: 이미지 파일 경로
        """
        if market_type == "KOSPI200":
            MARKET_CODE = "1028"
        elif market_type == "KOSDAQ150":
            MARKET_CODE = "2203"
        else:
            print(f"Invalid market type: {market_type}")
            return None

        image_path = f"{market_type}_pbr.png"
        end_date = datetime.now().strftime("%Y%m%d")
        # 오늘로부터 5년전
        start_date = (datetime.now() - timedelta(days=365*5)).strftime("%Y%m%d")
        market_data = None
        try:
            '''
            ohlvc is DataFrame:
                        시가      고가       저가      종가      거래량        거래대금
            날짜
            2021-01-04  2874.50  2946.54  2869.11  2944.45  1026510465  25011393960858
            2021-01-05  2943.67  2990.57  2921.84  2990.57  1519911750  26548380179493
            2021-01-06  2993.34  3027.16  2961.37  2968.21  1793418534  29909396443430
            '''
            ohlcv = stock.get_index_ohlcv_by_date(start_date, end_date, MARKET_CODE)
            '''
            fundamentals is DataFrame:
                        종가            등락률       PER          선행PER       PBR       배당수익률
            날짜
            2021-01-04  2944.45        2.47       30.200001    0.0          1.19      1.44
            2021-01-05  2990.57        1.57       30.680000    0.0          1.20      1.42
            2021-01-06  2968.21       -0.75       30.450001    0.0          1.20      1.43
            '''
            fundamentals = stock.get_index_fundamental_by_date(start_date, end_date, MARKET_CODE)

            data = ohlcv.drop(columns=['종가']).merge(fundamentals, left_index=True, right_index=True)
            data.reset_index(inplace=True)
        except Exception as e:
            print("An error occurred while fetching data:", e)
            return None

        # PER, PBR 밴드 설정
        data['PER'] = data['PER'].fillna(0)
        data['PBR'] = data['PBR'].fillna(0)
        pbr_min = data['PBR'].min()
        pbr_max = data['PBR'].max()
        pbr_avg = data['PBR'].mean()

        # 그래프 그리기
        plt.figure(figsize=(12, 5))  # 그래프 크기 조정

        fig, ax1 = plt.subplots(figsize=(12, 5))
        ax1.set_ylabel('PBR', color='green', fontsize=8)
        ax1.tick_params(axis='y', labelcolor='green', labelsize=8)

        # PBR 그래프 (왼쪽 y축)
        ax1.plot(data['날짜'], data['PBR'], label='PBR', color='green')
        ax1.axhline(pbr_min, color='green', linestyle='--', label='PBR Min')
        ax1.axhline(pbr_max, color='green', linestyle='--', label='PBR Max')

        # data 종가 그래프 (오른쪽 y축)
        ax2 = ax1.twinx()
        ax2.plot(data['날짜'], data['종가'], label='Close', color='red')
        ax2.set_ylabel(f'{market_type} Close', color='red', fontsize=8)
        ax2.tick_params(axis='y', labelcolor='red', labelsize=8)

        fig.tight_layout()

        plt.title(f'{market_type} PBR Trends', fontsize=10)
        plt.xlabel('Date', fontsize=8)
        plt.grid(True)

        # 타이틀이 짤리지 않도록 여백 조정
        plt.subplots_adjust(top=0.9)

        plt.savefig(image_path, dpi=300)
        plt.close()
        return image_path


    # 그래프 저장 함수
    def foreign_net_buying_amount(self) -> str:
        """
        외국인 순매수 금액 추이 그래프
        Returns:
            str: 이미지 파일 경로
        """
        image_path = "foreign_net_buying_amount.png"
        def __get_foreign_net_buying__(market):
            # 1년 전부터 오늘까지 외국인 순매수 데이터 수집.
            end_date = datetime.today().strftime("%Y%m%d")
            start_date = (datetime.today() - timedelta(days=365)).strftime("%Y%m%d")
            data = stock.get_market_trading_value_by_date(start_date, end_date, market)
            data['외국인합계'] = data['외국인합계'] / 100_000_000  # 억 단위로 변경
            
            # 주 단위로 데이터 리샘플링
            #weekly_data = data.resample('W').sum()  # 주 단위로 합계 계산
            
            return data

        # KOSPI와 KOSDAQ 시장의 데이터 수집
        kospi_df = __get_foreign_net_buying__("KOSPI")
        kosdaq_df = __get_foreign_net_buying__("KOSDAQ")

        # KOSPI200 및 KOSDAQ150 지수 데이터 수집
        end_date = datetime.today().strftime("%Y-%m-%d")
        start_date = (datetime.today() - timedelta(days=365)).strftime("%Y-%m-%d")
        kospi200 = yf.download("^KS11", start=start_date, end=end_date)
        kosdaq150 = yf.download("^KQ11", start=start_date, end=end_date)

        # 그래프 그리기
        fig, axes = plt.subplots(nrows=2, ncols=1, figsize=(17, 12))
        
        # 첫 번째 그래프: KOSPI 외국인 순매수 및 KOSPI200 지수
        axes[0].bar(kospi_df.index, kospi_df['외국인합계'], label='KOSPI 외국인 순매수 (억)', 
                    color=['red' if x > 0 else 'blue' for x in kospi_df['외국인합계']])
        ax1_twin = axes[0].twinx()
        ax1_twin.plot(kospi200.index, kospi200['Close'], label='KOSPI200 지수', color='green')
        axes[0].set_title('KOSPI 외국인 순매수 추이')
        axes[0].set_ylabel('KOSPI 순매수 금액 (억)')
        axes[0].set_xlabel('Date')
        axes[0].grid(True)
        
        # 두 번째 그래프: KOSDAQ 외국인 순매수 및 KOSDAQ150 지수
        axes[1].bar(kosdaq_df.index, kosdaq_df['외국인합계'], label='KOSDAQ 외국인 순매수 (억)', 
                    color=['red' if x > 0 else 'blue' for x in kosdaq_df['외국인합계']])
        ax2_twin = axes[1].twinx()
        ax2_twin.plot(kosdaq150.index, kosdaq150['Close'], label='KOSDAQ150 지수', color='purple')
        axes[1].set_title('KOSDAQ 외국인 순매수 추이')
        axes[1].set_ylabel('KOSDAQ 순매수 금액 (억)')
        axes[1].set_xlabel('Date')
        axes[1].grid(True)

        plt.tight_layout()

        # 그래프 저장
        plt.savefig(image_path, dpi=300)
        plt.close()

        return image_path

    def won_doller_kospi_index_trend(self) -> str:
        """
        원/달러 환율과 코스피 지수의 가격 추이 그래프
        Returns:
            str: 이미지 파일 경로
        """
        # 원/달러 환율 데이터를 가져오는 함수
        def __get_won_doller_data__():
            ticker = 'KRW=X'
            start_date = "2021-01-01"
            end_date = datetime.now().strftime('%Y-%m-%d')
            data = yf.download(ticker, start=start_date, end=end_date)
            return data
        # 코스피 지수 데이터를 가져오는 함수
        def __get_kospi_data__():
            ticker = '^KS11'
            start_date = "2021-01-01"
            end_date = datetime.now().strftime('%Y-%m-%d')
            data = yf.download(ticker, start=start_date, end=end_date)
            return data
        # 데이터를 시각화하는 함수
        def __plot_won_doller_and_kospi__(won_doller_data, kospi_data) -> str:
            fig, ax1 = plt.subplots(figsize=(16, 7))
            # 원/달러 환율 (왼쪽 Y축)
            ax1.plot(won_doller_data.index, won_doller_data['Close'], label='USD/KRW Exchange Rate', color='green')
            ax1.set_xlabel('Date', fontsize=10)
            ax1.set_ylabel('USD/KRW Exchange Rate', fontsize=10, color='green')
            ax1.tick_params(axis='y', labelcolor='green')
            ax1.grid(True)
            # 코스피 지수 (오른쪽 Y축)
            ax2 = ax1.twinx()
            ax2.plot(kospi_data.index, kospi_data['Close'], label='KOSPI Index', color='blue')
            ax2.set_ylabel('KOSPI Index', fontsize=10, color='blue')
            ax2.tick_params(axis='y', labelcolor='blue')
            # 제목 및 범례 추가
            plt.title('USD/KRW Exchange Rate and KOSPI Index Trend (2021 - Today)', fontsize=12)
            fig.tight_layout()
            image_path = "won_doller_kospi_index_trend.png"
            plt.savefig(image_path, dpi=300)
            plt.legend()
            plt.close()
            return image_path
        won_doller_data = __get_won_doller_data__()
        kospi_data = __get_kospi_data__()
        return __plot_won_doller_and_kospi__(won_doller_data, kospi_data)


    def bitcoin_doller_index_trend(self) -> str:
        """
        2021년부터 오늘까지의 비트코인과 달러 인덱스의 가격 추이 그래프
        Returns:
            str: 이미지 파일 경로
        """
        # 비트코인 데이터를 가져오는 함수
        def __get_bitcoin_data__():
            ticker = 'BTC-USD'  # 비트코인 티커
            start_date = "2021-01-01"
            end_date = datetime.now().strftime('%Y-%m-%d')
            data = yf.download(ticker, start=start_date, end=end_date)
            return data

        # 달러 환율 데이터를 가져오는 함수
        def __get_usd_data__():
            ticker = "DX-Y.NYB"  # 필요에 따라 "DXY=X"로 변경 가능
            start_date = "2021-01-01"
            end_date = datetime.now().strftime('%Y-%m-%d')
            data = yf.download(ticker, start=start_date, end=end_date)
            return data

        # 데이터를 시각화하는 함수
        def __plot_bitcoin_and_usd__(bitcoin_data, usd_data) -> str:
            fig, ax1 = plt.subplots(figsize=(16, 7))

            # 비트코인 가격 (왼쪽 Y축)
            ax1.plot(bitcoin_data.index, bitcoin_data['Close'], label='Bitcoin Price (Close)', color='green')
            ax1.set_xlabel('Date', fontsize=10)
            ax1.set_ylabel('Bitcoin Price (USD)', fontsize=10, color='green')
            ax1.tick_params(axis='y', labelcolor='green')
            ax1.grid(True)

            # 달러 인덱스 (오른쪽 Y축)
            ax2 = ax1.twinx()
            ax2.plot(usd_data.index, usd_data['Close'], label='USD Index', color='blue')
            ax2.set_ylabel('USD Index', fontsize=10, color='blue')
            ax2.tick_params(axis='y', labelcolor='blue')

            # 제목 및 범례 추가
            plt.title('Bitcoin and USD Index Trend (2021 - Today)', fontsize=12)
            fig.tight_layout()
            image_path = "bitcoin_usd_index_trend.png"
            plt.savefig(image_path, dpi=300)
            plt.legend()
            plt.close()
            return image_path

        bitcoin_data = __get_bitcoin_data__()
        usd_data = __get_usd_data__()
        return __plot_bitcoin_and_usd__(bitcoin_data, usd_data)


    def copper_yuan_price_trend(self) -> str:
        """
        구리와 위안화 가격 추이 그래프
        Returns:
            str: 이미지 파일 경로
        """
        # 2021년부터 현재까지의 데이터를 가져오는 함수
        def __get_copper_data__():
            ticker = 'HG=F'  # 구리 선물 티커
            start_date = "2021-01-01"
            end_date = datetime.now().strftime('%Y-%m-%d')
            data = yf.download(ticker, start=start_date, end=end_date)
            return data

        # 중국 위안화 데이터를 가져오는 함수
        def __get_yuan_data__():
            ticker = 'CNY=X'  # 중국 위안화 환율 티커
            start_date = "2021-01-01"
            end_date = datetime.now().strftime('%Y-%m-%d')
            data = yf.download(ticker, start=start_date, end=end_date)
            return data

    # 데이터를 시각화하는 함수
        def __plot_copper_and_yuan__(copper_data, yuan_data) -> str:
            fig, ax1 = plt.subplots(figsize=(16, 7))

            # 구리가격 (왼쪽 Y축)
            ax1.plot(copper_data.index, copper_data['Close'], label='Copper Price (Close)', color='green')
            ax1.set_xlabel('Date', fontsize=10)
            ax1.set_ylabel('Copper Price (USD)', fontsize=10, color='green')
            ax1.tick_params(axis='y', labelcolor='green')
            ax1.grid(True)

            # 중국 위안화 (오른쪽 Y축)
            ax2 = ax1.twinx()
            ax2.plot(yuan_data.index, yuan_data['Close'], label='CNY/USD (Close)', color='blue')
            ax2.set_ylabel('CNY/USD Exchange Rate', fontsize=10, color='blue')
            ax2.tick_params(axis='y', labelcolor='blue')

            # 제목 및 범례 추가
            plt.title('Copper Price and CNY/USD Exchange Rate Trend (2021 - Today)', fontsize=12)
            fig.tight_layout()
            image_path = "copper_yuan_price_trend.png"
            plt.savefig(image_path, dpi=300)
            plt.legend()
            plt.close()
            return image_path

        copper_data = __get_copper_data__()
        yuan_data = __get_yuan_data__()
        return __plot_copper_and_yuan__(copper_data, yuan_data)

    def options_put_call_ratio(self) -> str:
        # 시작일과 종료일 설정
        start_date = "20230101"
        end_date = datetime.now().strftime("%Y%m%d")

        # pyKRX를 사용하여 옵션 데이터를 가져오고 PUT/CALL RATIO 계산
        def __get_put_call_ratio__(start_date, end_date):
            # KRX 옵션 데이터를 가져옵니다
            df = stock.get_index_option_ohlcv_by_date(start_date, end_date, "KOSPI")

            # PUT/CALL 거래량을 계산
            put_volume = df[df["옵션구분"] == "풋옵션"]["거래량"].groupby(df.index).sum()
            call_volume = df[df["옵션구분"] == "콜옵션"]["거래량"].groupby(df.index).sum()

            # PUT/CALL RATIO 계산
            put_call_ratio = (put_volume / call_volume).fillna(0)

            # 결과를 데이터프레임으로 반환
            return pd.DataFrame({"Date": put_call_ratio.index, "Put/Call Ratio": put_call_ratio.values}).set_index("Date")
        data = __get_put_call_ratio__(start_date, end_date)

        # 그래프 시각화
        if not data.empty:
            plt.figure(figsize=(12, 6))
            plt.plot(data.index, data['Put/Call Ratio'], label='Put/Call Ratio', color='blue')
            plt.axhline(y=1.0, color='red', linestyle='--', label='Threshold (1.0)')
            plt.title('KOSPI Futures and Options Put/Call Ratio (2023 - Present)', fontsize=14)
            plt.xlabel('Date', fontsize=12)
            plt.ylabel('Put/Call Ratio', fontsize=12)
            plt.legend()
            plt.grid()
            plt.tight_layout()
            plt.show()
        else:
            print("데이터가 없습니다. 확인 후 다시 시도해주세요.")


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