"""Offline Strategy 3 stochastic crossover backtest using completed period bars.

Signal-day close fills are a research assumption. Buys use 10/20/30/40 percent
of a fixed stock budget, one week apart. Stops use daily closes against the
quantity-weighted average buy price. No broker or notification is used here.
"""

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from html import escape
import json
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd


TIMEFRAMES = {"weekly": "W-FRI", "monthly": "ME"}
BUY_STAGE_WEIGHTS = (1, 2, 3, 4)
BUY_INTERVAL_DAYS = 7
TRADE_COLUMNS = ["ticker", "name", "entry_date", "exit_date", "entry_price",
                 "exit_price", "quantity", "pnl", "return_pct", "reason",
                 "first_entry_price", "buy_count", "invested_amount"]
OPEN_COLUMNS = ["ticker", "name", "entry_date", "entry_price", "quantity",
                "last_price", "price_date", "unrealized_pnl", "first_entry_price",
                "buy_count", "processed_stages", "invested_amount", "stop_price",
                "reserved_budget", "next_buy_date"]
BUY_COLUMNS = ["ticker", "name", "entry_date", "date", "stage", "budget_pct",
               "stage_budget", "price", "quantity", "amount", "commission",
               "total_cost", "total_quantity", "average_entry_price", "status"]


@dataclass
class _StagedPosition:
    entry_date: pd.Timestamp
    budget: Decimal
    first_entry_price: float
    quantity: int = 0
    gross_cost: Decimal = Decimal("0")
    entry_cost: Decimal = Decimal("0")
    next_stage: int = 0
    buy_count: int = 0
    next_buy_date: pd.Timestamp = None

    @property
    def average_price(self):
        return float(self.gross_cost / self.quantity) if self.quantity else 0.0

    @property
    def reserved_budget(self):
        return self.budget * sum(BUY_STAGE_WEIGHTS[self.next_stage:]) / 10


def parse_start_date(value):
    if not re.fullmatch(r"\d{8}", value):
        raise ValueError("시작일은 YYYYMMDD 형식이어야 합니다.")
    try:
        return pd.Timestamp(datetime.strptime(value, "%Y%m%d"))
    except ValueError as exc:
        raise ValueError("존재하지 않는 시작일입니다.") from exc


@dataclass(frozen=True)
class Strategy3BacktestConfig:
    initial_capital: float = 40_000_000
    position_budget: float = 4_000_000
    max_positions: int = 10
    commission_rate: float = 0.0

    def __post_init__(self):
        for key in ("initial_capital", "position_budget"):
            if not np.isfinite(getattr(self, key)) or getattr(self, key) <= 0:
                raise ValueError(f"{key} must be positive and finite")
        if isinstance(self.max_positions, bool) or not isinstance(self.max_positions, int) or self.max_positions < 1:
            raise ValueError("max_positions must be a positive integer")
        if not np.isfinite(self.commission_rate) or not 0 <= self.commission_rate < 1:
            raise ValueError("commission_rate must be in [0, 1)")


@dataclass
class Strategy3BacktestResult:
    start_date: str
    end_date: str
    timeframe: str
    config: Strategy3BacktestConfig
    trades: pd.DataFrame
    open_positions: pd.DataFrame
    equity: pd.DataFrame
    buy_ledger: pd.DataFrame
    diagnostics: pd.DataFrame
    skipped_entries: int
    skipped_additions: int

    @property
    def summary(self):
        final = float(self.equity.iloc[-1]["equity"])
        values = pd.Series([self.config.initial_capital] + self.equity["equity"].tolist())
        mdd = float(((values / values.cummax()) - 1).min() * -100)
        return {
            "start_date": self.start_date, "end_date": self.end_date,
            "actual_first_date": str(self.equity.iloc[0]["date"]),
            "actual_last_date": str(self.equity.iloc[-1]["date"]),
            "timeframe": self.timeframe, "stochastic": [20, 10, 5],
            "strategy_version": "STAGED_BUY_10_20_30_40_V1",
            "buy_stage_pct": [10, 20, 30, 40], "buy_interval_calendar_days": BUY_INTERVAL_DAYS,
            "stop_reference": "quantity_weighted_average_price_excluding_fees",
            "config": asdict(self.config), "final_equity": final,
            "total_return_pct": (final / self.config.initial_capital - 1) * 100,
            "max_drawdown_pct": mdd, "completed_trades": len(self.trades),
            "win_rate_pct": float((self.trades["pnl"] > 0).mean() * 100) if len(self.trades) else 0.0,
            "realized_pnl": float(self.trades["pnl"].sum()),
            "open_positions": len(self.open_positions), "skipped_entries": self.skipped_entries,
            "buy_executions": int(self.buy_ledger["status"].eq("FILLED").sum()),
            "skipped_additions": self.skipped_additions,
        }


