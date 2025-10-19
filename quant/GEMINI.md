# GEMINI.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

JjalJjal2 is a Korean stock market automated trading system featuring:
- Quantitative trading strategies with backtesting
- Real-time trading via LS Securities OpenAPI
- Market trend analysis and Telegram notifications
- Stock screening for KOSPI200/KOSDAQ150

## Development Environment

### Virtual Environment (Critical)
**All Python commands MUST be run in the virtual environment:**

```bash
# Activate virtual environment (required before any Python commands)
source .venv/bin/activate  # macOS/Linux
.venv\Scripts\activate     # Windows

# Verify activation - should show (.venv) in prompt and correct Python path
which python  # Should show path in .venv directory
```

### Common Commands

```bash
# Run main trading program
python main.py

# Update stock data (1 day by default)
python main.py
# Then select menu option 2

# Run backtesting
python main.py
# Then select menu option 9

# Run specific tests
python test_roce.py
python test_6month_avg.py

# Install new packages
pip install package_name
pip freeze > requirements.txt
```

### Windows-specific
```bash
# Auto-run scripts (handles venv activation)
run.bat
install_windows.bat
install_windows.ps1
```

## Architecture

### Core System Structure
```
main.py                    # Entry point with interactive menu
├── JjalJjalE             # Main trading orchestrator class
├── db/                   # SQLite database layer
│   ├── stock_db.py       # Stock data storage/retrieval
│   ├── stock_finance_info.py
│   └── stock_market_info.py
├── quant/                # Trading strategies and analysis
│   ├── quant_strategy.py  # Strategy1/Strategy2 implementations
│   ├── quant_backtesting.py
│   └── market_trend.py    # Market analysis and visualization
├── screener/             # Stock filtering and selection
│   └── stock_screener.py  # KOSPI200/KOSDAQ150 screening
└── sys_trading/          # External API integration
    └── ls_security_openapi.py # LS Securities trading API
```

### Key Classes and Responsibilities

**JjalJjalE** (main.py:17): Central orchestrator
- Manages trading lifecycle (data update → analysis → execution)
- Coordinates between components (DB, API, strategies)
- Handles Telegram notifications and error recovery

**StockDB** (db/stock_db.py:9): SQLite data layer
- Stores historical OHLCV data with technical indicators
- Optimized with WAL mode and indexing
- Converts between API formats and pandas DataFrames

**QuantStrategy** (quant/quant_strategy.py:12): Strategy engine
- **strategy1()**: 5MA/60MA crossover + MACD + RSI + distance filters
- **strategy2()**: Weekly MA-based with 50% gain limit
- **check_buy_signal()**: Intraday entry timing (price > prev_close, curr_price == high)
- **check_sell_signal()**: 3% stop-loss + trend-based exits

**LSSecurityOpenAPI** (sys_trading/ls_security_openapi.py:19): Trading execution
- OAuth token management with auto-refresh
- Order placement and status monitoring
- Real-time and historical data fetching
- Account balance and position management

**MarketTrend** (quant/market_trend.py): Market analysis
- Generates trend visualizations (PBR, foreign buying, credit trends)
- Creates PNG charts sent via Telegram
- Monitors market-wide indicators

### Data Flow
1. **Data Collection**: LSSecurityOpenAPI fetches OHLCV → StockDB stores
2. **Strategy Analysis**: QuantStrategy analyzes stored data → generates signals  
3. **Trade Execution**: JjalJjalE coordinates buy/sell via LSSecurityOpenAPI
4. **Monitoring**: Real-time position tracking and Telegram notifications

### Trading Schedule (execute_strategy1)
- **08:30**: Token refresh and data update
- **09:00-15:15**: Sell-only period (exit positions)
- **15:15-15:20**: Buy-only period (enter new positions)
- **16:00**: Generate market trend reports

## Configuration

### Required Settings (config.ini)
```ini
[telegram]
T_BOT_TOKEN = your_telegram_bot_token
T_CHAT_ID = your_telegram_chat_id

[ls_security]
APP_KEY = your_ls_security_app_key  
APP_SECRET = your_ls_security_app_secret
```

### Trading Parameters (main.py:42-43)
```python
self.amount_per_stock = 500000      # 50만원 per position
self.max_num_buy_stocks = 10        # Max 10 concurrent positions
```

## Testing and Development

