# JjalJjal2

JjalJjal2 is a command-line application for researching, backtesting, and trading Korean equities. It stores market data in SQLite, connects to LS Securities OpenAPI for quotes and live orders, and generates screening, market analysis, and trade reports. The interactive menu is in Korean. The menu numbers in this guide match the prompts in the application.

> **Live trading.** The application can send real market orders. Use the backtests to validate the strategy and review the live-trading options before running them against a brokerage account.

## Getting started

Use Python 3.12, the version used in the local development environment. Run the commands from the repository root so the application can find its configuration, ticker lists, and databases.

### macOS and Linux

```bash
git clone https://github.com/jongheeyun/jjaljjal2.git
cd jjaljjal2
python3 -m venv .venv-1
source .venv-1/bin/activate
python -m pip install -r requirements.txt
cp config.example.ini config.ini
```

### Windows

Run these commands in Command Prompt.

```bat
git clone https://github.com/jongheeyun/jjaljjal2.git
cd jjaljjal2
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
copy config.example.ini config.ini
```

After filling in your settings, you can also launch the application with `run.bat`. See the [Windows setup guide](WINDOWS_SETUP.md).

### Configuration

Fill in the sections for your workflow in the local copy of the [configuration template](config.example.ini). Keep `config.ini`, credentials, tokens, and account information out of Git and application logs.

| Section | What it controls |
| --- | --- |
| `[ls_security]` | LS Securities OpenAPI credentials for authentication, quotes, historical prices, account queries, and live orders. |
| `[telegram]` | Bot credentials and the destination chat for messages, charts, and reports. |
| `[pykrx-openapi]` | KRX Open API access for the workflows that fetch KRX data. |
| `[strategy1]` | Candidate CSV (`candidated_stock_list`), budget per stock (`amount_per_stock`), and position limit (`max_num_buy_stocks`). |
| `[strategy_trend]` | Budget per stock and position limit for the trend-following workflow. |

To run Strategy 2 from the menu, add this section to `config.ini`. Both the backtest and live mode read these values.

```ini
[strategy2]
max_positions = 10
max_position_pct = 0.15
risk_per_trade = 0.01
reduced_entry_budget_multiplier = 0.50
```

These settings allow up to 10 concurrent positions and cap each position at 15% of account equity. With a 7% initial stop, position sizing targets at most 1% of account equity at risk per trade. The next entry uses half of its normal budget when the previous completed trade failed to qualify as a realized 3R win.

### Launch the menu

```bash
python main.py
```

| Option | Action |
| --- | --- |
| `1` | Show LS Securities account information. |
| `2` | Update historical stock data. Enter a number of daily bars or `0` for a full history refresh. |
| `3` | Open market analysis. Choose `a` for the full report, `c` for Strategy 3 candidates, or `21` for the Qullamaggie screen. |
| `4` | Run Strategy 1 live. |
| `5` | Run trend-following monitoring, which can execute stop-loss sell orders. |
| `8` | Check the local stock database. |
| `9` | Run the Strategy 1 backtest. |
| `10` | Send sell orders for account holdings. |
| `11` | Run the Strategy 2 backtest. |
| `12` | Generate and send the monthly Strategy 2 investment report. |
| `13` | Run Strategy 2 on the live account after entering `LIVE`. |
| `14` | Run the weekly or monthly Strategy 3 backtest. |
| `15` | Update foreign investor flow data and open the charts. |
| `q` | Quit. |

A fresh checkout needs historical prices for backtests and database-backed screens. Use option `2` to populate `db/stock.db` before running them. The shared `stock_price` table stores daily OHLCV, trading value, and investor flows by ticker and date.

## Strategies and backtests

### Strategy 1

Strategy 1 checks a configured candidate list using daily volume and weekly price trends. Entries require volume of at least twice the previous five-session average, price at least 5% above both the 5-week and 60-week moving averages, a price between the previous close and 10% above it, and a price within 10% of the session high. The configured position limit also applies.

