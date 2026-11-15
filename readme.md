# JjalJjal2 주식 트레이딩 시스템

한국 주식시장을 위한 CLI 기반 트레이딩·분석 시스템입니다. LS증권 OpenAPI 실시간 매매, SQLite 주가 데이터, 기술적 전략, 시장 분석, 백테스팅, 텔레그램 리포트를 하나의 프로그램에서 제공합니다.

> 이 프로그램은 실제 계좌에 시장가 주문을 전송할 수 있습니다. 교육·연구 목적으로 충분히 검증한 뒤 사용하세요.

## 주요 기능

- **Strategy 1 자동매매**: 후보 종목의 거래량·주봉 추세를 검사하고 LS증권 시장가 주문 실행
- **Strategy 2 실전매매**: 백테스트와 동일한 KOSPI200 추세 전략을 LS증권 실계좌에서 실행하고 상태·분할매도·연속손절 휴식을 영구 저장
- **추세추종 모니터링**: 신고가·상대강도 후보 리포트, 기술적 매도 경고, 7% 자동 손절
- **컵앤핸들 스크리너**: KOSPI200 실시간 시세를 분석해 RS 상위 20개 리포트 생성
- **시장 분석**: 지수, 수급, 거래량, 상대강도 등 HTML·PNG 리포트 생성
- **백테스팅**: Strategy 1 포트폴리오 및 컵앤핸들 스크리너 성과 검증
- **텔레그램 알림**: 매매 결과, 경고, 차트, HTML 문서 전송
- **로컬 데이터베이스**: SQLite에 종목별 OHLCV·수급 데이터 저장

## 시스템 요구사항

- Python 3.9 이상
- Windows 10/11, macOS 또는 Linux
- 최소 4GB RAM, 2GB 이상의 여유 저장공간
- LS증권 OpenAPI, Telegram Bot, pykrx-openapi 자격증명

## 설치

```bash
git clone <repository-url> jjaljjal2
cd jjaljjal2

# macOS/Linux: 현재 저장소에서 사용하는 환경 이름
python3 -m venv .venv-1
source .venv-1/bin/activate

pip install -r requirements.txt
cp config.example.ini config.ini
```

Windows에서는 다음과 같이 준비합니다.

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy config.example.ini config.ini
```

이후 `config.ini`에 실제 자격증명과 전략 설정을 입력합니다. Windows에서는 설정 후 `run.bat`을 사용할 수 있습니다. 자세한 내용은 [WINDOWS_SETUP.md](WINDOWS_SETUP.md)를 참고하세요.

## 설정

`config.ini`는 Git에 커밋하지 않습니다. 저장소의 `config.example.ini`를 복사해서 사용하세요.

```ini
[telegram]
T_BOT_TOKEN = YOUR_TELEGRAM_BOT_TOKEN
T_CHAT_ID = YOUR_TELEGRAM_CHAT_ID

[ls_security]
APP_KEY = YOUR_LS_SECURITY_APP_KEY
APP_SECRET = YOUR_LS_SECURITY_APP_SECRET

[pykrx-openapi]
API_KEY = YOUR_PYKRX_OPENAPI_KEY

[strategy1]
candidated_stock_list = screener/trend_stock_candidate.csv
amount_per_stock = 2000000
max_num_buy_stocks = 15

[strategy_trend]
amount_per_stock = 2000000
max_num_buy_stocks = 15

