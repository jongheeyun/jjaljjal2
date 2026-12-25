import os
import json
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime, timedelta
from quant.ma200_screening import build_recommendations


def assess_breadth(series):
    """One set of status labels and thresholds for both dashboard and text exports."""
    latest = series[-1]
    above = latest['ewi_norm'] >= latest['ewi_ma200_norm']
    ratio = latest['breadth_ratio']
    if not above and ratio <= 40:
        level, label = 'danger', '하락 강세 (BEARISH)'
        description = '동일가중 200일선 이탈 및 200일선 상회 비율 40% 이하로 시장 내부 하락세가 전방위적으로 심화된 상태입니다. 매수 보류 및 보수적인 대응 권장.'
    elif not above or ratio <= 50:
        level, label = 'warn', '추세 약화 (CAUTION)'
        description = '지수가 상승하더라도 개별 종목들의 이평선 이탈이 확산되고 있어 내부 추세가 왜곡/약화되고 있습니다. 리스크 관리 필요.'
    else:
        level, label = 'safe', '상승세 유지 (BULLISH)'
        description = '동일가중 지수가 200일선 위에 머물고 있으며 50% 이상의 다수 종목이 상승 탄력을 유지하고 있는 견고한 상승세입니다.'
    previous = series[-2]['kospi'] if len(series) > 1 else None
    change = latest['kospi'] - previous if previous is not None else None
    return {
        'kospi_change': change,
        'kospi_change_pct': change / previous * 100 if previous else None,
        'ewi': {'level': 'safe', 'label': '상회 (SAFE)'} if above else {'level': 'danger', 'label': '이탈 (DANGER)'},
        'ratio': ({'level': 'safe', 'label': '정상 (SAFE)'} if ratio > 50 else
                  {'level': 'warn', 'label': '경고 (WARNING)'} if ratio > 40 else
                  {'level': 'danger', 'label': '위험 (DANGER)'}),
        'assessment': {'level': level, 'label': label, 'description': description},
    }


