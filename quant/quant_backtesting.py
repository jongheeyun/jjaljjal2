import yfinance as yf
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
        kospi200_tickers = screener.get_n_kospi200_tickers(20)
        kospi200_tickers = [ticker for ticker, _ in kospi200_tickers]
        kosdaq150_tickers = screener.get_n_kosdaq150_tickers(50)
        kosdaq150_tickers = [ticker for ticker, _ in kosdaq150_tickers]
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
                        if strategy_signal == "SELL" or sell_signal:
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
        # 오늘 상승이 5% 이하일 때
        if curr_price <= prev_close * 1.05:
            buy_signal = True
        # 오늘 하락이 3% 이하일 때
        if curr_price >= prev_close * 0.93:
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
        Function to plot daily profit amount, the number of sold stocks, and KOSPI index as a graph.
        - Left Y-axis: KOSPI index (red line)
        - Right Y-axis (ax2): Total profit amount (blue line)
        - Additional right Y-axis (ax3): Number of gain stocks minus loss stocks (bar graph)
        
        Args:
            start_date (str): Start date of the backtesting period in "YYYYMMDD" format.
            end_date (str): End date of the backtesting period in "YYYYMMDD" format.
            daily_profits (List[Tuple[datetime, float, int]]): List of tuples (date, profit amount, num_loss_stocks, num_gain_stocks).
        """
        if not daily_profits:
            self.logger.warning("No profit data to plot")
            return

        # 코스피 지수 데이터를 가져오기 (yfinance 사용)
        ticker = '^KS11'
        start_date_fmt = datetime.strptime(start_date, "%Y%m%d").strftime("%Y-%m-%d")
        end_date_fmt = datetime.strptime(end_date, "%Y%m%d").strftime("%Y-%m-%d")
        kospi_data = yf.download(ticker, start=start_date_fmt, end=end_date_fmt)

        # daily_profits 데이터를 날짜, 수익금, 매도 종목 수로 분리
        dates, profits, num_loss_stocks, num_gain_stocks = zip(*daily_profits)

        # Figure 및 첫 번째 축(ax1) 생성
        fig, ax1 = plt.subplots(figsize=(20, 6), dpi=300)
        
        # 오른쪽 y축: 매도 수익금
        ax2 = ax1.twinx()
        # 추가 오른쪽 y축: 매도한 종목의 수 (범위 0~20, y축은 숨김)
        ax3 = ax1.twinx()
        # ax3의 위치를 오른쪽으로 약간 이동 (겹치지 않게)
        ax3.spines["right"].set_position(("outward", 60))
        # ax3의 y축 범위를 0~20으로 고정
        ax3.set_ylim(0, 20)
        # ax3의 y축 눈금 및 레이블 숨기기
        ax3.get_yaxis().set_visible(False)

        # ax1: 코스피 지수 (빨간 선)
        ax1.plot(kospi_data.index, kospi_data['Close'], label='KOSPI Index', color='red')
        ax1.set_ylabel("KOSPI Index", color='red')
        ax1.tick_params(axis='y', labelcolor='red')

        # ax2: 매도 수익금 (파란 선)
        line_profit, = ax2.plot(dates, profits, label='수익금', color='blue')
        ax2.set_ylabel("Profit Amount", color='blue')
        ax2.tick_params(axis='y', labelcolor='blue')
        ax2.axhline(0, color='black', linewidth=0.5)


        # ax3: 매도 종목의 수를 바 그래프로 표시
        sell_stocks = [gain + loss for gain, loss in zip(num_gain_stocks, num_loss_stocks)]
        bars = ax3.bar(dates, sell_stocks, color='gray', alpha=0.5)
        # 바 그래프 위에 숫자 표시
        for bar, sell_stock in zip(bars, sell_stocks):
            height = bar.get_height()
            ax3.text(bar.get_x() + bar.get_width() / 2, height, f'{sell_stock}', ha='center', va='bottom')

        # x축 레이블, 제목, 회전 등 설정
        plt.xticks(rotation=45)
        plt.tight_layout()
        plt.savefig("daily_account_profit.png", dpi=300)
        plt.close()