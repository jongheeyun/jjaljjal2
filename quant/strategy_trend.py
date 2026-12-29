import pandas as pd
import numpy as np
import yfinance as yf
import inspect
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from time import sleep

from quant.strategy_executor import BaseStrategy
from quant.quant_strategy import QuantStrategy

class StrategyTrend(BaseStrategy):
    def __init__(self, name: str, config: dict, ls_openapi, screener, logger):
        super().__init__(name, config, ls_openapi, screener, logger)
        # 종목당 총 투자한도액 (기본값 200만원)
        self.amount_per_stock = config.get('amount_per_stock', 2000000)
        self.max_num_buy_stocks = config.get('max_num_buy_stocks', 15)
        self.logger.info(f"StrategyTrend 초기화 완료: 종목당 최대 투자금 {self.amount_per_stock:,}원, 최대 보유 {self.max_num_buy_stocks}종목")

    def _get_kospi_weekly_trend(self) -> tuple:
        """
        KOSPI 종합지수(^KS11) 데이터를 받아와 5주 이동평균선(w_5_ma) 대비 현재 가격 위치를 판정합니다.
        Returns:
            tuple: (is_above_5ma (bool), current_index (float), w_5_ma (float))
        """
        func_name = inspect.currentframe().f_code.co_name
        end_date_dt = datetime.now()
        start_date_dt = end_date_dt - timedelta(days=100)  # 최근 100일 다운로드

        try:
            index_df = yf.download("^KS11", 
                                   start=start_date_dt.strftime("%Y-%m-%d"), 
                                   end=(end_date_dt + timedelta(days=1)).strftime("%Y-%m-%d"), 
                                   progress=False)
            if index_df.empty:
                self.logger.warning(f"[{func_name}] KOSPI 지수 데이터를 가져올 수 없습니다.")
                return False, 1.0, 1.0

            if isinstance(index_df.columns, pd.MultiIndex):
                index_df.columns = index_df.columns.get_level_values(0)
            index_df.index = pd.to_datetime(index_df.index).tz_localize(None)

            # 일봉 데이터를 주봉 데이터로 변환 (resample)
            weekly_index = index_df.resample("W").agg({
                "Open": "first",
                "High": "max",
                "Low": "min",
                "Close": "last",
                "Volume": "sum"
            })
            # 5주 이동평균선 계산
            weekly_index["w_5_ma"] = weekly_index["Close"].rolling(window=5).mean()
            
            if len(weekly_index) < 5 or pd.isna(weekly_index["w_5_ma"].iloc[-1]):
                self.logger.warning(f"[{func_name}] KOSPI 주봉 5MA 계산을 위한 데이터가 부족합니다.")
                return False, 1.0, 1.0

            curr_close = float(index_df["Close"].iloc[-1])
            w_5_ma_val = float(weekly_index["w_5_ma"].iloc[-1])
            is_above = curr_close > w_5_ma_val

            return is_above, curr_close, w_5_ma_val
        except Exception as e:
            self.logger.error(f"[{func_name}] KOSPI 지수 분석 중 에러 발생: {e}")
            return False, 1.0, 1.0

    async def execute_buy_monitoring(self, stock_df: pd.DataFrame, update_ticker_func, print_func):
        """
        장중 실시간 매수 조건 스크리닝을 실행하고, 조건 만족 시 텔레그램으로 알림 및 투자 가이드를 전송합니다.
        """
        func_name = inspect.currentframe().f_code.co_name
        await print_func(f"🟢 [{self.name}] 장중 매수 조건 실시간 스크리닝을 진행합니다...")

        # 1. KOSPI 지수 5주 이평선 정보 조회
        is_above_5ma, kospi_curr, kospi_5ma = self._get_kospi_weekly_trend()
        
        # 지수 상태에 따른 유닛 투자 금액 계산
        # 전체 투자금의 3분할 기준 (1유닛 = 1/3)
        unit_amount = self.amount_per_stock / 3
        if is_above_5ma:
            recommended_units = 2
            recommended_amount = unit_amount * 2
            market_trend_msg = f"📈 KOSPI 지수가 5주 이평선 위에 위치하여 강세 흐름입니다. (KOSPI: {kospi_curr:,.2f} / 5주선: {kospi_5ma:,.2f})"
        else:
            recommended_units = 1
            recommended_amount = unit_amount
            market_trend_msg = f"📉 KOSPI 지수가 5주 이평선 아래에 위치하여 약세 흐름입니다. (KOSPI: {kospi_curr:,.2f} / 5주선: {kospi_5ma:,.2f})"

        # 2. 코스피 200 종목 가져오기
        tickers = self.screener.get_kospi200_tickers()
        if not tickers:
            await print_func(f"⚠️ [{func_name}] KOSPI200 종목 리스트를 읽을 수 없습니다.")
            return

        # 3. KOSPI Index (^KS11) 60영업일 전 대비 수익률 계산 (RS 3M 계산용)
        end_date_dt = datetime.now()
        start_date_dt = end_date_dt - timedelta(days=200)
        try:
            kospi_history = yf.download("^KS11", 
                                        start=start_date_dt.strftime("%Y-%m-%d"), 
                                        end=(end_date_dt + timedelta(days=1)).strftime("%Y-%m-%d"), 
                                        progress=False)
            if isinstance(kospi_history.columns, pd.MultiIndex):
                kospi_history.columns = kospi_history.columns.get_level_values(0)
            kospi_history.index = pd.to_datetime(kospi_history.index).tz_localize(None)
            
            if len(kospi_history) >= 61:
                idx_curr = float(kospi_history['Close'].iloc[-1])
                idx_past = float(kospi_history['Close'].iloc[-61])
                index_perf = idx_curr / idx_past
            else:
                index_perf = 1.0
        except Exception as e:
            self.logger.error(f"[{func_name}] RS 계산을 위한 KOSPI 다운로드 실패: {e}")
            index_perf = 1.0

        # 4. 실시간으로 각 종목 조건 스크리닝 실행
        grouped = stock_df.groupby('ticker')
        total_tickers = len(tickers)

        for idx, (ticker, name) in enumerate(tickers, 1):
            # API 제한 방지 대기 (1초 대기)
            sleep(1.0)
            
            # 실시간 시세 수집
            quote = self.ls_openapi.get_current_stock_data(ticker)
            if not quote or 'price' not in quote or 'volume' not in quote:
                continue

            # 해당 종목 과거 데이터 가져오기
            if ticker not in grouped.groups:
                continue

            history = grouped.get_group(ticker).sort_index().copy()
            if len(history) < 60:
                continue

            today_str = datetime.now().strftime("%Y%m%d")
            
            # 실시간 시세 데이터 병합
            if today_str in history.index.strftime("%Y%m%d"):
                df_ticker = history
            else:
                try:
                    new_row = pd.DataFrame([{
                        'ticker': ticker,
                        'name': name,
                        'close': float(quote['price']),
                        'open': float(quote['open']),
                        'high': float(quote['high']),
                        'low': float(quote['low']),
                        'volume': int(quote['volume']),
                        'diff_volume': 0.0,
                        'value': int(quote['value']),
                        'diff': float(quote['diff']),
                        'market_cap': 0,
                        'foreign_investor_volume': 0,
                        'institution_volume': 0,
                        'individual_volume': 0,
                        'sign': quote['sign']
                    }], index=[pd.to_datetime(today_str, format='%Y%m%d')])
                    df_ticker = pd.concat([history, new_row])
                except Exception as e:
                    continue

            curr_price = df_ticker.iloc[-1]['close']
            curr_volume = df_ticker.iloc[-1]['volume']
            
            # 1. 거래량 조건 (최근 5일평균 대비 150% 이상 증가 - 2.5배 이상)
            avg_volume_5d = df_ticker.iloc[-6:-1]['volume'].mean()
            if pd.isna(avg_volume_5d) or avg_volume_5d == 0 or curr_volume < avg_volume_5d * 2.5:
                continue

            # 2. 최근 3개월 지수대비 상승률 상회 (RS 3M > 100)
            if len(df_ticker) >= 61:
                stock_curr = df_ticker['close'].iloc[-1]
                stock_past = df_ticker['close'].iloc[-61]
                stock_perf = float(stock_curr / stock_past)
                rs_3m = (stock_perf / index_perf) * 100.0
            else:
                rs_3m = 100.0

            if rs_3m <= 100.0:
                continue

            # 3. 52주 최고가 또는 20일 최고가 돌파 확인
            is_breakout_52w = False
            is_breakout_20d = False

            if len(df_ticker) >= 250:
                max_52w = df_ticker['close'].iloc[-251:-1].max()
                if curr_price >= max_52w:
                    is_breakout_52w = True

            if len(df_ticker) >= 20:
                max_20d = df_ticker['close'].iloc[-21:-1].max()
                if curr_price >= max_20d:
                    is_breakout_20d = True

            if not (is_breakout_52w or is_breakout_20d):
                continue

            # 모든 조건 충족! 매수 후보 알림 텔레그램 전송
            breakout_reason = []
            if is_breakout_52w: breakout_reason.append("52주 신고가 돌파")
            if is_breakout_20d: breakout_reason.append("최근 20거래일 최고가 돌파")
            
            vol_increase_pct = ((curr_volume / avg_volume_5d) - 1.0) * 100.0
            naver_url = f"https://stockeasy.intellio.kr/stock-analysis/stock-info/{ticker}"

            msg = (
                f"🔔 [트렌드 추종 전략 매수 후보 포착!]\n\n"
                f"• 종목명: {name} ({ticker}) - 스탁이지: {naver_url}\n"
                f"• 현재가: {curr_price:,.0f}원\n"
                f"• 거래량 증가율: +{vol_increase_pct:.1f}% (오늘: {curr_volume:,.0f}주 / 5일평균: {avg_volume_5d:,.0f}주)\n"
                f"• 상대강도 (3M RS): {rs_3m:.2f} (시장 대비 우위)\n"
                f"• 돌파 사유: {', '.join(breakout_reason)}\n\n"
                f"💡 [자금 관리 투자 추천 가이드]\n"
                f"• {market_trend_msg}\n"
                f"• 추천 진입 유닛: {recommended_units} 유닛\n"
                f"• 추천 매수 금액: {recommended_amount:,.0f}원 (전체 한도액 {self.amount_per_stock:,}원의 {recommended_units}/3)"
            )
            await print_func(msg)
            self.logger.info(f"[{func_name}] 매수 포착 알림 전송 완료: {name}({ticker})")

        await print_func(f"✅ [{self.name}] 장중 매수 조건 실시간 스크리닝 완료!")

    async def execute_sell_monitoring(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func):
        """
        보유 종목들을 대상으로 장중 실시간 매도 모니터링을 실행합니다.
        7% 손실 시 시장가 즉시 자동 매도를 수행하며, 추세 이탈 등 매도 조건 발생 시 알림을 전송합니다.
        """
        func_name = inspect.currentframe().f_code.co_name
        if not holdings:
            return

        await print_func(f"🔴 [{self.name}] 보유 종목에 대한 매도 모니터링을 진행합니다...")

        for ticker, details in list(holdings.items()):
            sleep(0.5)
            name = details['name']
            quantity = int(details['quantity'])  # 보유 수량

            # 1. 실시간 주가 정보 조회
            quote = self.ls_openapi.get_current_stock_data(ticker)
            if not quote or 'price' not in quote:
                continue
            
            try:
                buy_price = Decimal(str(details.get('price')))
                current = Decimal(str(quote['price']))
            except InvalidOperation:
                self.logger.warning(f"[{func_name}] {ticker} 매입가 또는 현재가를 읽을 수 없습니다.")
                continue
            if not (buy_price.is_finite() and current.is_finite() and buy_price > 0 and current > 0):
                self.logger.warning(f"[{func_name}] {ticker} 매입가 또는 현재가가 유효하지 않아 건너뜁니다.")
                continue

            # 현재 수익률 계산
            profit_rate = (current - buy_price) * 100 / buy_price

            # 손실률 표시값을 쓰지 않고 매입가의 93% 이하인지 십진수로 비교한다.
            if current <= buy_price * Decimal("0.93"):
                await print_func(f"🚨🚨 [{self.name}] {name}({ticker}) 손실률 {profit_rate:.1f}%로 즉시 손절 조건 도달!")
                sell_result = self._execute_sell_order(ticker, holdings, func_name)
                if sell_result is not None:
                    profit_amount, final_profit_rate = sell_result
                    msg = (
                        f"🚨 [트렌드 추종 전략 즉시 손절 완료]\n\n"
                        f"• 종목명: {name} ({ticker})\n"
                        f"• 최종 수익금: {profit_amount:,.0f}원\n"
                        f"• 최종 수익률: {final_profit_rate:.1f}%\n"
                        f"• 보유 수량: {quantity}주 전량 시장가 매도 완료"
                    )
                    await print_func(msg)
                else:
                    await print_func(f"❌ [즉시 손절 에러] {name}({ticker}) 즉시 손절 매도 주문 전송 실패!")
                continue

            # 3. [알림 매도 조건] 기술적 매도 조건 분석
            curr_price = float(current)
            prev_close = float(quote['prev_close']) if 'prev_close' in quote else curr_price
            ticker_daily_data = stock_df[stock_df['ticker'] == ticker].copy()
            ticker_daily_data = update_ticker_func(ticker, name, ticker_daily_data)
            if ticker_daily_data is None or len(ticker_daily_data) < 300:
                continue

            # QuantStrategy 기술적 지표 인스턴스 생성
            quant = QuantStrategy(ticker, name, ticker_daily_data)
            
            # 주봉 데이터 생성 및 5주선 계산
            weekly_df = quant.weekly_data
            if weekly_df.empty or "w_5_ma" not in weekly_df.columns:
                continue
            w_5_ma = weekly_df["w_5_ma"].iloc[-1]

            # 20일 이동평균선 계산
            d_20_ma = ticker_daily_data["close"].rolling(window=20).mean().iloc[-1]

            # 주봉 Stochastic Slow 매도 신호 구하기
            stoch_weekly = quant._cal_stochastic_slow(20, 5, 3, weekly_df)
            has_stoch_sell = False
            if not stoch_weekly.empty and "Stoch_Signal" in stoch_weekly.columns:
                has_stoch_sell = stoch_weekly["Stoch_Signal"].iloc[-1] == "SELL"

            # 개별 알림 매도 사유 체크
            sell_reasons = []
            if curr_price < w_5_ma:
                sell_reasons.append(f"현재가({curr_price:,.0f}원)가 5주 이동평균선({w_5_ma:,.0f}원)을 하회")
            if curr_price < d_20_ma:
                sell_reasons.append(f"현재가({curr_price:,.0f}원)가 20일 이동평균선({d_20_ma:,.0f}원)을 하회")
            if has_stoch_sell:
                sell_reasons.append("주봉 Stochastic Slow 매도 신호 발생")
            if curr_price <= prev_close * 0.90:
                sell_reasons.append(f"현재가가 전일 대비 10% 이상 급락 (전일종가: {prev_close:,.0f}원)")

            # 매도 권장 신호 중 하나라도 발견되면 텔레그램 경고 알림 전송
            if sell_reasons:
                reasons_str = "\n".join([f"  - ⚠️ {reason}" for reason in sell_reasons])
                naver_url = f"https://stockeasy.intellio.kr/stock-analysis/stock-info/{ticker}"
                msg = (
                    f"⚠️ [트렌드 추종 전략 매도 권장 알림]\n\n"
                    f"• 종목명: {name} ({ticker}) - 스탁이지: {naver_url}\n"
                    f"• 현재가: {curr_price:,.0f}원 (매입가: {buy_price:,.0f}원 / 수익률: {profit_rate:.1f}%)\n"
                    f"• 매도 조건 발생 사유:\n{reasons_str}\n\n"
                    f"💡 본 알림은 투자 가이드이며, 7% 손절 라인 이외의 사유에 대해서는 자동으로 주문이 나가지 않았습니다. 직접 검토 후 대응을 결정해 주시기 바랍니다."
                )
                await print_func(msg)
                self.logger.info(f"[{func_name}] 매도 권장 알림 전송 완료: {name}({ticker})")

        await print_func(f"✅ [{self.name}] 보유 종목 매도 모니터링 완료!")

    # 백테스팅 규격 준수를 위한 빈 메서드 구현
    def execute_sell(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> tuple:
        return 0, 0, 0

    def execute_buy(self, holdings: dict, stock_df: pd.DataFrame, update_ticker_func, print_func) -> int:
        return 0

    def generate_buy_candidates_report(self, stock_df: pd.DataFrame, update_ticker_func) -> str:
        """
        장중 실시간 매수 조건 스크리닝을 실행하고, 조건 만족 종목들을 모아 HTML 보고서를 생성합니다.
        """
        import os
        func_name = inspect.currentframe().f_code.co_name
        self.logger.info(f"[{func_name}] 매수 후보군 보고서 생성 시작")

        # 1. KOSPI 지수 5주 이평선 정보 조회
        is_above_5ma, kospi_curr, kospi_5ma = self._get_kospi_weekly_trend()
        
        # 지수 상태에 따른 추천 가이드 메시지 작성
        unit_amount = self.amount_per_stock / 3
        if is_above_5ma:
            recommended_units = 2
            recommended_amount = unit_amount * 2
            market_trend_msg = f"📈 KOSPI 지수가 5주 이평선 위에 위치하여 강세 흐름입니다. (KOSPI: {kospi_curr:,.2f} / 5주선: {kospi_5ma:,.2f})"
        else:
            recommended_units = 1
            recommended_amount = unit_amount
            market_trend_msg = f"📉 KOSPI 지수가 5주 이평선 아래에 위치하여 약세 흐름입니다. (KOSPI: {kospi_curr:,.2f} / 5주선: {kospi_5ma:,.2f})"

        # 2. 코스피 200 종목 가져오기
        tickers = self.screener.get_kospi200_tickers()
        if not tickers:
            self.logger.warning(f"[{func_name}] KOSPI200 종목 리스트를 읽을 수 없습니다.")
            return ""

        # 3. KOSPI Index (^KS11) 60영업일 전 대비 수익률 계산 (RS 3M 계산용)
        end_date_dt = datetime.now()
        start_date_dt = end_date_dt - timedelta(days=200)
        try:
            kospi_history = yf.download("^KS11", 
                                        start=start_date_dt.strftime("%Y-%m-%d"), 
                                        end=(end_date_dt + timedelta(days=1)).strftime("%Y-%m-%d"), 
                                        progress=False)
            if isinstance(kospi_history.columns, pd.MultiIndex):
                kospi_history.columns = kospi_history.columns.get_level_values(0)
            kospi_history.index = pd.to_datetime(kospi_history.index).tz_localize(None)
            
            if len(kospi_history) >= 61:
                idx_curr = float(kospi_history['Close'].iloc[-1])
                idx_past = float(kospi_history['Close'].iloc[-61])
                index_perf = idx_curr / idx_past
            else:
                index_perf = 1.0
        except Exception as e:
            self.logger.error(f"[{func_name}] RS 계산을 위한 KOSPI 다운로드 실패: {e}")
            index_perf = 1.0

        # 4. 실시간으로 각 종목 조건 스크리닝 실행
        grouped = stock_df.groupby('ticker')
        candidates = []

        for idx, (ticker, name) in enumerate(tickers, 1):
            # API 제한 방지 대기 (1초 대기)
            sleep(1.0)
            
            # 실시간 시세 수집
            quote = self.ls_openapi.get_current_stock_data(ticker)
            if not quote or 'price' not in quote or 'volume' not in quote:
                continue

            # 해당 종목 과거 데이터 가져오기
            if ticker not in grouped.groups:
                continue

            history = grouped.get_group(ticker).sort_index().copy()
            if len(history) < 60:
                continue

            today_str = datetime.now().strftime("%Y%m%d")
            
            # 실시간 시세 데이터 병합
            if today_str in history.index.strftime("%Y%m%d"):
                df_ticker = history
            else:
                try:
                    new_row = pd.DataFrame([{
                        'ticker': ticker,
                        'name': name,
                        'close': float(quote['price']),
                        'open': float(quote['open']),
                        'high': float(quote['high']),
                        'low': float(quote['low']),
                        'volume': int(quote['volume']),
                        'diff_volume': 0.0,
                        'value': int(quote['value']),
                        'diff': float(quote['diff']),
                        'market_cap': 0,
                        'foreign_investor_volume': 0,
                        'institution_volume': 0,
                        'individual_volume': 0,
                        'sign': quote['sign']
                    }], index=[pd.to_datetime(today_str, format='%Y%m%d')])
                    df_ticker = pd.concat([history, new_row])
                except Exception as e:
                    continue

            curr_price = df_ticker.iloc[-1]['close']
            curr_volume = df_ticker.iloc[-1]['volume']
            
            # 1. 거래량 조건 (최근 5일평균 대비 150% 이상 증가 - 2.5배 이상)
            avg_volume_5d = df_ticker.iloc[-6:-1]['volume'].mean()
            if pd.isna(avg_volume_5d) or avg_volume_5d == 0 or curr_volume < avg_volume_5d * 2.5:
                continue

            # 2. 최근 3개월 지수대비 상승률 상회 (RS 3M > 100)
            if len(df_ticker) >= 61:
                stock_curr = df_ticker['close'].iloc[-1]
                stock_past = df_ticker['close'].iloc[-61]
                stock_perf = float(stock_curr / stock_past)
                rs_3m = (stock_perf / index_perf) * 100.0
            else:
                rs_3m = 100.0

            if rs_3m <= 100.0:
                continue

            # 3. 52주 최고가 또는 20일 최고가 돌파 확인
            is_breakout_52w = False
            is_breakout_20d = False

            if len(df_ticker) >= 250:
                max_52w = df_ticker['close'].iloc[-251:-1].max()
                if curr_price >= max_52w:
                    is_breakout_52w = True

            if len(df_ticker) >= 20:
                max_20d = df_ticker['close'].iloc[-21:-1].max()
                if curr_price >= max_20d:
                    is_breakout_20d = True

            if not (is_breakout_52w or is_breakout_20d):
                continue

            # 모든 조건 충족! 매수 후보 저장
            breakout_reasons = []
            if is_breakout_52w:
                breakout_reasons.append("52주 신고가 돌파")
            if is_breakout_20d:
                breakout_reasons.append("20일 최고가 돌파")
            
            vol_increase_pct = ((curr_volume / avg_volume_5d) - 1.0) * 100.0
            naver_url = f"https://stockeasy.intellio.kr/stock-analysis/stock-info/{ticker}"

            candidates.append({
                'ticker': ticker,
                'name': name,
                'price': curr_price,
                'volume': curr_volume,
                'avg_volume_5d': avg_volume_5d,
                'vol_increase_pct': vol_increase_pct,
                'rs_3m': rs_3m,
                'reasons': ", ".join(breakout_reasons),
                'url': naver_url
            })

        # 5. HTML 보고서 생성
        html_content = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Trend-Following Strategy #1 - Buy Candidates</title>
    <style>
        body {{
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background-color: #f4f6f8;
            color: #2d3748;
            margin: 0;
            padding: 24px;
        }}
        .container {{
            max-width: 1000px;
            margin: 0 auto;
            background: #ffffff;
            padding: 32px;
            border-radius: 12px;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.05);
        }}
        h1 {{
            color: #1b4332;
            font-size: 22px;
            font-weight: 700;
            margin-top: 0;
            margin-bottom: 6px;
            text-align: center;
        }}
        .timestamp {{
            text-align: center;
            color: #52b788;
            font-size: 13px;
            margin-bottom: 20px;
            font-weight: 500;
        }}
        .market-info {{
            background-color: #e8f5e9;
            border-left: 4px solid #2e7d32;
            padding: 16px;
            border-radius: 8px;
            margin-bottom: 24px;
            font-size: 14px;
            color: #1b5e20;
            line-height: 1.6;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            margin-top: 16px;
        }}
        th {{
            background-color: #2d6a4f;
            color: #ffffff;
            font-weight: 600;
            padding: 12px 14px;
            font-size: 13px;
            text-align: left;
        }}
        th:first-child {{
            border-top-left-radius: 6px;
        }}
        th:last-child {{
            border-top-right-radius: 6px;
        }}
        td {{
            padding: 12px 14px;
            border-bottom: 1px solid #e2e8f0;
            font-size: 13px;
        }}
        tr:hover {{
            background-color: #f4fbf7;
        }}
        a {{
            color: #2d6a4f;
            text-decoration: none;
            font-weight: 600;
        }}
        a:hover {{
            text-decoration: underline;
        }}
        .badge {{
            display: inline-block;
            padding: 4px 8px;
            border-radius: 4px;
            font-size: 11px;
            font-weight: 600;
            background-color: #d8f3dc;
            color: #1b4332;
        }}
        .text-right {{
            text-align: right;
        }}
        .empty-msg {{
            text-align: center;
            color: #718096;
            padding: 40px 0;
            font-style: italic;
        }}
        .guide-box {{
            margin-top: 24px;
            background-color: #f7fafc;
            border: 1px solid #e2e8f0;
            padding: 16px;
            border-radius: 8px;
            font-size: 13px;
        }}
        .guide-title {{
            font-weight: 700;
            color: #2d6a4f;
            margin-bottom: 8px;
        }}
    </style>
