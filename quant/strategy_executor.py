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
    def __init__(self, name: str, config: dict, ls_openapi: ls_api.LSSecurityOpenAPI, screener: stock_screener.StockScreener, logger):
        self.name = name
        self.amount_per_stock = config.get('amount_per_stock', 2000000)
        self.max_num_buy_stocks = config.get('max_num_buy_stocks', 15)
        self.bought_stock_list_file = config.get('bought_stock_list')
        self.candidated_stock_list_file = config.get('candidated_stock_list')
        self.ls_openapi = ls_openapi
        self.screener = screener
        self.logger = logger
        
        # Load initially bought stocks from memory/API, or use file if possible.
        # But wait, usually `holdings` comes from ls_openapi globally.
        # Since strategies might share the same account, each strategy filters its managed stocks
        # by reading from its bought_stock_list_file.
        self.managed_tickers = self._load_managed_tickers_from_file()
        
    def _load_managed_tickers_from_file(self) -> set:
        tickers = set()
        if os.path.exists(self.bought_stock_list_file):
            with open(self.bought_stock_list_file, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                for row in reader:
                    if row:
                        tickers.add(row[0].zfill(6))
        return tickers

    def _save_managed_tickers_to_file(self):
        os.makedirs(os.path.dirname(self.bought_stock_list_file), exist_ok=True)
        with open(self.bought_stock_list_file, 'w', encoding='utf-8', newline='') as f:
            writer = csv.writer(f)
            for ticker in self.managed_tickers:
                writer.writerow([ticker])

    def execute_sell(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> tuple:
        raise NotImplementedError("Subclasses should implement execute_sell()")

    def execute_buy(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> tuple:
        raise NotImplementedError("Subclasses should implement execute_buy()")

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
        
        # 종목 매도 성공시 매수종목 목록에서 제외
        if ticker in self.managed_tickers:
            self.managed_tickers.remove(ticker)
            self._save_managed_tickers_to_file()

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

        # 종목 매수 성공시 관리 목록에 추가
        self.managed_tickers.add(ticker)
        self._save_managed_tickers_to_file()

        return True


class Strategy1(BaseStrategy):
    def execute_sell(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> tuple:
        func_name = inspect.currentframe().f_code.co_name
        daily_total_profit_amount = 0
        num_sell_stocks = 0
        num_profit_stocks = 0

        tickers_and_names = self.screener.get_trend_stock_candidates(self.candidated_stock_list_file)
        tickers_and_names = [list(t) for t in set(tuple(item) for item in tickers_and_names)] # 중복제거

        # 전략이 관리 중인 종목만 추출
        managed_holdings = {ticker: data for ticker, data in holdings.items() if ticker in self.managed_tickers}
        if not managed_holdings:
            return 0, 0, 0

        for ticker, name in tickers_and_names:
            if ticker not in managed_holdings:
                continue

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
            
            # TODO: Add dynamic strategy method parsing based on strategy Name, assuming check_sell_signal3 for now.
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
        func_name = inspect.currentframe().f_code.co_name
        num_buy_stocks = 0

        # 자신이 관리 중인 종목의 수 (전략마다 제한을 가지기 위함)
        current_managed_count = len(self.managed_tickers)
        if current_managed_count >= self.max_num_buy_stocks:
            return 0

        strategy_tickers_and_names = self.screener.get_trend_stock_candidates(self.candidated_stock_list_file)
        strategy_tickers_and_names = [list(t) for t in set(tuple(item) for item in strategy_tickers_and_names)]

        for ticker, name in strategy_tickers_and_names:
            if current_managed_count >= self.max_num_buy_stocks:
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
            prev_data = ticker_daily_data.iloc[-2]
            prev_close = prev_data['close']

            # TODO: dynamic condition based on the strategy name
            quant = QuantStrategy(ticker, name, ticker_daily_data)
            strategy2_signal = quant.strategy2()
            buy_signal = quant.check_buy_signal(curr_price, prev_close, curr_high)
            if strategy2_signal == "BUY" and buy_signal:
                result = self._execute_buy_order(ticker, name, curr_price, func_name)
                if result:
                    num_buy_stocks += 1
                    current_managed_count += 1
                    print_func(f"{func_name} [{self.name}] BUY {name} 매수가: {curr_price:,.0f}원 (주문가 기준)")
                else:
                    print_func(f"{func_name} [{self.name}] BUY {name} ERROR 매수 실패!!")
            sleep(1)
        return num_buy_stocks

# ==========================================
# [새로운 전략 추가 가이드]
# 1. 아래 StrategyTemplate 클래스를 복사하여 새로운 클래스(예: Strategy2)를 만듭니다.
# 2. execute_sell 과 execute_buy 내부의 TODO 주석에 맞게 새로운 매도/매수 로직(시그널)을 구현합니다.
# 3. 파일 마지막의 create_strategy() 함수 내 딕셔너리에 'strategy2': Strategy2 형식을 추가해줍니다.
# 4. config.ini 에서 [strategy2] 섹션을 만들어 주면 프로그램이 자동으로 인식합니다.
# ==========================================
class StrategyTemplate(BaseStrategy):
    def execute_sell(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> tuple:
        func_name = inspect.currentframe().f_code.co_name
        daily_total_profit_amount = 0
        num_sell_stocks = 0
        num_profit_stocks = 0

        strategy_tickers_and_names = self.screener.get_trend_stock_candidates(self.candidated_stock_list_file)
        strategy_tickers_and_names = [list(t) for t in set(tuple(item) for item in strategy_tickers_and_names)]

        managed_holdings = {ticker: data for ticker, data in holdings.items() if ticker in self.managed_tickers}
        if not managed_holdings:
            return 0, 0, 0

        for ticker, name in strategy_tickers_and_names:
            if ticker not in managed_holdings:
                continue

            sleep(1)
            ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
            ticker_daily_data = update_ticker_func(ticker, name, ticker_daily_data)
            if ticker_daily_data is None or len(ticker_daily_data) < 300:
                continue

            quant = QuantStrategy(ticker, name, ticker_daily_data)
            curr_price = ticker_daily_data.iloc[-1]['close']
            prev_close = ticker_daily_data.iloc[-2]['close']
            buy_price = holdings[ticker]['price']
            
            # TODO: 여기에 새로운 매도 시그널 로직을 구현하세요 (예: quant.check_sell_signal2 사용 등)
            sell_signal = False # 수정 필요
            
            if sell_signal:
                result = self._execute_sell_order(ticker, holdings, func_name)
                if result is not None:
                    profit_amount, profit_rate = result
                    daily_total_profit_amount += profit_amount
                    num_sell_stocks += 1
                    if profit_rate > 0:
                        num_profit_stocks += 1
                    print_func(f"{func_name} [{self.name}] 매도 {name} 수익률: {profit_rate:.1f}%")

        return daily_total_profit_amount, num_sell_stocks, num_profit_stocks


    def execute_buy(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> int:
        func_name = inspect.currentframe().f_code.co_name
        num_buy_stocks = 0

        current_managed_count = len(self.managed_tickers)
        if current_managed_count >= self.max_num_buy_stocks:
            return 0

        strategy_tickers_and_names = self.screener.get_trend_stock_candidates(self.candidated_stock_list_file)
        strategy_tickers_and_names = [list(t) for t in set(tuple(item) for item in strategy_tickers_and_names)]

        for ticker, name in strategy_tickers_and_names:
            if current_managed_count >= self.max_num_buy_stocks:
                break
            
            if ticker in holdings: continue

            sleep(1)
            ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
            ticker_daily_data = update_ticker_func(ticker, name, ticker_daily_data)
            if ticker_daily_data is None or len(ticker_daily_data) < 300:
                continue

            quant = QuantStrategy(ticker, name, ticker_daily_data)
            curr_price = ticker_daily_data.iloc[-1]['close']
            curr_high = ticker_daily_data.iloc[-1]['high']
            prev_close = ticker_daily_data.iloc[-2]['close']

            # TODO: 여기에 새로운 매수 시그널 로직을 구현하세요 (예: quant.strategy1 적용 등)
            buy_signal = quant.check_buy_signal(curr_price, prev_close, curr_high)
            strategy_signal = "BUY" # 수정 필요
            
            buy_condition = (strategy_signal == "BUY" and buy_signal)

            if buy_condition:
                result = self._execute_buy_order(ticker, name, curr_price, func_name)
                if result:
                    num_buy_stocks += 1
                    current_managed_count += 1
                    print_func(f"{func_name} [{self.name}] BUY {name} 매수가: {curr_price:,.0f}원")

        return num_buy_stocks

# ==========================================
# 전략 생성 팩토리
# ==========================================
def create_strategy(name: str, config: dict, ls_openapi, screener, logger) -> BaseStrategy:
    """
    config.ini의 섹션 이름(name)을 바탕으로 알맞은 전략 객체를 생성하여 반환합니다.
    새로운 전략을 추가했다면, 아래 STRATEGY_MAP 에 클래스를 등록하세요.
    """
    STRATEGY_MAP = {
        'strategy1': Strategy1, # config.ini의 [strategy1] 섹션은 Strategy 클래스와 연결
        # 'strategy2': Strategy2, # 예시
    }
    
    # 전략 이름과 매핑되는 클래스가 없으면 에러를 발생시킵니다.
    strategy_class = STRATEGY_MAP.get(name.lower())
    if strategy_class is None:
        raise ValueError(f"전략 '{name}'을 찾을 수 없습니다.")
    return strategy_class(name=name, config=config, ls_openapi=ls_openapi, screener=screener, logger=logger)
