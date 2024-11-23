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

class QuantBacktesting:
    def __init__(self, start_date: str, end_date: str):
        '''
        Backtesting initial setup
        Args:
            start_date (str): Backtesting start date (YYYYMMDD)
            end_date (str): Backtesting end date (YYYYMMDD)
        '''
        self.logger = logging.getLogger(__name__)
        self.MAX_NUM_BUY_STOCKS = 10 # Maximum number of stocks to invest in
        self.start_date = start_date
        self.end_date = end_date
    
    def run(self):
        ''' Execute backtesting '''
        print(f"Final account profit: {self._backtest():.1f}%")

    # internal methods

    def _backtest(self) -> float:
        '''
        Execute backtesting for the strategy
            Invest in up to MAX_NUM_BUY_STOCKS stocks (1/MAX_NUM_BUY_STOCKS per stock)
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
        holdings = {}  # {ticker: {'buy_price': price, 'quantity': qty, 'buy_date': date}}
        daily_profits = []

        # Prepare data
        screener = StockScreener()
        kospi200_tickers = screener.get_n_kospi200_tickers(50)
        kospi200_tickers = [ticker for ticker, _ in kospi200_tickers]
        kosdaq150_tickers = screener.get_n_kosdaq150_tickers(20)
        kosdaq150_tickers = [ticker for ticker, _ in kosdaq150_tickers]
        test_stock_tickers = kospi200_tickers + kosdaq150_tickers

        # Test
        #test_stock_tickers = ["028300"]

        db = StockDB()
        # Adjust start_date to be 10 weeks before the original start_date
        adjusted_start_date = (datetime.strptime(self.start_date, "%Y%m%d") - timedelta(weeks=10)).strftime("%Y%m%d")
        test_stock_data = db.get_stock_data(test_stock_tickers, adjusted_start_date, self.end_date)
        test_stock_df = self._convert_db_data_to_df(test_stock_data)

        dates = test_stock_df.index.unique()
        for i in range(1, len(dates)):
            date = dates[i]
            if date < datetime.strptime(self.start_date, "%Y%m%d"):
                continue
            prev_date = dates[i-1]

            print(f"date: {date}")

            daily_total_profit = 0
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

                    quant = QuantStrategy(ticker, today_data)
                    strategy1_signal = quant.strategy1()
                    
                    if ticker in holdings:
                        buy_price = holdings[ticker]['buy_price']
                        prev_close = prev_data['close']
                        
                        sell_signal = False
                        if curr_price <= buy_price * 0.98:  # 2% stop-loss
                            curr_price = buy_price * 0.98  # it must be sold at 2% below the buy price
                            sell_signal = True
                        elif curr_price <= prev_close * 0.97:  # 3% drop from previous day's close
                            curr_price = prev_close * 0.97
                            sell_signal = True
                        elif strategy1_signal == "SELL":
                            sell_signal = True
                        if sell_signal:
                            profit = (curr_price - buy_price) / buy_price * 100
                            daily_total_profit += profit
                            del holdings[ticker]
                            print(f"\033[94m[SELL]\033[0m {ticker} Price: {curr_price:.0f} Profit: {profit:.1f}% Holdings: {len(holdings)}")
                    else:
                        if strategy1_signal == "BUY" and len(holdings) < self.MAX_NUM_BUY_STOCKS:
                            holdings[ticker] = {
                                'buy_price': curr_price,
                                'buy_date': date
                            }
                            print(f"\033[91m[BUY]\033[0m {ticker} Price: {curr_price:.0f} Holdings: {len(holdings)}")
                except KeyError:
                    self.logger.error(f"KeyError: {ticker} not found in data")
                    continue
            daily_profits.append((date, daily_total_profit))

        self._plot_daily_profits(daily_profits)
        final_profit = sum(profit for _, profit in daily_profits)
        return final_profit / self.MAX_NUM_BUY_STOCKS

    def _plot_daily_profits(self, daily_profits: List[Tuple[datetime, float]]):
        ''' Function to plot daily account profit as a graph '''
        dates, profits = zip(*daily_profits)  # Separate dates and profits
        fig, ax1 = plt.subplots(figsize=(20, 6))

        ax1.plot(dates, profits, label='Account Profit', color='blue')
        ax1.set_xlabel("Date")
        ax1.set_ylabel("Profit (%)", color='blue')
        ax1.tick_params(axis='y', labelcolor='blue')
        ax1.grid(True)

        plt.title("Daily Profit")
        plt.xticks(rotation=45)
        plt.tight_layout()
        plt.savefig("daily_account_profit.png")

    def _convert_db_data_to_df(self, db_data):
        ''' Convert DB data to DataFrame '''
        df = pd.DataFrame(db_data, columns=[
            'ticker', 'name', 'date', 'close', 'open', 'high', 'low', 
            'volume', 'value', 'diff_volume', 'market_cap', 
            'foreign_investor_volume', 'institution_volume', 
            'individual_volume', 'sign', 'diff'
        ])
        # Convert date format from YYYYMMDD to datetime
        df['date'] = pd.to_datetime(df['date'], format='%Y%m%d')
        df.set_index('date', inplace=True)
        return df


backtesting = QuantBacktesting(start_date="20240102", end_date="20241120")
backtesting.run()
