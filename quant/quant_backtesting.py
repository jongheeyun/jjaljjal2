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
        self._backtest()

    # internal methods

    def _backtest(self) -> float:
        '''
        Execute backtesting for a trading strategy by simulating buy/sell decisions on historical stock data.
        Algorithm:
            1. Setup initial portfolio with empty holdings
            2. Get test universe of stocks from KOSDAQ150 and KOSPI200 indices
            3. Load historical price data for test stocks
            4. For each trading day:
                - For each stock in test universe:
                    a. If stock is in holdings:
                        - Check sell signals (strategy1 or stop-loss)
                        - Sell if signals triggered, calculate profit/loss
                    b. If stock not in holdings and portfolio not full:
                        - Check buy signals (strategy1 and price conditions)
                        - Buy if signals triggered
            5. Track daily portfolio value and profits
            6. Calculate final performance metrics:
                - Total profit/loss amount and percentage
                - Win/loss ratio
                - Plot equity curve
                float: Total cumulative profit/loss percentage over the backtest period
        Key Features:
            - Implements position sizing (max stocks and amount per position)
            - Stop-loss triggers (2% per position, 3% on daily gap down)
            - Transaction costs factored in (1%)
            - Tracks both winning and losing trades
            - Visualizes performance with equity curve
        Returns:
            - float: Cumulative profit (%)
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
        kospi200_tickers = screener.get_n_kospi200_tickers(50)
        kospi200_tickers = [ticker for ticker, _ in kospi200_tickers]
        test_stock_tickers = kosdaq150_tickers + kospi200_tickers
        # kospi200 종목 수와 kosdaq150 종목 수 출력
        print(f"[종목 후보 수] kospi: {len(kospi200_tickers)}, kosdaq: {len(kosdaq150_tickers)}")

        db = StockDB()
        # Adjust start_date to be 10 weeks before the original start_date
        adjusted_start_date = (datetime.strptime(self.start_date, "%Y%m%d") - timedelta(weeks=65)).strftime("%Y%m%d")
        test_stock_data = db.get_stock_data(test_stock_tickers, adjusted_start_date, self.end_date)
        test_stock_df = db.convert_db_data_to_df(test_stock_data)

        dates = test_stock_df.index.unique()
        date = None

        num_loss_stocks = 0
        num_gain_stocks = 0
        num_buy_stocks = 0
        for i in range(1, len(dates)):
            date = dates[i]
            if date < datetime.strptime(self.start_date, "%Y%m%d"):
                continue
            prev_date = dates[i - 1]

            print(f"\n{date}")

            for ticker in test_stock_tickers:
                try:
                    daily_data = test_stock_df[test_stock_df['ticker'] == ticker]
                    curr_data = daily_data.loc[date]
                    prev_data = daily_data.loc[prev_date]
                    curr_price = curr_data['close']
                    curr_high = curr_data['high']
                    
                    # daily_data.index를 유지하면서 백테스팅할 데이터까지만 추출
                    today_data = daily_data.loc[:date]

                    quant = QuantStrategy(ticker, "test", today_data)
                    strategy_signal = quant.strategy1()
                    if ticker in holdings:
                        buy_price = holdings[ticker]['buy_price']
                        prev_close = prev_data['close']
                        
                        sell_signal, reason = quant.check_sell_signal(ticker, "", curr_price, buy_price, prev_close)
                        if strategy_signal == "SELL" or sell_signal:
                            quantity = holdings[ticker]['quantity']
                            if reason == 1:
                                curr_price = buy_price * 0.97 # 2% 손절 + 1% 수수료
                            elif reason == 2:
                                curr_price = prev_close * 0.96 # 3% 급락 + 1% 수수료
                            profit = (curr_price - buy_price) / buy_price * 100
                            total_profit_amount += (curr_price - buy_price) * quantity
                            del holdings[ticker]
                            color_profit = "\033[91m" if profit > 0 else "\033[94m"
                            print(f"\033[94m[SELL]\033[0m {ticker} {color_profit}{profit:.1f}%\033[0m 매도가: {curr_price:,.0f}원 보유: {len(holdings)}")
                            if profit <= 0:
                                num_loss_stocks += 1
                            else:
                                num_gain_stocks += 1
                    else:
                        if len(holdings) < self.max_buy_stocks:
                            prev_close = prev_data['close']
                            buy_signal = quant.check_buy_signal(curr_price, prev_close, curr_high)
                            if strategy_signal == "BUY" and buy_signal:
                                quantity = int(self.max_buy_amount / curr_price)
                                holdings[ticker] = {
                                    'buy_price': curr_price,
                                    'quantity': quantity
                                }
                                num_buy_stocks += 1
                                print(f"\033[91m[BUY]\033[0m {ticker} 매수가: {curr_price:,.0f}원 Holdings: {len(holdings)}")
                except KeyError:
                    self.logger.error(f"KeyError: {ticker} not found in data")
                    continue
            daily_profits_amount.append((date, total_profit_amount, num_loss_stocks, num_gain_stocks))
            if total_profit_amount > 0:
                color = "\033[91m"  # Red color for positive profit
            else:
                color = "\033[94m"  # Blue color for negative profit
            investment_amount = self.max_buy_amount * self.max_buy_stocks
            total_profit_rate = (total_profit_amount / investment_amount) * 100
            print(f"오늘까지 수익률: {color}{total_profit_rate:,.2f}%\033[0m")

        # 투자금 대비 수익률 계산
        investment_amount = self.max_buy_amount * self.max_buy_stocks
        total_profit_rate = (total_profit_amount / investment_amount) * 100
        print(f"\n투자금: {investment_amount:,.0f}원")
        print(f"최총 수익금: {total_profit_amount:,.0f}원")
        print(f"최종 수익률: {total_profit_rate:.2f}%")
        gain_loss_rate = round(num_gain_stocks / num_loss_stocks, 2) if num_loss_stocks > 0 else 0.0
        print(f"손익비: {gain_loss_rate}")

        self._plot_daily_profits2(self.start_date, self.end_date, daily_profits_amount, total_profit_rate, gain_loss_rate)
        return total_profit_rate

    def _plot_daily_profits2(self, start_date, end_date, daily_profits, total_profit_rate, gain_loss_rate):
        """
        Function to plot daily profit amount as a graph.
        - Y-axis: Total profit amount (blue line)
        - Y-axis: KOSPI index closing price (red line)
        
        Args:
            start_date (str): Start date of the backtesting period in "YYYYMMDD" format.
            end_date (str): End date of the backtesting period in "YYYYMMDD" format.
            daily_profits (List[Tuple[datetime, float, int, int]]): List of tuples (date, profit amount, num_loss_stocks, num_gain_stocks).
            total_profit_rate (float): Total profit rate (%).
            gain_loss_rate (float): Gain-loss rate.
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
        ax1.axhline(0, color='black', linestyle='-', linewidth=1)
        for y in range(int(min(profits)), int(max(profits)), 1000000):  # 1000000 단위로 점선 추가
            ax1.axhline(y, color='gray', linestyle='--', linewidth=0.5, alpha=0.7)
        # 수익금의 마지막 값 텍스트로 추가
        last_profit = profits[-1]
        result_text = f"수익률: {total_profit_rate:.2f}% / 손익비: {gain_loss_rate}"
        ax1.text(dates[-1], last_profit + 100000, result_text, fontsize=10, verticalalignment='bottom')

        # KOSPI 지수 (빨간 선)
        ax2 = ax1.twinx()
        ax2.plot(df.index, df["종가"], label="KOSPI (종가)", color='red')
        ax2.set_ylabel("KOSPI 종가", color='red')
        ax2.tick_params(axis='y', labelcolor='red')

        # x축 레이블, 제목, 회전 등 설정
        plt.title("누적 수익금 및 KOSPI 지수 ({} ~ {})".format(start_date, end_date))
        plt.xticks(rotation=45)
        fig.tight_layout()
        plt.savefig(f"backtesting_profit_{start_date[:4]}.png", dpi=300)
        plt.close()