The strategy checks exits from 09:00 until 15:00 and checks entries from 15:00 through 15:20. Exit triggers include a 7% loss from entry, a weekly close more than 2% below the 5-week moving average, a 7% drop from the previous daily close, or a weekly Slow Stochastic sell signal. The post-market routine runs market analysis at or after 16:00 and refreshes the candidate CSV at or after 19:00.

The Strategy 1 backtest simulates up to 10 positions at KRW 4 million per stock, using the first 100 KOSPI 200 tickers and first 100 KOSDAQ 150 tickers in the repository lists. Results are shown before fees and taxes.

### Trend-following monitoring

The monitoring workflow looks for new 52-week or 20-session highs, volume of at least 2.5 times the prior five-session average, and three-month relative strength above 100 against the KOSPI. Candidate reports show a suggested position size of one-third or two-thirds of the per-stock budget based on the KOSPI's position relative to its 5-week moving average.

A 7% loss triggers a full market sell. Breaks below the 5-week or 20-day moving average, a Slow Stochastic sell signal, and a 10% drop from the prior close generate alerts. While this workflow runs, it sends high-volume reports at 10:00 and 13:00, candidate reports at 11:00 and 14:00, and a market report at 14:30. These times apply to menu option `5`.

### Strategy 2

Strategy 2 is a KOSPI 200 trend-following strategy. It looks for 52-week highs and 20-session breakouts above the 60-day and 5-week moving averages, with elevated volume, sufficient trading value, and positive relative strength against the KOSPI. The KOSPI's 25-day moving average and a 15% cap on the stock's gain from the previous close also apply. The backtest uses completed daily bars and models entry at the next session's open. Live entry checks, when enabled, use LS Securities intraday quotes and cumulative volume.

**New live buy orders are paused by default.** The live workflow continues to manage Strategy 2 positions and refresh market data.

| Local time | Strategy 2 live workflow |
| --- | --- |
| 08:00 | Refresh the latest five daily bars for the configured KOSPI 200, KOSDAQ 150, and ETF lists before loading the strategy's data. A later start begins the refresh immediately. |
| 09:00 | Begin checking stops on existing Strategy 2 holdings after the opening refresh completes. |
| 11:00 | Begin scanning KOSPI 200 entry candidates if live buys are enabled. |
| 15:00 | Evaluate moving-average exits. |
| 15:20 | End the intraday trading loop. |

The initial stop is 7% below entry (1R). At a 14% gain (2R), the stop moves to breakeven. After a 21% gain (3R), a break below the 10-day average can sell 20% of the original position, a break below the 20-day average can bring cumulative sales to 50%, and a break below the 60-day average exits the remainder. Three consecutive initial stop-outs pause new entries for seven days.

Strategy 2 keeps position quantities and partial-exit state in `data/strategy2_live_state.json` and manages only the shares it owns. It stops for manual review if it cannot reconcile positions or confirm an order fill. Check LS Securities order and fill history before restarting after an uncertain fill. Confirmed trades are sent to Telegram after the state is saved. See the [project context](PROJECT_CONTEXT.md) for the full strategy rules and operating details.

### Strategy 3

The candidate screen evaluates weekly and monthly Slow Stochastic (20, 10, 5) and MACD on the KOSPI 200 and KOSDAQ 150 lists. It can include the current, unfinished period. Open it from `3 → c` or from the full market analysis at `3 → a`.

The backtest uses completed weekly or monthly bars and reads SQLite data through yesterday in Korea Standard Time. An upward stochastic crossover triggers the first buy at 10% of the position budget. If the position remains open, the simulation adds 20%, 30%, and 40% at seven-day intervals using the next available close when needed. A downward crossover or a daily close at least 7% below the weighted average entry price closes the position. The backtest assumes fills at the relevant closing prices and uses a read-only stock database.

Run it from menu option `14` or from the command line. Use `--timeframe monthly` for monthly bars.

```bash
python -m quant.strategy3_backtesting --start 20250101 --timeframe weekly
```

