"""Daily HTML investment report for Strategy 4 (15:30 close snapshot).

Combines three local Strategy 4 data sources:
- ``data/strategy4_buy_events.csv``: today's live buy executions
- ``data/strategy4_completed_trades.csv``: today's live completed sell trades
- ``data/strategy4_live_state.json``: current Strategy 4-owned holdings and 5-unit state

Optional closing quotes can be injected via ``quote_lookup(ticker)`` so the
15:30 scheduler includes live closing prices, evaluation amounts, unrealized
PnL, and distance to the -8% hard stop without touching other strategies or
manual holdings.
"""

from __future__ import annotations

import csv
import html
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

from quant.strategy4 import Strategy4, Strategy4Config
from quant.strategy4_live import (
    Strategy4LiveState,
    Strategy4LiveStateStore,
)

STOCKEASY_URL_TEMPLATE = (
    "https://stockeasy.intellio.kr/stock-analysis/stock-info/{ticker}"
)


@dataclass(frozen=True)
class DailyBuyEvent:
    executed_at: str
    buy_date: str
    ticker: str
    name: str
    entry_price: float
    quantity: int
    entry_cost: float
    stop_price: float
    rank: Optional[int] = None
    score: Optional[float] = None
    allowed_units: Optional[int] = None


@dataclass(frozen=True)
class DailySellTrade:
    ticker: str
    name: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    quantity: int
    entry_cost: float
    net_proceeds: float
    pnl_amount: float
    return_pct: float
    holding_days: int
    exit_reason: str
    highest_price: float
    perf_units_after: Optional[int] = None


@dataclass(frozen=True)
class HoldingSnapshot:
    ticker: str
    name: str
    entry_date: str
    holding_days: int
    quantity: int
    entry_price: float
    current_price: float
    price_quoted: bool
    entry_cost: float
    evaluation_amount: float
    unrealized_pnl: float
    unrealized_return_pct: float
    highest_price: float
    stop_price: float
    stop_margin_pct: float


@dataclass(frozen=True)
class Strategy4DailyReportSummary:
    report_path: str
    report_date: str
    buy_count: int
    buy_total_amount: float
    sell_count: int
    realized_pnl: float
    holding_count: int
    total_entry_cost: float
    total_evaluation: float
    unrealized_pnl: float
    unrealized_return_pct: float
    perf_units: int
    max_perf_units: int


