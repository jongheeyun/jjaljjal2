# CLAUDE.md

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
source /Users/jongheeyun/Workspace/jjaljjal2/.venv-1/bin/activate  # macOS/Linux
# source .venv-1/bin/activate  (Alternative)

# Windows
.venv-1\Scripts\activate     # Windows

# Verify activation - should show (.venv-1) in prompt and correct Python path
which python  # Should show path in .venv-1 directory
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
main.py                    # Entry point with interactive menu (Options 11 & 12 integrated)
├── JjalJjalE             # Main trading orchestrator class
├── run_screener.py        # Cup with Handle real-time screener standalone script
├── run_backtest_screener.py # Screener performance backtest standalone script
├── db/                   # SQLite database layer
│   ├── stock_db.py       # Stock data storage/retrieval
│   ├── stock_finance_info.py
│   └── stock_market_info.py
├── quant/                # Trading strategies and analysis
│   ├── quant_strategy.py  # Strategy1/Strategy2 & Cup-with-Handle screener
│   ├── quant_backtesting.py # Auto-trading strategy backtester
│   ├── screener_backtesting.py # Modular screener performance backtester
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

**ScreenerBacktester** (quant/screener_backtesting.py): Extensible Screener Backtester
- Decoupled from strategy logic using Strategy Injection pattern.
- Simulates historical screening dates and tracks forward returns (5d, 20d, 60d) via SQLite DB.
- Caps downside with -7% stop-loss, leaves upside uncapped, and computes wins as return >= 21%.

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
source /Users/jongheeyun/Workspace/jjaljjal2/.venv-1/bin/activate
python test_roce.py        # ROE/ROCE analysis test
python test_6month_avg.py  # Moving average test
```

### Debug Trading Logic
- Strategy signals: Use QuantStrategy methods directly with historical data
- API responses: Enable detailed logging in ls_security_openapi.py
- Database queries: Use StockDB methods in isolation

### Backtesting

**1. Auto-trading Strategy Backtest**
```python
from quant.quant_backtesting import QuantBacktesting
backtester = QuantBacktesting("20240101", "20241231", "strategy1")
backtester.run()
```

**2. Screener Performance Backtest**
```python
from quant.screener_backtesting import ScreenerBacktester
backtester = ScreenerBacktester(
    start_date="20251001",
    end_date="20251231",
    strategy_name="새로운 컵앤핸들 전략",
    candidate_check_func_name="is_new_strategy_candidate"
)
backtester.run_backtest(step_days=5)
```
Or via terminal script:
```bash
python run_backtest_screener.py --start 20251001 --end 20251231 --step 5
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