Reports are saved to `data/strategy3_backtest/` by default. They include an HTML dashboard, a summary JSON file, and CSVs for completed trades, open positions, staged buys, daily equity, and diagnostics. Use `--db` and `--output-dir` to change the input and output paths.

## Market analysis and reports

### Text reports for AI tools

Menu `3 → a` and scheduled runs of the full dashboard create two UTF-8 files. Open the links at the top of the dashboard or find the files under `reports/` in the ZIP. Local copies remain in `data/market_reports/YYYYMMDD_HHMMSS/` after cleanup.

- Give **`market_report.json`** to a file-reading tool for a full analysis. It contains the tables, notes, full chart history, MA200 screening results and per-stock Qullamaggie diagnostics. For large files, ask the tool to load the JSON and inspect each entry under `reports` separately.
- Use **`market_report.md`** for a smaller input. It includes the main tables and the latest 20 rows of each chart. The full per-stock diagnostics are in the JSON.

Each JSON entry records its source filename and conversion status. Check the original collection warnings even when conversion succeeded. Table rows follow `columns` order. Stock codes retain leading zeros. Chart values preserve the underlying numbers, with `null` for missing data. The KOSPI 200 cash-flow summary displays rounded amounts. The export uses the existing data and sends no requests to AI services.

Full runs also collect JSON-only data in `value_analysis` (schema version 2). Check `coverage` for valid counts, then inspect `stocks` for EPS forecasts and revisions, estimated forward P/E, annual valuation samples, quarterly financials, flows relative to market cap, drawdown from the 52-week high and additional KOSDAQ diagnostics. The research universe uses the project's KOSPI list and the Korea Investment & Securities KOSDAQ 150 membership file. A failed membership check falls back to the local list with a warning.

FnGuide supplies reported quarterly operating income and the matching revenue used to calculate margins. The report excludes estimates and provisional results from this calculation. Yahoo Finance supplies cash flow, balance sheet data and EPS estimates. FnGuide fills missing 2026–2028 annual EPS forecasts. For 2028, FnGuide revisions require matching fiscal periods, accounting basis, observation dates and current EPS. The company monitor supplies `forward.per_12m` and `forward.pbr_12m` directly from its `Fwd. 12M(E)` column. The separate `estimated_per_12m` uses a two-year Yahoo EPS blend. Missing values remain null.

Check `coverage.complete_10d_flow` for stocks with complete ten-session totals for both investor groups. The report uses the market cap on the final session and compares that close with the high over the last 52 weeks. Historical P/E and P/B use up to five fiscal year-end observations from Stock Analysis or Yahoo Finance. The public FnGuide and Naver charts checked did not supply five years of daily multiples. Extra market data requests can extend the run. The local cache is under `data/market_reports/cache/`. These diagnostics do not change the trading universe or place orders.

### Scheduled Telegram reports

The main menu starts these weekday report jobs independently of Strategy 2 live trading. Times follow the computer's local clock. For Korean market hours, set the host to Korea Standard Time and keep the program running before the scheduled times. Check market holidays separately.

| Local time | Report |
| --- | --- |
| 10:00 and 14:30 | KOSPI 200 stocks with cumulative intraday volume at least 1.5 times their average volume over the previous 10 sessions. The scheduled time starts quote collection. |
| 15:30 | Strategy 2 daily trade CSV and HTML report. |
| 16:00 | Full market analysis, equivalent to menu `3 → a`, packaged as a Telegram ZIP. |

The market dashboard includes market breadth with an MA200 screen, Strategy 3 candidates, a Qullamaggie-style screen for KOSPI 200 setups and breakouts, and investor-flow charts. The high-volume scheduler saves its reports and delivery diagnostics under `data/strategy2_high_volume/`. Strategy 2's monthly trade report is available from option `12`.

### Foreign investor flows

