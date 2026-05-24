'''
퀀트투자 전략을 구현하는 파일
'''

import pandas as pd
import numpy as np
import pandas_ta as ta
import logging_config
import inspect
from typing import Tuple

class QuantStrategy:
    def __init__(self, ticker: str, name: str, daily_data: pd.DataFrame):
        self.ticker = ticker
        self.name = name
        self.daily_data = daily_data.copy()
        self.daily_data = self._create_daily_ma()
        self.weekly_data = self._create_weekly_data()
        self.monthly_data = self._create_monthly_data()
        self.logger = logging_config.get_logger("jjaljjal2")

    ##########################################################
    # public methods
    ##########################################################

    def strategy1(self) -> str:
        '''
        전략1을 적용하는 함수
        Buy condition:
            - 현재가가 5주 이평선 이상이고 60주 이평선 돌파
            - MACD OSC가 3일간 음수 영역에서 상승하고 2일간 양수 영역으로 전환하여 상승 
            - 60일 이동평균선 이격도가 20% 이하
            - 3일 연속 RSI가 상승하고, 70 이하
        Sell condition:
            - 종가가 5일 이동평균선 아래에 있음
            - 3일 연속 종가가 하락
        Returns:
            str: "BUY" or "SELL"
        '''
        # 데이터가 충분한지 확인
        if len(self.daily_data) < 60:
            return "SELL"  # 데이터가 부족하면 매수 신호를 보내지 않음

        # RSI 추세: 3일 연속 RSI가 상승하고, 70 이하인지 확인
        rsi_trend = False
        rsi = self._cal_rsi(14)
        if len(rsi.dropna()) < 3:  # RSI 계산에 필요한 데이터가 부족한 경우
            return "SELL"
        rsi_values = rsi.iloc[-3:].values
        all_below_70 = all(rsi_values[i] < 70 for i in range(len(rsi_values)))
        all_rise = all(rsi_values[i] > rsi_values[i-1] for i in range(1, len(rsi_values)))
        if all_below_70 and all_rise:
            rsi_trend = True

        # MACD Osillilator: 3일간 음수 영역에서 상승하고 2일간 양수 영역으로 전환하여 상승 
        macd_osc = self._cal_macd_oscillator(12, 26, 9)
        if len(macd_osc.dropna()) < 5:  # MACD 계산에 필요한 데이터가 부족한 경우
            return "SELL"
        macd_osc_values = np.round(macd_osc.iloc[-5:].values, 1)
        macd_osc_trend = False
        if (macd_osc_values[-1] > 0 and macd_osc_values[-2] > 0) and \
           (macd_osc_values[-1] > macd_osc_values[-2]) and \
           (macd_osc_values[-3] < 0 and macd_osc_values[-4] < 0 and macd_osc_values[-5] < 0) and \
           (macd_osc_values[-3] > macd_osc_values[-4] and macd_osc_values[-4] > macd_osc_values[-5]):
            macd_osc_trend = True
        
        # 이동평균선 추세 확인
        price_above_d_5ma = self._is_last_close_above_daily_5ma()
        price_above_w_5ma = self._is_last_close_above_weekly_5ma()
        price_above_w_60ma = self._is_last_close_above_weekly_60ma()

        # 60일 이동평균선 계산
        d_60ma = self.daily_data["close"].rolling(window=60).mean()
        if len(d_60ma.dropna()) < 30:  # 60일 이동평균선 계산에 필요한 데이터가 부족한 경우
            return "SELL"
            
        # 오늘의 일봉 60일 이평선 값
        today_d_60ma = d_60ma.iloc[-1]
        # 30일전 일봉 60일 이평선 값
        thirty_days_ago_d_60ma = d_60ma.iloc[-30]
        # 오늘의 일봉 60일 이평선이 30일전 일봉 60일 이평선보다 높다면 True
        d_60ma_trend = today_d_60ma > thirty_days_ago_d_60ma

        # 이격도 확인
        disparity_ratio_60ma_under_120 = self._check_disparity_ratio(60) < 120

        signal = None
        if (macd_osc_trend and
            rsi_trend and
            price_above_d_5ma and
            d_60ma_trend and
            price_above_w_5ma and
            price_above_w_60ma and
            disparity_ratio_60ma_under_120 and
            True):
            signal = "BUY"

        # 디버깅 출력 추가
        def strategy1_condition():
            func_name = inspect.currentframe().f_code.co_name
            conditions = [
                f"MacdOsc: {macd_osc_trend}",
                f"RSI: {rsi_trend}",
                f"d_5ma: {price_above_d_5ma}",
                f"w_5ma: {price_above_w_5ma}",
                f"w_60ma: {price_above_w_60ma}",
                f"disparity_ratio_60ma_under_120: {disparity_ratio_60ma_under_120}",
            ]
            print(f"{func_name} " + " | ".join(conditions))
            self.logger.info(f"{func_name} " + " | ".join(conditions))

        def strategy1_debug_info():
            func_name = inspect.currentframe().f_code.co_name
            print(f"\n{func_name} Conditions {self.ticker} {self.name}")
            self.logger.info(f"{func_name} Conditions {self.ticker} {self.name}")
            strategy1_condition()
            print(f"{func_name} current price: {self.daily_data['close'].iloc[-1].round(1)}")
            self.logger.info(f"{func_name} current price: {self.daily_data['close'].iloc[-1].round(1)}")
            print(f"{func_name} 5MA: {self.daily_data['close'].rolling(window=5).mean().iloc[-1].round(1)}")
            self.logger.info(f"{func_name} 5MA: {self.daily_data['close'].rolling(window=5).mean().iloc[-1].round(1)}")
            print(f"{func_name} W_5MA: {self.weekly_data['close'].rolling(window=5).mean().iloc[-1].round(1)}")
            self.logger.info(f"{func_name} W_5MA: {self.weekly_data['close'].rolling(window=5).mean().iloc[-1].round(1)}")
            print(f"{func_name} W_60MA: {self.weekly_data['close'].rolling(window=60).mean().iloc[-1].round(1)}")
            self.logger.info(f"{func_name} W_60MA: {self.weekly_data['close'].rolling(window=60).mean().iloc[-1].round(1)}")
        if signal == "BUY" or signal == "SELL":
            #strategy1_debug_info()
            pass

        return signal if signal else "SELL"


    def strategy3_weekly(self) -> str:
        return self.strategy3(self.weekly_data)

    def strategy3_monthly(self) -> str:
        return self.strategy3(self.monthly_data)

    def strategy3(self, data: pd.DataFrame) -> str:
        """
        전략3: 
            - MACD Osilliator가 2일간 음수 영역에서 상승하고,
            - 오늘 종가 기준으로 stochastic slow에 매수 신호가 발생하면 "BUY"를 반환
        Args:
            data: 주가 데이터
        Returns:
            str: "BUY" or "NONE"
        """

        # MACD Osillilator: 2일간 음수 영역에서 상승
        macd_osc = self._cal_macd_oscillator(12, 26, 9, data)
        if len(macd_osc.dropna()) < 3:  # MACD 계산에 필요한 데이터가 부족한 경우
            return "NONE"
        macd_osc_values = np.round(macd_osc.iloc[-3:].values, 1)
        macd_osc_trend = False
        if (macd_osc_values[-1] < 0 and macd_osc_values[-2] < 0) and \
           (macd_osc_values[-1] > macd_osc_values[-2]):
            macd_osc_trend = True

        # Stochastic Slow에 과매수 이고 매수 신호 발생
        stoch_slow = self._cal_stochastic_slow(20, 5, 3, data)
        if stoch_slow.empty:
            return "NONE"
        stoch_slow_trend = False
        if stoch_slow["Stoch_Status"].iloc[-1] == "OVERSOLD" and \
           stoch_slow["Stoch_Signal"].iloc[-1] == "BUY":
            stoch_slow_trend = True
        if macd_osc_trend and stoch_slow_trend:
            return "BUY"

        return "NONE"


    def check_buy_signal1(self, curr_price, prev_close, curr_high) -> bool:
        """
        매수 신호를 체크하는 메서드
        주봉 5주 이평선이 60주 이평선 위에 있으면서 오늘 종가가 5주 이평선 위에 있으면 매수
        Args:
            curr_price (float): 현재 주가
            prev_close (float): 이전 종가
            curr_high (float): 오늘 고가
        Returns:
            bool: 매수 신호 여부
        """
        buy_signal = False

        # 현재가가 주봉 60주 이평선 5% 이상 위에 있는지 확인
        is_above_60ma_5_percent = self._is_last_close_above_weekly_60ma(1.05)
        # 현재가가 주봉 5주 이평선 5% 이상 위에 있는지 확인
        is_above_5ma_5_percent = self._is_last_close_above_weekly_5ma(1.05)
        # 오늘 상승이 10% 이하 and 현재가가 어제 종가보다 높아야 함
        limit_up_down_rate = curr_price <= prev_close * 1.10 and curr_price >= prev_close
        # 고가와 현재가가 10% 이상 차이나면 매수하지 않음
        gap_curr_high = curr_high * 0.90 <= curr_price

        if is_above_60ma_5_percent and \
           is_above_5ma_5_percent and \
           limit_up_down_rate and \
           gap_curr_high:
            return True
        return False
    

    def check_sell_signal3(self, ticker, name, curr_price, buy_price, prev_close) -> Tuple[bool, int]:
        """
        매도 신호를 체크하는 메서드 3
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            curr_price (float): 현재 주가
            buy_price (float): 매입가
            prev_close (float): 이전 종가
        매도 조건:
            - 손절가에 도달
            - 주봉 5주 이평선을 2% 하회
            - 급락 5%
        Returns:
            Tuple[bool, int]: 매도 신호 여부, 매도 이유
        """

        func_name = inspect.currentframe().f_code.co_name
        sell_signal = False
        reason = 0

        # 손절가에 도달
        if curr_price <= buy_price * 0.93:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 7% 손절 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 7% 손절 매도 신호")
            reason = "손절"
        # 주봉 5주 이평선을 2% 하회
        elif self.weekly_data["close"].iloc[-1] < self.weekly_data["w_5_ma"].iloc[-1] * 0.98:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 5주 이평선 2% 하회 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 5주 이평선 2% 하회 매도 신호")
            reason = "5주 이평선 2% 하회"
        # 급락
        elif curr_price <= prev_close * 0.93:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 어제 대비 7% 하락 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 어제 대비 7% 하락 매도 신호")
            reason = "7% 급락"
        else:
            # 주봉 데이터 기준으로 Stochastic Slow에 매도 신호 발생
            stoch_slow = self._cal_stochastic_slow(20, 5, 3, self.weekly_data)
            if not stoch_slow.empty and stoch_slow["Stoch_Signal"].iloc[-1] == "SELL":
                sell_signal = True
                print(f"{func_name} {ticker} {name} 주봉 Stochastic Slow 매도 신호")
                self.logger.info(f"{func_name} {ticker} {name} 주봉 Stochastic Slow 매도 신호")
                reason = "주봉 Stochastic Slow 매도 신호"
        return (sell_signal, reason)


    def check_sell_signal2(self, ticker, name, curr_price, buy_price, prev_close) -> Tuple[bool, int]:
        """
        매도 신호를 체크하는 메서드 2
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            curr_price (float): 현재 주가
            buy_price (float): 매입가
            prev_close (float): 이전 종가
        매도 조건:
            - 손절가에 도달
            - 주봉 5주 이평선을 2% 하회
            - 주봉 60주 이평선을 1% 하회
            - 현재가가 일봉 5일 이평선 아래에 있고, 지난 2일간 일봉 5일 이평선 하회
            - 급락
        Returns:
            bool: 매도 신호 여부
        """

        func_name = inspect.currentframe().f_code.co_name
        sell_signal = False
        reason = 0

        # 손절가에 도달
        if curr_price <= buy_price * 0.97:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 3% 손절 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 3% 손절 매도 신호")
            reason = "손절"
        # 주봉 5주 이평선을 2% 하회
        elif self.weekly_data["close"].iloc[-1] < self.weekly_data["w_5_ma"].iloc[-1] * 0.98:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 5주 이평선 2% 하회 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 5주 이평선 2% 하회 매도 신호")
            reason = "5주 이평선 2% 하회"
        # 주봉 60주 이평선을 1% 하회
        elif self.weekly_data["close"].iloc[-1] < self.weekly_data["w_60_ma"].iloc[-1] * 0.99:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 60주 이평선 1% 하회 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 60주 이평선 1% 하회 매도 신호")
            reason = "60주 이평선 1% 하회"
        # 급락
        elif curr_price <= prev_close * 0.95:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 어제 대비 5% 하락 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 어제 대비 5% 하락 매도 신호")
            reason = "5% 급락"
        # 현재가가 5일 이평선 아래에 있고, 과거 2일간 5일 이평선 하회
        elif curr_price < self.daily_data["close"].rolling(window=5).mean().iloc[-1] and \
             self.daily_data["close"].iloc[-2] < self.daily_data["close"].rolling(window=5).mean().iloc[-2] and \
             self.daily_data["close"].iloc[-3] < self.daily_data["close"].rolling(window=5).mean().iloc[-3]:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 5일 이평선 3일간 하락 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 5일 이평선 3일간 하락 매도 신호")
            reason = "5일 이평선 3일간 하락"
        return (sell_signal, reason)


    def check_sell_signal(self, ticker, name, curr_price, buy_price, prev_close) -> Tuple[bool, int]:
        """
        매도 신호를 체크하는 메서드
        Args:
            ticker (str): 주식 티커
            name (str): 주식 이름
            curr_price (float): 현재 주가
            buy_price (float): 매입가
            prev_close (float): 이전 종가
        매도 조건:
            손절가에 도달
            60주 이평선 하회
            20일 이평선 하회
            3일 연속 하락하면서 5일 이평선 하회
            5% 급락
        Returns:
            bool: 매도 신호 여부
        """
        func_name = inspect.currentframe().f_code.co_name
        sell_signal = False
        is_under_daily_10ma = self.is_last_close_under_daily_10ma(0.99)
        is_under_weekly_60ma = self._is_last_close_under_weekly_60ma(0.99)
        reason = 0

        # 손절가에 도달
        if curr_price <= buy_price * 0.97:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 3% 손절 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 3% 손절 매도 신호")
            reason = "손절"
        # 5% 급락
        elif curr_price <= prev_close * 0.95:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 어제 대비 5% 하락 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 어제 대비 5% 하락 매도 신호")
            reason = "급락"
        # 10일 이평선 1% 하회
        elif is_under_daily_10ma:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 10일 이동평균선 아래로 떨어져 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 10일 이동평균선 아래로 떨어져 매도 신호")
            reason = "10일 이평선 하회"
        # 3일 연속 하락
        elif self.daily_data["close"].iloc[-3] < self.daily_data["close"].iloc[-4] and \
             self.daily_data["close"].iloc[-2] < self.daily_data["close"].iloc[-3] and \
             self.daily_data["close"].iloc[-1] < self.daily_data["close"].iloc[-2]:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 3일 연속 하락 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 3일 연속 하락 매도 신호")
            reason = "연속 하락"
        # 2일 연속 일봉 5일 이동평균선 하회
        elif self.daily_data["close"].iloc[-2] < self.daily_data["close"].rolling(window=5).mean().iloc[-2] and \
             self.daily_data["close"].iloc[-1] < self.daily_data["close"].rolling(window=5).mean().iloc[-1]:
            sell_signal = True
            print(f"{func_name} {ticker} {name} 2일 연속 일봉 5일 이동평균선 하회 매도 신호")
            self.logger.info(f"{func_name} {ticker} {name} 2일 연속 일봉 5일 이동평균선 하회 매도 신호")
            reason = "5일 이평선 하회"
        return (sell_signal, reason)


    def is_today_close_over_60ma(self) -> bool:
        '''
        오늘 종가가 주봉 60일 이동평균선 보다 상승했는지 체크
        Returns:
            bool: 오늘 종가가 주봉 60일 이동평균선보다 높고, 지난 주 종가가 주봉 60일 이동평균선보다 낮으면 True
        '''
        return self._is_today_close_over_60ma()
 

    def strategy2_over_daily_200ma(self) -> bool:
        '''
        전략2: 오늘 종가가 200일 이동평균선 보다 상승했는지 체크하고,
        200일 이동평균선이 10일간 평평한지 확인
        Returns:
            bool: 조건을 만족하면 True
        '''
        # 200일 이동평균선 계산
        ma200 = self.daily_data["close"].rolling(window=200).mean()
        
        # 최근 10일간의 200일 이동평균선 기울기가 0.5% 이내인 경우를 평평하다고 판단
        recent_ma200 = ma200.iloc[-10:]
        ma200_slope = abs((recent_ma200.iloc[-1] - recent_ma200.iloc[0]) / recent_ma200.iloc[0])
        is_flat = ma200_slope <= 0.005
        
        if (is_flat and self.daily_data["close"].iloc[-1] > ma200.iloc[-1]):
            return True
        return False


    def is_daily_bullish_alignment(self) -> bool:
        '''
        일봉 이동평균선 정배열 체크
          - 5일 이평선, 10일 이평선, 20일 이평선, 60일 이평선이 정배열인 경우
        Returns:
            bool: 정배열이면 True, 아니면 False
        '''
        # 일봉 이동평균선 계산
        self.daily_data["d_5_ma"] = self.daily_data["close"].rolling(window=5).mean()
        self.daily_data["d_10_ma"] = self.daily_data["close"].rolling(window=10).mean()
        self.daily_data["d_20_ma"] = self.daily_data["close"].rolling(window=20).mean()
        self.daily_data["d_60_ma"] = self.daily_data["close"].rolling(window=60).mean()

        def _is_bullish_alignment(row):
            return (
                row["close"]
                > row["d_5_ma"]
                > row["d_10_ma"]
                > row["d_20_ma"]
                > row["d_60_ma"]
            )

        # 정배열인지 확인
        return _is_bullish_alignment(self.daily_data.iloc[-1])


    def is_weekly_bullish_alignment(self, weeks=3) -> bool:
        '''
        주봉 이평선 정배열 체크
        Args:
            weeks (int): 확인할 최근 주의 수
        Returns:
            bool: 최근 weeks주 동안 이평선이 정배열인 경우 True
        '''
        # 필요한 모든 컬럼이 있는지 확인
        required_columns = ["close", "w_5_ma", "w_10_ma", "w_20_ma", "w_60_ma"]
        if not all(col in self.weekly_data.columns for col in required_columns):
            return False
        
        # 최근 weeks주 동안의 데이터를 확인
        recent_data = self.weekly_data.dropna(subset=required_columns).iloc[-weeks:]
        
        # 충분한 데이터가 없으면 False 반환
        if len(recent_data) < weeks:
            return False

        def is_bullish_alignment(row):
            # 숫자형 데이터인지 확인하고 비교
            try:
                return (float(row["w_60_ma"]) < float(row["w_20_ma"]) < 
                       float(row["w_10_ma"]) < float(row["w_5_ma"]) < 
                       float(row["close"]))
            except (ValueError, TypeError):
                return False

        # 모든 주에 대해 정배열 확인
        return all(is_bullish_alignment(recent_data.iloc[i]) for i in range(len(recent_data)))


    def count_weekly_bullish_alignment_weeks(self) -> int:
        '''
        최근 몇 주 연속으로 주봉 정배열( close > w_5_ma > w_10_ma > w_20_ma > w_60_ma )이 유지됐는지 계산
        Args:
            lookback_weeks (int): 최대로 거슬러 올라가 확인할 주 수
        Returns:
            int: 연속 정배열 주 수 (가장 최근 주부터 연속 카운트)
        '''
        required_columns = ["close", "w_5_ma", "w_10_ma", "w_20_ma", "w_60_ma"]
        if not all(col in self.weekly_data.columns for col in required_columns):
            return 0

        weekly_df = self.weekly_data.dropna(subset=required_columns)
        if weekly_df.empty:
            return 0

        def is_bullish(row) -> bool:
            try:
                return (
                    float(row["w_60_ma"]) < float(row["w_20_ma"]) <
                    float(row["w_10_ma"]) < float(row["w_5_ma"]) <
                    float(row["close"]) 
                )
            except (ValueError, TypeError):
                return False

        # 주봉 데이터에서 결측을 제거한 유효 주 수 전체를 확인 범위로 설정
        lookback_weeks = len(weekly_df)
        count = 0
        start_idx = len(weekly_df) - 1
        end_idx = max(-1, start_idx - lookback_weeks)
        for i in range(start_idx, end_idx, -1):
            row = weekly_df.iloc[i]
            if is_bullish(row):
                count += 1
            else:
                break
        return count


    def is_stochastic_buy_in_last_5_days(self) -> bool:
        """
        최근 5일 이내에 Stochastic Slow 매수 신호('BUY')가 발생했는지 확인
        Returns:
            bool: 발생했으면 True
        """
        stoch_slow = self._cal_stochastic_slow(20, 5, 3)
        if stoch_slow.empty or len(stoch_slow) < 5:
             return False
        
        # 최근 5일 데이터 확인
        recent_signals = stoch_slow['Stoch_Signal'].iloc[-5:]
        return "BUY" in recent_signals.values

    def is_macd_oscillator_rising_last_3_days(self) -> bool:
        """
        최근 3일간 MACD Oscillator가 연속 상승했는지 확인
        Returns:
            bool: 연속 상승했으면 True
        """
        macd_osc = self._cal_macd_oscillator(12, 26, 9)
        if macd_osc.empty or len(macd_osc) < 3:
            return False
            
        recent_osc = macd_osc.iloc[-3:]
        # 3일 연속 상승: [0] < [1] < [2] (즉, 2일전 < 1일전 < 오늘)
        return (recent_osc.iloc[0] < recent_osc.iloc[1]) and (recent_osc.iloc[1] < recent_osc.iloc[2])

    def is_new_strategy_candidate(self, data: pd.DataFrame = None) -> bool:
        """
        새로운 투자 전략의 4가지 조건을 모두 만족하는지 여부를 판단
        1. 최근 5거래일 평균 거래량 대비 당일 거래량이 50% 이상 증가
        2. 컵 앤 핸들(Cup with Handle) 패턴에 속하는 경우
        3. 당일 또는 최근 5거래일 이내에 Stochastic Slow 매수 신호가 발생한 경우
        4. 현재가가 60일 이동평균선 위에 있는 경우
        """
        df = self.daily_data if data is None else data
        
        if df is None or len(df) < 60:
            return False
            
        # 1. 거래량 조건 (50% 이상 증가)
        if not self._check_screener_volume(df):
            return False
            
        # 4. 60일 이평선 위에 있는지 체크
        if not self._is_price_above_60ma(df):
            return False
            
        # 5. 5일 이평선 위에 있는지 체크 (단기 모멘텀 지지)
        if len(df) >= 5:
            ma5 = df['close'].rolling(window=5).mean().iloc[-1]
            if df.iloc[-1]['close'] <= ma5:
                return False
                
        # 6. 당일 상승 마감 여부 체크 (음봉 및 하락 마감 종목 배제)
        if len(df) >= 2:
            prev_close = df.iloc[-2]['close']
            curr_close = df.iloc[-1]['close']
            if curr_close < prev_close:
                return False
            
        # 3. 스토캐스틱 슬로우 매수 신호 체크 (최근 5일 이내)
        stoch_slow = self._cal_stochastic_slow(20, 5, 3, df)
        if stoch_slow.empty or len(stoch_slow) < 5:
            stoch_buy = False
        else:
            recent_signals = stoch_slow['Stoch_Signal'].iloc[-5:]
            stoch_buy = "BUY" in recent_signals.values
        if not stoch_buy:
            return False
            
        # 2. 컵 앤 핸들 패턴 체크
        if not self._is_cup_with_handle(df):
            return False
            
        return True


    ##########################################################
    # internal methods
    ##########################################################


    def _check_kospi_above_5ma(self) -> bool:
        """
        KOSPI 지수의 오늘 값이 5일 이동평균선보다 위에 있는지 확인하는 함수
        Returns:
            bool: KOSPI 지수가 5일 이동평균선보다 높으면 True, 아니면 False
        """
        close = self.kospi_data["close"].iloc[-1]  # 오늘 KOSPI 종가
        daily_5ma = self.kospi_data["close"].rolling(window=5).mean().iloc[-1]  # KOSPI 5일 이동평균
        return close > daily_5ma

    def _check_screener_volume(self, df: pd.DataFrame) -> bool:
        """
        최근 5거래일 평균 거래량 대비 당일 거래량이 50% 이상 증가했는지 확인
        """
        if len(df) < 6:
            return False
        curr_volume = df.iloc[-1]['volume']
        # 어제부터 최근 5거래일 평균 거래량 (오늘 제외: iloc[-6:-1])
        avg_volume_5d = df.iloc[-6:-1]['volume'].mean()
        if pd.isna(avg_volume_5d) or avg_volume_5d == 0:
            return False
        return curr_volume >= avg_volume_5d * 1.5

    def _is_price_above_60ma(self, df: pd.DataFrame) -> bool:
        """
        현재가가 60일 이동평균선 위에 있는지 확인
        """
        if len(df) < 60:
            return False
        curr_price = df.iloc[-1]['close']
        ma60 = df['close'].rolling(window=60).mean().iloc[-1]
        if pd.isna(ma60):
            return False
        return curr_price > ma60

    def _is_cup_with_handle(self, df: pd.DataFrame) -> bool:
        """
        주어진 종목 데이터가 컵 앤 핸들(Cup with Handle) 패턴에 해당하는지 판별
        """
        # 컵 앤 핸들을 판별하려면 최소 60일 이상의 충분한 데이터 필요
        if len(df) < 60:
            return False
            
        # 최근 120일(또는 전체 데이터 길이) 범위 내에서 분석
        window_size = min(120, len(df))
        df_window = df.iloc[-window_size:].copy()
        prices = df_window['close'].values
        
        # 1. 왼쪽 고점(Left Peak) 찾기: 전체 창의 앞쪽 60% 영역에서 최고가 탐색
        left_region_end = int(window_size * 0.6)
        if left_region_end < 10:
            return False
            
        idx_left = np.argmax(prices[:left_region_end])
        P_left = prices[idx_left]
        
        # 왼쪽 고점이 최소한 앞쪽에 형성되었는지 확인
        if idx_left >= left_region_end - 5:
            return False
            
        # 2. 컵 바닥(Cup Bottom) 찾기: 왼쪽 고점 이후부터 핸들 시작 전(마지막 10일 전) 사이의 최저가
        bottom_region_end = window_size - 10
        if bottom_region_end <= idx_left + 5:
            return False
            
        idx_bottom = idx_left + np.argmin(prices[idx_left:bottom_region_end])
        P_bottom = prices[idx_bottom]
        
        # 컵 깊이(수정 비율) 계산: 15% ~ 50% 이내
        cup_depth = (P_left - P_bottom) / P_left
        if not (0.15 <= cup_depth <= 0.50):
            return False
            
        # 3. 오른쪽 고점(Right Peak) 찾기: 바닥 이후부터 마지막 5일 전 사이의 최고가
        right_region_start = idx_bottom + 1
        right_region_end = window_size - 5
        if right_region_end <= right_region_start:
            return False
            
        idx_right = right_region_start + np.argmax(prices[right_region_start:right_region_end])
        P_right = prices[idx_right]
        
        # 오른쪽 고점이 왼쪽 고점 가격과 근접한지 확인 (80% ~ 120% 수준)
        if not (P_left * 0.80 <= P_right <= P_left * 1.20):
            return False
            
        # 컵의 기간(좌측 고점 ~ 우측 고점)이 20일 ~ 120일 범위인지 확인
        cup_duration = idx_right - idx_left
        if not (20 <= cup_duration <= 120):
            return False
            
        # 4. 핸들(Handle) 영역 판별: 오른쪽 고점 이후부터 현재(마지막 날)까지
        handle_prices = prices[idx_right:]
        if len(handle_prices) < 3: # 핸들 기간이 너무 짧으면 제외
            return False
            
        P_handle_min = np.min(handle_prices)
        
        # 핸들 되돌림 비율(오른쪽 고점 대비 핸들 최저점 하락 비율) 계산: 최대 20% 이내
        handle_retracement = (P_right - P_handle_min) / P_right
        if handle_retracement < 0 or handle_retracement > 0.20:
            return False
            
        # 5. 현재가 위치(Breakout/Trigger): 현재 종가가 오른쪽 고점 가격 근처에 있거나 돌파 시도 중인지 확인
        P_today = prices[-1]
        # 현재가가 오른쪽 고점의 -10% ~ +10% 범위 내에 위치
        if not (P_right * 0.90 <= P_today <= P_right * 1.10):
            return False
            
        return True
    

    def _cal_stochastic_slow(self, P: int, K: int, D: int, data: pd.DataFrame = None) -> pd.DataFrame:
        """
        pandas-ta를 사용하여 스토캐스틱 슬로우 지표를 계산하는 함수
        Args:
            P: Fast %K 계산을 위한 기간 (fastk_period)
            K: Slow %K 계산을 위한 이동평균 기간 (slowk_period)
            D: Slow %D 계산을 위한 이동평균 기간 (slowd_period)
            data: 주가 데이터 (Optional)
        Returns:
            Stoch_K, Stoch_D, Stoch_Signal, Stoch_Status 컬럼이 추가된 DataFrame
        Note: data가 None이면 self.daily_data를 사용
        """
        data_to_use = self.daily_data
        if data is not None:
            data_to_use = data.copy() # 원본 수정을 방지하기 위해 복사본 사용

        # data가 P + K + D + 2일 이상이어야 함
        if len(data_to_use) < P + K + D + 2:
            return pd.DataFrame()

        # pandas-ta를 사용하여 스토캐스틱 지표를 계산하고 data_to_use에 직접 추가합니다.
        data_to_use.ta.stoch(
            high=data_to_use["high"],
            low=data_to_use["low"],
            close=data_to_use["close"],
            k=P,          # Fast %K 기간 (fastk_period)
            d=D,          # Slow %D 기간 (slowd_period)
            smooth_k=K,   # Slow %K 기간 (slowk_period)
            append=True
        )

        data_to_use["Stoch_K"] = data_to_use[f'STOCHk_{P}_{D}_{K}']
        data_to_use["Stoch_D"] = data_to_use[f'STOCHd_{P}_{D}_{K}']

        # 매수/매도 신호 생성 (벡터화 연산 사용)
        buy_signal = (data_to_use["Stoch_K"].shift(1) < data_to_use["Stoch_D"].shift(1)) & \
                     (data_to_use["Stoch_K"] > data_to_use["Stoch_D"])
        sell_signal = (data_to_use["Stoch_K"].shift(1) > data_to_use["Stoch_D"].shift(1)) & \
                      (data_to_use["Stoch_K"] < data_to_use["Stoch_D"])

        data_to_use["Stoch_Signal"] = np.where(buy_signal, "BUY", np.where(sell_signal, "SELL", None))

        # 과매수/과매도 구간 체크
        conditions = [
            data_to_use["Stoch_K"] >= 80,
            data_to_use["Stoch_K"] <= 30
        ]
        choices = ["OVERBOUGHT", "OVERSOLD"]
        data_to_use["Stoch_Status"] = np.select(conditions, choices, default="NEUTRAL")
        return data_to_use


    def _cal_rsi(self, period=14) -> pd.Series:
        """
        pandas-ta를 사용하여 RSI 지표를 계산하는 함수
        """
        rsi = ta.rsi(self.daily_data["close"], length=period)
        return rsi


    def _cal_macd_oscillator(self, short_span = 10, long_span = 20, signal_span = 9, data = None) -> pd.Series:
        """
        MACD Oscillator 지표를 계산하는 함수
            - data: 주가 데이터
            - MACD Line = short_span일 EMA - long_span일 EMA
            - Signal Line = MACD Line의 signal_span일 EMA
            - MACD Oscillator = MACD Line - Signal Line
        Returns:
            - pd.Series: MACD Oscillator (히스토그램) 값
        Note: data가 None이면 self.daily_data를 사용
        """

        data_to_use = self.daily_data
        if data is not None:
            data_to_use = data

        # data가 long_span + signal_span + 2일 이상이어야 함
        if len(data_to_use) < long_span + signal_span + 2:
            return pd.Series()

        # pandas-ta를 사용하여 MACD 계산
        # DataFrame에 직접 macd 함수를 적용
        data_to_use.ta.macd(
            close='close',
            fast=short_span,
            slow=long_span,
            signal=signal_span,
            append=True) # data_to_use에 직접 컬럼 추가
        
        # MACDh_{fast}_{slow}_{signal} 컬럼이 MACD Histogram (Oscillator)
        histogram_col = f'MACDh_{short_span}_{long_span}_{signal_span}'
        if histogram_col in data_to_use.columns:
            return data_to_use[histogram_col]
        return pd.Series() # 해당 컬럼이 없으면 빈 Series 반환


    def _check_disparity_ratio(self, days: int) -> int:
        """
        이동평균선과 현재가격 간의 이격도를 계산하는 함수
        Args:
            ma: 이동평균선 기간
        Returns:
            int: 이동평균선과 현재가격 간의 이격도. 계산할 수 없는 경우 999 반환
        """
        curr_price = self.daily_data["close"].iloc[-1]
        days_ma = self.daily_data[f"d_{days}_ma"].iloc[-1]
        if pd.isna(curr_price) or pd.isna(days_ma) or days_ma== 0:
            return 999
        return int(curr_price / days_ma * 100)

    def _is_last_close_above_weekly_60ma(self, offset=1.0) -> bool:
        '''
        마지막날 종가가 60주 이동평균선 보다 상승했는지 체크
        Returns:
            bool: 오늘 종가가 60주 이동평균선보다 높은면 True
        '''
        last_week = self.weekly_data.iloc[-1]
        last_close = self.daily_data["close"].iloc[-1]

        # 60주 이동평균선이 NaN인지 확인
        if pd.isna(last_week["w_60_ma"]):
            return False
        return last_close > last_week["w_60_ma"] * offset

    def _is_last_close_under_weekly_60ma(self, offset=1.0) -> bool:
        '''
        마지막날 종가가 60주 이동평균선보다 아래에 있는지 확인하는 함수
        Returns:
            bool: 종가가 60주 이동평균선보다 높으면 True, 아니면 False
        '''
        last_week = self.weekly_data.iloc[-1]
        last_close = self.daily_data["close"].iloc[-1]
        if pd.isna(last_week["w_60_ma"]):
            return False
        return last_close < last_week["w_60_ma"] * offset

    def _is_last_close_below_daily_5ma(self) -> bool:
        """
        마지막날 종가가 5일 이동평균선보다 아래에 있는지 확인하는 함수
        Returns:
            bool: 종가가 5일 이동평균선보다 2% 낮으면 True, 아니면 False
        """
        close_last_day = self.daily_data["close"].iloc[-1]
        daily_5ma = self.daily_data["close"].rolling(window=5).mean().iloc[-1]  # 5일 이동평균
        # 5일 이동평균선이 NaN인 경우 False 반환
        if pd.isna(daily_5ma):
            return False
        return close_last_day < daily_5ma * 0.98  # 2% 더 낮은지 확인


    def _is_last_close_above_daily_5ma(self) -> bool:
        """
        마지막날 종가가 5일 이동평균선보다 위에 있는지 확인하는 함수
        Returns:
            bool: 종가가 5일 이동평균선보다 높으면 True, 아니면 False
        """
        close_last_day = self.daily_data["close"].iloc[-1]
        daily_5ma = self.daily_data["close"].rolling(window=5).mean().iloc[-1]  # 5일 이동평균
        return close_last_day >= daily_5ma
    
    def is_last_close_under_daily_10ma(self, offset=1.0) -> bool:
        """
        마지막날 종가가 10일 이동평균선보다 아래에 있는지 확인하는 함수
        Returns:
            bool: 종가가 10일 이동평균선보다 낮으면 True, 아니면 False
        """
        close_last_day = self.daily_data["close"].iloc[-1]
        daily_10ma = self.daily_data["close"].rolling(window=10).mean().iloc[-1]
        return close_last_day < daily_10ma * offset

    def is_last_close_under_daily_20ma(self, offset=1.0) -> bool:
        """
        마지막날 종가가 20일 이동평균선보다 위에 있는지 확인하는 함수
        Returns:
            bool: 종가가 20일 이동평균선보다 높으면 True, 아니면 False
        """
        close_last_day = self.daily_data["close"].iloc[-1]
        daily_20ma = self.daily_data["close"].rolling(window=20).mean().iloc[-1]
        return close_last_day < daily_20ma * offset

    def _is_last_close_above_daily_10ma(self) -> bool:
        """
        마지막날 종가가 10일 이동평균선보다 위에 있는지 확인하는 함수
        Returns:
            bool: 종가가 10일 이동평균선보다 높으면 True, 아니면 False
        """
        close_last_day = self.daily_data["close"].iloc[-1]
        daily_10ma = self.daily_data["close"].rolling(window=10).mean().iloc[-1]
        return close_last_day >= daily_10ma

    def _is_last_close_above_daily_60ma(self) -> bool:
        '''
        마지막날 종가가 60일 이동평균선 보다 상승했는지 체크
        Returns:
            bool: 종가가 60일 이동평균선보다 높으면 True
        '''
        close_last_day = self.daily_data["close"].iloc[-1]  # 종가
        daily_60ma = self.daily_data["close"].rolling(window=60).mean().iloc[-1]  # 60일 이동평균
        return close_last_day >= daily_60ma

    def _min_close_last_4weeks(self) -> float:
        '''
        최근 4주 종가 중 최저가를 반환하는 함수
        Returns:
            최근 4주 중 최저가
        '''
        return self.daily_data['close'].iloc[-28:].min()


    def _is_last_close_below_50_percent_rise(self) -> bool:
        '''
        과거 4주 동안의 가장 낮은 종가보다 현재가가 50% 이하로 상승한 경우 True
        Returns:
            bool: 종가가 50% 이하로 상승한 경우 True, 아니면 False
        '''
        min_close_last_4weeks = self._min_close_last_4weeks()
        last_close = self.daily_data['close'].iloc[-1]
        # 예를들어, 최근 4주 중 최저가가 10000원이고, 현재가가 15000원이면 50% 상승한 것임
        return last_close < min_close_last_4weeks * 1.5


    def _is_last_close_above_weekly_5ma(self, offset=1.0) -> bool:
        """
        마지막날 종가가 5주 이동평균선보다 위에 있는지 확인하는 함수
        Returns:
            bool: 종가가 5주 이동평균선보다 높으면 True, 아니면 False
        """
        last_week = self.weekly_data.iloc[-1]
        last_close = self.daily_data["close"].iloc[-1]
        # 5주 이동평균선이 NaN인지 확인
        if pd.isna(last_week["w_5_ma"]):
            return False
        return last_close > last_week["w_5_ma"] * offset


    def _create_daily_ma(self) -> pd.DataFrame:
        '''
        일봉 데이터에 이동평균선 컬럼을 추가하는 함수
        Returns:
            pd.DataFrame: 이동평균선이 추가된 데이터프레임
        '''
        # 일봉 이동평균선 계산
        self.daily_data["d_5_ma"] = self.daily_data["close"].rolling(window=5).mean()
        self.daily_data["d_10_ma"] = self.daily_data["close"].rolling(window=10).mean()
        self.daily_data["d_20_ma"] = self.daily_data["close"].rolling(window=20).mean()
        self.daily_data["d_60_ma"] = self.daily_data["close"].rolling(window=60).mean()
        return self.daily_data
    

    def _create_weekly_data(self) -> pd.DataFrame:
        ''' 
        일봉 데이터를 주봉 데이터로 변환하는 함수
        Returns:
            weekly_data: 주봉 데이터
        '''
        # self.daily_data의 복사본 생성
        daily_copy = self.daily_data.copy()
        
        # 인덱스를 datetime으로 변환
        if not pd.api.types.is_datetime64_any_dtype(daily_copy.index):
            daily_copy.index = pd.to_datetime(daily_copy.index, errors='coerce')
        
        # 주별 데이터 생성
        weekly_data = daily_copy.resample("W").agg({
            "open": "first", 
            "high": "max", 
            "low": "min", 
            "close": "last", 
            "volume": "sum"
        })
        
        # 이동평균선 계산
        weekly_data["w_5_ma"] = weekly_data["close"].rolling(window=5).mean()
        weekly_data["w_10_ma"] = weekly_data["close"].rolling(window=10).mean()
        weekly_data["w_20_ma"] = weekly_data["close"].rolling(window=20).mean()
        weekly_data["w_60_ma"] = weekly_data["close"].rolling(window=60).mean()
        
        return weekly_data


    def _create_monthly_data(self) -> pd.DataFrame:
        ''' 
        일봉 데이터를 월봉 데이터로 변환하는 함수
        Returns:
            monthly_data: 월봉 데이터
        '''
        # self.daily_data의 복사본 생성
        daily_copy = self.daily_data.copy()
        
        # 인덱스를 datetime으로 변환
        if not pd.api.types.is_datetime64_any_dtype(daily_copy.index):
            daily_copy.index = pd.to_datetime(daily_copy.index, errors='coerce')
        
        # 월별 데이터 생성
        monthly_data = daily_copy.resample("ME").agg({
            "open": "first", 
            "high": "max", 
            "low": "min", 
            "close": "last", 
            "volume": "sum"
        })
        
        # 이동평균선 계산
        monthly_data["m_5_ma"] = monthly_data["close"].rolling(window=5).mean()
        monthly_data["m_10_ma"] = monthly_data["close"].rolling(window=10).mean()
        monthly_data["m_20_ma"] = monthly_data["close"].rolling(window=20).mean()
        monthly_data["m_60_ma"] = monthly_data["close"].rolling(window=60).mean()
        
        return monthly_data

    def _is_today_close_over_60ma(self) -> bool:
        '''
        오늘 종가가 60일 이동평균선 보다 상승했는지 체크
        Returns:
            bool: 종가가 60일 이동평균선보다 높으면 True
        '''
        return self.daily_data["close"].iloc[-1] > self.daily_data["close"].rolling(window=60).mean().iloc[-1]


