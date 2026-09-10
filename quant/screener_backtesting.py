import os
import sys
import time
from datetime import datetime, timedelta
import pandas as pd
import numpy as np
import yfinance as yf

# Project Imports
from screener.stock_screener import StockScreener
from db.stock_db import StockDB
from quant.quant_strategy import QuantStrategy

class ScreenerBacktester:
    def __init__(self, start_date: str, end_date: str, strategy_name: str, candidate_check_func_name: str):
        """
        Screener Backtesting Engine
        Args:
            start_date (str): 백테스팅 시작일 (YYYYMMDD)
            end_date (str): 백테스팅 종료일 (YYYYMMDD)
            strategy_name (str): 스크리닝 전략 이름
            candidate_check_func_name (str): QuantStrategy 클래스에서 후보를 판별할 메소드 이름
        """
        self.start_date = start_date
        self.end_date = end_date
        self.strategy_name = strategy_name
        self.candidate_check_func_name = candidate_check_func_name

    def run_backtest(self, step_days: int = 5) -> str:
        """
        백테스트 실행
        Args:
            step_days (int): 시뮬레이션 간격 (영업일 기준, 기본값: 5일마다 실행)
        Returns:
            str: 생성된 HTML 보고서 파일 경로
        """
        print(f"\n🧪 [{self.strategy_name}] 스크리너 백테스팅 시작...")
        print(f"• 시뮬레이션 기간: {self.start_date} ~ {self.end_date}")
        print(f"• 실행 주기: {step_days} 영업일 마다")
        print(f"• 기술적 체크 함수: {self.candidate_check_func_name}")

        # 1. KOSPI200 종목 리스트 수집
        screener = StockScreener()
        tickers = screener.get_kospi200_tickers()
        if not tickers:
            print("❌ KOSPI200 종목 리스트가 존재하지 않습니다.")
            return ""

        # 2. 날짜 기간 최적화 및 일괄 DB 쿼리
        # 과거 이평선/지표 분석용 165주 여유 시작일 계산
        adjusted_start_dt = datetime.strptime(self.start_date, "%Y%m%d") - timedelta(weeks=165)
        # 60 영업일(약 90일) 뒤의 미래 성과 측정을 위한 종료일 계산
        adjusted_end_dt = datetime.strptime(self.end_date, "%Y%m%d") + timedelta(days=120)
        
        start_query_str = adjusted_start_dt.strftime("%Y%m%d")
        end_query_str = adjusted_end_dt.strftime("%Y%m%d")

        print("💾 DB로부터 전체 분석 대상 종목 데이터 일괄 로딩 중...")
        ticker_codes = [t[0] for t in tickers]
        db = StockDB()
        db_data = db.get_stock_data(ticker_codes, start_query_str, end_query_str)
        df_all = db.convert_db_data_to_df(db_data)
        db.close()
        
        print(f"일괄 로드 완료 (레코드 수: {len(df_all)}개)")

        # 3. KOSPI 지수 다운로드 (3M RS 계산 및 플로팅 보조용)
        print("📈 KOSPI 지수 데이터 다운로드 중...")
        index_ticker = "^KS11"
        try:
            index_df = yf.download(index_ticker, 
                                   start=adjusted_start_dt.strftime("%Y-%m-%d"), 
                                   end=(adjusted_end_dt + timedelta(days=1)).strftime("%Y-%m-%d"), 
                                   progress=False)
            if isinstance(index_df.columns, pd.MultiIndex):
                index_df.columns = index_df.columns.get_level_values(0)
            index_df.index = pd.to_datetime(index_df.index).tz_localize(None)
        except Exception as e:
            print(f"⚠️ KOSPI 지수 로드 실패: {e}")
            index_df = pd.DataFrame()

        # 4. 시뮬레이션 일자 계산
        # start_date와 end_date 사이에 해당하는 실제 주가 데이터상의 고유 거래일 추출
        backtest_start_dt = pd.to_datetime(self.start_date, format='%Y%m%d')
        backtest_end_dt = pd.to_datetime(self.end_date, format='%Y%m%d')
        
        all_trading_dates = sorted(df_all.index.unique())
        sim_dates = [d for d in all_trading_dates if backtest_start_dt <= d <= backtest_end_dt]
        
        # 지정된 주기(step_days)에 따라 샘플링
        sim_dates = sim_dates[::step_days]
        print(f"📊 총 {len(sim_dates)}개 영업일 시뮬레이션 대상 선정 완료.")

        # 중간지점(mid-point)과 최종지점(end-point) 타겟 날짜 계산
        mid_dt = backtest_start_dt + (backtest_end_dt - backtest_start_dt) / 2
        mid_date_str = mid_dt.strftime("%Y-%m-%d")
        end_date_str = backtest_end_dt.strftime("%Y-%m-%d")
        mid_ts = pd.to_datetime(mid_date_str)
        end_ts = pd.to_datetime(end_date_str)

        # 5. 시뮬레이션 루프 실행
        grouped = df_all.groupby('ticker')
        backtest_records = []

        total_sims = len(sim_dates)
        for idx, sim_date in enumerate(sim_dates, 1):
            sim_date_str = sim_date.strftime("%Y-%m-%d")
            print(f"⌛ [{idx}/{total_sims}] 시뮬레이션 일자 분석 중: {sim_date_str}...")

            # 60 영업일 전 지수값 찾기 (RS 3M 계산용)
            if not index_df.empty and sim_date in index_df.index:
                # index_df에서 sim_date 이전 60 영업일 전 찾기
                past_idx_dates = index_df.index[index_df.index <= sim_date]
                if len(past_idx_dates) >= 61:
                    idx_curr = index_df.loc[sim_date]['Close']
                    idx_past = index_df.loc[past_idx_dates[-61]]['Close']
                    index_perf = float(idx_curr / idx_past)
                else:
                    index_perf = 1.0
            else:
                index_perf = 1.0

            candidates_on_date = []

            for ticker, name in tickers:
                if ticker not in grouped.groups:
                    continue
                
                ticker_df_full = grouped.get_group(ticker).sort_index()
                
                # look-ahead 방지: 시뮬레이션 일자(sim_date) 이전 데이터만 슬라이싱
                ticker_df_past = ticker_df_full.loc[:sim_date]
                if len(ticker_df_past) < 60:
                    continue
                
                # 오늘(sim_date) 데이터가 존재하지 않으면 분석 불가
                if sim_date not in ticker_df_past.index:
                    continue

                try:
                    # 전략 인스턴스 생성 및 주입된 기술적 조건 메소드 동적 실행
                    strategy = QuantStrategy(ticker, name, ticker_df_past)
                    check_func = getattr(strategy, self.candidate_check_func_name)
                    
                    if check_func(ticker_df_past):
                        candidates_on_date.append({
                            'ticker': ticker,
                            'name': name,
                            'history': ticker_df_full,
                            'past_df': ticker_df_past
                        })
                except Exception as e:
                    # 개별 종목 예외는 무시하고 계속 진행
                    continue

            # 해당 날짜에 검출된 종목이 없으면 패스
            if not candidates_on_date:
                continue

            # 3M RS 지표 계산 및 상위 20개 종목 추출
            rs_results = []
            for item in candidates_on_date:
                past_df = item['past_df']
                if len(past_df) >= 61:
                    stock_curr = past_df['close'].iloc[-1]
                    stock_past = past_df['close'].iloc[-61]
                    stock_perf = float(stock_curr / stock_past)
                    rs_3m = (stock_perf / index_perf) * 100.0
                else:
                    rs_3m = 100.0
                
                rs_results.append({
                    'ticker': item['ticker'],
                    'name': item['name'],
                    'history': item['history'],
                    'rs_3m': rs_3m
                })

            # RS 3M 지표가 100을 초과하는(시장을 이긴) 종목만 필터링
            rs_results = [item for item in rs_results if item['rs_3m'] > 100.0]

            # 내림차순 정렬 후 상위 20개 슬라이싱
            rs_results = sorted(rs_results, key=lambda x: x['rs_3m'], reverse=True)[:20]

            # 6. 미래 성과 추적 (중간지점 및 최종지점까지의 성과 시뮬레이션 - 손절 7% & 익절 21% 적용)
            for item in rs_results:
                ticker = item['ticker']
                name = item['name']
                history = item['history']
                rs_3m = item['rs_3m']

                # 1) 중간지점 시뮬레이션
                subseq_mid = history.loc[sim_date:mid_ts]
                ret_mid = None
                sell_date_mid = "N/A"
                P_0 = None
                if sim_date <= mid_ts and len(subseq_mid) >= 2:
                    P_0 = float(subseq_mid.iloc[0]['close'])
                    state = "ACTIVE"
                    locked_return = None
                    sim_days_mid = len(subseq_mid)
                    exit_idx = None
                    
                    for t in range(1, sim_days_mid):
                        row_t = subseq_mid.iloc[t]
                        low_t = float(row_t['low'])
                        high_t = float(row_t['high'])
                        
                        if state == "ACTIVE":
                            if high_t >= P_0 * 1.21:
                                state = "TAKE_PROFIT"
                                locked_return = 21.0
                                exit_idx = t
                                break
                            elif low_t <= P_0 * 0.93:
                                state = "STOP_LOSS"
                                locked_return = -7.0
                                exit_idx = t
                                break
                    
                    if locked_return is not None:
                        ret_mid = locked_return
                        sell_date_mid = subseq_mid.index[exit_idx].strftime("%Y-%m-%d")
                    else:
                        P_last = float(subseq_mid.iloc[-1]['close'])
                        ret_mid = min(21.0, ((P_last / P_0) - 1.0) * 100.0)
                        sell_date_mid = subseq_mid.index[-1].strftime("%Y-%m-%d")

                # 2) 최종지점 시뮬레이션
                subseq_end = history.loc[sim_date:end_ts]
                ret_end = None
                sell_date_end = "N/A"
                if len(subseq_end) >= 2:
                    P_0 = float(subseq_end.iloc[0]['close'])
                    state = "ACTIVE"
                    locked_return = None
                    sim_days_end = len(subseq_end)
                    exit_idx = None
                    
                    for t in range(1, sim_days_end):
                        row_t = subseq_end.iloc[t]
                        low_t = float(row_t['low'])
                        high_t = float(row_t['high'])
                        
                        if state == "ACTIVE":
                            if high_t >= P_0 * 1.21:
                                state = "TAKE_PROFIT"
                                locked_return = 21.0
                                exit_idx = t
                                break
                            elif low_t <= P_0 * 0.93:
                                state = "STOP_LOSS"
                                locked_return = -7.0
                                exit_idx = t
                                break
                    
                    if locked_return is not None:
                        ret_end = locked_return
                        sell_date_end = subseq_end.index[exit_idx].strftime("%Y-%m-%d")
                    else:
                        P_last = float(subseq_end.iloc[-1]['close'])
                        ret_end = min(21.0, ((P_last / P_0) - 1.0) * 100.0)
                        sell_date_end = subseq_end.index[-1].strftime("%Y-%m-%d")

                # P_0 값을 찾지 못한 예외적인 경우 방지
                if P_0 is None and len(subseq_end) >= 1:
                    P_0 = float(subseq_end.iloc[0]['close'])
                if P_0 is None:
                    continue

                backtest_records.append({
                    'date': sim_date_str,
                    'ticker': ticker,
                    'name': name,
                    'price_at_detect': P_0,
                    'rs_3m': rs_3m,
                    'ret_mid': ret_mid,
                    'sell_date_mid': sell_date_mid,
                    'ret_end': ret_end,
                    'sell_date_end': sell_date_end
                })

        print("\n✅ 백테스팅 완료! 데이터 요약 및 HTML 보고서 생성 중...")

        if not backtest_records:
            print("ℹ️ 백테스팅 기간 중 검출된 후보 종목이 전혀 없습니다.")
            return ""

        # 7. 성과 통계 분석 및 요약
        perf_df = pd.DataFrame(backtest_records)
        total_detections = len(perf_df)

        # 중간지점 통계 (ret_mid가 Not Null인 데이터 기준)
        mid_valid = perf_df['ret_mid'].dropna()
        if len(mid_valid) > 0:
            avg_mid = mid_valid.mean()
            win_mid = (mid_valid >= 21.0).mean() * 100.0
        else:
            avg_mid = 0.0
            win_mid = 0.0

        # 최종지점 통계 (ret_end가 Not Null인 데이터 기준)
        end_valid = perf_df['ret_end'].dropna()
        if len(end_valid) > 0:
            avg_end = end_valid.mean()
            win_end = (end_valid >= 21.0).mean() * 100.0
        else:
            avg_end = 0.0
            win_end = 0.0

        target_passed = (win_end > 30.0)
        target_status_str = "PASS" if target_passed else "FAIL"

        # 터미널 콘솔 성과 출력
        print("\n==========================================================================")
        print("📊 [백테스팅 최종 요약 통계]")
        print(f"• 총 검출 건수: {total_detections}건")
        print(f"• 1년 전체 최종 승률 목표 달성 여부: {target_status_str} (최종 승률: {win_end:.1f}% / 기준: 30.0%)")
        print(f"• 중간지점 ({mid_date_str}) 성과:")
        print(f"  - 평균 수익률: {avg_mid:+.2f}%  (목표도달 승률: {win_mid:.1f}%)")
        print(f"• 최종지점 ({end_date_str}) 성과:")
        print(f"  - 평균 수익률: {avg_end:+.2f}%  (목표도달 승률: {win_end:.1f}%)")
        print("==========================================================================\n")

        # 8. 프리미엄 HTML 보고서 생성
        rows_html = ""
        sorted_records = sorted(backtest_records, key=lambda x: x['date'], reverse=True)
        
        for record in sorted_records:
            date = record['date']
            ticker = record['ticker']
            name = record['name']
            price = record['price_at_detect']
            rs_3m = record['rs_3m']
            ret_mid = record['ret_mid']
            sell_date_mid = record['sell_date_mid']
            ret_end = record['ret_end']
            sell_date_end = record['sell_date_end']
            
            naver_url = f"https://stockeasy.intellio.kr/stock-analysis/stock-info/{ticker}"
            
            def fmt_return(val):
                if val is None or pd.isna(val):
                    return "<span class='val-neutral'>-</span>"
                val_str = f"{val:+.2f}%"
                if val > 0:
                    return f"<span class='val-up'>{val_str}</span>"
                elif val < 0:
                    return f"<span class='val-down'>{val_str}</span>"
                else:
                    return f"<span class='val-neutral'>{val_str}</span>"

            rows_html += f"""
            <tr>
                <td class='center'>{date}</td>
                <td><span class='ticker-code'>{ticker}</span></td>
                <td><a href='{naver_url}' target='_blank' class='stock-link'>{name}</a></td>
                <td class='num'>{price:,.0f}원</td>
                <td class='num'><span class='val-blue'>{rs_3m:.2f}</span></td>
                <td class='num'>{fmt_return(ret_mid)}</td>
                <td class='center'><span class='val-neutral'>{sell_date_mid}</span></td>
                <td class='num'>{fmt_return(ret_end)}</td>
                <td class='center'><span class='val-neutral'>{sell_date_end}</span></td>
            </tr>"""

        # Hero Dashboard 카드 조립
        target_badge_class = "PASS" if target_passed else "FAIL"
        target_badge_text = "PASS" if target_passed else "FAIL"
        target_headline_text = f"1년 최종 익절승률 목표 달성! ({win_end:.1f}% > 30.0%)" if target_passed else f"1년 최종 익절승률 목표 미달 ({win_end:.1f}% ≤ 30.0%)"
        target_desc_text = f"백테스팅 기간 전체({self.start_date} ~ {self.end_date}) 동안 +21.0% 이상 익절을 달성한 비율이 전략 채택 기준(30.0%)을 성공적으로 상회했습니다. 전략 채택 적합판정." if target_passed else f"백테스팅 기간 전체({self.start_date} ~ {self.end_date}) 동안 +21.0% 이상 익절을 달성한 비율이 전략 채택 기준(30.0%)에 미치지 못했습니다. 전략 보완 필요 판정."

        target_card_html = f"""
        <div class="target-card {target_badge_class}">
            <div class="target-badge-lg {target_badge_class}">{target_badge_text}</div>
            <div class="target-info">
                <div class="target-title">1년 최종 익절승률 검증 결과 (기준: 30.0%)</div>
                <div class="target-headline">{target_headline_text}</div>
                <div class="target-desc">{target_desc_text}</div>
            </div>
        </div>
        """

        generation_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        html_content = f"""<!DOCTYPE html>
<html lang="ko">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>[백테스트] KOSPI200 스크리너 성과 분석 보고서</title>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
    <style>
        :root {{
            --bg-color: #0f172a;
            --card-bg: rgba(30, 41, 59, 0.75);
            --border-color: rgba(255, 255, 255, 0.08);
            --text-primary: #f8fafc;
            --text-secondary: #94a3b8;
            --accent-green: #10b981;
            --accent-red: #ef4444;
            --accent-blue: #38bdf8;
            --header-bg: #1e293b;
            --row-hover: rgba(51, 65, 85, 0.5);
        }}
        
        * {{
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }}
        
        body {{
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
            background-color: var(--bg-color);
            background-image: radial-gradient(circle at top right, rgba(99, 102, 241, 0.08), transparent 450px),
                              radial-gradient(circle at bottom left, rgba(16, 185, 129, 0.05), transparent 450px);
            color: var(--text-primary);
            min-height: 100vh;
            padding: 2.5rem 1.5rem;
            line-height: 1.6;
        }}
        
        .container {{
            max-width: 1200px;
            margin: 0 auto;
            animation: fadeIn 0.6s ease-out;
        }}
        
        header {{
            margin-bottom: 2.5rem;
            text-align: center;
        }}
        
        h1 {{
            font-size: 2.25rem;
            font-weight: 700;
            letter-spacing: -0.05em;
            background: linear-gradient(to right, #60a5fa, #c084fc);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 0.75rem;
        }}
        
        .meta-info {{
            font-size: 0.9rem;
            color: var(--text-secondary);
        }}

        .summary-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
            gap: 1.5rem;
            margin-bottom: 2.5rem;
        }}

        .stat-card {{
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 16px;
            padding: 1.5rem;
            backdrop-filter: blur(12px);
            text-align: center;
            box-shadow: 0 10px 25px -10px rgba(0, 0, 0, 0.5);
        }}

        .stat-title {{
            font-size: 0.85rem;
            font-weight: 600;
            color: var(--text-secondary);
            text-transform: uppercase;
            letter-spacing: 0.05em;
            margin-bottom: 0.5rem;
        }}

        .stat-value {{
            font-size: 1.75rem;
            font-weight: 700;
            margin-bottom: 0.25rem;
        }}

        .stat-sub {{
            font-size: 0.75rem;
            color: var(--text-secondary);
        }}
        
        .card {{
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 18px;
            backdrop-filter: blur(12px);
            box-shadow: 0 15px 35px -10px rgba(0, 0, 0, 0.6);
            overflow: hidden;
            margin-bottom: 2rem;
        }}
        
        .table-responsive {{
            width: 100%;
            overflow-x: auto;
        }}
        
        table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 0.95rem;
            text-align: left;
        }}
        
        th {{
            background-color: var(--header-bg);
            color: var(--text-primary);
            font-weight: 600;
            padding: 1.1rem 1.3rem;
            text-transform: uppercase;
            font-size: 0.75rem;
            letter-spacing: 0.06em;
            border-bottom: 2px solid var(--border-color);
        }}
        
        th.num, td.num {{
            text-align: right;
        }}
        
        th.center, td.center {{
            text-align: center;
        }}
        
        td {{
            padding: 1.1rem 1.3rem;
            border-bottom: 1px solid var(--border-color);
            color: var(--text-primary);
            transition: all 0.2s ease;
        }}
        
        tr:last-child td {{
            border-bottom: none;
        }}
        
        tr {{
            transition: background-color 0.2s ease;
        }}
        
        tr:hover {{
            background-color: var(--row-hover);
        }}
        
        .stock-link {{
            color: var(--accent-blue);
            text-decoration: none;
            font-weight: 500;
        }}
        
        .stock-link:hover {{
            color: #60a5fa;
            text-decoration: underline;
        }}
        
        .ticker-code {{
            font-family: monospace;
            font-size: 0.8rem;
            background: rgba(255, 255, 255, 0.05);
            padding: 0.2rem 0.4rem;
            border-radius: 4px;
            color: var(--text-secondary);
        }}
        
        .val-up {{
            color: var(--accent-green);
            font-weight: 600;
        }}

        .val-down {{
            color: var(--accent-red);
            font-weight: 600;
        }}
        
        .val-blue {{
            color: var(--accent-blue);
            font-weight: 600;
        }}

        .val-neutral {{
            color: var(--text-secondary);
        }}
        
        @keyframes fadeIn {{
            from {{
                opacity: 0;
                transform: translateY(12px);
            }}
            to {{
                opacity: 1;
                transform: translateY(0);
            }}
        }}
        
        @media (max-width: 768px) {{
            body {{
                padding: 1.5rem 0.5rem;
            }}
            h1 {{
                font-size: 1.6rem;
            }}
            td, th {{
                padding: 0.8rem 0.6rem;
                font-size: 0.85rem;
            }}
        }}

        /* Target Dashboard Card Styles */
        .target-card {{
            background: var(--card-bg);
            border: 2px solid rgba(255, 255, 255, 0.08);
            border-radius: 20px;
            padding: 2rem;
            backdrop-filter: blur(15px);
            margin-bottom: 2.5rem;
            box-shadow: 0 20px 40px -15px rgba(0, 0, 0, 0.7);
            display: flex;
            align-items: center;
            gap: 2rem;
            position: relative;
            overflow: hidden;
            transition: all 0.3s ease;
        }}
        
        .target-card::before {{
            content: '';
            position: absolute;
            top: 0;
            left: 0;
            width: 6px;
            height: 100%;
        }}
        
        .target-card.PASS {{
            border-color: rgba(16, 185, 129, 0.3);
            box-shadow: 0 20px 40px -15px rgba(16, 185, 129, 0.15), 0 0 1px 1px rgba(16, 185, 129, 0.1) inset;
        }}
        .target-card.PASS::before {{
            background: var(--accent-green);
        }}
        
        .target-card.FAIL {{
            border-color: rgba(239, 68, 68, 0.3);
            box-shadow: 0 20px 40px -15px rgba(239, 68, 68, 0.15), 0 0 1px 1px rgba(239, 68, 68, 0.1) inset;
        }}
        .target-card.FAIL::before {{
            background: var(--accent-red);
        }}
        
        .target-badge-lg {{
            font-size: 2.5rem;
            font-weight: 800;
            padding: 1rem 2rem;
            border-radius: 14px;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            text-shadow: 0 0 10px rgba(255, 255, 255, 0.2);
            display: flex;
            align-items: center;
            justify-content: center;
            min-width: 180px;
        }}
        
        .target-badge-lg.PASS {{
            background: linear-gradient(135deg, rgba(16, 185, 129, 0.2), rgba(16, 185, 129, 0.4));
            color: #34d399;
            border: 1px solid rgba(16, 185, 129, 0.4);
            box-shadow: 0 0 20px rgba(16, 185, 129, 0.3);
        }}
        
        .target-badge-lg.FAIL {{
            background: linear-gradient(135deg, rgba(239, 68, 68, 0.2), rgba(239, 68, 68, 0.4));
            color: #f87171;
            border: 1px solid rgba(239, 68, 68, 0.4);
            box-shadow: 0 0 20px rgba(239, 68, 68, 0.3);
        }}
        
        .target-info {{
            flex-grow: 1;
        }}
        
        .target-title {{
            font-size: 0.85rem;
            font-weight: 600;
            color: var(--text-secondary);
            text-transform: uppercase;
            letter-spacing: 0.08em;
            margin-bottom: 0.4rem;
        }}
        
        .target-headline {{
            font-size: 1.6rem;
            font-weight: 700;
            color: var(--text-primary);
            margin-bottom: 0.5rem;
            line-height: 1.3;
        }}
        
        .target-desc {{
            font-size: 0.85rem;
            color: var(--text-secondary);
        }}
        
        .badge-status {{
            font-size: 0.75rem;
            font-weight: 600;
            padding: 0.25rem 0.6rem;
            border-radius: 20px;
            display: inline-block;
        }}
        
        .badge-status.PASS {{
            background: rgba(16, 185, 129, 0.15);
            color: #34d399;
            border: 1px solid rgba(16, 185, 129, 0.3);
        }}
        
        .badge-status.FAIL {{
            background: rgba(239, 68, 68, 0.15);
            color: #f87171;
            border: 1px solid rgba(239, 68, 68, 0.3);
        }}
        
        .section-title {{
            font-size: 1.25rem;
            font-weight: 600;
            color: var(--text-primary);
            margin: 2.5rem 0 1rem 0;
            display: flex;
            align-items: center;
            gap: 0.5rem;
        }}
        
        .section-title::before {{
            content: '';
            display: inline-block;
            width: 4px;
            height: 1.25rem;
            background: var(--accent-blue);
            border-radius: 2px;
        }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>[{self.strategy_name}] 스크리너 백테스트 보고서</h1>
            <div class="meta-info">시뮬레이션 범위: {self.start_date} ~ {self.end_date} | 주기: {step_days} 영업일 | 보고서 생성: {generation_time}</div>
        </header>

        {target_card_html}

        <div class="section-title">백테스팅 종합 성과 지표</div>
        <div class="summary-grid">
            <div class="stat-card">
                <div class="stat-title">총 검출 건수</div>
                <div class="stat-value" style="color: var(--accent-blue);">{total_detections}건</div>
                <div class="stat-sub">시뮬레이션 전체 검출 수</div>
            </div>
            <div class="stat-card">
                <div class="stat-title">중간지점 ({mid_date_str}) 성과</div>
                <div class="stat-value" style="color: { 'var(--accent-green)' if avg_mid >= 0 else 'var(--accent-red)' };">{avg_mid:+.2f}%</div>
                <div class="stat-sub">익절승률(21%↑): {win_mid:.1f}%</div>
            </div>
            <div class="stat-card">
                <div class="stat-title">최종지점 ({end_date_str}) 성과</div>
                <div class="stat-value" style="color: { 'var(--accent-green)' if avg_end >= 0 else 'var(--accent-red)' };">{avg_end:+.2f}%</div>
                <div class="stat-sub">익절승률(21%↑): {win_end:.1f}%</div>
            </div>
        </div>

        <div class="section-title">상세 종목 검출 내역</div>
        <div class="card">
            <div class="table-responsive">
                <table>
                    <thead>
                        <tr>
                            <th class="center" rowspan="2">매수일 (검출일)</th>
                            <th rowspan="2">종목코드</th>
                            <th rowspan="2">종목명</th>
                            <th class="num" rowspan="2">매수가</th>
                            <th class="num" rowspan="2">RS 3M 지표</th>
                            <th class="center" colspan="2">중간지점 성과 ({mid_date_str})</th>
                            <th class="center" colspan="2">최종지점 성과 ({end_date_str})</th>
                        </tr>
                        <tr>
                            <th class="num">수익률</th>
                            <th class="center">매도일</th>
                            <th class="num">수익률</th>
                            <th class="center">매도일</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows_html}
                    </tbody>
                </table>
            </div>
        </div>
    </div>
</body>
</html>
"""

        # 결과 파일 저장
        date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_name = f"backtest_screener_results_{date_str}.html"
        file_path = os.path.abspath(file_name)
        
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_content)
            
        print(f"📄 백테스트 성과 분석 HTML 보고서 저장 완료: {file_path}")
        return file_path