Menu option `15` fills gaps in the local cache from January 1, 2024 through yesterday in Korea Standard Time and opens an offline HTML report. The initial view shows the latest three months. The report plots foreign net purchases in the KOSPI cash market and KOSPI 200 futures alongside the KOSPI 200 index. It also compares daily, five-session, and 20-session KOSPI 200 cash-market net purchases with the same totals excluding Samsung Electronics and SK hynix. The full market-analysis ZIP includes the investor-flow charts.

```bash
python main.py init
python main.py update --refresh-recent
python main.py validate
python main.py chart --open --period 1y --csv
python main.py chart --from 2026-01-01 --to 2026-10-31 --bar 20sum
```

- The default cache is `data/foreign_flow/foreign_flow.db`, with raw source records and normalized data stored separately. Set a different cache or report directory with `--db` or `--output-dir`.
- The default bars show a 20-session average of combined cash and futures flows. The two lines show 60-session and 120-session averages of that series. Switch the bars to `daily` or `20sum` or use the split cash and futures view in the chart. The date range, legend, and tooltips work offline.
- The KOSPI 200 cash-flow summary and tooltips display amounts rounded to the nearest KRW 10 billion. The chart coordinates and rolling sums use full precision. Missing sessions are shown as gaps and can leave rolling values unavailable.
- Use the chart's camera button to export PNG. For command-line PNG export, install Chrome and `python -m pip install "kaleido>=1,<2"`, then pass `--png`.
- LS Securities supplies KRX KOSPI cash flows (`t1665`), KOSPI 200 futures flows (`t1664`, market code `3`), and KOSPI 200 index closes (`t8429`, index code `101`). The flow series contain daily net amounts. The futures feed has recently been observed to return up to about 1,000 rows.
- The separate KOSPI Composite Index series uses KRX Open API. Set an approved key through `KRX_API_KEY`, `KRX_OPENAPI_KEY`, or `[pykrx-openapi] API_KEY`, in that order of precedence.

### Cup-and-handle screener

Run a one-time KOSPI 200 screen using live quotes and stored daily history.

```bash
python run_screener.py --now
```

The screen checks for volume at least 1.5 times the prior five-session average, a price above the 5-day moving average, and a price at or above the prior close. Its pattern rules look back up to 120 sessions, with a cup depth of 15–50%, a 20–120-session cup duration, a right peak within 80–120% of the left peak, a handle retracement of at most 20%, and a price within 10% of the right peak. The report ranks up to 20 matches with three-month relative strength above 100 against the KOSPI and sends the HTML to Telegram.

```bash
python run_backtest_screener.py --start 20251001 --end 20251231 --step 5
```

The screener backtest resamples candidates every five trading sessions by default and tracks the highest-ranked matches. It uses a 21% profit target and a 7% stop, and reports results at the midpoint and end of the requested period.

## Repository layout

| Path | Purpose |
| --- | --- |
| `main.py` | Interactive menu, report scheduling, and foreign-flow command dispatch. |
| `db/stock_db.py` | Shared SQLite storage for stock prices and investor flows. |
| `quant/` | Indicators, strategy engines, position management, backtests, screeners, and HTML reports. |
| `quant/market_trend.py` | Market analysis and dashboard generation. |
| `quant/foreign_flow.py`, `quant/foreign_flow_report.py` | Foreign-flow collection, caching, validation, and chart rendering. |
| `screener/` | Ticker-list loaders and the KOSPI 200, KOSDAQ 150, and ETF universes. |
| `sys_trading/` | LS Securities API integration and Telegram notifications. |
| `tests/` | Automated tests for strategies, market data, command paths, and reports. |

LS Securities provides brokerage and market data. Other workflows use Yahoo Finance, KRX, pykrx, and FnGuide for indices, exchange rates, market statistics, and company data.

## Development

With the environment activated, run the test suite from the repository root.

```bash
python -m pytest -q tests
```

The automated suite uses simulated orders and notifications. See the [development guide](DEVELOPMENT.md) and [project context](PROJECT_CONTEXT.md).

## License

This project was developed for personal use.