def test_is_last_close_above_daily_5ma():
    # 테스트용 날짜 인덱스 생성
    dates = pd.date_range(end='2024-01-05', periods=5, freq='D')
    
    # 테스트 케이스 1: 종가가 5일 이동평균선보다 높은 경우
    data1 = pd.DataFrame({
        'close': [10000, 10200, 9800, 10300, 11000]  # 마지막 종가 110, 5일 평균 102.6
    }, index=dates)
    
    # 테스트 케이스 2: 종가가 5일 이동평균선보다 낮은 경우 
    data2 = pd.DataFrame({
        'close': [10000, 10200, 9800, 10300, 9500]  # 마지막 종가 95, 5일 평균 99.6
    }, index=dates)
    
    # 테스트 케이스 3: 종가가 5일 이동평균선과 같은 경우
    data3 = pd.DataFrame({
        'close': [10000, 10000, 10000, 10000, 10000]  # 마지막 종가 100, 5일 평균 100
    }, index=dates)
    
    # 각 케이스 테스트
    for i, data in enumerate([data1, data2, data3], 1):
        strategy = QuantStrategy('TEST', 'dummy', data)
        result = strategy._is_last_close_above_daily_5ma()
        last_close = data['close'].iloc[-1]
        ma5 = data['close'].rolling(window=5).mean().iloc[-1]
        print(f'테스트 케이스 {i}:')
        print(f'  종가: {last_close:.1f}')
        print(f'  5일 이동평균: {ma5:.1f}')
        print(f'  함수 결과: {result}')
        print(f'  예상 결과: {last_close > ma5}')
        print()

