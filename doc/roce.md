# ROCE (Return on Capital Employed)

## 정의
기업의 자본 효율성을 나타내는 재무 지표이다. 
즉, 기업이 투자한 자본으로 얼마나 영업이익을 창출하는지 보여주는 지표이다.
ROCE는 높을수록 기업의 자본 활용도가 높고 수익성이 좋다는 것을 의미한다.

## ROCE를 구하는 공식
- ROCE = 영업이익 / (유동자산 + 비유동자산 - 유동부채)

## ROCE를 계산하기 위해서 필요한 데이터 수집 방법 
- 종목코드 리스트를 입력으로 받으면 각 기업의 과거 3년의 ROCE를 계산하고 csv 파일로 저장한다.
- csv 파일 포맷은 '종목명,종목코드,ROCE-22,ROCE-23,ROCE-24 이다.
- 영업이익, 유동자산, 비유동자산, 유동부채는 FnGuide 웹사이트를 스크랩하고 값을 추출해야 한다.
- FnGuide URL 예시
  - https://comp.fnguide.com/SVO2/ASP/SVD_Finance.asp?pGB=1&gicode=A005930&cID=&MenuYn=Y&ReportGB=&NewMenuID=103&stkGb=701
  - FnGuide URL에서 gicode=A005930 가 종목코드 이고 005930 를 변경하면 해당 기업의 정보를 스크랩 할 수 있다.

## 관련 소스코드
- quant/market_trend.py
- screener/stock_screener.py
