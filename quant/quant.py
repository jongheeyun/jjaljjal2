'''
퀀트투자 전략을 구현하는 파일
'''

import pandas as pd
import numpy as np

class Quant:
    def __init__(self, ticker, daily_data: pd.DataFrame, kospi_data: pd.DataFrame):
        self.ticker = ticker
        self.kospi_data = kospi_data
        self.daily_data = daily_data.copy()
        self.weekly_data = self._create_weekly_data()
    
    ##########################################################
    # public methods
    ##########################################################

    def strategy1(self) -> str:
        '''
        전략1을 적용하는 함수
            - 일봉 기준
            - 지난 2일 이내에 스토캐스틱 슬로우에 매수 신호가 있고
            - 지난 2일 간 MACD 오실레이터가 상승추세이고
            - 현재가가 60일 이동평균선 보다 위에 있고
            - 현재가가 5일 이동평균선 보다 위에 있다면 BUY 반환
        '''
        # Stocastic slow 매수 신호 확인
        stoch_slow = self._cal_stochastic_slow(P=15, K=5, D=3)
        stoch_buy_signal = (stoch_slow["Stoch_Signal"].iloc[-3:-1] == "BUY").any()
        stoch_sell_signal = (stoch_slow["Stoch_Signal"].iloc[-3:-1] == "SELL").any()
        stoch_trend = stoch_buy_signal and not stoch_sell_signal

        # MACD Osillilator 상승 추세 확인
        macd_osc = self._cal_macd_oscillator(10, 20, 9)
        macd_osc_values = np.round(macd_osc.iloc[-3:].values, 1)
        macd_osc_trend = all(macd_osc_values[i] > macd_osc_values[i-1] for i in range(1, len(macd_osc_values)))
        
        price_above_d_60ma = self._is_last_close_above_daily_60ma()
        price_above_d_5ma = self._is_last_close_above_daily_5ma()
        price_above_w_5ma = self._is_last_close_above_weekly_5ma()

        def print_condition():
            conditions = [
                f"Stoch: {stoch_trend}",
                f"MacdOsc: {macd_osc_trend}",
                f"D_60MA: {price_above_d_60ma}",
                f"D_5MA: {price_above_d_5ma}",
                f"W_5MA: {price_above_w_5ma}",
            ]
            print("전략1 조건 체크: " + " | ".join(conditions))

        def is_today_close_below_yesterday_close_by_3_percent():
            today_close = self.daily_data["Close"].iloc[-1]  # 오늘 종가
            yesterday_close = self.daily_data["Close"].iloc[-2]  # 어제 종가
            return today_close < yesterday_close * 0.97  # 3% 이상 하락 확인

        def is_3days_continuous_drop():
            """3일 연속 종가가 하락했는지 확인하는 함수"""
            prices = self.daily_data['Close'].iloc[-3:]
            return all(prices.iloc[i] < prices.iloc[i - 1] for i in range(1, len(prices)))

        signal = None
        if (stoch_trend and 
            macd_osc_trend and 
            price_above_d_60ma and 
            price_above_d_5ma and 
            price_above_w_5ma):
            signal = "BUY"
        elif not price_above_d_5ma: # 종가가 5일 이동평균선 아래에 있다면 매도
            signal = "SELL"
        elif is_today_close_below_yesterday_close_by_3_percent():
            signal = "SELL"
        elif is_3days_continuous_drop():
            signal = "SELL"

        return signal


    def is_daily_bullish(self) -> bool:
        '''
        일봉 이동평균선 정배열 체크
        Returns:
            bool: 최근 days 동안 일봉 5일 이동평균선이 정배열이고 이격도가 dev 이내인 경우 True
        '''
        return self._is_daily_bullish_alignment(days=3, dev=5)


    def is_weekly_bullish(self) -> bool:
        '''
        주봉 이평선 정배열 체크
        Returns:
            bool: 최근 weeks주 동안 주봉 이동평균선이 정배열이고, 이격도가 dev% 이내인 경우 True
        '''
        return self._is_weekly_bullish_alignment(weeks=3, dev=5)



    def is_today_close_over_60ma(self) -> bool:
        '''
        오늘 종가가 주봉 60일 이동평균선 보다 상승했는지 체크
        Returns:
            bool: 오늘 종가가 주봉 60일 이동평균선보다 높고, 지난 주 종가가 주봉 60일 이동평균선보다 낮으면 True
        '''
        return self._is_today_close_over_60ma()   

    ##########################################################
    # internal methods
    ##########################################################

    def _check_kospi_above_5ma(self) -> bool:
        """
        KOSPI 지수의 오늘 값이 5일 이동평균선보다 위에 있는지 확인하는 함수
        Returns:
            bool: KOSPI 지수가 5일 이동평균선보다 높으면 True, 아니면 False
        """
        close = self.kospi_data["Close"].iloc[-1]  # 오늘 KOSPI 종가
        daily_5ma = self.kospi_data["Close"].rolling(window=5).mean().iloc[-1]  # KOSPI 5일 이동평균
        return close > daily_5ma
    

    def _cal_stochastic_slow(self, P, K, D) -> pd.DataFrame:
        """
        스토캐스틱 슬로우 지표를 계산하는 함수
            stoch_slow["Stoch_Signal"]: "BUY" or "SELL"
            stoch_slow["Stoch_Status"]: "OVERBOUGHT" or "OVERSOLD"
        Args:
            P: Fast %K 계산을 위한 기간
            K: Slow %K 계산을 위한 이동평균 기간
            D: Slow %D 계산을 위한 이동평균 기간
        Returns:
            Stoch_K, Stoch_D, Stoch_Signal, Stoch_Status 컬럼이 추가된 DataFrame
        """

        # 1. Fast %K 계산 (기간 15일)
        high_15 = self.daily_data["High"].rolling(window=P).max()
        low_15 = self.daily_data["Low"].rolling(window=P).min()
        fast_k = ((self.daily_data["Close"] - low_15) / (high_15 - low_15)) * 100

        # 2. Slow %K 계산 (Fast %K의 5일 이동평균)
        self.daily_data["Stoch_K"] = fast_k.rolling(window=K).mean()

        # 3. Slow %D 계산 (Slow %K의 3일 이동평균)
        self.daily_data.loc[:, "Stoch_D"] = self.daily_data["Stoch_K"].rolling(window=D).mean()

        # 4. 매수/매도 신호 생성
        self.daily_data["Stoch_Signal"] = None
        for i in range(1, len(self.daily_data)):
            if (self.daily_data["Stoch_K"].iloc[i-1] < self.daily_data["Stoch_D"].iloc[i-1]) and \
               (self.daily_data["Stoch_K"].iloc[i] > self.daily_data["Stoch_D"].iloc[i]):
                self.daily_data.loc[self.daily_data.index[i], "Stoch_Signal"] = "BUY"
            elif (self.daily_data["Stoch_K"].iloc[i-1] > self.daily_data["Stoch_D"].iloc[i-1]) and \
                 (self.daily_data["Stoch_K"].iloc[i] < self.daily_data["Stoch_D"].iloc[i]):
                self.daily_data.loc[self.daily_data.index[i], "Stoch_Signal"] = "SELL"

        # 과매수/과매도 구간 체크
        self.daily_data["Stoch_Status"] = "NEUTRAL"
        self.daily_data.loc[self.daily_data["Stoch_K"] >= 80, "Stoch_Status"] = "OVERBOUGHT"
        self.daily_data.loc[self.daily_data["Stoch_K"] <= 20, "Stoch_Status"] = "OVERSOLD"
        
        return self.daily_data


    def _cal_macd_oscillator(self, short_span = 10, long_span = 20, signal_span = 9) -> pd.Series:
        """
        MACD 오실레이터를 계산하는 함수
        - MACD Line = short_span일 EMA - long_span일 EMA
        - Signal Line = MACD Line의 signal_span일 EMA
        - MACD Oscillator = MACD Line - Signal Line
        """
        # MACD Line 계산
        exp1 = self.daily_data['Close'].ewm(span=short_span, adjust=False).mean()
        exp2 = self.daily_data['Close'].ewm(span=long_span, adjust=False).mean()
        macd = exp1 - exp2
        
        # Signal Line 계산
        macd_signal = macd.ewm(span=signal_span, adjust=False).mean()
        
        # MACD Oscillator(히스토그램) 계산
        macd_oscillator = macd - macd_signal
        return macd_oscillator

    
    def _is_daily_bullish_alignment(self, days=3, dev=5) -> bool:
        '''
        일봉 이동평균선 정배열 체크
        Args:
            dev: 이격도 퍼센트
        Returns:
            bool: 정배열이면 True, 아니면 False
        '''
        # 일봉 이동평균선 계산
        self.daily_data["D_5_MA"] = self.daily_data["Close"].rolling(window=5).mean()
        self.daily_data["D_10_MA"] = self.daily_data["Close"].rolling(window=10).mean()
        self.daily_data["D_20_MA"] = self.daily_data["Close"].rolling(window=20).mean()
        self.daily_data["D_60_MA"] = self.daily_data["Close"].rolling(window=60).mean()

        # 이격도 계산 함수
        def cal_deviation(close, ma):
            return abs((close - ma) / ma) * 100

        # 일봉 이동평균선 이격도 계산
        self.daily_data["D_5_MA_dev"] = cal_deviation(self.daily_data["Close"], self.daily_data["D_5_MA"])
        self.daily_data["D_10_MA_dev"] = cal_deviation(self.daily_data["D_5_MA"], self.daily_data["D_10_MA"])
        self.daily_data["D_20_MA_dev"] = cal_deviation(self.daily_data["D_10_MA"], self.daily_data["D_20_MA"])
        self.daily_data["D_60_MA_dev"] = cal_deviation(self.daily_data["D_20_MA"], self.daily_data["D_60_MA"])

        # 최근 3일간의 데이터를 확인
        recent_data = self.daily_data.dropna().iloc[-days:]

        # 데이터가 days 이상 있는지 확인
        if len(recent_data) < days:
            return False

        # 모든 이동평균선의 이격도 확인
        def is_within_deviation(row, dev):
            return (
                row["D_5_MA_dev"] <= dev
                and row["D_10_MA_dev"] <= dev
                and row["D_20_MA_dev"] <= dev
                and row["D_60_MA_dev"] <= dev
            )

        # 정배열 상태 확인 함수
        def is_bullish_alignment(row):
            return (
                row["Close"]
                > row["D_5_MA"]
                > row["D_10_MA"]
                > row["D_20_MA"]
                > row["D_60_MA"]
            )

        # 지난 3일과 오늘이 모두 정배열인지와 이격도 확인
        daily_deviation = all(is_within_deviation(recent_data.iloc[i], dev) for i in range(0, days))
        bullish_alignment = all(is_bullish_alignment(recent_data.iloc[i]) for i in range(0, days))
        return daily_deviation and bullish_alignment

    
    def _is_weekly_bullish_alignment(self, weeks=3, dev=5) -> bool:
        '''
        주봉 이평선 정배열 체크
        Args:
            dev: 이격도 퍼센트
        Returns:
            bool: 최근 weeks주 동안 이평선이 정배열이고, 이격도가 dev% 이내인 경우 True
        '''
        # 최근 weeks주 동안의 데이터를 확인
        recent_data = self.weekly_data.dropna().iloc[-weeks:]
        if len(recent_data) < weeks:
            return False

        # 이격도 계산 함수
        def cal_deviation(close, ma):
            return abs((close - ma) / ma) * 100

        # 정배열 및 이격도 확인 함수
        def is_valid_alignment(row):
            # 정배열 확인
            basic_alignment = (row["W_60_MA"] < row["W_20_MA"] < row["W_10_MA"] < row["W_5_MA"] < row["Close"])
            # 이격도 확인
            deviations = [
                cal_deviation(row["Close"], row["W_5_MA"]),
                cal_deviation(row["W_5_MA"], row["W_10_MA"]),
                cal_deviation(row["W_10_MA"], row["W_20_MA"]),
                cal_deviation(row["W_20_MA"], row["W_60_MA"])
            ]
            return basic_alignment and all(deviation <= dev for deviation in deviations)

        # 최근 weeks주 동안 모두 조건을 만족하는지 확인
        return all(is_valid_alignment(recent_data.iloc[i]) for i in range(len(recent_data)))


    def _is_last_close_above_weekly_60ma(self) -> bool:
        '''
        마지막날 종가가 60주 이동평균선 보다 상승했는지 체크
        Returns:
            bool: 오늘 종가가 60주 이동평균선보다 높은면 True
        '''
        last_week = self.weekly_data.iloc[-1]
        return last_week["Close"] > last_week["W_60_MA"]


    def _is_last_close_below_daily_5ma(self) -> bool:
        """
        마지막날 종가가 5일 이동평균선보다 아래에 있는지 확인하는 함수
        Returns:
            bool: 종가가 5일 이동평균선보다 2% 낮으면 True, 아니면 False
        """
        close_last_day = self.daily_data["Close"].iloc[-1]
        daily_5ma = self.daily_data["Close"].rolling(window=5).mean().iloc[-1]  # 5일 이동평균
        return close_last_day < daily_5ma * 0.98  # 2% 더 낮은지 확인


    def _is_last_close_above_daily_5ma(self) -> bool:
        """
        마지막날 종가가 5일 이동평균선보다 위에 있는지 확인하는 함수
        Returns:
            bool: 종가가 5일 이동평균선보다 높으면 True, 아니면 False
        """
        close_last_day = self.daily_data["Close"].iloc[-1]
        daily_5ma = self.daily_data["Close"].rolling(window=5).mean().iloc[-1]  # 5일 이동평균
        return close_last_day > daily_5ma
    

    def _is_last_close_above_daily_60ma(self) -> bool:
        '''
        마지막날 종가가 60일 이동평균선 보다 상승했는지 체크
        Returns:
            bool: 종가가 60일 이동평균선보다 높으면 True
        '''
        close_last_day = self.daily_data["Close"].iloc[-1]  # 종가
        daily_60ma = self.daily_data["Close"].rolling(window=60).mean().iloc[-1]  # 60일 이동평균
        return close_last_day > daily_60ma

    def _is_last_close_above_weekly_5ma(self) -> bool:
        """
        마지막날 종가가 5주 이동평균선보다 위에 있는지 확인하는 함수
        Returns:
            bool: 종가가 5주 이동평균선보다 높으면 True, 아니면 False
        """
        close_last_day = self.weekly_data["Close"].iloc[-1]  # 마지막 주 종가
        weekly_5ma = self.weekly_data["Close"].rolling(window=5).mean().iloc[-1]  # 5주 이동평균
        return close_last_day > weekly_5ma

    
    def _create_weekly_data(self) -> pd.DataFrame:
        ''' 
        일봉 데이터를 주봉 데이터로 변환하는 함수
        Returns:
            DataFrame: 주봉 데이터
        '''
        self.daily_data["Week"] = self.daily_data.index.to_period("W")
        weekly_data = self.daily_data.resample("W").agg(
            {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
        # 60주 이동평균선 계산하기
        weekly_data["W_5_MA"] = weekly_data["Close"].rolling(window=5).mean()
        weekly_data["W_10_MA"] = weekly_data["Close"].rolling(window=10).mean()
        weekly_data["W_20_MA"] = weekly_data["Close"].rolling(window=20).mean()
        weekly_data["W_60_MA"] = weekly_data["Close"].rolling(window=60).mean()
        return weekly_data