def test_create_weekly_data():
    """주봉 데이터 생성 테스트 함수"""
    # 테스트용 일봉 데이터 생성 (2주치 데이터)
    dates = pd.date_range(start='2024-01-01', end='2024-01-14', freq='D')
    daily_data = pd.DataFrame({
        'open': [10000, 10200, 9800, 10300, 10500, 10100, 10400, 10700, 10600, 10800, 10500, 10300, 10200, 10400],
        'high': [10500, 10400, 10000, 10500, 10700, 10300, 10600, 10900, 10800, 11000, 10700, 10500, 10400, 10600],
        'low':  [9800, 10000, 9600, 10100, 10300, 9900, 10200, 10500, 10400, 10600, 10300, 10100, 10000, 10200],
        'close': [10200, 9800, 9900, 10500, 10100, 10400, 10600, 10800, 10700, 10500, 10300, 10200, 10400, 10500],
        'volume': [10000, 12000, 8000, 15000, 13000, 9000, 11000, 14000, 16000, 12000, 10000, 9000, 11000, 13000]
    }, index=dates)

    # QuantStrategy 인스턴스 생성
    strategy = QuantStrategy('TEST', 'dummy', daily_data)
    weekly_data = strategy.weekly_data

    # 테스트 결과 출력
    print("=== 주봉 데이터 생성 테스트 ===")
    
    # 1. 주봉 데이터 기본 검증
    print("\n1. 주봉 데이터 기본 검증:")
    print(f"주봉 데이터 행 수: {len(weekly_data)} (예상: 2주)")
    print(f"주봉 데이터 컬럼: {weekly_data.columns.tolist()}")
    
    # 2. 첫 번째 주의 OHLC 검증
    first_week = weekly_data.iloc[0]
    first_week_daily = daily_data['2024-01-01':'2024-01-07']
    print("\n2. 첫 번째 주 OHLC 검증:")
    print(f"시가(예상: {first_week_daily['open'].iloc[0]}, 실제: {first_week['open']})")
    print(f"고가(예상: {first_week_daily['high'].max()}, 실제: {first_week['high']})")
    print(f"저가(예상: {first_week_daily['low'].min()}, 실제: {first_week['low']})")
    print(f"종가(예상: {first_week_daily['close'].iloc[-1]}, 실제: {first_week['close']})")
    print(f"거래량(예상: {first_week_daily['volume'].sum()}, 실제: {first_week['volume']})")

    # 3. 이동평균선 검증
    print("\n3. 이동평균선 존재 여부 검증:")
    ma_columns = ['w_5_ma', 'w_10_ma', 'w_20_ma', 'w_60_ma']
    for col in ma_columns:
        print(f"{col} 존재: {col in weekly_data.columns}")

    # 4. 데이터 타입 검증
    print("\n4. 데이터 타입 검증:")
    print(weekly_data.dtypes)

    # 5. 주봉 기간 검증
    print("\n5. 주봉 기간 검증:")
    print(f"시작일: {weekly_data.index[0]}")
    print(f"종료일: {weekly_data.index[-1]}")

    return weekly_data