class Strategy4DailyReport:
    """Generate the 15:30 Strategy 4 daily HTML report (trades + holdings)."""

    def __init__(
        self,
        output_dir: str | Path = "reports/strategy4",
        state_path: str | Path = "data/strategy4_live_state.json",
        buy_ledger_path: str | Path = "data/strategy4_buy_events.csv",
        sell_ledger_path: str | Path = "data/strategy4_completed_trades.csv",
        strategy_config: Optional[Strategy4Config] = None,
    ):
        self.output_dir = Path(output_dir)
        self.state_path = Path(state_path)
        self.buy_ledger_path = Path(buy_ledger_path)
        self.sell_ledger_path = Path(sell_ledger_path)
        self.strategy_config = strategy_config or Strategy4Config()

    def generate_daily(
        self,
        report_date: date | datetime | str,
        quote_lookup: Optional[Callable[[str], Optional[Mapping[str, object]]]] = None,
        pause_seconds: float = 0.0,
        sleep_func: Callable[[float], None] = time.sleep,
        generated_at: Optional[datetime] = None,
    ) -> Strategy4DailyReportSummary:
        """Build and write the daily HTML report for ``report_date``."""
        normalized_date = self._normalize_date(report_date)
        target_dt = datetime.strptime(normalized_date, "%Y-%m-%d")
        now = generated_at or datetime.now()

        state = self._load_state()
        buys = self._load_daily_buys(normalized_date, state)
        sells = self._load_daily_sells(normalized_date)
        holdings = self._build_holding_snapshots(
            state,
            target_dt.date(),
            quote_lookup=quote_lookup,
            pause_seconds=pause_seconds,
            sleep_func=sleep_func,
        )

        compact_date = normalized_date.replace("-", "")
        report_path = self.output_dir / f"strategy4_daily_report_{compact_date}.html"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            self._render_html(
                target_dt=target_dt,
                state=state,
                buys=buys,
                sells=sells,
                holdings=holdings,
                generated_at=now,
            ),
            encoding="utf-8",
        )

        buy_total = sum(item.entry_cost for item in buys)
        realized_pnl = sum(item.pnl_amount for item in sells)
        total_entry_cost = sum(item.entry_cost for item in holdings)
        total_evaluation = sum(item.evaluation_amount for item in holdings)
        unrealized_pnl = total_evaluation - total_entry_cost
        unrealized_return_pct = (
            unrealized_pnl / total_entry_cost * 100.0 if total_entry_cost > 0 else 0.0
        )

        return Strategy4DailyReportSummary(
            report_path=str(report_path.resolve()),
            report_date=normalized_date,
            buy_count=len(buys),
            buy_total_amount=buy_total,
            sell_count=len(sells),
            realized_pnl=realized_pnl,
            holding_count=len(holdings),
            total_entry_cost=total_entry_cost,
            total_evaluation=total_evaluation,
            unrealized_pnl=unrealized_pnl,
            unrealized_return_pct=unrealized_return_pct,
            perf_units=state.unit_manager.perf_units,
            max_perf_units=state.unit_manager.max_perf_units,
        )

    def _load_state(self) -> Strategy4LiveState:
        store = Strategy4LiveStateStore(self.state_path)
        state = store.load(Strategy4(self.strategy_config))
        state.unit_manager.max_positions = self.strategy_config.max_positions
        return state

    def _load_daily_buys(
        self, normalized_date: str, state: Strategy4LiveState
    ) -> List[DailyBuyEvent]:
        buys: List[DailyBuyEvent] = []
        seen_tickers: set[str] = set()
        if self.buy_ledger_path.exists():
            with self.buy_ledger_path.open("r", encoding="utf-8-sig", newline="") as file:
                for row in csv.DictReader(file):
                    buy_date = self._safe_normalize_date(row.get("매수일", ""))
                    if buy_date != normalized_date:
                        continue
                    ticker = row.get("종목코드", "").strip()
                    if not ticker:
                        continue
                    rank_val = self._optional_int(row.get("모멘텀순위"))
                    score_val = self._optional_float(row.get("모멘텀점수"))
                    units_val = self._optional_int(row.get("허용유닛"))
                    buys.append(
                        DailyBuyEvent(
                            executed_at=row.get("체결시각", "").strip() or normalized_date,
                            buy_date=buy_date,
                            ticker=ticker,
                            name=row.get("종목명", "").strip(),
                            entry_price=self._number(row.get("매수가")),
                            quantity=int(self._number(row.get("수량"))),
                            entry_cost=self._number(row.get("매수금액")),
                            stop_price=self._number(row.get("손절가")),
                            rank=rank_val,
                            score=score_val,
                            allowed_units=units_val,
                        )
                    )
                    seen_tickers.add(ticker)

        # Fallback: include same-day open positions from state file if bought
        # before the buy-event journal existed.
        for ticker, managed in sorted(state.positions.items()):
            pos = managed.position
            if pos.entry_date.strftime("%Y-%m-%d") != normalized_date:
                continue
            if ticker in seen_tickers:
                continue
            buys.append(
                DailyBuyEvent(
                    executed_at=pos.entry_date.strftime("%Y-%m-%d %H:%M:%S"),
                    buy_date=normalized_date,
                    ticker=ticker,
                    name=managed.name,
                    entry_price=pos.entry_price,
                    quantity=pos.quantity,
                    entry_cost=managed.entry_cost,
                    stop_price=pos.stop_price,
                )
            )

        buys.sort(key=lambda item: (item.executed_at, item.ticker))
        return buys

    def _load_daily_sells(self, normalized_date: str) -> List[DailySellTrade]:
        sells: List[DailySellTrade] = []
        if not self.sell_ledger_path.exists():
            return sells
        with self.sell_ledger_path.open("r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                exit_date = self._safe_normalize_date(row.get("매도일", ""))
                if exit_date != normalized_date:
                    continue
                ticker = row.get("종목코드", "").strip()
                if not ticker:
                    continue
                sells.append(
                    DailySellTrade(
                        ticker=ticker,
                        name=row.get("종목명", "").strip(),
                        entry_date=self._safe_normalize_date(row.get("매수일", "")) or "",
                        exit_date=exit_date,
                        entry_price=self._number(row.get("매수가")),
                        exit_price=self._number(row.get("매도가")),
                        quantity=int(self._number(row.get("수량"))),
                        entry_cost=self._number(row.get("매수비용")),
                        net_proceeds=self._number(row.get("순매도금액")),
                        pnl_amount=self._number(row.get("손익금액")),
                        return_pct=self._number(row.get("수익률(%)")),
                        holding_days=int(self._number(row.get("보유일수"), default=1.0)),
                        exit_reason=row.get("매도사유", "").strip() or "미분류",
                        highest_price=self._number(row.get("보유중최고가")),
                        perf_units_after=self._optional_int(row.get("거래후종목유닛")),
                    )
                )
        sells.sort(key=lambda item: (item.ticker, item.entry_date))
        return sells

    def _build_holding_snapshots(
        self,
        state: Strategy4LiveState,
        report_day: date,
        quote_lookup: Optional[Callable[[str], Optional[Mapping[str, object]]]] = None,
        pause_seconds: float = 0.0,
        sleep_func: Callable[[float], None] = time.sleep,
    ) -> List[HoldingSnapshot]:
        snapshots: List[HoldingSnapshot] = []
        items = sorted(state.positions.items())
        for idx, (ticker, managed) in enumerate(items):
            pos = managed.position
            quoted_price = 0.0
            if quote_lookup is not None:
                try:
                    quote = quote_lookup(ticker) or {}
                    quoted_price = float(quote.get("price", 0) or 0)
                except Exception:
                    quoted_price = 0.0
                if pause_seconds > 0 and idx + 1 < len(items):
                    sleep_func(pause_seconds)

            price_quoted = quoted_price > 0
            current_price = quoted_price if price_quoted else pos.entry_price
            highest_price = max(pos.highest_price, current_price)
            evaluation = current_price * pos.quantity
            unrealized_pnl = evaluation - managed.entry_cost
            unrealized_ret = (
                unrealized_pnl / managed.entry_cost * 100.0
                if managed.entry_cost > 0
                else 0.0
            )
            stop_margin_pct = (
                (current_price / pos.stop_price - 1.0) * 100.0
                if pos.stop_price > 0
                else 0.0
            )
            holding_days = max(1, (report_day - pos.entry_date.date()).days + 1)
            snapshots.append(
                HoldingSnapshot(
                    ticker=ticker,
                    name=managed.name,
                    entry_date=pos.entry_date.strftime("%Y-%m-%d"),
                    holding_days=holding_days,
                    quantity=pos.quantity,
                    entry_price=pos.entry_price,
                    current_price=current_price,
                    price_quoted=price_quoted,
                    entry_cost=managed.entry_cost,
                    evaluation_amount=evaluation,
                    unrealized_pnl=unrealized_pnl,
                    unrealized_return_pct=unrealized_ret,
                    highest_price=highest_price,
                    stop_price=pos.stop_price,
                    stop_margin_pct=stop_margin_pct,
                )
            )
        snapshots.sort(key=lambda item: (-item.unrealized_return_pct, item.ticker))
        return snapshots

    def _render_html(
        self,
        *,
        target_dt: datetime,
        state: Strategy4LiveState,
        buys: List[DailyBuyEvent],
        sells: List[DailySellTrade],
        holdings: List[HoldingSnapshot],
        generated_at: datetime,
    ) -> str:
        date_label = target_dt.strftime("%Y년 %m월 %d일")
        um = state.unit_manager
        max_pos = um.max_positions or self.strategy_config.max_units
        buy_total = sum(item.entry_cost for item in buys)
        realized_pnl = sum(item.pnl_amount for item in sells)
        total_entry_cost = sum(item.entry_cost for item in holdings)
        total_eval = sum(item.evaluation_amount for item in holdings)
        unrealized_pnl = total_eval - total_entry_cost
        unrealized_ret = (
            unrealized_pnl / total_entry_cost * 100.0 if total_entry_cost > 0 else 0.0
        )

        if state.manual_review_required:
            status_badge = '<span class="badge badge-danger">수동확인 필요</span>'
        elif state.halted_reason:
            status_badge = '<span class="badge badge-warn">자동매매 중단</span>'
        else:
            status_badge = '<span class="badge badge-ok">정상 가동</span>'

        warning_banner = ""
        if state.manual_review_required or state.halted_reason:
            reason_text = state.halted_reason or "상태 파일 확인이 필요합니다."
            warning_banner = (
                '<section class="panel warning" style="margin-top:16px">'
                f"<strong>주의:</strong> {html.escape(reason_text)}"
                "</section>"
            )

        rebal_date = state.last_rebalance_date or "없음"
        rebal_note = (
            f"경과 {state.sessions_since_rebalance}/"
            f"{self.strategy_config.rebalance_interval_days}거래일"
        )
        cards = "".join(
            [
                self._metric_card(
                    "현재 보유 종목",
                    f"{len(holdings)} / {max_pos}종목",
                    note=f"종목유닛 {um.perf_units}/{um.max_perf_units} · 허용 {um.allowed_units(False)}~{um.allowed_units(True)}유닛",
                ),
                self._metric_card(
                    "보유 총 평가금액",
                    self._won(total_eval, signed=False),
                    note=f"매입금액 {self._won(total_entry_cost, signed=False)}",
                ),
                self._metric_card(
                    "보유 평가손익",
                    self._won(unrealized_pnl),
                    sentiment=unrealized_pnl,
                    note=f"평가수익률 {self._pct(unrealized_ret)}",
                ),
                self._metric_card(
                    "당일 매수",
                    f"{len(buys)}건",
                    note=f"매수금액 {self._won(buy_total, signed=False)}",
                ),
                self._metric_card(
                    "당일 매도 · 실현손익",
                    self._won(realized_pnl),
                    sentiment=realized_pnl if sells else None,
                    note=f"청산 {len(sells)}건",
                ),
                self._metric_card(
                    "최근 리밸런싱",
                    rebal_date,
                    note=rebal_note,
                ),
            ]
        )

        return f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>전략4 일일 투자 보고서 - {html.escape(date_label)}</title>
  <style>
    :root {{ --bg:#f4f7fb; --card:#fff; --ink:#172033; --muted:#667085;
      --line:#e4e9f2; --good:#067647; --bad:#b42318; --accent:#0f4c81; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,
      BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR",sans-serif; }}
    main {{ max-width:1200px; margin:0 auto; padding:36px 20px 64px; }}
    header {{ padding:28px; color:white; border-radius:18px;
      background:linear-gradient(120deg,#0f294a,#0f4c81 60%,#1d74b8); box-shadow:0 15px 40px #0f294a29; }}
    .head-row {{ display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; }}
    h1 {{ margin:0; font-size:28px; }} h2 {{ margin:32px 0 12px; font-size:19px; }}
    p {{ margin:6px 0 0; }} .sub {{ color:#d9ebff; font-size:14px; }}
    .badge {{ display:inline-block; padding:5px 12px; border-radius:999px; font-size:12px; font-weight:700; }}
    .badge-ok {{ background:#dcfce7; color:#166534; }}
    .badge-warn {{ background:#fef3c7; color:#92400e; }}
    .badge-danger {{ background:#fee2e2; color:#991b1b; }}
    .tag {{ display:inline-block; padding:2px 7px; border-radius:6px; font-size:11px; background:#eef2ff; color:#3730a3; margin-left:4px; }}
    .tag-muted {{ background:#f2f4f7; color:#475467; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(185px,1fr)); gap:12px; margin-top:18px; }}
    .card,.panel {{ background:var(--card); border:1px solid var(--line); border-radius:14px; box-shadow:0 5px 18px #18243b0a; }}
    .card {{ padding:16px; }} .label {{ color:var(--muted); font-size:13px; }}
    .value {{ margin-top:7px; font-size:22px; font-weight:750; }} .note {{ margin-top:4px; color:var(--muted); font-size:12px; }}
    .good {{ color:var(--good); }} .bad {{ color:var(--bad); }}
    .panel {{ padding:16px; overflow-x:auto; }}
    .empty {{ margin:0; color:var(--muted); font-size:14px; }}
    table {{ width:100%; border-collapse:collapse; font-size:13px; }}
    th {{ color:var(--muted); background:#f8faff; font-weight:650; text-align:right; }}
    th:first-child,td:first-child {{ text-align:left; }}
    th,td {{ padding:10px 9px; border-bottom:1px solid var(--line); text-align:right; white-space:nowrap; }}
    tr:last-child td {{ border-bottom:0; }}
    tfoot td {{ font-weight:700; background:#f8faff; border-top:2px solid var(--line); }}
    a.stock-link {{ color:var(--accent); text-decoration:none; font-weight:650; }}
    a.stock-link:hover {{ text-decoration:underline; }}
    .code {{ color:var(--muted); font-size:12px; margin-left:4px; }}
    .warning {{ background:#fffaeb; border-color:#fedf89; color:#7a2e0e; font-size:14px; }}
    footer {{ margin-top:24px; color:var(--muted); font-size:12px; line-height:1.6; }}
    @media(max-width:560px) {{ main {{ padding:18px 12px 40px; }} .grid {{ grid-template-columns:1fr 1fr; }} }}
  </style>
</head>
<body><main>
  <header>
    <div class="head-row">
      <h1>전략4 일일 투자 보고서</h1>
      {status_badge}
    </div>
    <p class="sub">{html.escape(date_label)} · U5 듀얼 모멘텀 리더 로테이션 + 5유닛 동적 자금관리 (KOSPI200)</p>
    <p class="sub">당일 매수 {len(buys)}건 · 당일 매도 {len(sells)}건 · 현재 보유 {len(holdings)}종목</p>
  </header>
  {warning_banner}
  <section class="grid">{cards}</section>
  <h2>1. 당일 매수 내역</h2>
  <section class="panel">{self._buy_table(buys)}</section>
  <h2>2. 당일 매도(청산) 내역</h2>
  <section class="panel">{self._sell_table(sells)}</section>
  <h2>3. 현재 보유종목 현황 (전략4)</h2>
  <section class="panel">{self._holdings_table(holdings)}</section>
  <footer>
    전략4 상태 파일(<code>data/strategy4_live_state.json</code>)에 기록된 포지션만 집계하며 타 전략·수동 보유 종목은 제외합니다.<br>
    보유종목 현재가는 15:30 시점 LS증권 현재가(종가)를 기준으로 하며, 시세 미조회 종목은 매수가 기준 참고값으로 표시합니다.<br>
    생성 시각: {generated_at:%Y-%m-%d %H:%M:%S}
  </footer>
</main></body></html>"""

    @classmethod
    def _buy_table(cls, buys: List[DailyBuyEvent]) -> str:
        if not buys:
            return '<p class="empty">당일 매수 체결 내역이 없습니다.</p>'
        rows = []
        for item in buys:
            rank_text = (
                f"#{item.rank} ({item.score:.2f})"
                if item.rank and item.score is not None
                else (f"#{item.rank}" if item.rank else "-")
            )
            units_text = f"{item.allowed_units}유닛" if item.allowed_units else "-"
            rows.append(
                "<tr>"
                f"<td>{cls._stock_link(item.ticker, item.name)}</td>"
                f"<td>{html.escape(item.executed_at)}</td>"
                f"<td>{item.entry_price:,.0f}원</td>"
                f"<td>{item.quantity:,}주</td>"
                f"<td>{item.entry_cost:,.0f}원</td>"
                f"<td>{item.stop_price:,.0f}원</td>"
                f"<td>{html.escape(rank_text)}</td>"
                f"<td>{html.escape(units_text)}</td>"
                "</tr>"
            )
        total_amount = sum(item.entry_cost for item in buys)
        return (
            "<table><thead><tr>"
            "<th>종목</th><th>체결시각</th><th>매수가</th><th>수량</th>"
            "<th>매수금액(수수료 포함)</th><th>하드 손절가(-8%)</th>"
            "<th>모멘텀 순위</th><th>허용 유닛</th>"
            "</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody>"
            f"<tfoot><tr><td>합계 ({len(buys)}건)</td><td></td><td></td><td></td>"
            f"<td>{total_amount:,.0f}원</td><td></td><td></td><td></td></tr></tfoot>"
            "</table>"
        )

    @classmethod
    def _sell_table(cls, sells: List[DailySellTrade]) -> str:
        if not sells:
            return '<p class="empty">당일 매도 체결 내역이 없습니다.</p>'
        rows = []
        for item in sells:
            tone = cls._tone_class(item.pnl_amount)
            units_text = (
                f"{item.perf_units_after}유닛"
                if item.perf_units_after is not None
                else "-"
            )
            rows.append(
                "<tr>"
                f"<td>{cls._stock_link(item.ticker, item.name)}</td>"
                f"<td>{html.escape(item.entry_date)}</td>"
                f"<td>{html.escape(item.exit_date)}</td>"
                f"<td>{item.entry_price:,.0f}원</td>"
                f"<td>{item.exit_price:,.0f}원</td>"
                f"<td>{item.quantity:,}주</td>"
                f'<td class="{tone}">{cls._won(item.pnl_amount)}</td>'
                f'<td class="{tone}">{cls._pct(item.return_pct)}</td>'
                f"<td>{item.holding_days}일</td>"
                f"<td>{html.escape(item.exit_reason)}</td>"
                f"<td>{html.escape(units_text)}</td>"
                "</tr>"
            )
        total_pnl = sum(item.pnl_amount for item in sells)
        total_cost = sum(item.entry_cost for item in sells)
        agg_ret = total_pnl / total_cost * 100.0 if total_cost > 0 else 0.0
        tone = cls._tone_class(total_pnl)
        return (
            "<table><thead><tr>"
            "<th>종목</th><th>매수일</th><th>매도일</th><th>매수가</th><th>매도가</th>"
            "<th>수량</th><th>실현손익</th><th>수익률</th><th>보유일수</th>"
            "<th>매도 사유</th><th>거래 후 종목유닛</th>"
            "</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody>"
            f"<tfoot><tr><td>합계 ({len(sells)}건)</td><td></td><td></td><td></td><td></td><td></td>"
            f'<td class="{tone}">{cls._won(total_pnl)}</td>'
            f'<td class="{tone}">{cls._pct(agg_ret)}</td>'
            "<td></td><td></td><td></td></tr></tfoot>"
            "</table>"
        )

    @classmethod
    def _holdings_table(cls, holdings: List[HoldingSnapshot]) -> str:
        if not holdings:
            return '<p class="empty">현재 전략4가 보유 중인 종목이 없습니다.</p>'
        rows = []
        for item in holdings:
            tone = cls._tone_class(item.unrealized_pnl) if item.price_quoted else ""
            price_cell = f"{item.current_price:,.0f}원"
            if not item.price_quoted:
                price_cell += ' <span class="tag tag-muted">미조회</span>'
            stop_tone = "bad" if item.stop_margin_pct <= 2.0 else ""
            rows.append(
                "<tr>"
                f"<td>{cls._stock_link(item.ticker, item.name)}</td>"
                f"<td>{html.escape(item.entry_date)} ({item.holding_days}일)</td>"
                f"<td>{item.quantity:,}주</td>"
                f"<td>{item.entry_price:,.0f}원</td>"
                f"<td>{price_cell}</td>"
                f"<td>{item.entry_cost:,.0f}원</td>"
                f"<td>{item.evaluation_amount:,.0f}원</td>"
                f'<td class="{tone}">{cls._won(item.unrealized_pnl)}</td>'
                f'<td class="{tone}">{cls._pct(item.unrealized_return_pct)}</td>'
                f"<td>{item.highest_price:,.0f}원</td>"
                f"<td>{item.stop_price:,.0f}원</td>"
                f'<td class="{stop_tone}">{cls._pct(item.stop_margin_pct)}</td>'
                "</tr>"
            )
        total_cost = sum(item.entry_cost for item in holdings)
        total_eval = sum(item.evaluation_amount for item in holdings)
        total_pnl = total_eval - total_cost
        total_ret = total_pnl / total_cost * 100.0 if total_cost > 0 else 0.0
        tone = cls._tone_class(total_pnl)
        return (
            "<table><thead><tr>"
            "<th>종목</th><th>매수일(보유)</th><th>수량</th><th>매수가</th>"
            "<th>현재가(15:30)</th><th>매입금액</th><th>평가금액</th>"
            "<th>평가손익</th><th>평가수익률</th><th>최고가</th>"
            "<th>하드 손절가</th><th>손절 여유</th>"
            "</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody>"
            f"<tfoot><tr><td>합계 ({len(holdings)}종목)</td><td></td><td></td><td></td><td></td>"
            f"<td>{total_cost:,.0f}원</td><td>{total_eval:,.0f}원</td>"
            f'<td class="{tone}">{cls._won(total_pnl)}</td>'
            f'<td class="{tone}">{cls._pct(total_ret)}</td>'
            "<td></td><td></td><td></td></tr></tfoot>"
            "</table>"
        )

    @classmethod
    def _stock_link(cls, ticker: str, name: str) -> str:
        label = html.escape(name or ticker)
        code = html.escape(ticker)
        url = html.escape(STOCKEASY_URL_TEMPLATE.format(ticker=ticker), quote=True)
        return (
            f'<a class="stock-link" href="{url}" target="_blank" '
            f'rel="noopener noreferrer">{label}</a>'
            f'<span class="code">({code})</span>'
        )

    @classmethod
    def _metric_card(
        cls,
        label: str,
        value: str,
        sentiment: Optional[float] = None,
        note: str = "",
    ) -> str:
        tone = cls._tone_class(sentiment) if sentiment is not None else ""
        note_html = f'<div class="note">{html.escape(note)}</div>' if note else ""
        return (
            '<div class="card">'
            f'<div class="label">{html.escape(label)}</div>'
            f'<div class="value {tone}">{html.escape(value)}</div>'
            f"{note_html}"
            "</div>"
        )

    @staticmethod
    def _tone_class(value: float) -> str:
        if value > 0:
            return "good"
        if value < 0:
            return "bad"
        return ""

    @staticmethod
    def _won(value: float, signed: bool = True) -> str:
        if signed:
            return f"{value:+,.0f}원"
        return f"{value:,.0f}원"

    @staticmethod
    def _pct(value: float) -> str:
        return f"{value:+.2f}%"

    @staticmethod
    def _normalize_date(value: date | datetime | str) -> str:
        if isinstance(value, (datetime, date)):
            return value.strftime("%Y-%m-%d")
        for fmt in ("%Y-%m-%d", "%Y%m%d"):
            try:
                return datetime.strptime(value, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        raise ValueError("report_date must be YYYY-MM-DD or YYYYMMDD")

    @classmethod
    def _safe_normalize_date(cls, value: Optional[str]) -> Optional[str]:
        if not value or not value.strip():
            return None
        try:
            return cls._normalize_date(value.strip())
        except ValueError:
            return None

    @staticmethod
    def _number(value: Optional[str], default: float = 0.0) -> float:
        if value is None or not str(value).strip():
            return default
        try:
            return float(str(value).replace(",", "").strip())
        except ValueError:
            return default

    @staticmethod
    def _optional_int(value: Optional[str]) -> Optional[int]:
        if value is None or not str(value).strip():
            return None
        try:
            return int(float(str(value).strip()))
        except ValueError:
            return None

    @staticmethod
    def _optional_float(value: Optional[str]) -> Optional[float]:
        if value is None or not str(value).strip():
            return None
        try:
            return float(str(value).strip())
        except ValueError:
            return None


def format_daily_report_telegram_message(
    summary: Strategy4DailyReportSummary,
) -> str:
    """Format the concise Telegram summary accompanying the 15:30 HTML file."""
    return "\n".join(
        [
            f"📊 [전략4 일일 투자 보고서] {summary.report_date}",
            f"당일 매수: {summary.buy_count}건 ({summary.buy_total_amount:,.0f}원)",
            f"당일 매도: {summary.sell_count}건 (실현손익 {summary.realized_pnl:+,.0f}원)",
            f"현재 보유: {summary.holding_count}종목 "
            f"(평가 {summary.total_evaluation:,.0f}원, "
            f"평가손익 {summary.unrealized_pnl:+,.0f}원 / {summary.unrealized_return_pct:+.2f}%)",
            f"종목유닛: {summary.perf_units}/{summary.max_perf_units}유닛",
        ]
    )


def cli(argv: Optional[list[str]] = None) -> int:
    """Standalone CLI entrypoint to generate a Strategy 4 daily HTML report."""
    import argparse

    from quant.strategy4_settings import load_strategy4_settings

    parser = argparse.ArgumentParser(
        description="전략4 일일 투자 보고서(HTML)를 생성합니다."
    )
    parser.add_argument(
        "--date",
        default=datetime.now().strftime("%Y%m%d"),
        help="보고서 기준일 (YYYYMMDD 또는 YYYY-MM-DD, 기본값: 오늘)",
    )
    args = parser.parse_args(argv)
    settings = load_strategy4_settings()
    reporter = Strategy4DailyReport(strategy_config=settings.strategy_config)
    summary = reporter.generate_daily(args.date)
    print(format_daily_report_telegram_message(summary))
    print(f"HTML 보고서: {summary.report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