def period_signals(history, calendar, end_date, timeframe):
    """Calculate 20/10/5 SMA stochastic on completed, gap-checked period bars.

    Calendar is the union of observed DB dates, not an official KRX calendar.
    A period ends on Friday/month-end; an unfinished last period is excluded.
    Its signal is mapped to its final observed daily close. Never forward-fill.
    """
    frequency = TIMEFRAMES[timeframe]
    aligned = history.reindex(calendar)
    valid = aligned[["high", "low", "close"]].notna().all(axis=1)
    bars = aligned.resample(frequency).agg({"high": "max", "low": "min", "close": "last"})
    complete = valid.resample(frequency).min().fillna(False).astype(bool)
    # The first stored period may start partway through a week/month.
    if len(complete):
        complete.iloc[0] = False
    bars.loc[~complete, :] = np.nan
    # A stale DB must not make a truncated last week/month look complete just
    # because the requested cutoff is later. Holiday-shortened final periods
    # are conservatively excluded until subsequent DB observations exist.
    nominal_last_weekdays = bars.index - pd.to_timedelta(
        np.maximum(bars.index.dayofweek - 4, 0), unit="D",
    )
    bars = bars.loc[(bars.index <= end_date) & (nominal_last_weekdays <= calendar.max())]
    low = bars["low"].rolling(20).min()
    high = bars["high"].rolling(20).max()
    fast_k = 100 * (bars["close"] - low) / (high - low).replace(0, np.nan)
    slow_k = fast_k.rolling(10).mean()
    slow_d = slow_k.rolling(5).mean()
    ready = slow_k.notna() & slow_d.notna() & slow_k.shift().notna() & slow_d.shift().notna()
    buy = (slow_k.shift() < slow_d.shift()) & (slow_k > slow_d) & ready
    sell = (slow_k.shift() > slow_d.shift()) & (slow_k < slow_d) & ready
    last_days = pd.Series(calendar, index=calendar).resample(frequency).last()
    signals = pd.DataFrame({"signal": "NONE", "k": slow_k, "d": slow_d})
    signals.loc[buy, "signal"] = "BUY"
    signals.loc[sell, "signal"] = "SELL"
    signals.index = pd.DatetimeIndex(last_days.reindex(bars.index).values)
    signals = signals.loc[signals.index.notna()]
    return signals, {
        "completed_periods": len(bars), "ready_periods": int(ready.sum()),
        "buy_signals": int(buy.sum()), "sell_signals": int(sell.sum()),
        "status": "OK" if ready.any() else "INSUFFICIENT_HISTORY",
    }