### Run Tests
```bash
source .venv/bin/activate
python test_roce.py        # ROE/ROCE analysis test
python test_6month_avg.py  # Moving average test
```

### Debug Trading Logic
- Strategy signals: Use QuantStrategy methods directly with historical data
- API responses: Enable detailed logging in ls_security_openapi.py
- Database queries: Use StockDB methods in isolation

### Backtesting
```python
from quant.quant_backtesting import QuantBacktesting
backtester = QuantBacktesting("20240101", "20241231", "strategy1")
backtester.run()
```

## Dependencies

Core packages (see requirements.txt):
- **pandas/numpy**: Data manipulation and analysis
- **pandas-ta**: Technical analysis indicators  
- **yfinance/pykrx**: Market data sources
- **python-telegram-bot**: Notification system
- **matplotlib**: Chart generation
- **requests/beautifulsoup4**: API calls and web scraping

## Common Issues

1. **ModuleNotFoundError**: Ensure virtual environment is activated
2. **Token expires**: LSSecurityOpenAPI auto-refreshes OAuth tokens
3. **Missing data**: Run data update (menu option 2) before trading
4. **API rate limits**: Built-in delays between API calls (time.sleep)

# 개발 가이드

## 🚨 필수 규칙: 가상환경 사용

**모든 Python 명령은 반드시 가상환경에서 실행해야 합니다!**

### 가상환경 활성화

```bash
# macOS/Linux
source .venv/bin/activate

# Windows
.venv\Scripts\activate
```

### 가상환경 확인

활성화가 제대로 되었는지 확인:
```bash
# 터미널 프롬프트에 (.venv) 표시 확인
# Python 경로 확인
which python  # macOS/Linux
where python  # Windows

# 결과 예시: /Users/username/Workspace/jjaljjal2/.venv/bin/python
```

## 🛠 개발 환경 설정

### 1. 초기 설정
```bash
# 가상환경 생성 (최초 1회만)
python3 -m venv .venv

# 가상환경 활성화
source .venv/bin/activate

# 의존성 설치
pip install -r requirements.txt
```

### 2. 일상 개발 워크플로우
```bash
# 1. 가상환경 활성화 (매번 필수!)
source .venv/bin/activate

# 2. 개발/테스트 작업
python test_6month_avg.py
python main.py

# 3. 새로운 패키지 설치 시
pip install 새패키지명
pip freeze > requirements.txt  # requirements.txt 업데이트
```

## 🧪 테스트 실행

```bash
# 가상환경 활성화 후
source .venv/bin/activate

# 특정 테스트 실행
python test_6month_avg.py
python test_roce.py

# 메인 프로그램 실행
python main.py
```

## 📦 패키지 관리

### 새 패키지 추가
```bash
source .venv/bin/activate
pip install 패키지명
pip freeze > requirements.txt
```

### 패키지 업데이트
```bash
source .venv/bin/activate
pip install --upgrade 패키지명
pip freeze > requirements.txt
```

## 🚫 하지 말아야 할 것들

❌ 가상환경 없이 Python 명령 실행
```bash
# 잘못된 예시
python main.py  # 가상환경 활성화 없이 실행
```

❌ 시스템 Python에 패키지 설치
```bash
# 잘못된 예시
pip install pandas-ta  # 가상환경 활성화 없이 설치
```

## ✅ 올바른 방법

```bash
# 1. 항상 가상환경 먼저 활성화
source .venv/bin/activate

# 2. 프롬프트에 (.venv) 표시 확인
(.venv) username@computer:~/Workspace/jjaljjal2$

# 3. Python 명령 실행
python main.py
python test_6month_avg.py
pip install 새패키지
```

## 🔧 문제 해결

### ModuleNotFoundError 발생 시
```bash
# 1. 가상환경 활성화 확인
source .venv/bin/activate

# 2. Python 경로 확인
which python

# 3. 패키지 재설치
pip install -r requirements.txt
```

### 가상환경이 손상된 경우

```bash
# 가상환경 삭제 후 재생성
rm -rf .venv
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 📋 체크리스트

개발 시작 전 확인사항:
- [ ] `.venv` 디렉토리 존재 확인
- [ ] `source .venv/bin/activate` 실행
- [ ] 터미널에 `(.venv)` 표시 확인
- [ ] `which python`으로 경로 확인
- [ ] 필요한 패키지 설치 확인

이 가이드를 항상 참고하여 가상환경에서 작업하세요!
