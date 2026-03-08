import pandas as pd
from datetime import datetime
import os
import csv
import inspect
from time import sleep

from quant.quant_strategy import QuantStrategy
import logging_config
import screener.stock_screener as stock_screener
import sys_trading.ls_security_openapi as ls_api

class BaseStrategy:
    def __init__(self, name: str, config: dict, ls_openapi, screener, logger):
        self.name = name
        self.amount_per_stock = config.get('amount_per_stock')
        self.max_num_buy_stocks = config.get('max_num_buy_stocks')
        self.candidated_stock_list_file = config.get('candidated_stock_list')
        self.ls_openapi = ls_openapi
        self.screener = screener
        self.logger = logger


    def execute_sell(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> tuple:
        raise NotImplementedError("Subclasses should implement execute_sell()")


    def execute_buy(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> tuple:
        raise NotImplementedError("Subclasses should implement execute_buy()")


    def check_buy_signal(self, ticker: str, today_data: pd.DataFrame,
                         curr_price: float, prev_close: float, curr_high: float) -> bool:
        """
        백테스팅 전용: 실제 주문 없이 매수 신호만 반환.
        today_data: 해당 날짜까지의 일봉 데이터 (look-ahead 방지)
        """
        raise NotImplementedError("Subclasses should implement check_buy_signal()")


    def check_sell_signal(self, ticker: str, today_data: pd.DataFrame,
                          curr_price: float, buy_price: float, prev_close: float) -> tuple:
        """
        백테스팅 전용: 실제 주문 없이 매도 신호 여부와 이유를 반환.
        Returns:
            tuple[bool, str]: (매도 여부, 매도 이유)
        """
        raise NotImplementedError("Subclasses should implement check_sell_signal()")


    def _execute_sell_order(self, ticker: str, holdings: dict, func_name: str) -> tuple:
        print(f"{func_name} {ticker} {holdings[ticker]['name']} {holdings[ticker]['price']}원, {holdings[ticker]['quantity']}주 매도")
        sell_result = self.ls_openapi.order_stock(ticker, holdings[ticker]['price'], holdings[ticker]['quantity'], "1", "03")
        if not sell_result:
            print(f"{func_name} ERROR {ticker} sell_result is invalid: {sell_result}")
            self.logger.error("%s %s sell_result is invalid: %s", func_name, ticker, sell_result)
            return None
        print(f"{func_name} {ticker} sell order: {sell_result}")
        self.logger.info("%s %s sell order: %s", func_name, ticker, sell_result)

        # 2초마다 매도가 체결되었는지 확인
        sell_order_status = None
        while True:
            sleep(2)
            sell_order_status = self.ls_openapi.check_order_status(ticker, chegb="0", medosu="1", sortgb="1", ord_no="")
            print(f"{func_name} {ticker} check sell order status: {sell_order_status}")
            self.logger.info("%s %s check sell order status: %s", func_name, ticker, sell_order_status)
            if 'ordrem' in sell_order_status and sell_order_status['ordrem'] == 0:
                break

        sell_quantity = sell_order_status['cheqty']
        sell_price = sell_order_status['cheprice']
        buy_quantity = holdings[ticker]['quantity']
        buy_price = holdings[ticker]['price']
        profit_amount = (sell_price * sell_quantity) - (buy_price * buy_quantity)
        profit_rate = (profit_amount / (buy_price * buy_quantity)) * 100
        return profit_amount, profit_rate


    def _execute_buy_order(self, ticker: str, name: str, curr_price: float, func_name: str) -> bool:
        if curr_price > self.amount_per_stock:
            quantity = 1
        else:
            quantity = int(self.amount_per_stock / curr_price)
            
        buy_result = self.ls_openapi.order_stock(ticker, curr_price, quantity, "2", "03")
        if not buy_result:
            print(f"{func_name} ERROR {ticker} {name} buy_result is invalid: {buy_result}")
            self.logger.error(f"{func_name} {ticker} {name} buy_result is invalid: {buy_result}")
            return False

        print(f"{func_name} {ticker} {name} buy_result: {buy_result}")
        self.logger.info(f"{func_name} {ticker} {name} buy_result: {buy_result}")

        while True:
            sleep(1)
            buy_order_status = self.ls_openapi.check_order_status(ticker, chegb="0", medosu="2", sortgb="1",
                                                                  ord_no=buy_result['ord_no'])
            print(f"{func_name} {ticker} {name} check buy order status: {buy_order_status}")
            self.logger.info(f"{func_name} {ticker} {name} check buy order status: {buy_order_status}")
            sleep(1)
            if buy_order_status['ordrem'] == 0:
                break

        return True


class Strategy1(BaseStrategy):
    def execute_sell(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> tuple:
        func_name = inspect.currentframe().f_code.co_name
        daily_total_profit_amount = 0
        num_sell_stocks = 0
        num_profit_stocks = 0

        for ticker, name in holdings.items():
            sleep(1)
            ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
            ticker_daily_data = update_ticker_func(ticker, name, ticker_daily_data)
            if ticker_daily_data is None:
                print_func(f"{func_name} [{self.name}] {name} 주가 데이터 업데이트 실패")
                sleep(10)
                continue
            if len(ticker_daily_data) < 300:
                print_func(f"{func_name} [{self.name}] {name} 주가 데이터 부족 (300일)")
                continue

            quant = QuantStrategy(ticker, name, ticker_daily_data)
            curr_price = ticker_daily_data.iloc[-1]['close']
            prev_data = ticker_daily_data.iloc[-2]
            prev_close = prev_data['close']
            buy_price = holdings[ticker]['price']
            
            sell_signal, _ = quant.check_sell_signal3(ticker, name, curr_price, buy_price, prev_close)
            if sell_signal:
                result = self._execute_sell_order(ticker, holdings, func_name)
                if result is not None:
                    profit_amount, profit_rate = result
                    daily_total_profit_amount += profit_amount
                    num_sell_stocks += 1
                    if profit_rate > 0:
                        num_profit_stocks += 1
                    print_func(f"{func_name} [{self.name}] 매도 {name} 수익률: {profit_rate:.1f}%")
                else:
                    print_func(f"{func_name} [{self.name}] 매도 {name} ERROR 매도 실패!")

        return daily_total_profit_amount, num_sell_stocks, num_profit_stocks


    def execute_buy(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> int:
        """
        최근 5거래일 평균 거래량보다 2배 이상의 거래량을 가진 종목을 매수한다.
        Returns:
            int: 이번 호출에서 새로 매수한 종목 수
        """
        func_name = inspect.currentframe().f_code.co_name

        strategy_tickers_and_names = self.screener.get_trend_stock_candidates(self.candidated_stock_list_file)
        strategy_tickers_and_names = [list(t) for t in set(tuple(item) for item in strategy_tickers_and_names)]

        current_holdings_count = len(holdings)  # 현재 보유 종목 수 (상한 체크용)
        newly_bought = 0                         # 이번 호출에서 신규 매수한 수

        for ticker, name in strategy_tickers_and_names:
            if current_holdings_count >= self.max_num_buy_stocks:
                break
            if ticker in holdings:
                continue

            ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
            ticker_daily_data = update_ticker_func(ticker, name, ticker_daily_data)
            if ticker_daily_data is None:
                print_func(f"{func_name} [{self.name}] {name} 주가 데이터 업데이트 실패")
                sleep(10)
                continue
            if len(ticker_daily_data) < 300:
                print_func(f"{func_name} [{self.name}] {name} 주가 데이터 부족 (300일)")
                continue
            curr_price = ticker_daily_data.iloc[-1]['close']
            curr_high = ticker_daily_data.iloc[-1]['high']
            curr_volume = ticker_daily_data.iloc[-1]['volume']
            prev_data = ticker_daily_data.iloc[-2]
            prev_close = prev_data['close']

            # 어제부터 최근 5거래일 평균 거래량 계산 (오늘 제외: iloc[-6:-1])
            avg_volume_5d = ticker_daily_data.iloc[-6:-1]['volume'].mean()
            volume_condition = curr_volume >= avg_volume_5d * 2
            if not volume_condition:
                print_func(f"{func_name} [{self.name}] SKIP {name} 거래량 조건 미충족 (오늘: {curr_volume:,.0f}, 5일평균: {avg_volume_5d:,.0f})")
                sleep(1)
                continue

            quant = QuantStrategy(ticker, name, ticker_daily_data)
            buy_signal = quant.check_buy_signal1(curr_price, prev_close, curr_high)
            if buy_signal:
                result = self._execute_buy_order(ticker, name, curr_price, func_name)
                if result:
                    current_holdings_count += 1
                    newly_bought += 1
                    print_func(f"{func_name} [{self.name}] BUY {name} 매수가: {curr_price:,.0f}원 (주문가 기준)")
                else:
                    print_func(f"{func_name} [{self.name}] BUY {name} ERROR 매수 실패!!")
            sleep(1)
        return newly_bought


    def check_buy_signal(self, ticker: str, today_data: pd.DataFrame,
                         curr_price: float, prev_close: float, curr_high: float) -> bool:
        """
        백테스팅 전용 매수 신호 확인.
        Strategy1 매수 조건:
          1. 최근 5거래일(어제 포함) 평균 거래량 대비 오늘 거래량 2배 이상
          2. check_buy_signal1: 주봉 5/60주 이평선 조건, 상승률 조건
        """
        if len(today_data) < 6:
            return False
        curr_volume = today_data.iloc[-1]['volume']
        avg_volume_5d = today_data.iloc[-6:-1]['volume'].mean()
        if curr_volume < avg_volume_5d * 2:
            return False
        quant = QuantStrategy(ticker, "", today_data)
        return quant.check_buy_signal1(curr_price, prev_close, curr_high)


    def check_sell_signal(self, ticker: str, today_data: pd.DataFrame,
                          curr_price: float, buy_price: float, prev_close: float) -> tuple:
        """
        백테스팅 전용 매도 신호 확인.
        Strategy1 매도 조건: check_sell_signal3 사용
        """
        quant = QuantStrategy(ticker, "", today_data)
        return quant.check_sell_signal3(ticker, "", curr_price, buy_price, prev_close)

# ==========================================
# 전략 생성 팩토리
# ==========================================
def create_strategy(name: str, config: dict, ls_openapi, screener, logger) -> BaseStrategy:
    """
    config.ini의 섹션 이름(name)을 바탕으로 알맞은 전략 객체를 생성하여 반환합니다.
    새로운 전략을 추가했다면, 아래 STRATEGY_MAP 에 클래스를 등록하세요.
    """
    STRATEGY_MAP = {
        'strategy1': Strategy1, # config.ini의 [strategy1] 섹션은 Strategy1 클래스와 연결
    }
    
    # 전략 이름과 매핑되는 클래스가 없으면 에러를 발생시킵니다.
    strategy_class = STRATEGY_MAP.get(name.lower())
    if strategy_class is None:
        raise ValueError(f"전략 '{name}'을 찾을 수 없습니다.")
    return strategy_class(name, config, ls_openapi, screener, logger)
