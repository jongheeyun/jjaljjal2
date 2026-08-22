# CLAUDE.md

This file provides repository-specific guidance for coding agents.

## Project Overview

JjalJjal2 is a CLI-based Korean stock trading and analysis system. It combines:

- Historical and real-time market data from LS Securities OpenAPI
- Local OHLCV and investor-flow storage in SQLite
- Strategy 1 automated trading
- Trend-following monitoring and Telegram reports
- KOSPI200 Cup-with-Handle screening
- Trading-strategy and screener backtesting
- Market-wide charts and reports

This project can place real market orders. Do not run `main.py` or instantiate
`LSSecurityOpenAPI` during tests unless network access and live trading behavior are
explicitly intended. Mock token and order requests in automated tests.

## Development Environment

All Python commands must run in the repository virtual environment.

```bash
# macOS/Linux (current repository environment)
source .venv-1/bin/activate

# Windows
.venv\Scripts\activate

# Verify
which python  # macOS/Linux
where python  # Windows
```

Install dependencies with:

```bash
pip install -r requirements.txt
```

## Common Commands

```bash
# Interactive main menu
python main.py

# Run the KOSPI200 Cup-with-Handle screener once
python run_screener.py --now

# Run the screener backtest
python run_backtest_screener.py --start 20251001 --end 20251231 --step 5

# Run the tracked pytest module
pytest test_market_breadth.py
```

The current `main.py` menu exposes account information, data update, market trend
analysis, Strategy 1, trend-following monitoring, DB checks, Strategy 1 backtesting,
and sell-all. Cup-with-Handle scheduler/backtest methods exist but are not wired to
menu options; use their standalone scripts.

## Architecture

```text
main.py                         # Interactive entry point and orchestration
├── db/stock_db.py              # SQLite OHLCV/investor-flow storage
├── quant/quant_strategy.py     # Technical indicators and signal rules
├── quant/strategy_executor.py  # BaseStrategy and live Strategy 1 execution
├── quant/strategy_trend.py     # Trend candidate reports and sell monitoring
├── quant/quant_backtesting.py  # Strategy 1 portfolio backtest
├── quant/screener_backtesting.py # Cup-with-Handle screener backtest
├── quant/market_trend.py       # Market-wide analysis and HTML/chart reports
├── screener/stock_screener.py  # KOSPI200/KOSDAQ150/ETF universes
├── sys_trading/ls_security_openapi.py # LS Securities REST integration
└── sys_trading/telegram_notifier.py   # Telegram messages and reports
```

### Runtime data flow

1. `LSSecurityOpenAPI` fetches historical or current quotes.
2. `StockDB` stores historical rows in `db/stock.db` and returns DataFrames.
3. Strategy classes combine stored history with the current quote.
4. `JjalJjalE` delegates signals and market orders to the selected strategy.
5. Results, warnings, HTML reports, and charts are sent through Telegram.

## Current Trading Behavior

### Strategy 1

Strategy 1 reads its candidate CSV and sizing from `[strategy1]` in `config.ini`.

Live buy conditions:

- Current volume is at least 2x the previous five-session average.
- Price is at least 5% above both the weekly 5-week and 60-week averages.
- Price is between the previous close and 110% of the previous close.
- Price has not fallen more than 10% from the current session high.
- The configured maximum position count is not exceeded.

Live sell conditions:

- 7% loss from the purchase price.
- Weekly close is at least 2% below the weekly 5-week average.
- 7% decline from the previous close.
- Weekly Stochastic Slow sell signal.

Current schedule in `main.py`:

- Before 08:00: wait; then refresh the LS token and synchronize daily data.
- 09:00–15:00: sell checks only.
- 15:00–15:20: buy checks only.
- After 16:00: market-trend reports.
- After 19:00: refresh the next candidate CSV.

### Trend-following monitoring

- Automatically sells the full position only at a 7% loss.
- Sends advisory alerts for weekly 5-week MA, daily 20-day MA, weekly
  Stochastic, and 10% daily-decline conditions.
- Sends high-volume reports at 10:00 and 13:00, candidate reports at 11:00 and
  14:00, and a complete market report at 14:30.

### Cup-with-Handle screener

The standalone screener analyzes KOSPI200 stocks using:

- Volume at least 1.5x the previous five-session average
- Close above the 5-day average and not below the previous close
- A 15–50% cup depth, similar left/right peaks, a handle retracement no deeper
  than 20%, and price near the right peak
- 3-month relative strength above the KOSPI

It ranks eligible stocks by 3-month relative strength, keeps the top 20, and
sends an HTML report through Telegram.

## Backtesting

- `QuantBacktesting` tests Strategy 1 over the first 100 KOSPI200 and first 100
  KOSDAQ150 members, with up to 10 positions and KRW 4,000,000 per position.
- `ScreenerBacktester` samples detection dates at `step_days`, ranks the top 20
  relative-strength candidates, and simulates +21% take-profit / -7% stop-loss
  outcomes through the midpoint and end of the requested period.
- The current Strategy 1 backtest does not explicitly deduct commissions or taxes.

## Configuration and Secrets

Copy `config.example.ini` to `config.ini` and fill every section used by the
selected feature. `config.ini` is ignored and must never contain values committed
to Git.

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
```

`LSSecurityOpenAPI` raises a clear error when the file, `[ls_security]` section,
credentials, or real values are missing. Never hardcode API credentials in Python,
tests, logs, or documentation.

## Dependencies and Operational Notes

- pandas/numpy/pandas-ta: data manipulation and indicators
- yfinance/pykrx/pykrx-openapi: market and index data
- requests/BeautifulSoup: LS REST calls and scraping
- python-telegram-bot: notifications
- matplotlib: charts

The external APIs have rate limits; preserve the existing request delays when
changing collection loops. The main orchestration mixes asyncio with blocking
`sleep` and synchronous API calls, so review scheduling effects carefully.
