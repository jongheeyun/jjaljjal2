# JjalJjal2 주식 트레이딩 시스템

한국 주식시장을 위한 자동 트레이딩 시스템입니다. 퀀트 전략 백테스팅, 시장 분석, 자동 매매 기능을 제공합니다.

## 🚀 주요 기능

- **자동 매매**: LS증권 OpenAPI를 통한 실시간 자동 매매
- **퀀트 전략**: 다양한 기술적 분석 기반 매매 전략
- **시장 분석**: 시장 트렌드, 외국인/기관 매매 동향 분석
- **백테스팅**: 과거 데이터를 활용한 전략 성과 검증
- **텔레그램 알림**: 실시간 매매 결과 및 시장 분석 알림
- **종목 스크리닝**: KOSPI200/KOSDAQ150 기반 종목 선별

## 📋 시스템 요구사항

- **운영체제**: Windows 10/11, macOS, Linux
- **Python**: 3.9 이상
- **메모리**: 최소 4GB RAM
- **저장공간**: 최소 2GB

## 🔧 Windows 설치 방법

### 자동 설치 (권장)

1. **배치 파일 사용**:
   ```bash
   # 명령 프롬프트에서 실행
   install_windows.bat
   ```

2. **PowerShell 사용**:
   ```powershell
   # PowerShell에서 실행 (관리자 권한 권장)
   Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
   .\install_windows.ps1
   ```

### 수동 설치

자세한 설치 가이드는 [WINDOWS_SETUP.md](WINDOWS_SETUP.md)를 참고하세요.

## 🏃‍♂️ 실행 방법

> ⚠️ **중요**: 모든 명령은 반드시 가상환경(venv)에서 실행해야 합니다!

### Windows
```bash
# 자동 실행 스크립트 사용 (권장)
run.bat

# 또는 수동 실행
.venv\Scripts\activate
python main.py
```

### macOS/Linux
```bash
# 가상환경 활성화 (필수!)
source .venv/bin/activate

# 프로그램 실행
python main.py
```

### 가상환경 확인
```bash
# 가상환경이 활성화되었는지 확인 (프롬프트에 (.venv) 표시되어야 함)
which python  # macOS/Linux
where python  # Windows
```

## ⚙️ 설정

`config.ini` 파일에 다음 정보를 입력하세요:

```ini
[telegram]
T_BOT_TOKEN = YOUR_TELEGRAM_BOT_TOKEN
T_CHAT_ID = YOUR_TELEGRAM_CHAT_ID

[ls_security]
APP_KEY = YOUR_LS_SECURITY_APP_KEY
APP_SECRET = YOUR_LS_SECURITY_APP_SECRET
```

## 📁 프로젝트 구조

```
jjaljjal2/
├── main.py                 # 메인 프로그램 (대화형 메뉴 통합)
├── run_screener.py         # 컵앤핸들 실시간 스크리너 단독 실행 스크립트
├── run_backtest_screener.py # 컵앤핸들 스크리너 백테스팅 단독 실행 스크립트
├── requirements.txt        # 필수 패키지 목록
├── config.ini             # 설정 파일 (사용자 생성)
├── 
├── db/                    # 데이터베이스 관련
│   ├── stock_db.py        # 주가 데이터 DB 관리
│   ├── stock_finance_info.py # 재무정보 조회
│   └── stock_market_info.py  # 시장정보 조회
├── 
├── quant/                 # 퀀트 전략
│   ├── quant_strategy.py  # 매매 전략 및 컵앤핸들 스크리너 로직 구현
│   ├── quant_backtesting.py # 매매 백테스팅 엔진 (자동매매 시뮬레이션)
│   ├── screener_backtesting.py # 스크리너 성과 백테스팅 엔진 (전략 주입식)
│   └── market_trend.py    # 시장 분석
├── 
├── screener/              # 종목 스크리닝
│   ├── stock_screener.py  # 종목 선별 로직
│   ├── kospi200_2025.csv  # KOSPI200 종목 리스트
│   └── kosdaq150.csv      # KOSDAQ150 종목 리스트
├── 
├── sys_trading/           # 시스템 트레이딩
│   └── ls_security_openapi.py # LS증권 API 연동
├── 
├── data/                  # 데이터 저장소
├── log/                   # 로그 파일
└── doc/                   # 문서
```

## 🔌 API 연동

