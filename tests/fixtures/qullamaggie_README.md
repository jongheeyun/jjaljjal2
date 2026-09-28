# Synthetic first-base fixture

These are frozen synthetic observations, not Korean market history or investment results.

- `qullamaggie_bars.csv`: 401 explicit OHLCV/turnover rows. Every turnover value is in KRW.
- `qullamaggie_calendar.csv`: the matching synthetic weekday calendar, flat benchmark and explicit week ends. It intentionally does not claim to model KRX holidays.
- Basis: one consistent synthetic price/volume unit; no corporate actions in the base fixture. Tests also apply an identical 2:1 price/volume transformation.
- Last day: 2026-09-23; previous setup: 2026-09-22.
- Pole: close 10,000 → 15,000 (+50%); peak high/Pivot 15,200.
- Previous setup: 19 base sessions; no prior 8%/5-day pullback; late volume 500,000 versus pole mean 1,000,000.
- Last day: O/H/L/C = 15,200 / 15,700 / 15,100 / 15,600, volume 1,500,000.
- Expected: previous observed WATCH passes, current WATCH fails, current observed breakout passes, lifecycle CONSUMED, `order_eligible=false`.

Tests introduce missing bars, invalid OHLC, conflicting duplicates, a second pullback, a weak-volume breakout, and future observations into copies. This validates the observed-data profile. It does not certify absent real-world listing/status/adjustment metadata or investment performance.