class Strategy3Backtester:
    def __init__(self, config=None, signal_builder=period_signals):
        self.config = config or Strategy3BacktestConfig()
        self.signal_builder = signal_builder

    def _buy_stage(self, position, ticker, name, price, day):
        """Process one stage; unused rounding cash is not rolled into later stages."""
        stage = position.next_stage
        budget = position.budget * BUY_STAGE_WEIGHTS[stage] / 10
        gross_unit_cost = Decimal(str(price))
        unit_cost = gross_unit_cost * (1 + Decimal(str(self.config.commission_rate)))
        quantity = int(budget // unit_cost)
        amount = gross_unit_cost * quantity
        cost = unit_cost * quantity
        position.quantity += quantity
        position.gross_cost += amount
        position.entry_cost += cost
        position.next_stage += 1
        if quantity:
            position.buy_count += 1
        position.next_buy_date = (
            day + pd.Timedelta(days=BUY_INTERVAL_DAYS)
            if position.next_stage < len(BUY_STAGE_WEIGHTS) else None
        )
        row = {"ticker": ticker, "name": name, "entry_date": position.entry_date.strftime("%Y-%m-%d"),
               "date": day.strftime("%Y-%m-%d"), "stage": stage + 1,
               "budget_pct": BUY_STAGE_WEIGHTS[stage] * 10, "stage_budget": float(budget),
               "price": price, "quantity": quantity, "amount": float(amount),
               "commission": float(cost - amount), "total_cost": float(cost),
               "total_quantity": position.quantity, "average_entry_price": position.average_price,
               "status": "FILLED" if quantity else "SKIPPED_ZERO_QUANTITY"}
        return cost, row

    def run(self, stock_data, start_date, end_date, timeframe="weekly", ticker_names=None):
        start = parse_start_date(start_date)
        end = parse_start_date(end_date)
        if start > end:
            raise ValueError("시작일은 종료일보다 늦을 수 없습니다.")
        if timeframe not in TIMEFRAMES:
            raise ValueError("주기는 weekly 또는 monthly이어야 합니다.")
        names = ticker_names or {}
        data, diagnostics = {}, []
        for ticker, raw in sorted(stock_data.items()):
            frame = raw[["high", "low", "close"]].copy()
            frame.index = pd.to_datetime(frame.index).normalize()
            frame = frame.loc[frame.index <= end].sort_index()
            if frame.index.has_duplicates:
                raise ValueError(f"{ticker}: 중복 날짜가 있습니다.")
            frame = frame.apply(pd.to_numeric, errors="coerce").astype(float)
            valid = np.isfinite(frame).all(axis=1) & (frame > 0).all(axis=1)
            valid &= (frame["low"] <= frame["close"]) & (frame["close"] <= frame["high"])
            invalid_count = int((~valid).sum())
            frame.loc[~valid, :] = np.nan
            data[ticker] = frame
            diagnostics.append({"ticker": ticker, "name": names.get(ticker, ticker),
                                "invalid_daily_rows": invalid_count})
        calendar = pd.DatetimeIndex(sorted({day for frame in data.values() for day in frame.index}))
        days = calendar[(calendar >= start) & (calendar <= end)]
        if not len(days):
            raise ValueError("선택한 기간의 주가 데이터가 DB에 없습니다.")
        signals = {}
        for diagnostic in diagnostics:
            ticker = diagnostic["ticker"]
            signal_frame, info = self.signal_builder(data[ticker], calendar, end, timeframe)
            signals[ticker] = signal_frame["signal"].to_dict()
            diagnostic.update(info)
            prices = data[ticker]["close"].dropna()
            diagnostic["last_data_date"] = prices.index[-1].strftime("%Y-%m-%d") if len(prices) else ""
            diagnostic["missing_test_days"] = int(data[ticker].reindex(days)["close"].isna().sum())
        cash = Decimal(str(self.config.initial_capital))
        position_budget = Decimal(str(self.config.position_budget))
        holdings, marks, trades, equity, buy_ledger = {}, {}, [], [], []
        skipped_entries = skipped_additions = 0
        for day in days:
            prices = {}
            for ticker, frame in data.items():
                if day in frame.index and pd.notna(frame.at[day, "close"]):
                    prices[ticker] = float(frame.at[day, "close"])
                    marks[ticker] = (prices[ticker], day)
            sold = set()
            for ticker, position in list(holdings.items()):
                if ticker not in prices:
                    continue
                price = prices[ticker]
                # Cross-multiplication avoids rounding a weighted-average price
                # before deciding the exact -7% boundary. Fees affect P&L only.
                stop = Decimal(str(price)) * position.quantity <= position.gross_cost * Decimal("0.93")
                signal = signals[ticker].get(day)
                if stop or signal == "SELL":
                    proceeds = position.quantity * Decimal(str(price)) * (1 - Decimal(str(self.config.commission_rate)))
                    cash += proceeds
                    pnl = proceeds - position.entry_cost
                    trades.append({"ticker": ticker, "name": names.get(ticker, ticker),
                                   "entry_date": position.entry_date.strftime("%Y-%m-%d"), "exit_date": day.strftime("%Y-%m-%d"),
                                   "entry_price": position.average_price, "exit_price": price,
                                   "quantity": position.quantity, "pnl": float(pnl),
                                   "return_pct": float(pnl / position.entry_cost * 100),
                                   "reason": "STOP_LOSS" if stop else "STOCH_SELL",
                                   "first_entry_price": position.first_entry_price,
                                   "buy_count": position.buy_count, "invested_amount": float(position.entry_cost)})
                    del holdings[ticker]
                    sold.add(ticker)
            # Existing positions receive their reserved additions before new
            # entries. A sell above cancels every remaining stage for that lot.
            for ticker, position in sorted(holdings.items()):
                if ticker not in prices or position.next_buy_date is None or day < position.next_buy_date:
                    continue
                cost, row = self._buy_stage(position, ticker, names.get(ticker, ticker), prices[ticker], day)
                if cost > cash:
                    raise RuntimeError("분할 매수 예약 예산보다 현금이 부족합니다.")
                cash -= cost
                buy_ledger.append(row)
                if not row["quantity"]:
                    skipped_additions += 1
            for ticker, price in sorted(prices.items()):
                if ticker in holdings or ticker in sold or signals[ticker].get(day) != "BUY":
                    continue
                reserved = sum((position.reserved_budget for position in holdings.values()), Decimal("0"))
                if len(holdings) >= self.config.max_positions or cash - reserved < position_budget:
                    skipped_entries += 1
                    continue
                position = _StagedPosition(day, position_budget, price)
                cost, row = self._buy_stage(position, ticker, names.get(ticker, ticker), price, day)
                buy_ledger.append(row)
                if not position.quantity:
                    skipped_entries += 1
                    continue
                cash -= cost
                holdings[ticker] = position
            market_value = sum((position.quantity * Decimal(str(marks[ticker][0]))
                                for ticker, position in holdings.items()), Decimal("0"))
            reserved = sum((position.reserved_budget for position in holdings.values()), Decimal("0"))
            equity.append({"date": day.strftime("%Y-%m-%d"), "cash": float(cash),
                           "reserved_cash": float(reserved), "available_cash": float(cash - reserved),
                           "market_value": float(market_value), "equity": float(cash + market_value),
                           "positions": len(holdings),
                           "stale_positions": sum(marks[ticker][1] != day for ticker in holdings)})
        open_positions = []
        for ticker, position in holdings.items():
            price, price_date = marks[ticker]
            open_positions.append({"ticker": ticker, "name": names.get(ticker, ticker),
                                   "entry_date": position.entry_date.strftime("%Y-%m-%d"), "entry_price": position.average_price,
                                   "quantity": position.quantity, "last_price": price,
                                   "price_date": price_date.strftime("%Y-%m-%d"),
                                   "unrealized_pnl": float(Decimal(str(price)) * position.quantity - position.entry_cost),
                                   "first_entry_price": position.first_entry_price, "buy_count": position.buy_count,
                                   "processed_stages": position.next_stage, "invested_amount": float(position.entry_cost),
                                   "stop_price": float(position.gross_cost * Decimal("0.93") / position.quantity),
                                   "reserved_budget": float(position.reserved_budget),
                                   "next_buy_date": position.next_buy_date.strftime("%Y-%m-%d") if position.next_buy_date is not None else ""})
        return Strategy3BacktestResult(start_date, end_date, timeframe, self.config,
                                      pd.DataFrame(trades, columns=TRADE_COLUMNS),
                                      pd.DataFrame(open_positions, columns=OPEN_COLUMNS),
                                      pd.DataFrame(equity), pd.DataFrame(buy_ledger, columns=BUY_COLUMNS),
                                      pd.DataFrame(diagnostics), skipped_entries, skipped_additions)


class Strategy3HistoricalBacktest:
    """Load the current KOSPI200/KOSDAQ150 universe and all available warmup rows."""

    def __init__(self, db_path="db/stock.db", config=None, screener=None):
        self.db_path = Path(db_path)
        self.config = config or Strategy3BacktestConfig()
        self.screener = screener

    def run(self, start_date, timeframe="weekly", *, today=None):
        reference = today or datetime.now(ZoneInfo("Asia/Seoul")).date()
        if isinstance(reference, datetime):
            reference = reference.date()
        end_date = (reference - timedelta(days=1)).strftime("%Y%m%d")
        if parse_start_date(start_date) > parse_start_date(end_date):
            raise ValueError("시작일은 어제보다 늦을 수 없습니다.")
        if timeframe not in TIMEFRAMES:
            raise ValueError("주기는 weekly 또는 monthly이어야 합니다.")
        if self.screener is None:
            from screener.stock_screener import StockScreener
            self.screener = StockScreener()
        names = dict(self.screener.get_kospi200_tickers() + self.screener.get_kosdaq150_tickers())
        if not names:
            raise ValueError("백테스트 대상 종목 목록이 비어 있습니다.")
        placeholders = ",".join("?" for _ in names)
        uri = self.db_path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            frame = pd.read_sql_query(
                f"SELECT ticker, date, high, low, close FROM stock_price "
                f"WHERE ticker IN ({placeholders}) AND date <= ? ORDER BY ticker, date",
                conn, params=[*names, end_date],
            )
        if frame.empty:
            raise ValueError("어제까지의 주가 데이터가 DB에 없습니다.")
        frame["date"] = pd.to_datetime(frame["date"].astype(str), format="%Y%m%d")
        frame = frame.set_index("date")
        data = {ticker: group for ticker, group in frame.groupby("ticker")}
        for ticker in names.keys() - data.keys():
            data[ticker] = pd.DataFrame(columns=["high", "low", "close"], index=pd.DatetimeIndex([]))
        return Strategy3Backtester(self.config).run(data, start_date, end_date, timeframe, names)


def format_summary(result):
    summary = result.summary
    period = "주봉" if result.timeframe == "weekly" else "월봉"
    insufficient = int((result.diagnostics["status"] != "OK").sum())
    return "\n".join([
        f"전략3 {period} 백테스트: {result.start_date} ~ {result.end_date}",
        f"실제 DB 기간: {summary['actual_first_date']} ~ {summary['actual_last_date']}",
        f"초기 자산: {result.config.initial_capital:,.0f}원 / 최종 평가자산: {summary['final_equity']:,.0f}원",
        f"누적 수익률: {summary['total_return_pct']:+.2f}% / MDD: {summary['max_drawdown_pct']:.2f}%",
        f"완료 거래: {summary['completed_trades']}건 / 수익 거래 비율: {summary['win_rate_pct']:.2f}%",
        f"미청산 보유: {summary['open_positions']}종목 / 데이터 부족: {insufficient}종목",
        f"종목당 예산: {result.config.position_budget:,.0f}원 / 최대 보유: {result.config.max_positions}종목",
        "분할 매수: 신호 시 10%, 보유 유지 시 7일 간격으로 20% → 30% → 40% 추가.",
        "매도: 일봉 종가 ≤ 평균매수가 × 0.93 또는 스토캐스틱 매도 신호 시 전량.",
        f"매수 체결: {summary['buy_executions']}회 / 수량 0으로 건너뛴 추가 매수: {summary['skipped_additions']}회",
        "체결: 신호일/추가 매수일 종가. 추가 매수용 잔여 단계 예산은 현금으로 예약.",
        "기본 거래비용 0, 현재 구성종목 사용. 진행 중인 주/월은 신호에서 제외.",
    ])


def write_reports(result, output_dir="data/strategy3_backtest"):
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    prefix = f"strategy3_{result.timeframe}_{result.start_date}_{result.end_date}_{datetime.now():%Y%m%d_%H%M%S_%f}"
    paths = {}
    for key, table in [("trades", result.trades), ("open_positions", result.open_positions),
                       ("buys", result.buy_ledger), ("equity", result.equity), ("diagnostics", result.diagnostics)]:
        paths[key] = directory / f"{prefix}_{key}.csv"
        table.to_csv(paths[key], index=False, encoding="utf-8-sig")
    paths["summary"] = directory / f"{prefix}_summary.json"
    paths["summary"].write_text(json.dumps(result.summary, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    values = [result.config.initial_capital] + result.equity["equity"].tolist()
    lo, hi = min(values), max(values)
    span = hi - lo or 1
    points = " ".join(f"{20 + i * 760 / max(1, len(values) - 1):.2f},{210 - (value - lo) * 180 / span:.2f}" for i, value in enumerate(values))
    paths["html"] = directory / f"{prefix}.html"
    sections = "".join(f"<h2>{label}</h2>{table.to_html(index=False, escape=True)}" for label, table in [
        ("매수 단계 내역", result.buy_ledger),
        ("완료 거래 (entry_price: 평균매수가)", result.trades),
        ("미청산 보유 (entry_price: 평균매수가)", result.open_positions), ("데이터 진단", result.diagnostics)])
    html = f"""<!doctype html><html lang="ko"><meta charset="utf-8"><title>전략3 백테스트</title>
<style>body{{font-family:system-ui;margin:32px;line-height:1.6}}table{{border-collapse:collapse;font-size:13px}}td,th{{border:1px solid #ddd;padding:6px}}pre{{white-space:pre-wrap}}svg{{max-width:900px;width:100%;border:1px solid #ddd}}</style>
<h1>전략3 백테스트</h1><pre>{escape(format_summary(result))}</pre>
<p>스토캐스틱 20·10·5 상향 교차 시 종목 예산의 10%를 매수합니다. 보유가 유지되면 7일 간격으로 20%, 30%, 40%를 추가 매수합니다.
월봉을 선택해도 추가 매수 간격은 7일입니다. 휴장 또는 종가 결측 시 다음 유효 관측 거래일에 실행하고 그날부터 다음 7일을 계산합니다.
매일 추가 매수보다 먼저 매도 조건을 검사합니다. 수량 가중 평균매수가 대비 -7% 하락 또는 하향 교차 시 전량 매도하고 남은 추가 매수를 취소합니다. MACD·과매도 필터 없음.
수수료는 손익과 예산에 포함하지만 평균매수가에는 포함하지 않습니다. 매수 시 종목별 전체 예산을 확보하고 추가 매수용 금액은 현금으로 예약합니다.
각 단계는 수수료 포함 예산 내 정수 수량으로 매수하고, 반올림 잔액은 다음 단계로 이월하지 않습니다. 1주도 살 수 없는 단계는 SKIPPED_ZERO_QUANTITY로 기록합니다.
예약 현금도 평가자산에 포함하며 일별 CSV에 reserved_cash/available_cash를 기록합니다. 매도 → 기존 보유 추가 매수 → 신규 매수 순서이고 종목코드 순으로 처리합니다.
기간 말 보유는 강제 매도하지 않고 마지막 관측 종가로 평가합니다.
종가 확인 후 같은 종가에 체결된다고 가정한 연구 결과입니다. 손절 손실은 -7%를 넘을 수 있습니다.
현재 구성종목 사용에 따른 생존편향, DB의 기업행동 수정 기준 및 결측의 한계가 있습니다.
공식 거래일 달력 대신 대상 종목의 DB 관측일 합집합을 사용합니다. 첫 저장 주/월은 불완전할 수 있어 제외합니다.
결측은 보간하지 않으며 보유 평가에 사용한 오래된 가격은 equity CSV의 stale_positions에 기록합니다.
주봉은 금요일, 월봉은 달력 말일이 지난 봉만 인정합니다. DB 마지막 주/월이 금요일 또는 월말 마지막 평일 전에 끊기면 보수적으로 제외합니다.
거래비용 설정: 매수·매도 수수료 {result.config.commission_rate:g}, 세금·슬리피지 0.</p>
<h2>일별 평가자산</h2><p>{lo:,.0f}원 ~ {hi:,.0f}원 · {escape(result.summary['actual_first_date'])} ~ {escape(result.summary['actual_last_date'])}</p>
<svg viewBox="0 0 800 240" role="img" aria-label="일별 평가자산 추이"><polyline points="{points}" fill="none" stroke="#2563eb" stroke-width="2"/></svg>
{sections}</html>"""
    paths["html"].write_text(html, encoding="utf-8")
    return paths


def main():
    parser = argparse.ArgumentParser(description="전략3 백테스트: 입력 시작일부터 어제까지")
    parser.add_argument("--start", help="시작일 YYYYMMDD")
    parser.add_argument("--timeframe", choices=TIMEFRAMES)
    parser.add_argument("--db", default="db/stock.db")
    parser.add_argument("--output-dir", default="data/strategy3_backtest")
    parser.add_argument("--initial-capital", type=float, default=40_000_000)
    parser.add_argument("--position-budget", type=float, default=4_000_000)
    parser.add_argument("--max-positions", type=int, default=10)
    args = parser.parse_args()
    start = args.start or input("시작일 (YYYYMMDD): ").strip()
    timeframe = args.timeframe
    if timeframe is None:
        selection = input("주기 (1: 주봉, 2: 월봉) [1]: ").strip() or "1"
        timeframe = {"1": "weekly", "2": "monthly"}.get(selection)
        if timeframe is None:
            parser.error("주기는 1 또는 2를 입력하세요.")
    try:
        config = Strategy3BacktestConfig(args.initial_capital, args.position_budget, args.max_positions)
        result = Strategy3HistoricalBacktest(args.db, config).run(start, timeframe)
        paths = write_reports(result, args.output_dir)
        print(format_summary(result))
        print(f"HTML 보고서: {paths['html']}\n거래 CSV: {paths['trades']}\n분할 매수 CSV: {paths['buys']}")
    except (ValueError, sqlite3.Error, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