</head>
<body>
    <div class="container">
        <h1>📈 Trend-Following Strategy #1 후보 종목</h1>
        <div class="timestamp">Generated at: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</div>
        
        <div class="market-info">
            <strong>시장 현황 및 가이드:</strong><br>
            {market_trend_msg}
        </div>

        <table>
            <thead>
                <tr>
                    <th>종목명 (코드)</th>
                    <th class="text-right">현재가 (원)</th>
                    <th class="text-right">거래량 증가율</th>
                    <th class="text-right">오늘 거래량 (주)</th>
                    <th class="text-right">5일 평균 (주)</th>
                    <th class="text-right">상대강도 (3M RS)</th>
                    <th>돌파 사유</th>
                </tr>
            </thead>
            <tbody>
"""

        if not candidates:
            html_content += """
                <tr>
                    <td colspan="7" class="empty-msg">조건을 충족하는 트렌드 추종 매수 후보 종목이 없습니다.</td>
                </tr>
"""
        else:
            for c in candidates:
                html_content += f"""
                <tr>
                    <td><a href="{c['url']}" target="_blank">{c['name']} ({c['ticker']})</a></td>
                    <td class="text-right">{c['price']:,.0f}</td>
                    <td class="text-right" style="color: #c53030; font-weight: 600;">+{c['vol_increase_pct']:.1f}%</td>
                    <td class="text-right">{c['volume']:,.0f}</td>
                    <td class="text-right">{c['avg_volume_5d']:,.0f}</td>
                    <td class="text-right" style="color: #2f855a; font-weight: 600;">{c['rs_3m']:.2f}</td>
                    <td><span class="badge">{c['reasons']}</span></td>
                </tr>
"""

        html_content += f"""
            </tbody>
        </table>

        <div class="guide-box">
            <div class="guide-title">💡 자금 관리 투자 추천 가이드 (종목당 한도액: {self.amount_per_stock:,}원)</div>
            • 추천 진입 유닛: {recommended_units} 유닛<br>
            • 추천 매수 금액: {recommended_amount:,.0f}원 (전체 한도액의 {recommended_units}/3)
        </div>
    </div>
</body>
</html>
"""

        # Save to file
        os.makedirs("reports", exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_path = os.path.join("reports", f"trend_buy_candidates_{timestamp}.html")
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_content)
            
        self.logger.info(f"[{func_name}] 매수 후보군 보고서 생성 완료: {file_path}")
        return os.path.abspath(file_path)