def test_cal_stochastic_slow():
    """스토캐스틱 슬로우 계산 테스트 함수"""
    # 테스트용 일봉 데이터 생성
    dates = pd.date_range(start='2024-01-01', end='2024-01-20', freq='D')
    daily_data = pd.DataFrame({
        'open': [10900, 10900, 10100, 10300, 10500, 10400, 10600, 10700, 10800, 10700, 10600, 10500, 10400, 10300, 10200, 10100, 10000, 9900, 9800, 9700],
        'high': [10200, 10900, 10200, 10400, 10600, 10500, 10700, 10800, 10900, 10800, 10700, 10600, 10500, 10400, 10300, 10200, 10100, 10000, 9900, 9800],
        'low':  [9900, 20090, 10000, 10100, 10300, 10200, 10400, 10500, 10600, 10500, 10400, 10300, 10200, 10100, 10000, 9900, 9800, 9700, 9600, 9500],
        'close': [10100, 13200, 10100, 10300, 10500, 10400, 10600, 10700, 10800, 10700, 10600, 10500, 10400, 10300, 10200, 10100, 10000, 9900, 9800, 9700],
        'volume': [18000, 14000, 8000, 15000, 13000, 9000, 11000, 14000, 16000, 12000, 10000, 9000, 11000, 13000, 14000, 15000, 16000, 17000, 18000, 19000]
    }, index=dates)

    strategy = QuantStrategy('TEST', 'dummy', daily_data)
    stoch_slow = strategy._cal_stochastic_slow(P=7, K=5, D=3)

    # daily_data로 slow 계산.  strategy._cal_stochastic_slow()을 사용하지 않고 테스트 함수에서 직접 계산하고 비교
    # stochastic_slow 계산 공식
    # Stoch_K = ((close - low.rolling(window=P).min()) / (high.rolling(window=P).max() - low.rolling(window=P).min())) * 100
    # Stoch_D = Stoch_K.rolling(window=D).mean()
    # Stoch_Signal = Stoch_D.rolling(window=S).mean()
    daily_data["Stoch_K"] = ((daily_data["close"] - daily_data["low"].rolling(window=7).min()) / (daily_data["high"].rolling(window=7).max() - daily_data["low"].rolling(window=7).min())) * 100
    daily_data["Stoch_D"] = daily_data["Stoch_K"].rolling(window=5).mean()
    daily_data["Stoch_Signal"] = daily_data["Stoch_D"].rolling(window=3).mean() 

    # 결과 출력
    print("=== 스토캐스틱 슬로우 계산 결과 ===")
    print("strategy._cal_stochastic_slow():")
    print(stoch_slow[['Stoch_K', 'Stoch_D', 'Stoch_Signal']].tail(12))
    print("daily_data 직접 계산:")
    print(daily_data[['Stoch_K', 'Stoch_D', 'Stoch_Signal']].tail(12))

