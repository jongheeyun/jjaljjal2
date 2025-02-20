import yfinance as yf
from pykrx import stock
from matplotlib import pyplot as plt
from screener.stock_screener import StockScreener
from quant.quant_strategy import QuantStrategy
from typing import List, Tuple
import pandas as pd
from datetime import datetime, timedelta
import time
import requests
from io import StringIO
import logging
from db.stock_db import StockDB
import numpy as np
import logging_config

class QuantBacktesting:
    def __init__(self, start_date: str, end_date: str, strategy: str):
        '''
        Backtesting initial setup
        Args:
            start_date (str): Backtesting start date (YYYYMMDD)
            end_date (str): Backtesting end date (YYYYMMDD)
        '''
        self.logger = logging_config.get_logger("jjaljjal2")
        self.max_buy_stocks = 10 # Maximum number of stocks to invest in
        self.max_buy_amount = 4_000_000 # Maximum amount of money to invest in
        self.start_date = start_date
        self.end_date = end_date
        self.strategy = strategy

    def run(self):
        ''' Execute backtesting '''
        print(f"Final account profit: {self._backtest():.1f}%")

    # internal methods

    def _backtest(self) -> float:
        '''
        Execute backtesting for the strategy
            Invest in up to max_buy_stocks stocks (1/max_buy_stocks per stock)
            FOR (from begin_date to end_date):
                FOR (each ticker):
                    - If not held and conditions are met, buy
                        - QuantStrategy.strategy1() returns "BUY"
                    - If held and conditions are met, sell
                        - QuantStrategy.strategy1() returns "SELL"
                        - Sell if current price drops more than 2% from the initial buy price (stop-loss)
                        - Sell if current price drops more than 3% from the previous day's close
                        - Calculate profit for sold stocks
                - Calculate daily account profit
                - Calculate cumulative profit
            Plot cumulative profit as a graph and save as a PNG file
            Return cumulative profit for the period from begin_date to end_date
        
        Returns:
            float: Cumulative profit (%)
        '''
        # Initial setup
        holdings = {}  # {ticker: {'buy_price': price, 'quantity': qty}}
        daily_profits_amount = []
        investment_amount = 0
        total_profit_amount = 0

        # Prepare data
        screener = StockScreener()
        kosdaq150_tickers = screener.get_n_kosdaq150_tickers(80)
        kosdaq150_tickers = [ticker for ticker, _ in kosdaq150_tickers]
        kospi200_tickers = screener.get_n_kospi200_tickers(2)
        kospi200_tickers = [ticker for ticker, _ in kospi200_tickers]
        test_stock_tickers = kospi200_tickers + kosdaq150_tickers
        # kospi200 종목 수와 kosdaq150 종목 수 출력
        print(f"[종목 후보 수] kospi: {len(kospi200_tickers)}, kosdaq: {len(kosdaq150_tickers)}")

        db = StockDB()
        # Adjust start_date to be 10 weeks before the original start_date
        adjusted_start_date = (datetime.strptime(self.start_date, "%Y%m%d") - timedelta(weeks=15)).strftime("%Y%m%d")
        test_stock_data = db.get_stock_data(test_stock_tickers, adjusted_start_date, self.end_date)
        test_stock_df = db.convert_db_data_to_df(test_stock_data)

        dates = test_stock_df.index.unique()
        date = None
        for i in range(1, len(dates)):
            date = dates[i]
            if date < datetime.strptime(self.start_date, "%Y%m%d"):
                continue
            prev_date = dates[i-1]

            print(f"date: {date}")

            num_loss_stocks = 0
            num_gain_stocks = 0

            for ticker in test_stock_tickers:
                try:
                    daily_data = test_stock_df[test_stock_df['ticker'] == ticker]
                    if len(daily_data) < 60:
                        continue
                    curr_data = daily_data.loc[date]
                    prev_data = daily_data.loc[prev_date]
                    curr_price = curr_data['close']
                    
                    # daily_data.index를 유지하면서 백테스팅할 데이터까지만 추출
                    today_data = daily_data.loc[:date]

                    # 전략 선택
                    quant = QuantStrategy(ticker, "test", today_data)
                    strategy_signal = None
                    if self.strategy == "strategy1":
                        strategy_signal = quant.strategy1()
                    elif self.strategy == "strategy2":
                        strategy_signal = quant.strategy2()
                    else:
                        raise ValueError(f"Invalid strategy: {self.strategy}")

                    if ticker in holdings:
                        buy_price = holdings[ticker]['buy_price']
                        prev_close = prev_data['close']
                        
                        sell_signal = False
                        if curr_price <= buy_price * 0.98:  # 2% stop-loss
                            sell_signal = True
                            curr_price = buy_price * 0.97 # adding 1% to the drop
                        elif curr_price <= prev_close * 0.97:  # 3% drop from previous day's close
                            sell_signal = True
                            curr_price = prev_close * 0.96 # adding 1% to the drop
                        elif quant.is_last_close_under_daily_10ma():
                            sell_signal = True
                            curr_price = curr_price * 0.99 # adding 1% to the drop
                        #if strategy_signal == "SELL" or sell_signal:
                        if sell_signal:
                            quantity = holdings[ticker]['quantity']
                            profit = (curr_price - buy_price) / buy_price * 100
                            profit_amount = (curr_price - buy_price) * quantity
                            total_profit_amount += (curr_price - buy_price) * quantity
                            del holdings[ticker]
                            if profit > 0:
                                print(f"\033[94m[SELL]\033[0m {ticker} \033[91m{profit:.1f}%\033[0m 수익금: {profit_amount:,.0f}원 Holdings: {len(holdings)}")
                                num_gain_stocks += 1
                            else:
                                print(f"\033[94m[SELL]\033[0m {ticker} \033[94m{profit:.1f}%\033[0m 손실금: {profit_amount:,.0f}원 Holdings: {len(holdings)}")
                                num_loss_stocks += 1
                    else:
                        if len(holdings) < self.max_buy_stocks:
                            prev_close = prev_data['close']
                            if strategy_signal == "BUY" and self._check_buy_signal(curr_price, prev_close):
                                curr_price = curr_price * 1.01 # adding 1% to the price
                                quantity = int(self.max_buy_amount / curr_price)
                                holdings[ticker] = {
                                    'buy_price': curr_price,
                                    'quantity': quantity
                                }
                                buy_amount = curr_price * quantity
                                print(f"\033[91m[BUY]\033[0m {ticker} 매수 금액: {buy_amount:,.0f}원 Holdings: {len(holdings)}")
                except KeyError:
                    self.logger.error(f"KeyError: {ticker} not found in data")
                    continue
            daily_profits_amount.append((date, total_profit_amount, num_loss_stocks, num_gain_stocks))
            print(f"오늘 총 수익금: {total_profit_amount:,.0f}원, 손절 종목 수: {num_loss_stocks}, 익절 종목 수: {num_gain_stocks}\n")

        self._plot_daily_profits2(self.start_date, self.end_date, daily_profits_amount)

        # 투자금 대비 수익률 계산
        investment_amount = self.max_buy_amount * self.max_buy_stocks
        total_profit_rate = (total_profit_amount / investment_amount) * 100
        print(f"\n투자금: {investment_amount:,.0f}원, 총 수익금: {total_profit_amount:,.0f}원, 최종 수익률: {total_profit_rate:.1f}%")
        return total_profit_rate

    def _check_buy_signal(self, curr_price, prev_close) -> bool:
        """
        매수 신호를 체크하는 메서드
            - 오늘 상승이 5% 이하일 때
            - 오늘 하락이 3% 이하일 때
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            curr_price (float): 현재 주가
            prev_close (float): 이전 종가
        Returns:
            bool: 매수 신호 여부
        """
        buy_signal = False
        # 오늘 상승이 5% 이하 and 하락이 3% 이하일 때
        if curr_price <= prev_close * 1.15 and curr_price >= prev_close * 0.90:
            buy_signal = True
        return buy_signal

    def _check_sell_signal(self, curr_price, buy_price, prev_close):
        """
        매도 신호를 체크하는 메서드
        Args:
            curr_price (float): 현재 주가
            buy_price (float): 매입가
            prev_close (float): 이전 종가
        Returns:
            bool: 매도 신호 여부
        """
        sell_signal = False
        if curr_price <= buy_price * 0.98:  # 2% stop-loss
            sell_signal = True
        elif curr_price <= prev_close * 0.97:  # 3% drop from previous day's close
            sell_signal = True
        return sell_signal

    def _plot_daily_profits2(self, start_date, end_date, daily_profits: List[Tuple[datetime, float, int, int]]):
        """
        Function to plot daily profit amount as a graph.
        - Y-axis: Total profit amount (blue line)
        - Y-axis: KOSPI index closing price (red line)
        
        Args:
            start_date (str): Start date of the backtesting period in "YYYYMMDD" format.
            end_date (str): End date of the backtesting period in "YYYYMMDD" format.
            daily_profits (List[Tuple[datetime, float, int, int]]): List of tuples (date, profit amount, num_loss_stocks, num_gain_stocks).
        """
        if not daily_profits:
            self.logger.warning("No profit data to plot")
            return

        # 코스피 지수의 티커는 "1001"입니다.
        # 인덱스 OHLCV 데이터 조회 (날짜가 인덱스로, '종가' 등 컬럼 포함)
        index_ticker = "1001"
        df = stock.get_index_ohlcv(start_date, end_date, index_ticker)

        # daily_profits 데이터를 날짜와 수익금으로 분리
        dates, profits, _, _ = zip(*daily_profits)

        # Figure 및 축 생성
        fig, ax1 = plt.subplots(figsize=(20, 6), dpi=300)

        # 수익금 (파란 선)
        ax1.plot(dates, profits, label='누적 수익금', color='blue')
        ax1.set_ylabel("수익금", color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')
        # Y축 가로 점선 추가
        for y in range(int(min(profits)), int(max(profits)), 1000000):  # 1000000 단위로 점선 추가
            ax1.axhline(y, color='gray', linestyle='--', linewidth=0.5, alpha=0.7)
        # 수익금의 마지막 값 텍스트로 추가
        last_profit = profits[-1]
        ax1.text(dates[-1], last_profit + 100000, f"{last_profit:,.0f}원", fontsize=9, verticalalignment='bottom')

        # KOSPI 지수 (빨간 선)
        ax2 = ax1.twinx()
        ax2.plot(df.index, df["종가"], label="KOSPI (종가)", color='red')
        ax2.set_ylabel("KOSPI 종가", color='red')
        ax2.tick_params(axis='y', labelcolor='red')

        # x축 레이블, 제목, 회전 등 설정
        plt.title("누적 수익금 및 KOSPI 지수 ({} ~ {})".format(start_date, end_date))
        plt.xticks(rotation=45)
        fig.tight_layout()
        plt.savefig("daily_account_profit_and_kospi.png", dpi=300)
        plt.close()