[strategy2]
max_positions = 10
max_position_pct = 0.15
risk_per_trade = 0.01
reduced_entry_budget_multiplier = 0.50
```

- `amount_per_stock`: 종목당 투자 한도
- `max_num_buy_stocks`: 최대 동시 보유 종목 수
- `candidated_stock_list`: Strategy 1이 검사할 후보 CSV
- `strategy2.max_positions`: 전략2 최대 동시 보유 종목 수
- `strategy2.max_position_pct`: 전략2 종목당 계좌 평가금액 최대 비중
- `strategy2.risk_per_trade`: 7% 손절을 기준으로 한 거래당 계좌 위험 비중
- `strategy2.reduced_entry_budget_multiplier`: 직전 완료 거래가 3R 실현승리가 아닐 때 적용할 다음 매수 예산 배율

LS증권 키가 없거나 예시 값 그대로이면 프로그램은 토큰 요청 전에 명확한 설정 오류를 발생시킵니다.

## 실행

### 메인 메뉴

```bash
source .venv-1/bin/activate
python main.py
```

현재 메인 메뉴는 다음 기능을 제공합니다.

1. 계좌 정보
2. 종목 데이터 업데이트
3. 시장 추세 확인
4. Strategy 1 실행
5. 추세추종 모니터링
8. DB 점검
9. Strategy 1 백테스트
10. 전체 매도
11. Strategy 2 백테스트
12. Strategy 2 투자 보고서
13. Strategy 2 실전매매 (LS증권 실계좌)
14. 전략3 백테스트
15. 외국인 선현물 동향

### 외국인 선현물 동향

**3 → a. 모두 확인하기**의 최종 대시보드 세 번째 항목에서 KOSPI200 외국인 현물 순매수를 확인할 수 있습니다. 전체와 삼성전자·SK하이닉스 제외 수급을 같은 날짜 축의 일별·5거래일·20거래일 그래프에서 비교하며, 텔레그램 ZIP에도 HTML이 포함됩니다.

`python main.py`의 **15. 외국인 선현물 동향**을 선택하면 2024년 1월 1일부터 한국 시각 전일까지 누락된 데이터를 수집하고 기본 브라우저에 최근 3개월 HTML 차트를 엽니다. 같은 페이지에 KOSPI200 외국인 현물 순매수 요약표와 일별·5일·20일 그래프가 있으며, 상단 링크로 이동할 수 있습니다. 다음 실행부터는 저장된 일자를 재사용합니다.

차트의 KOSPI200 종가는 LS증권 업종 일봉 `t8429`의 지수코드 `101`을 사용합니다. LS증권 조회는 기존 `[ls_security]` 설정을 사용합니다. 기존 CSV의 KOSPI 종합지수 항목을 갱신하려면 KRX에서 **KOSPI 시리즈 일별시세정보** 이용 승인을 받은 키를 `KRX_API_KEY` 또는 `[pykrx-openapi] API_KEY`에 설정합니다. [KRX 지수 API](https://openapi.krx.co.kr/contents/OPP/USES/service/OPPUSES001_S2.cmd?BO_ID=EREKZauXnMmxyIlqzeDN) · [LS증권 API 가이드](https://openapi.ls-sec.co.kr/apiservice)

```bash
python -m pip install -r requirements.txt
python main.py init
python main.py update --refresh-recent
python main.py validate
python main.py chart --open --period 1y --csv
python main.py chart --from 2026-01-01 --to 2026-10-31 --bar 20sum
```

- 저장 위치는 `data/foreign_flow/`입니다. `--db`와 `--output-dir`로 변경할 수 있습니다. SQLite에는 출처별 원본 행과 정규화 값이 따로 저장됩니다.
- HTML에서 기간 버튼, 아래 날짜 슬라이더, 범례 토글, 통합 수급·현물/선물 분리 전환, 날짜별 상세 툴팁을 사용할 수 있습니다. 기간이나 표시 지표를 변경하면 두 Y축은 화면에 표시되는 값에 맞춰 조정됩니다. 기본 막대는 20거래일 평균입니다. CLI에서 `--bar daily` 또는 `--bar 20sum`으로 바꿀 수 있습니다. 60MA와 120MA는 각각 20MA의 이동평균입니다.
- HTML의 카메라 버튼으로 PNG를 내려받을 수 있습니다. CLI에서 PNG를 함께 저장하려면 Chrome과 `python -m pip install "kaleido>=1,<2"` 설치 후 `--png`를 지정하세요.
- 현물은 LS `t1665`의 KRX KOSPI 전체, 선물은 `t1664`의 선물 시장 코드 `3`을 사용합니다. 두 응답의 일별 순매수 금액은 억원 단위입니다. 선물 만기별·세션별 집계 명세와 과거 일별 매수·매도 개별 금액은 이 응답 형식에서 확인할 수 없어 개별 금액 칸은 비워 둡니다. 선물은 최근 최대 약 1,000행까지 조회되며, 그보다 오래된 미수집 날짜는 결측으로 남습니다.
- 인증 또는 부분 수집 오류가 생기면 저장된 자료로 가능한 차트를 열고 누락을 표시합니다. 데이터가 부족한 기간의 이동평균은 빈 값으로 표시됩니다.

### 컵앤핸들 스크리너

```bash
python run_screener.py --now
```

현재 독립 실행 스크립트는 호출 시 한 번 실행합니다. `main.py`에 10시·12시·14시 스케줄러 메서드가 있지만 메인 메뉴에는 연결되어 있지 않습니다.

### 스크리너 백테스트

```bash
python run_backtest_screener.py --start 20251001 --end 20251231 --step 5
```

## 프로젝트 구조

```text
jjaljjal2/
├── main.py                         # 대화형 메뉴와 전체 오케스트레이션
├── config.example.ini              # 비밀값 없는 설정 예시
├── run_screener.py                 # 컵앤핸들 스크리너 1회 실행
├── run_backtest_screener.py        # 스크리너 백테스트 CLI
├── db/
│   └── stock_db.py                 # SQLite 주가·수급 데이터
├── quant/
│   ├── quant_strategy.py           # 지표와 매수·매도 조건
│   ├── strategy_executor.py        # Strategy 1 실매매 실행
│   ├── strategy2_live.py           # Strategy 2 실계좌 실행과 영구 상태
│   ├── strategy_trend.py           # 추세 후보 및 매도 모니터링
│   ├── quant_backtesting.py        # Strategy 1 백테스트
│   ├── screener_backtesting.py     # 컵앤핸들 스크리너 백테스트
│   └── market_trend.py             # 시장 분석과 리포트
├── screener/
│   ├── stock_screener.py           # 종목 유니버스 로딩
│   ├── kospi200_2025.csv
│   ├── kosdaq150.csv
│   └── etf_all_tickers.csv
└── sys_trading/
    ├── ls_security_openapi.py       # LS증권 REST API
    └── telegram_notifier.py         # 텔레그램 메시지·파일 전송