def calculate_market_breadth(csv_path='screener/kospi200_2025.csv',
                             template_path='templates/market_breadth_template.html', *, export=None):
    """
    KOSPI 200 종목 데이터를 바탕으로 동일가중 지수 및 200일선 상회 비율을 계산하여
    HTML 보고서를 생성하는 함수
    """
    print("1. KOSPI 200 종목 리스트 불러오는 중...")
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"KOSPI 200 CSV 파일을 찾을 수 없습니다: {csv_path}")
        
    df_tickers = pd.read_csv(csv_path, dtype={'ticker': str}).drop_duplicates('ticker')
    df_tickers['ticker_yf'] = df_tickers['ticker'].astype(str).str.zfill(6) + '.KS'
    
    tickers_yf = df_tickers['ticker_yf'].tolist()
    
    # KOSPI 종합지수 (^KS11) 및 대표 ETF (226490.KS) 추가
    download_tickers = tickers_yf + ['^KS11', '226490.KS']
    
    end_dt = datetime.now()
    # 200일 이동평균선과 6개월 시각화 데이터를 위해 넉넉하게 600일 전부터 데이터 다운로드
    start_dt = end_dt - timedelta(days=600)
    
    print(f"2. 야후 파이낸스에서 데이터 다운로드 중... ({start_dt.strftime('%Y-%m-%d')} ~ {end_dt.strftime('%Y-%m-%d')})")
    try:
        # 기존 시장 폭 차트의 수정 가격 기준을 명시한다.
        raw_data = yf.download(download_tickers, start=start_dt.strftime('%Y-%m-%d'), end=(end_dt + timedelta(days=1)).strftime('%Y-%m-%d'), progress=False, auto_adjust=True)
    except Exception as e:
        print(f"데이터 다운로드 중 오류 발생: {e}")
        return None
        
    if raw_data.empty:
        print("다운로드된 데이터가 없습니다.")
        return None
        
    if isinstance(raw_data.columns, pd.MultiIndex):
        close_df = raw_data['Close']
    else:
        close_df = raw_data
        
    # KOSPI 종합지수 분리
    kospi_series = close_df.reindex(columns=['^KS11'])['^KS11']
    stocks_close = close_df.reindex(columns=tickers_yf)
    
    # 결측치가 너무 많은 종목(예: 신규 상장 등) 제외하고 유효한 종목만 필터링
    valid_stocks = []
    for col in stocks_close.columns:
        # 전체 데이터의 50% 이상이 유효한 데이터인 경우만 사용
        if stocks_close[col].notna().sum() > len(stocks_close) * 0.5:
            valid_stocks.append(col)
            
    print(f"유효한 종목 수: {len(valid_stocks)} / {len(tickers_yf)}")
    stocks_close = stocks_close[valid_stocks]
    
    # 결측치 전일 종가로 채우기 (주말/공휴일 개별 거래일 연산 오류 및 200일선 NaN 방지)
    stocks_close_filled = stocks_close.ffill().bfill()
    
    print("3. 동일가중 지수(EWI) 및 200일 이동평균선 계산 중...")
    # 개별 종목의 일일 등락률 계산
    daily_returns = stocks_close_filled.pct_change(fill_method=None)
    # 일별 평균 등락률 계산 (종목별 가중치가 동일)
    mean_daily_returns = daily_returns.mean(axis=1, skipna=True)
    # 동일가중 누적 지수 생성 (시작일 기준 100)
    ewi_series = (1 + mean_daily_returns.fillna(0)).cumprod() * 100
    
    # 동일가중 지수의 200일 이평선 계산 (영업일 기준 200일)
    ewi_ma200 = ewi_series.rolling(window=200).mean()
    
    # 각 종목의 200일 이평선 계산
    stocks_ma200 = stocks_close_filled.rolling(window=200).mean()
    
    # 200일선 상회 종목 비율 계산
    above_ma200 = stocks_close_filled > stocks_ma200
    valid_ma200 = stocks_ma200.notna()
    
    # 각 일자별로 200일선 상회 종목 수 및 유효한 이평선을 가진 종목 수 계산
    count_above = (above_ma200 & valid_ma200).sum(axis=1)
    total_valid = valid_ma200.sum(axis=1)
    
    # 비율 계산 (단위: %)
    breadth_ratio = (count_above / total_valid * 100).fillna(0)
    
    # KOSPI 종합지수 결측치 복원 (yfinance 지수 데이터 누락 시 KODEX 코스피 ETF 변동률 혹은 개별 구성 종목 가격 합산 변동률을 추적하여 보정)
    kospi_series_filled = kospi_series.copy()
    
    # 1순위: KODEX 코스피 ETF (226490.KS) 등락률 활용
    if '226490.KS' in close_df.columns:
        etf_close = close_df['226490.KS'].ffill().bfill()
        pct_change = etf_close.pct_change(fill_method=None).fillna(0)
    # 2순위: KOSPI 200 구성 종목 가격 합산의 등락률 활용
    else:
        sum_prices = stocks_close_filled.sum(axis=1)
        pct_change = sum_prices.pct_change(fill_method=None).fillna(0)
        
    for i in range(len(kospi_series_filled)):
        if pd.isna(kospi_series_filled.iloc[i]):
            if i > 0:
                kospi_series_filled.iloc[i] = kospi_series_filled.iloc[i-1] * (1 + pct_change.iloc[i])
    kospi_series_filled = kospi_series_filled.bfill()

    # 데이터 통합 DataFrame 생성
    combined_df = pd.DataFrame({
        'kospi': kospi_series_filled,
        'ewi': ewi_series,
        'ewi_ma200': ewi_ma200,
        'breadth_ratio': breadth_ratio,
        'valid_prices_count': stocks_close.notna().sum(axis=1)
    })
    
    # 200일 이평선과 KOSPI 종합지수가 존재하고, 최소 80% 이상의 종목 가격이 존재하는 실거래일만 필터링 (주말/휴일 결측치 제거)
    min_stocks_count = len(valid_stocks) * 0.8
    combined_df = combined_df.dropna(subset=['ewi_ma200', 'kospi'])
    combined_df = combined_df[combined_df['valid_prices_count'] >= min_stocks_count]
    
    # 최근 6개월 데이터로 필터링 (약 180 calendar days)
    visual_start_dt = end_dt - timedelta(days=180)
    visual_df = combined_df[combined_df.index >= visual_start_dt]
    
    if visual_df.empty:
        print("6개월 필터링 후 데이터가 없습니다.")
        return None
        
    print("4. 최근 6개월 기준 지수 정규화 진행 중...")
    # 시각화 시작일 기준 가격으로 정규화 (시작일 값을 100으로 설정)
    base_kospi = float(visual_df['kospi'].iloc[0])
    base_ewi = float(visual_df['ewi'].iloc[0])
    
    visual_df = visual_df.copy()
    visual_df['kospi_norm'] = visual_df['kospi'] / base_kospi * 100
    visual_df['ewi_norm'] = visual_df['ewi'] / base_ewi * 100
    visual_df['ewi_ma200_norm'] = visual_df['ewi_ma200'] / base_ewi * 100
    
    # JSON 파일 주입용 시계열 데이터 가공
    series_data = []
    for idx, row in visual_df.iterrows():
        series_data.append({
            'date': idx.strftime('%Y-%m-%d'),
            'kospi': float(row['kospi']),
            'kospi_norm': float(row['kospi_norm']),
            'ewi': float(row['ewi']),
            'ewi_norm': float(row['ewi_norm']),
            'ewi_ma200_norm': float(row['ewi_ma200_norm']),
            'breadth_ratio': float(row['breadth_ratio'])
        })
        
    # 추천은 차트의 보간 가격과 분리하여 DB 원본 일봉과 관측 KOSPI만 사용한다.
    print("5. MA200 조건 충족 종목 추천 분석 중...")
    latest_date = visual_df.index[-1]
    recommendations = build_recommendations(
        dict(zip(df_tickers['ticker'].str.zfill(6), df_tickers['name'])),
        kospi_series,
    )

    # 6. HTML 리포트 생성
    print("6. HTML 보고서 생성 중...")
    if not os.path.exists(template_path):
        raise FileNotFoundError(f"HTML 템플릿 파일을 찾을 수 없습니다: {template_path}")
        
    with open(template_path, 'r', encoding='utf-8') as f:
        html_content = f.read()
        
    generated_time_str = latest_date.strftime('%Y-%m-%d')
    
    # 템플릿에 데이터 치환
    html_content = html_content.replace('{{GENERATED_TIME}}', generated_time_str)
    html_content = html_content.replace('{{DATA_JSON}}', json.dumps(series_data, ensure_ascii=False))
    metrics = assess_breadth(series_data)
    html_content = html_content.replace('{{ASSESSMENT_JSON}}', json.dumps(metrics, ensure_ascii=False))
    report_json = json.dumps(recommendations, ensure_ascii=False, allow_nan=False)
    html_content = html_content.replace('{{SCREENING_JSON}}', report_json.replace('<', r'\u003c'))
    
    # reports 디렉토리 생성
    os.makedirs('reports', exist_ok=True)
    report_filename = f"reports/kospi_market_breadth_{latest_date.strftime('%Y%m%d')}.html"
    
    screening_date = recommendations['evaluation_date'] or latest_date.strftime('%Y-%m-%d')
    revision = recommendations.get('input_hash', 'unavailable')[:12]
    with open(f'reports/ma200_recommendations_{screening_date}_{revision}.json', 'w', encoding='utf-8') as f:
        f.write(report_json)

    with open(report_filename, 'w', encoding='utf-8') as f:
        f.write(html_content)
        
    print(f"🎉 성공적으로 보고서가 생성되었습니다: {os.path.abspath(report_filename)}")
    if export is not None:
        export.update(metrics=metrics, screening=recommendations, series=series_data, benchmark=kospi_series)
    return os.path.abspath(report_filename)

if __name__ == '__main__':
    calculate_market_breadth()
