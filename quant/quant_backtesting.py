from matplotlib import pyplot as plt
from quant.quant import Quant
from screener.stock_screener import StockScreener
from typing import List, Tuple
import pandas as pd
import yfinance as yf
from datetime import datetime, timedelta
import time
import requests
from io import StringIO


class QuantBacktesting:
    def __init__(self, stock_start_date, backtest_start_date):
        self.MAX_NUM_BUY_STOCKS = 5 # 최대 열 종목을 투자
        self.stock_start_date = stock_start_date
        self.backtest_start_date = backtest_start_date
        #self.kospi_stock_list = self._get_stock_list("stockMkt")
        #self.kosdaq_stock_list = self._get_stock_list("kosdaqMkt")

    
    def backtest_report(self):
        '''
        백테스트 결과를 보고
        '''
        profit = self._backtest() # 투자 종목들의 수익률
        print(f"최종 계좌 수익률: {profit:.1f}%")


    def _cal_account_earnings(self, profit):
        PORTFOLIO_RATIO = 1 / self.MAX_NUM_BUY_STOCKS
        return profit * PORTFOLIO_RATIO


    def _cal_account_total_profits(self, stock_profits):
        PORTFOLIO_RATIO = 1 / self.MAX_NUM_BUY_STOCKS
        profits = sum([PORTFOLIO_RATIO * profit for _, profit in stock_profits.values()])
        return profits

    # internal methods

    def _backtest(self) -> dict[str, (str, float)]:
        '''
        여러 전략에 대한 백테스트 실행
        Returns:
            dict[str, float]: 각 종목별 총 수익률 딕셔너리 (%)
            예: {'삼성전자': 15.5, 'LG전자': 20.3, ...}
        '''
        kospi200_tickers = StockScreener.get_n_kospi200_stocks(50) # Test
        kosdaq150_tickers = StockScreener.get_n_kosdaq150_stocks(20) # Test
        test_stock_tickers = kospi200_tickers + kosdaq150_tickers
        test_stock_data = self._fetch_stock_data_from_yf(test_stock_tickers)
        kospi_data = self._fetch_kospi_index()
        kospi200_data = self._fetch_kospi200_index()

        num_buy_stocks = 0

        PORTFOLIO_RATIO = 1 / self.MAX_NUM_BUY_STOCKS
        current_position = {} # {ticker: "BUY" or None}
        daily_profits = [] # 매일의 계좌 수익률을 저장할 리스트

        # 날짜별로 루프를 돌면서
        for date in test_stock_data[0][2].index[test_stock_data[0][2].index >= self.backtest_start_date]:
            today_profit = 0.0
            
            for ticker, name, stock_data in test_stock_data:
                try:
                    current_price = stock_data.loc[date, 'Close']
                except KeyError as e:
                    print(f"Error: {e}, ticker: {ticker}, date: {date}")
                    continue  # 에러 발생 시 현재 반복 건너뛰고 다음 ticker로 이동

                # 전략 실행
                quant = Quant(ticker, stock_data.loc[:date], kospi_data.loc[:date])
                signal = quant.strategy1()

                # 매도 조건 함수로 분리
                def should_sell(signal, current_price, buy_price):
                    """
                    매도 조건을 확인하는 함수
                    - 매도 신호이거나, 현재 가격이 매수 가격보다 3% 이상 하락한 경우 True 반환
                    """
                    if signal == "SELL":
                        return True
                    if current_price <= buy_price * 0.97:  # 3% 하락 시 손절매
                        return True
                    return False

                # 현재 ticker가 매수 상태인지 확인
                if ticker in current_position:
                    buy_price = current_position[ticker]["buy_price"]

                    # 매도 조건을 만족하면 매도
                    if should_sell(signal, current_price, buy_price):
                        profit = ((current_price - buy_price) / buy_price) * 100
                        if profit <= -2.0: # 손해가 2%를 넘어가면 바로 매도하고 손실을 -2%로 설정
                            profit = -2.0
                        today_profit += profit
                        num_buy_stocks -= 1
                        del current_position[ticker]  # 매도 후 정보 삭제
                        print(f"매도 {date.strftime('%Y-%m-%d')} {name} 수익률: {profit:.1f}%")
                else:
                    # 매수 조건을 만족하고 현재 매수 상태가 아니면 매수
                    if signal == "BUY":
                        if num_buy_stocks < self.MAX_NUM_BUY_STOCKS:
                            num_buy_stocks += 1
                            current_position[ticker] = {"buy_date": date, "buy_price": current_price}
                            print(f"매수 {date.strftime('%Y-%m-%d')} {name} {current_price} 보유종목 수: {num_buy_stocks}")
            daily_profits.append((date, today_profit * PORTFOLIO_RATIO))

        # TODO: 마지막 날짜에 매수 포지션이 있다면 매도하고 수익률 처리

        # 백테스팅 종료 후 수익률 그래프 그리기
        self._plot_daily_profits(daily_profits, kospi200_data)

        total_profit = sum(profit for _, profit in daily_profits)
        return total_profit


    def _plot_daily_profits(self, daily_profits: List[Tuple[datetime, float]], kospi_data: pd.DataFrame):
        """
        매일의 계좌 수익률을 그래프로 그리는 함수
        """
        dates, profits = zip(*daily_profits)  # 날짜와 수익률 분리

        # KOSPI 데이터에서 백테스팅 기간과 일치하는 데이터만 추출
        kospi_start_date = dates[0]
        kospi_end_date = dates[-1]
        filtered_kospi = kospi_data[(kospi_data.index >= kospi_start_date) & (kospi_data.index <= kospi_end_date)]

        fig, ax1 = plt.subplots(figsize=(20, 6))

        # 계좌 수익률 그래프 (왼쪽 Y 축)
        ax1.plot(dates, profits, label='Account Profit', color='blue')
        ax1.set_xlabel("Date")
        ax1.set_ylabel("Profit (%)", color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')
        ax1.grid(True)

        # KOSPI 지수 그래프 (오른쪽 Y 축)
        ax2 = ax1.twinx()  # 두 번째 Y 축 생성
        ax2.plot(filtered_kospi.index, filtered_kospi["Close"], label='KOSPI200 Index', color='red')
        ax2.set_ylabel("KOSPI200 Index", color='red')
        ax2.tick_params(axis='y', labelcolor='red')

        plt.title("Daily Profit vs KOSPI200 Index")
        plt.xticks(rotation=45)
        plt.tight_layout()
        plt.savefig("daily_account_profit_vs_kospi200.png")
        #plt.show()


    def _fetch_stock_data_from_yf(self, tickers: List[Tuple[str, str]]) -> List[Tuple[str, str, pd.DataFrame]]:
        '''
        주식 데이터를 Yahoo Finance에서 가져오는 함수
        Returns:
            List[Tuple[str, str, pd.DataFrame]]: 종목 코드, 종목 이름, 주가 데이터를 포함한 리스트
        '''
        today = datetime.now().date()
        end_date = today + timedelta(days=1)
        
        stock_data = []
        for ticker, name in tickers:
            data = yf.download(ticker, start=self.stock_start_date, end=end_date.strftime("%Y-%m-%d"))
            stock_data.append((ticker, name, data))
            time.sleep(0.5)  # 요청 사이에 짧은 지연 추가
        return stock_data


    def _fetch_kospi200_index(self) -> pd.DataFrame:
        """KOSPI200 지수 데이터를 가져오는 함수
        Returns:
            pd.DataFrame: KOSPI 지수 데이터 (시가, 고가, 저가, 종가, 거래량 포함)
        """
        today = datetime.now().date()
        try:
            kospi200_data = yf.download(
                "^KS200",  # KOSPI200의 올바른 Yahoo Finance 티커
                start=self.stock_start_date,
                end=today.strftime("%Y-%m-%d")  # 종료일을 오늘로 설정
            )
            return kospi200_data
        except Exception as e:
            print(f"KOSPI200 지수 데이터 다운로드 중 오류 발생: {e}")
            return pd.DataFrame()


    def _fetch_kospi_index(self) -> pd.DataFrame:
        """KOSPI 지수 데이터를 가져오는 함수
        Returns:
            pd.DataFrame: KOSPI 지수 데이터 (시가, 고가, 저가, 종가, 거래량 포함)
        """
        today = datetime.now().date()
        end_date = today + timedelta(days=1)
        
        try:
            kospi_data = yf.download(
                "^KS11",  # KOSPI 지수의 Yahoo Finance 티커
                start=self.stock_start_date,
                end=end_date.strftime("%Y-%m-%d")
            )
            return kospi_data
        except Exception as e:
            print(f"KOSPI 지수 데이터 다운로드 중 오류 발생: {e}")
            return pd.DataFrame()


    # KOSPI 및 KOSDAQ 종목 코드, 종목명을 가져오는 함수
    def _get_stock_list(self, market_type: str) -> List[Tuple[str, str]]:
        try:
            url = f"https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&marketType={market_type}"
            response = requests.get(url)
            response.encoding = "euc-kr"
            
            df = pd.read_html(StringIO(response.text), header=0)[0]
            df["종목코드"] = df["종목코드"].apply(
                lambda x: f"{x:06d}.KS" if market_type == "stockMkt" else f"{x:06d}.KQ"
            )
            df = df[~df["회사명"].str.contains("스팩")]  # '스팩'이 포함된 종목 제외

            stock_list: List[Tuple[str, str]] = []
            for _, row in df.iterrows():
                ticker = row["종목코드"]
                name = row["회사명"]
                stock_list.append((ticker, name))

            return stock_list
            
        except requests.RequestException as e:
            print(f"데이터 다운로드 중 오류 발생: {e}")
            return []
        except Exception as e:
            print(f"데이터 처리 중 오류 발생: {e}")
            return []


backtesting = QuantBacktesting(stock_start_date="2023-01-01", backtest_start_date="2024-01-02")
backtesting.backtest_report()