```

## 동작 흐름

1. LS증권에서 과거 일봉 또는 현재 시세를 조회합니다.
2. 과거 OHLCV와 외국인·기관·개인 수급을 `db/stock.db`에 저장합니다.
3. 저장 데이터에 당일 시세를 결합해 이동평균, RSI, MACD, Stochastic 등을 계산합니다.
4. 전략이 신호를 생성하면 실제 주문을 내거나 텔레그램 후보 리포트를 보냅니다.
5. 장 마감 후 시장 리포트와 다음 거래일 후보 CSV를 갱신합니다.

## Strategy 1 실제 조건

### 매수

- 오늘 거래량이 직전 5거래일 평균의 2배 이상
- 현재가가 주봉 5주선과 60주선보다 각각 5% 이상 위
- 전일 종가 이상이면서 당일 상승률 10% 이하
- 현재가가 당일 고가의 90% 이상
- 설정한 최대 보유 종목 수 이하

### 매도

- 매입가 대비 7% 손실
- 주봉 종가가 5주선보다 2% 이상 아래
- 전일 종가 대비 7% 급락
- 주봉 Stochastic Slow 매도 신호

### 시간대

- 08:00 이후: 토큰 재발급 및 전일까지의 일봉 동기화
- 09:00~15:00: 매도 검사
- 15:00~15:20: 매수 검사
- 16:00 이후: 시장 전체 분석
- 19:00 이후: 후보 종목 CSV 갱신

## 추세추종 모니터링

- 5일 평균 대비 거래량 2.5배 이상
- KOSPI 대비 3개월 상대강도 `RS 3M > 100`
- 52주 최고가 또는 최근 20거래일 최고가 돌파
- KOSPI의 주봉 5주선 위치에 따라 종목당 한도의 1/3 또는 2/3 진입 권장
- 손실률 -7%에만 자동 시장가 전량 매도
- 5주선·20일선 하회, Stochastic 매도, 전일 대비 10% 급락은 권고 알림만 전송

보고서 시간은 10시·13시 고거래량, 11시·14시 추세 후보, 14시 30분 시장 종합 분석입니다.

## Strategy 2 실전매매

메뉴 13은 `LIVE` 확인문구를 입력한 경우에만 LS증권 실계좌에 시장가 주문을 전송합니다.

- 09:00: LS증권에서 최근 5개 일봉을 받아 KOSPI200·KOSDAQ150·ETF 전체 종목의 전 거래일 데이터를 DB에 먼저 저장
- 11:00 이후: KOSPI200 각 종목의 LS 현재가를 순서대로 읽어 매수 조건을 다시 평가하고 종목 사이에 3초 대기
- 한 턴: KOSPI200 매수검사를 마친 뒤 전략2 보유 종목의 활성화된 -7% 초기 손절 또는 본전 손절을 종목별 3초 간격으로 검사
- 15:00: 2R·3R 도달 상태를 갱신하고 10일선 20%, 20일선 누적 50%, 60일선 잔량 전부 매도
- 15:31 이후: KOSPI200 확정 일봉을 LS증권에서 받아 DB에 저장
- 15:30: 완료 거래 CSV·HTML 보고서를 텔레그램으로 자동 전송
- 주문 체결 즉시: 매수는 체결가·수량·금액·1R/2R/3R 가격을, 매도는 사유·잔여수량·실현손익·수익률을 텔레그램으로 전송

장중 진입 판단에서는 LS 현재가·당일 고가·누적 거래량을 오늘의 임시 일봉으로 사용합니다. KOSPI 상대강도와 25일 시장 필터는 직전 거래일의 확정 지수 종가를 사용합니다.

실전 상태는 `data/strategy2_live_state.json`에 저장됩니다. Strategy 2가 매수한 수량만 관리하며, 다른 전략이나 수동 보유 종목에는 주문하지 않습니다. 저장 수량과 LS 계좌 수량이 다르거나 주문 체결이 불확실하면 중복 주문 방지를 위해 자동주문을 중단합니다. 이 경우 LS증권 주문·체결 내역을 먼저 확인해야 합니다.

## 컵앤핸들 스크리너

KOSPI200 종목에서 다음 조건을 모두 검사합니다.

1. 당일 거래량이 직전 5거래일 평균의 1.5배 이상
2. 종가가 5일선 위이고 전일보다 하락하지 않음
3. 최근 최대 120일 내 컵 깊이 15~50%
4. 좌우 고점 가격이 80~120% 범위이고 컵 기간이 20~120일
5. 핸들 되돌림이 20% 이내이며 현재가가 오른쪽 고점 ±10% 범위
6. KOSPI 대비 3개월 상대강도가 100 초과

조건을 통과한 종목을 RS 순으로 정렬해 상위 20개 HTML 리포트를 텔레그램으로 보냅니다.

## 백테스팅

### Strategy 1

`QuantBacktesting`은 KOSPI200 앞 100개와 KOSDAQ150 앞 100개를 대상으로, 종목당 400만 원·최대 10종목을 시뮬레이션합니다. 판단 함수에는 해당 거래일까지의 데이터만 전달합니다. 현재 계산에는 수수료와 세금이 명시적으로 차감되지 않습니다.

### 스크리너

`ScreenerBacktester`는 기본 5거래일 간격으로 컵앤핸들 후보를 재검출하고 RS 상위 20개를 추적합니다. 검출가 기준 +21% 익절과 -7% 손절을 적용해 요청 기간의 중간 지점과 종료 지점 성과를 HTML로 생성합니다.

## API 및 외부 데이터

- LS증권 OpenAPI: 인증, 현재가·일봉·잔고·주문·투자자 동향
- yfinance: KOSPI·해외 지수·환율
- pykrx / pykrx-openapi: 한국 시장 지표
- KRX 기업 목록, FnGuide 웹 데이터
- Telegram Bot API

## 주의사항

- 실계좌에서 사용하기 전 백테스트와 모의 검증을 수행하세요.
- `config.ini`, API 키, 토큰, 계좌 정보는 커밋하거나 로그에 출력하지 마세요.
- LS증권과 데이터 제공자의 요청 제한을 고려해 기존 수집 지연을 유지하세요.
- 설정 오류는 먼저 `config.example.ini`와 로그를 확인하세요.

## 라이선스

개인 사용을 위해 제작된 프로젝트입니다.
