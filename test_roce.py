#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from quant.market_trend import MarketTrend
import sys_trading.ls_security_openapi

def test_roce_calculation():
    """ROCE 계산 기능 테스트"""
    
    # LS OpenAPI 인스턴스 생성 (실제 사용하지 않지만 MarketTrend 초기화에 필요)
    ls_openapi = sys_trading.ls_security_openapi.LSSecurityOpenAPI()
    
    # MarketTrend 인스턴스 생성
    market_trend = MarketTrend(ls_openapi)
    
    # 테스트용 종목 리스트 (삼성전자, SK하이닉스, 현대차)
    test_tickers = [
        ('005930', '삼성전자'),
        ('000660', 'SK하이닉스'),
        ('005380', '현대차')
    ]
    
    print("ROCE 계산 테스트를 시작합니다...")
    print(f"테스트 종목: {[name for _, name in test_tickers]}")
    print("-" * 50)
    
    # ROCE 계산 실행
    csv_filename = market_trend.calculate_roce_for_stocks(test_tickers)
    
    print("-" * 50)
    print(f"테스트 완료! 결과 파일: {csv_filename}")
    
    # 생성된 CSV 파일 내용 확인
    if os.path.exists(csv_filename):
        print("\n생성된 CSV 파일 내용:")
        with open(csv_filename, 'r', encoding='utf-8-sig') as f:
            for line in f:
                print(line.strip())

if __name__ == "__main__":
    test_roce_calculation() 