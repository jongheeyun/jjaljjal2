# 주식 백테스트와 시스템 트레이딩 프로그램

## 1. 주식 백테스트관련 파일
- quant_backtesting.py: 주식 백테스트 클래스
- stock_screener.py: 주식 스크리너 클래스
- quant.py: 퀀트 전략 클래스

## 2. 시스템 트레이딩 프로그램 관련 파일
- system_trading.py: 시스템 트레이딩 클래스
    - 시스템 트레이딩은 REST API를 사용하여 주식 매매를 진행
    - REST API 문서
        - [OAuth 인증](https://openapi.ls-sec.co.kr/apiservice?group_id=ffd2def7-a118-40f7-a0ab-cd4c6a538a90&api_id=33bd887a-6652-4209-88cd-5324bc7c5e36)
        - [주식 시세 조회](https://openapi.ls-sec.co.kr/apiservice?group_id=73142d9f-1983-48d2-8543-89b75535d34c&api_id=54a99b02-dbba-4057-8756-9ac759c9a2ed)
        - [주식 계좌 조회](https://openapi.ls-sec.co.kr/apiservice?group_id=73142d9f-1983-48d2-8543-89b75535d34c&api_id=37d22d4d-83cd-40a4-a375-81b010a4a627)
        - [주식 주문](https://openapi.ls-sec.co.kr/apiservice?group_id=73142d9f-1983-48d2-8543-89b75535d34c&api_id=d0e216e0-10d9-479f-8a4d-e175b8bae307)
        - [ETF 시세 조회](https://openapi.ls-sec.co.kr/apiservice?group_id=73142d9f-1983-48d2-8543-89b75535d34c&api_id=30b6dfd6-b0bd-4e63-a510-7d5d94edc740)
        - TODO: 선물 시세 조회
- telegram_notifier.py: 텔레그램 알리미 클래스
- readme.md: 이 파일



# jjaljjal2
