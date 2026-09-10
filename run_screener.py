import os
import sys
import time
import argparse
import configparser
from datetime import datetime, timedelta
import pandas as pd
import numpy as np
import yfinance as yf

# Project Imports
from screener.stock_screener import StockScreener
from db.stock_db import StockDB
from sys_trading.ls_security_openapi import LSSecurityOpenAPI
from sys_trading.telegram_notifier import TelegramNotifier
from quant.quant_strategy import QuantStrategy

def run_screener_job(ls_openapi=None, db=None, screener=None, notifier=None):
    """
    KOSPI200 종목들을 대상으로 컵앤핸들 및 스토캐스틱 슬로우 스크리너를 실행하고
    상위 20개 종목을 3M RS 순으로 정렬하여 HTML 보고서 생성 및 텔레그램 전송을 수행합니다.
    """
    print(f"\n🚀 스크리너 잡 시작 시간: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    
    # 1. 의존성 및 객체 초기화 (인자로 전달되지 않은 경우 신규 생성)
    if not ls_openapi:
        ls_openapi = LSSecurityOpenAPI()
    if not db:
        db = StockDB()
    if not screener:
        screener = StockScreener()
    if not notifier:
        config = configparser.ConfigParser()
        config.read('config.ini', encoding='utf-8')
        t_bot_token = config['telegram']['T_BOT_TOKEN']
        t_chat_id = config['telegram']['T_CHAT_ID']
        notifier = TelegramNotifier(token=t_bot_token, chat_id=t_chat_id)

    # 2. KOSPI200 종목 리스트 수집
    print("📋 KOSPI200 종목 리스트 수집 중...")
    tickers = screener.get_kospi200_tickers()
    if not tickers:
        print("❌ KOSPI200 종목 리스트가 비어 있거나 읽을 수 없습니다.")
        return
    
    print(f"총 {len(tickers)}개 종목 분석 대기")

    # 3. 로컬 DB에서 모든 KOSPI200 종목의 과거 데이터 (어제까지) 일괄 로드
    print("💾 로컬 DB에서 과거 주가 데이터(어제 마감 기준) 일괄 조회 중...")
    start_date = (datetime.now() - timedelta(weeks=165)).strftime("%Y%m%d")
    end_date = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
    
    ticker_codes = [t[0] for t in tickers]
    stock_data = db.get_stock_data(ticker_codes, start_date, end_date)
    df_all = db.convert_db_data_to_df(stock_data)
    
    print(f"과거 데이터 조회 완료 (총 레코드 수: {len(df_all)}개)")

    # 4. 각 종목별 오늘 장중 실시간 데이터 수집 (LS OpenAPI 활용)
    print("⚡ LS Securities OpenAPI로부터 실시간 장중 시세(현재가/거래량) 수집 중...")
    today_quotes = {}
    total_tickers = len(tickers)
    
    for idx, (ticker, name) in enumerate(tickers, 1):
        # LS OpenAPI 요청 속도 제한(초당 3~5회)을 고려한 0.2초 대기
        time.sleep(0.2)
        progress = (idx / total_tickers) * 100
        print(f"\r실시간 시세 수집 진행률: {progress:.1f}% ({idx}/{total_tickers}) - {name}", end="")
        
        quote = ls_openapi.get_current_stock_data(ticker)
        if quote and 'price' in quote and 'volume' in quote:
            today_quotes[ticker] = quote
        else:
            # 실패 시 로그 기록 후 다음 종목 진행
            print(f"\n⚠️ {name}({ticker}) 실시간 시세 조회 실패")
            
    print("\n✅ 실시간 시세 수집 완료!")

    # 5. 과거 데이터와 오늘 실시간 데이터 병합 후 기술적 조건 검증
    print("🔍 스크리닝 조건 검증 중 (Volume, Cup with Handle, 5일 이동평균선 5MA)...")
    candidates = []
    today_str = datetime.now().strftime("%Y%m%d")
    grouped = df_all.groupby('ticker')

    for ticker, name in tickers:
        if ticker not in today_quotes:
            continue
        
        # 해당 종목의 과거 데이터 추출
        if ticker not in grouped.groups:
            continue
            
        history = grouped.get_group(ticker).sort_index().copy()
        if len(history) < 60:
            continue
            
        today_quote = today_quotes[ticker]
        
        # 오늘 날짜가 이미 과거 데이터 인덱스에 존재하지 않는 경우에만 실시간 행 결합
        if today_str in history.index.strftime("%Y%m%d"):
            df_ticker = history
        else:
            try:
                new_row = pd.DataFrame([{
                    'ticker': ticker,
                    'name': name,
                    'close': float(today_quote['price']),
                    'open': float(today_quote['open']),
                    'high': float(today_quote['high']),
                    'low': float(today_quote['low']),
                    'volume': int(today_quote['volume']),
                    'diff_volume': 0.0,
                    'value': int(today_quote['value']),
                    'diff': float(today_quote['diff']),
                    'market_cap': 0,
                    'foreign_investor_volume': 0,
                    'institution_volume': 0,
                    'individual_volume': 0,
                    'sign': today_quote['sign']
                }], index=[pd.to_datetime(today_str, format='%Y%m%d')])
                df_ticker = pd.concat([history, new_row])
            except Exception as e:
                print(f"⚠️ {name}({ticker}) 데이터 병합 중 오류 발생: {e}")
                continue

        # 전략 인스턴스 생성 및 스크리닝 수행
        try:
            strategy = QuantStrategy(ticker, name, df_ticker)
            if strategy.is_new_strategy_candidate(df_ticker):
                curr_volume = df_ticker.iloc[-1]['volume']
                avg_volume_5d = df_ticker.iloc[-6:-1]['volume'].mean()
                volume_increase_pct = ((curr_volume / avg_volume_5d) - 1.0) * 100.0 if avg_volume_5d > 0 else 0.0
                curr_price = df_ticker.iloc[-1]['close']
                ma60 = df_ticker['close'].rolling(window=60).mean().iloc[-1]
                
                candidates.append({
                    'ticker': ticker,
                    'name': name,
                    'df': df_ticker,
                    'price': curr_price,
                    'volume': curr_volume,
                    'avg_volume_5d': avg_volume_5d,
                    'vol_increase_pct': volume_increase_pct,
                    'ma60': ma60
                })
                print(f"🎯 매수 후보 검출! -> {name}({ticker})")
        except Exception as e:
            print(f"⚠️ {name}({ticker}) 분석 중 예외 발생: {e}")

    print(f"총 {len(candidates)}개의 매수 후보 검출 완료")
    if not candidates:
        print("ℹ️ 조건에 부합하는 매수 후보 종목이 존재하지 않습니다.")
        # 빈 결과 보고서도 텔레그램으로 보낼 수 있도록 처리
        send_empty_report(notifier)
        return

    # 6. KOSPI Index (^KS11) 60일 변동율 조회 (RS 3M 계산용)
    print("📈 KOSPI 종합지수 데이터 다운로드 중 (Relative Strength 계산용)...")
    index_ticker = "^KS11"
    end_date_dt = datetime.now()
    start_date_dt = end_date_dt - timedelta(days=200)
    
    try:
        index_df = yf.download(index_ticker, start=start_date_dt.strftime("%Y-%m-%d"), 
                               end=(end_date_dt + timedelta(days=1)).strftime("%Y-%m-%d"), 
                               progress=False)
        if isinstance(index_df.columns, pd.MultiIndex):
            index_df.columns = index_df.columns.get_level_values(0)
        index_df.index = pd.to_datetime(index_df.index).tz_localize(None)
    except Exception as e:
        print(f"⚠️ KOSPI 지수 다운로드 실패: {e}")
        index_df = pd.DataFrame()

    # 7. 후보 종목들의 3M RS 지표 계산
    print("⚖️ 각 후보 종목의 3M RS 지표 계산 및 정렬 중...")
    rs_results = []
    
    # KOSPI 지수 상승률 계산
    if not index_df.empty and len(index_df) >= 61:
        idx_curr = index_df['Close'].iloc[-1]
        idx_past = index_df['Close'].iloc[-61]  # 60 영업일 전
        index_perf = float(idx_curr / idx_past)
    else:
        index_perf = 1.0  # 지수 데이터를 구할 수 없을 때 기본값
        print("⚠️ KOSPI 지수 60 영업일 데이터 부족으로 지수 상승률을 1.0으로 대체합니다.")

    for item in candidates:
        df_ticker = item['df']
        if len(df_ticker) >= 61:
            stock_curr = df_ticker['close'].iloc[-1]
            stock_past = df_ticker['close'].iloc[-61]  # 60 영업일 전
            stock_perf = float(stock_curr / stock_past)
            
            # Relative Strength 3M 공식
            rs_3m = (stock_perf / index_perf) * 100.0
        else:
            rs_3m = 100.0  # 기본값
            
        rs_results.append({
            'ticker': item['ticker'],
            'name': item['name'],
            'price': item['price'],
            'volume': item['volume'],
            'avg_volume_5d': item['avg_volume_5d'],
            'vol_increase_pct': item['vol_increase_pct'],
            'ma60': item['ma60'],
            'rs_3m': rs_3m
        })

    # RS 3M 지표가 100을 초과하는(시장을 이긴) 종목만 필터링 후 상위 20개 선택
    rs_df = pd.DataFrame(rs_results)
    rs_df = rs_df[rs_df['rs_3m'] > 100.0]
    
    if rs_df.empty:
        print("ℹ️ 스크리닝된 종목 중 RS 3M 지표가 100을 초과하는(시장을 이긴) 종목이 존재하지 않습니다.")
        send_empty_report(notifier)
        return
        
    rs_df.sort_values(by='rs_3m', ascending=False, inplace=True)
    rs_df = rs_df.head(20)

    # 8. 프리미엄 HTML 보고서 작성
    print("🎨 프리미엄 다크 테마 HTML 보고서 작성 중...")
    rows_html = ""
    rank = 1
    
    for _, row in rs_df.iterrows():
        ticker = row['ticker']
        name = row['name']
        price = row['price']
        volume = row['volume']
        avg_vol = row['avg_volume_5d']
        vol_inc = row['vol_increase_pct']
        ma60 = row['ma60']
        rs_3m = row['rs_3m']
        
        naver_url = f"https://stockeasy.intellio.kr/stock-analysis/stock-info/{ticker}"
        
        row_html = f"""
        <tr>
            <td class='center'>{rank}</td>
            <td><span class='ticker-code'>{ticker}</span></td>
            <td><a href='{naver_url}' target='_blank' class='stock-link'>{name}</a></td>
            <td class='num'>{price:,.0f}원</td>
            <td class='num'>{volume:,.0f}주</td>
            <td class='num'>{avg_vol:,.0f}주</td>
            <td class='num'><span class='val-up'>+{vol_inc:.1f}%</span></td>
            <td class='num'><span class='val-blue'>{rs_3m:.2f}</span></td>
            <td class='num'>{ma60:,.0f}원</td>
            <td class='center'><span class='badge badge-green'>조건 만족</span></td>
        </tr>
        """
        rows_html += row_html
        rank += 1

    generation_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    html_content = f"""<!DOCTYPE html>
<html lang="ko">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>KOSPI200 Cup with Handle & Stochastic Slow 스크리닝 보고서</title>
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
            --highlight-bg: rgba(16, 185, 129, 0.08);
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
            font-weight: 400;
        }}
        
        .card {{
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 18px;
            backdrop-filter: blur(12px);
            -webkit-backdrop-filter: blur(12px);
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
            transition: color 0.2s ease;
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
        
        .badge {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            padding: 0.3rem 0.8rem;
            font-size: 0.75rem;
            font-weight: 600;
            border-radius: 9999px;
        }}
        
        .badge-green {{
            background-color: rgba(16, 185, 129, 0.15);
            color: var(--accent-green);
            border: 1px solid rgba(16, 185, 129, 0.3);
        }}
        
        .val-up {{
            color: var(--accent-green);
            font-weight: 600;
        }}
        
        .val-blue {{
            color: var(--accent-blue);
            font-weight: 600;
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
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>KOSPI200 Cup with Handle & Stoch Slow 보고서</h1>
            <div class="meta-info">생성일시: {generation_time} | 조건: 당일 거래량 50%↑ & 60일선 위 & Stochastic Slow 골든크로스 & Cup with Handle 패턴 | 상위 20개 종목</div>
        </header>
        
        <div class="card">
            <div class="table-responsive">
                <table>
                    <thead>
                        <tr>
                            <th class="center">순위</th>
                            <th>종목코드</th>
                            <th>종목명</th>
                            <th class="num">현재가</th>
                            <th class="num">당일 거래량</th>
                            <th class="num">5일 평균 거래량</th>
                            <th class="num">거래량 증가율</th>
                            <th class="num">RS 3M 지표</th>
                            <th class="num">60일 이평선</th>
                            <th class="center">상태</th>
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
    
    # 파일명 저장
    date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    file_name = f"screener_candidates_{date_str}.html"
    file_path = os.path.abspath(file_name)
    
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(html_content)
        
    print(f"📄 HTML 보고서 파일 저장 완료: {file_path}")

    # 9. 텔레그램 전송
    top_stocks_str = ", ".join([row['name'] for _, row in rs_df.head(5).iterrows()])
    msg = (
        f"🔔 [KOSPI200 컵앤핸들 스크리너 결과]\n\n"
        f"• 분석 시간: {generation_time}\n"
        f"• 검출 후보 종목: 총 {len(candidates)}개\n"
        f"• 3M RS 상위 종목: {top_stocks_str} 등\n\n"
        f"💡 상세한 조건 부합 정보는 첨부된 HTML 보고서 파일을 다운로드하여 확인해 주세요!"
    )
    
    # 텔레그램 비동기 메시지 전송 및 도큐먼트 전송
    # notifier.send_message 와 send_document는 비동기(async) 메소드일 가능성이 높음 (main.py에서 await 호출함)
    import asyncio
    async def send_tele():
        try:
            await notifier.send_message(msg)
            await notifier.send_document(file_path)
            print("🚀 텔레그램 보고서 전송 완료!")
        except Exception as e:
            print(f"❌ 텔레그램 전송 실패: {e}")
            
    loop = asyncio.get_event_loop()
    if loop.is_running():
        # 이미 이벤트 루프가 돌고 있다면 태스크로 실행
        loop.create_task(send_tele())
    else:
        loop.run_until_complete(send_tele())


def send_empty_report(notifier):
    """후보 종목이 없는 경우 알림 전송"""
    generation_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    msg = (
        f"🔔 [KOSPI200 컵앤핸들 스크리너 결과]\n\n"
        f"• 분석 시간: {generation_time}\n"
        f"• 결과: 조건에 부합하는 매수 후보 종목이 존재하지 않습니다."
    )
    import asyncio
    async def send_tele():
        try:
            await notifier.send_message(msg)
            print("🚀 텔레그램 빈 결과 알림 전송 완료!")
        except Exception as e:
            print(f"❌ 텔레그램 전송 실패: {e}")
            
    loop = asyncio.get_event_loop()
    if loop.is_running():
        loop.create_task(send_tele())
    else:
        loop.run_until_complete(send_tele())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="KOSPI200 Cup with Handle 스크리너")
    parser.add_argument("--now", action="store_true", help="지연 대기 없이 즉시 스크리너 실행")
    args = parser.parse_args()
    
    # standalone 실행
    run_screener_job()