### LS증권 OpenAPI
- [OAuth 인증](https://openapi.ls-sec.co.kr/apiservice?group_id=ffd2def7-a118-40f7-a0ab-cd4c6a538a90&api_id=33bd887a-6652-4209-88cd-5324bc7c5e36)
- [주식 시세 조회](https://openapi.ls-sec.co.kr/apiservice?group_id=73142d9f-1983-48d2-8543-89b75535d34c&api_id=54a99b02-dbba-4057-8756-9ac759c9a2ed)
- [주식 계좌 조회](https://openapi.ls-sec.co.kr/apiservice?group_id=73142d9f-1983-48d2-8543-89b75535d34c&api_id=37d22d4d-83cd-40a4-a375-81b010a4a627)
- [주식 주문](https://openapi.ls-sec.co.kr/apiservice?group_id=73142d9f-1983-48d2-8543-89b75535d34c&api_id=d0e216e0-10d9-479f-8a4d-e175b8bae307)

### 외부 데이터 소스
- **yfinance**: 해외 지수 및 환율 데이터
- **pykrx**: 한국거래소 데이터
- **BeautifulSoup**: 웹 스크래핑

## 📊 주요 전략

### Strategy 1 (자동 매매)
- 5주 이평선 이상, 60주 이평선 돌파
- MACD 오실레이터 신호
- 60일 이평선 이격도 20% 이하
- RSI 상승 추세 (70 이하)

### Strategy 2 (자동 매매)
- 주봉 5주/60주 이평선 기반
- 현재가 기준 상승률 제한 (50% 이하)
- 이평선 대비 일정 비율 이상 위치

### Cup with Handle & Stochastic Slow 스크리너 전략 (알림/분석)
- 대상: KOSPI200 종목 전체
- **매수 후보 검출 조건 (4가지 동시 충족)**:
  1. **거래량**: 당일 현재 누적 거래량 $\ge$ 최근 5거래일(전일 기준) 평균 거래량의 1.5배 (50% 이상 폭발)
  2. **차트 패턴**: 윌리엄 오닐의 컵 앤 핸들(Cup with Handle) 패턴 만족 (최근 120일 기준 15~50% 깊이의 U자형 조정, 우측 고점 근처에서 얕은 20% 이내 핸들 되돌림 후 돌파 임박 검출)
  3. **보조 지표**: 당일 또는 최근 5거래일 이내에 Stochastic Slow (20, 5, 3) 골든크로스 매수 신호 발생
  4. **이동평균선**: 현재 종가가 60일 단순 이동평균선(60MA) 위에 위치
- **출력**: 조건 만족 종목 중 **3M 상대강도(RS 3M)** 지표가 가장 높은 **상위 20개 종목**만 네이버 증권 연결 링크를 포함한 프리미엄 다크 테마 HTML 리포트로 텔레그램 전송 (오전 10시, 12시, 오후 2시 자동 전송 및 즉시 수동 분석 지원)

## 🛡️ 리스크 관리

- **손절매**: 3% 손실 시 자동 매도
- **포지션 사이징**: 종목당 최대 투자금액 제한
- **최대 보유 종목**: 동시 보유 종목 수 제한
- **시장 상황 모니터링**: 외국인/기관 매매 동향 추적

### 1. 자동 매매 전략 백테스팅 (QuantBacktesting)
```python
# 백테스트 실행 예시 (매매 손익/시뮬레이션)
from quant.quant_backtesting import QuantBacktesting

backtester = QuantBacktesting("20240101", "20241231", "strategy1")
backtester.run()
```

### 2. 스크리너 성과 추적 백테스팅 (ScreenerBacktester)
전략 주입(Strategy Injection) 구조로 설계되어 어떤 스크리닝 조건 함수도 파라미터로 주입받아 과거 검출 시점 대비 미래(5일, 20일, 60일 후) 성과와 승률을 역추적 시각화합니다.
```python
from quant.screener_backtesting import ScreenerBacktester

backtester = ScreenerBacktester(
    start_date="20251001",
    end_date="20251231",
    strategy_name="새로운 컵앤핸들 전략",
    candidate_check_func_name="is_new_strategy_candidate"
)
# 5 영업일 주기로 시뮬레이션 실행 및 성과 추적 HTML 보고서 파일 경로 반환
report_path = backtester.run_backtest(step_days=5)
```

## 🔍 문제 해결

일반적인 문제들과 해결 방법은 [WINDOWS_SETUP.md](WINDOWS_SETUP.md)의 문제 해결 섹션을 참고하세요.

## ⚠️ 주의사항

- 이 시스템은 교육 및 연구 목적으로 제작되었습니다
- 실제 투자 시에는 충분한 검토와 리스크 관리가 필요합니다
- 투자 손실에 대한 책임은 사용자에게 있습니다
- 시장 상황에 따라 전략의 성과가 달라질 수 있습니다

## 📞 지원

- 문제 발생 시 로그 파일(`log/` 디렉토리) 확인
- 설정 파일 및 API 키 확인
- Python 버전 및 패키지 설치 상태 확인

## 📄 라이선스

이 프로젝트는 개인적인 사용을 위해 제작되었습니다.