# 테스트 실행
#test_cal_stochastic_slow()

def test_create_monthly_data():
    """월봉 데이터 생성 테스트 함수"""
    # 테스트용 일봉 데이터 생성 (3달치 데이터, 약 90일)
    dates = pd.date_range(start='2024-01-01', end='2024-03-31', freq='D')
    # 랜덤 데이터 생성 (간단하게)
    np.random.seed(42)
    daily_data = pd.DataFrame({
        'open': np.random.randint(10000, 11000, size=len(dates)),
        'high': np.random.randint(11000, 12000, size=len(dates)),
        'low': np.random.randint(9000, 10000, size=len(dates)),
        'close': np.random.randint(10000, 11000, size=len(dates)),
        'volume': np.random.randint(1000, 10000, size=len(dates))
    }, index=dates)

    # QuantStrategy 인스턴스 생성
    strategy = QuantStrategy('TEST', 'dummy', daily_data)
    monthly_data = strategy.monthly_data

    # 테스트 결과 출력
    print("=== 월봉 데이터 생성 테스트 ===")
    
    # 1. 월봉 데이터 기본 검증
    print("\n1. 월봉 데이터 기본 검증:")
    print(f"월봉 데이터 행 수: {len(monthly_data)} (예상: 3달)")
    print(f"월봉 데이터 컬럼: {monthly_data.columns.tolist()}")
    
    # 2. 첫 번째 달의 OHLC 검증
    first_month = monthly_data.iloc[0]
    # 1월 데이터
    first_month_daily = daily_data['2024-01-01':'2024-01-31']
    print("\n2. 첫 번째 달 OHLC 검증:")
    print(f"시가(예상: {first_month_daily['open'].iloc[0]}, 실제: {first_month['open']})")
    print(f"고가(예상: {first_month_daily['high'].max()}, 실제: {first_month['high']})")
    print(f"저가(예상: {first_month_daily['low'].min()}, 실제: {first_month['low']})")
    print(f"종가(예상: {first_month_daily['close'].iloc[-1]}, 실제: {first_month['close']})")
    print(f"거래량(예상: {first_month_daily['volume'].sum()}, 실제: {first_month['volume']})")

    # 3. 이동평균선 검증
    print("\n3. 이동평균선 존재 여부 검증:")
    ma_columns = ['m_5_ma', 'm_10_ma', 'm_20_ma', 'm_60_ma']
    for col in ma_columns:
        print(f"{col} 존재: {col in monthly_data.columns}")

    # 4. 데이터 타입 검증
    print("\n4. 데이터 타입 검증:")
    print(monthly_data.dtypes)

    # 5. 월봉 기간 검증
    print("\n5. 월봉 기간 검증:")
    print(f"시작일: {monthly_data.index[0]}")
    print(f"종료일: {monthly_data.index[-1]}")

    return monthly_data
