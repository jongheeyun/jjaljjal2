"""Monthly HTML investment report built from Strategy 2 daily trade CSV files."""

from __future__ import annotations

import csv
import html
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class MonthlyTrade:
    ticker: str
    name: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    quantity: int
    pnl_amount: float
    return_pct: float
    winner_reached: bool
    winner_realized: bool
    exit_reason: str
    budget_multiplier: float
    highest_price: float
    exit_executions: str

    @property
    def entry_amount(self) -> float:
        return self.entry_price * self.quantity


class Strategy2InvestmentReport:
    """Aggregate one calendar month of daily reports into an HTML dashboard."""

    DAILY_FILE_PATTERN = re.compile(r"strategy2_daily_trades_(\d{8})\.csv$")

    def __init__(
        self,
        daily_report_dir: str | Path = "reports/strategy2",
        output_dir: str | Path = "reports/strategy2",
    ):
        self.daily_report_dir = Path(daily_report_dir)
        self.output_dir = Path(output_dir)

    def generate(self, year_month: str) -> Tuple[str, int]:
        """Create an HTML report for ``YYYYMM`` and return its path and trade count."""
        month_start, next_month = self._month_bounds(year_month)
        trades, source_files = self._load_monthly_trades(month_start, next_month)
        report_path = self.output_dir / (
            f"strategy2_investment_report_{year_month}.html"
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            self._render_html(
                year_month,
                trades,
                source_files,
                title="전략2 투자 보고서",
            ),
            encoding="utf-8",
        )
        return str(report_path.resolve()), len(trades)

    def generate_daily(self, report_date: str | datetime) -> Tuple[str, int]:
        """Create the HTML report sent automatically after the 15:30 close."""
        normalized_date = self._normalize_date(
            report_date.strftime("%Y-%m-%d")
            if isinstance(report_date, datetime)
            else report_date
        )
        target_date = datetime.strptime(normalized_date, "%Y-%m-%d")
        month_start, next_month = self._month_bounds(target_date.strftime("%Y%m"))
        monthly_trades, source_files = self._load_monthly_trades(
            month_start, next_month
        )
        trades = [
            trade for trade in monthly_trades if trade.exit_date == normalized_date
        ]
        source_files = [
            path
            for path in source_files
            if path.name == f"strategy2_daily_trades_{target_date:%Y%m%d}.csv"
        ]
        report_path = self.output_dir / (
            f"strategy2_daily_trade_report_{target_date:%Y%m%d}.html"
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            self._render_html(
                target_date.strftime("%Y%m"),
                trades,
                source_files,
                title="전략2 일일 거래 상세보고서",
                period_label=target_date.strftime("%Y년 %m월 %d일"),
            ),
            encoding="utf-8",
        )
        return str(report_path.resolve()), len(trades)

    def _load_monthly_trades(
        self,
        month_start: datetime,
        next_month: datetime,
    ) -> Tuple[List[MonthlyTrade], List[Path]]:
        trades: List[MonthlyTrade] = []
        source_files: List[Path] = []
        seen = set()
        if not self.daily_report_dir.exists():
            return trades, source_files

        for path in sorted(self.daily_report_dir.glob("strategy2_daily_trades_*.csv")):
            match = self.DAILY_FILE_PATTERN.match(path.name)
            if not match:
                continue
            file_date = datetime.strptime(match.group(1), "%Y%m%d")
            if not month_start <= file_date < next_month:
                continue
            source_files.append(path)
            with path.open("r", encoding="utf-8-sig", newline="") as file:
                for row in csv.DictReader(file):
                    trade = self._parse_trade(row)
                    if trade is None:
                        continue
                    exit_date = datetime.strptime(trade.exit_date, "%Y-%m-%d")
                    if not month_start <= exit_date < next_month:
                        continue
                    key = (
                        trade.ticker,
                        trade.entry_date,
                        trade.exit_date,
                        trade.quantity,
                        trade.exit_price,
                    )
                    if key not in seen:
                        seen.add(key)
                        trades.append(trade)
        trades.sort(key=lambda trade: (trade.exit_date, trade.ticker))
        return trades, source_files

    @classmethod
    def _parse_trade(cls, row: Dict[str, str]) -> Optional[MonthlyTrade]:
        try:
            entry_date = cls._normalize_date(row.get("매수일", ""))
            exit_date = cls._normalize_date(row.get("매도일", ""))
            return MonthlyTrade(
                ticker=row.get("종목코드", "").strip(),
                name=row.get("종목명", "").strip(),
                entry_date=entry_date,
                exit_date=exit_date,
                entry_price=cls._number(row.get("매수가")),
                exit_price=cls._number(row.get("평균매도가")),
                quantity=int(cls._number(row.get("수량"))),
                pnl_amount=cls._number(row.get("손익금액")),
                return_pct=cls._number(row.get("수익률(%)")),
                winner_reached=cls._boolean(row.get("3R도달여부")),
                winner_realized=cls._boolean(row.get("3R이상실현승리")),
                exit_reason=row.get("매도사유", "").strip() or "미분류",
                budget_multiplier=cls._number(
                    row.get("적용예산배율"), default=1.0
                ),
                highest_price=cls._number(row.get("보유중최고가")),
                exit_executions=row.get("분할매도내역", "").strip(),
            )
        except (TypeError, ValueError):
            return None

    def _render_html(
        self,
        year_month: str,
        trades: List[MonthlyTrade],
        source_files: List[Path],
        title: str,
        period_label: Optional[str] = None,
    ) -> str:
        metrics = self._metrics(trades)
        ticker_stats = self._group_stats(trades, lambda trade: self._stock_label(trade))
        reason_stats = self._group_stats(trades, lambda trade: trade.exit_reason)
        budget_stats = self._group_stats(
            trades, lambda trade: f"{trade.budget_multiplier:.0%} 예산"
        )
        daily_stats = self._group_stats(trades, lambda trade: trade.exit_date)
        recommendations = self._recommendations(metrics, budget_stats)
        month_label = period_label or datetime.strptime(
            year_month, "%Y%m"
        ).strftime("%Y년 %m월")

        cards = "".join(
            [
                self._metric_card("실현 손익", self._won(metrics["pnl"]), metrics["pnl"]),
                self._metric_card(
                    "투입금 대비 수익률",
                    self._pct(metrics["capital_return"]),
                    metrics["capital_return"],
                ),
                self._metric_card("완료 거래", f"{metrics['count']:,}건"),
                self._metric_card(
                    "3R 실현 승률",
                    self._pct(metrics["winner_rate"]),
                    metrics["winner_rate"] - 30.0,
                    "목표 30%",
                ),
                self._metric_card(
                    "3R 도달률",
                    self._pct(metrics["target_rate"]),
                    metrics["target_rate"],
                ),
                self._metric_card(
                    "수익 거래 비율",
                    self._pct(metrics["positive_rate"]),
                    metrics["positive_rate"] - 50.0,
                ),
                self._metric_card(
                    "Profit Factor",
                    self._ratio(metrics["profit_factor"]),
                    metrics["profit_factor"] - 1.0,
                ),
                self._metric_card(
                    "평균 손익비",
                    self._ratio(metrics["payoff_ratio"]),
                    metrics["payoff_ratio"] - 3.0,
                    "목표 3.0 이상",
                ),
                self._metric_card(
                    "거래당 기대수익",
                    self._pct(metrics["expectancy"]),
                    metrics["expectancy"],
                ),
            ]
        )

        return f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} - {month_label}</title>
  <style>
    :root {{ --bg:#f4f7fb; --card:#fff; --ink:#172033; --muted:#667085;
      --line:#e4e9f2; --good:#067647; --bad:#b42318; --accent:#3157d5; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,
      BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR",sans-serif; }}
    main {{ max-width:1180px; margin:0 auto; padding:42px 24px 70px; }}
    header {{ padding:30px; color:white; border-radius:18px;
      background:linear-gradient(120deg,#172554,#3157d5 65%,#4f7cff); box-shadow:0 15px 40px #1d3b8a2b; }}
    h1 {{ margin:0 0 8px; font-size:30px; }} h2 {{ margin:36px 0 14px; font-size:20px; }}
    p {{ margin:5px 0; }} .sub {{ color:#dbe6ff; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:12px; margin-top:18px; }}
    .card,.panel {{ background:var(--card); border:1px solid var(--line); border-radius:14px; box-shadow:0 5px 18px #18243b0a; }}
    .card {{ padding:18px; }} .label {{ color:var(--muted); font-size:13px; }}
    .value {{ margin-top:7px; font-size:24px; font-weight:750; }} .note {{ color:var(--muted); font-size:12px; }}
    .good {{ color:var(--good); }} .bad {{ color:var(--bad); }}
    .panel {{ padding:18px; overflow-x:auto; }}
    table {{ width:100%; border-collapse:collapse; font-size:13px; }}
    th {{ color:var(--muted); background:#f8faff; font-weight:650; text-align:right; }}
    th:first-child,td:first-child {{ text-align:left; }} th,td {{ padding:11px 10px; border-bottom:1px solid var(--line); text-align:right; white-space:nowrap; }}
    tr:last-child td {{ border-bottom:0; }}
    ol {{ margin:0; padding-left:22px; }} li {{ margin:10px 0; line-height:1.55; }}
    .warning {{ background:#fffaeb; border-color:#fedf89; color:#7a2e0e; }}
    footer {{ margin-top:24px; color:var(--muted); font-size:12px; line-height:1.6; }}
    @media(max-width:520px) {{ main {{ padding:20px 12px 40px; }} .grid {{ grid-template-columns:1fr; }} }}
  </style>
</head>
<body><main>
  <header>
    <h1>{html.escape(title)}</h1>
    <p class="sub">{month_label} · KOSPI200 52주 신고가 추세추종</p>
    <p class="sub">일일 거래 CSV {len(source_files)}개를 통합해 완료 거래 {len(trades)}건을 분석했습니다.</p>
  </header>
  <section class="grid">{cards}</section>
  <h2>분석 결과와 다음 실험 제안</h2>
  <section class="panel{' warning' if not trades else ''}">
    <ol>{''.join(f'<li>{html.escape(item)}</li>' for item in recommendations)}</ol>
  </section>
  <h2>종목별 수익 기여</h2>
  <section class="panel">{self._stats_table(ticker_stats, sort_by_pnl=True)}</section>
  <h2>매도 사유별 성과</h2>
  <section class="panel">{self._stats_table(reason_stats)}</section>
  <h2>적용 예산 배율별 성과</h2>
  <section class="panel">{self._stats_table(budget_stats)}</section>
  <h2>일별 실현 성과</h2>
  <section class="panel">{self._stats_table(daily_stats, chronological=True)}</section>
  <h2>전체 거래 상세</h2>
  <section class="panel">{self._trade_table(trades)}</section>
  <footer>
    투입금 대비 수익률은 각 거래의 매수가×수량 합계 대비 실현손익으로, 계좌의 월간 수익률과 다릅니다.<br>
    일일 평가자산이 CSV에 없으므로 월간 MDD와 미실현 손익은 이 보고서에서 계산하지 않습니다.<br>
    생성 시각: {datetime.now():%Y-%m-%d %H:%M:%S}
  </footer>
</main></body></html>"""

    @staticmethod
    def _metrics(trades: List[MonthlyTrade]) -> dict:
        returns = [trade.return_pct for trade in trades]
        wins = [trade for trade in trades if trade.pnl_amount > 0]
        losses = [trade for trade in trades if trade.pnl_amount < 0]
        total_profit = sum(trade.pnl_amount for trade in wins)
        total_loss = abs(sum(trade.pnl_amount for trade in losses))
        average_win = sum(trade.return_pct for trade in wins) / len(wins) if wins else 0.0
        average_loss = (
            abs(sum(trade.return_pct for trade in losses) / len(losses))
            if losses else 0.0
        )
        entry_amount = sum(trade.entry_amount for trade in trades)
        count = len(trades)
        return {
            "count": count,
            "pnl": sum(trade.pnl_amount for trade in trades),
            "capital_return": (
                sum(trade.pnl_amount for trade in trades) / entry_amount * 100.0
                if entry_amount else 0.0
            ),
            "winner_rate": (
                sum(trade.winner_realized for trade in trades) / count * 100.0
                if count else 0.0
            ),
            "target_rate": (
                sum(trade.winner_reached for trade in trades) / count * 100.0
                if count else 0.0
            ),
            "positive_rate": len(wins) / count * 100.0 if count else 0.0,
            "profit_factor": (
                total_profit / total_loss
                if total_loss else (math.inf if total_profit else 0.0)
            ),
            "payoff_ratio": (
                average_win / average_loss
                if average_loss else (math.inf if average_win else 0.0)
            ),
            "expectancy": sum(returns) / count if count else 0.0,
            "average_win": average_win,
            "average_loss": average_loss,
        }

    @staticmethod
    def _group_stats(trades: Iterable[MonthlyTrade], key_func) -> List[dict]:
        groups = defaultdict(list)
        for trade in trades:
            groups[key_func(trade)].append(trade)
        rows = []
        for label, grouped in groups.items():
            count = len(grouped)
            rows.append(
                {
                    "label": str(label),
                    "count": count,
                    "pnl": sum(trade.pnl_amount for trade in grouped),
                    "avg_return": sum(trade.return_pct for trade in grouped) / count,
                    "positive_rate": sum(trade.pnl_amount > 0 for trade in grouped) / count * 100.0,
                    "winner_rate": sum(trade.winner_realized for trade in grouped) / count * 100.0,
                }
            )
        return rows

    @classmethod
    def _recommendations(cls, metrics: dict, budget_stats: List[dict]) -> List[str]:
        if metrics["count"] == 0:
            return [
                "선택한 달에 완료된 거래가 없어 성과를 평가할 수 없습니다. 일일 CSV 생성 여부와 실거래 원장 기록을 확인하세요."
            ]

        recommendations = []
        if metrics["winner_rate"] < 30.0:
            recommendations.append(
                f"3R 이상 실현 승률은 {metrics['winner_rate']:.1f}%로 목표 30%보다 낮습니다. 다음 백테스트에서는 52주 신고가 돌파 강도와 상대강도 순위 기준을 한 번에 하나씩 강화해 진입 품질 변화를 비교하세요."
            )
        else:
            recommendations.append(
                f"3R 이상 실현 승률은 {metrics['winner_rate']:.1f}%로 목표 30%를 충족했습니다. 진입 조건을 더 늘리기보다 현재 조건의 표본 확대와 재현성 검증을 우선하세요."
            )
        if metrics["profit_factor"] < 1.0:
            recommendations.append(
                f"Profit Factor가 {cls._ratio(metrics['profit_factor'])}로 1 미만입니다. 손실 거래가 집중된 종목과 매도 사유를 제외하는 조건을 후보로 만들되, 같은 기간 데이터에 즉시 최적화하지 말고 다음 기간에서 검증하세요."
            )
        else:
            recommendations.append(
                f"Profit Factor는 {cls._ratio(metrics['profit_factor'])}입니다. 수익을 만든 상위 종목 의존도를 확인하고, 해당 종목을 제외한 결과도 별도 백테스트해 전략의 견고성을 점검하세요."
            )

        budget_by_label = {row["label"]: row for row in budget_stats}
        full = budget_by_label.get("100% 예산")
        half = budget_by_label.get("50% 예산")
        if full and half:
            better = full if full["avg_return"] >= half["avg_return"] else half
            recommendations.append(
                f"예산 배율 비교에서는 {better['label']} 거래의 평균 수익률({better['avg_return']:+.2f}%)이 더 높았습니다. 다만 거래 수가 각각 {full['count']}건/{half['count']}건이므로 표본 수와 시장 국면을 함께 확인한 뒤 배율 규칙을 변경하세요."
            )
        else:
            recommendations.append(
                "100%와 50% 예산 거래가 모두 존재하지 않아 시장상황별 비중 조절 효과를 비교할 수 없습니다. 두 표본이 충분히 쌓일 때까지 현 규칙을 유지하세요."
            )
        recommendations.append(
            "이 보고서는 완료 거래만 분석합니다. 전략 변경 전에는 동일 조건으로 미실현 보유종목과 일별 평가자산을 함께 저장해 월간 MDD와 실제 계좌 수익률도 검증하세요."
        )
        return recommendations

    @classmethod
    def _stats_table(
        cls,
        rows: List[dict],
        sort_by_pnl: bool = False,
        chronological: bool = False,
    ) -> str:
        if not rows:
            return '<p class="note">표시할 거래가 없습니다.</p>'
        if chronological:
            rows = sorted(rows, key=lambda row: row["label"])
        elif sort_by_pnl:
            rows = sorted(rows, key=lambda row: row["pnl"], reverse=True)
        else:
            rows = sorted(rows, key=lambda row: (row["count"], row["pnl"]), reverse=True)
        body = "".join(
            "<tr>"
            f"<td>{html.escape(row['label'])}</td>"
            f"<td>{row['count']:,}</td>"
            f"<td class='{cls._value_class(row['pnl'])}'>{cls._won(row['pnl'])}</td>"
            f"<td class='{cls._value_class(row['avg_return'])}'>{cls._pct(row['avg_return'])}</td>"
            f"<td>{cls._pct(row['positive_rate'])}</td>"
            f"<td>{cls._pct(row['winner_rate'])}</td>"
            "</tr>"
            for row in rows
        )
        return (
            "<table><thead><tr><th>구분</th><th>거래</th><th>실현손익</th>"
            "<th>평균수익률</th><th>수익거래</th><th>3R 실현</th></tr></thead>"
            f"<tbody>{body}</tbody></table>"
        )

    @classmethod
    def _trade_table(cls, trades: List[MonthlyTrade]) -> str:
        if not trades:
            return '<p class="note">표시할 거래가 없습니다.</p>'
        body = "".join(
            "<tr>"
            f"<td>{html.escape(cls._stock_label(trade))}</td>"
            f"<td>{trade.entry_date}</td><td>{trade.exit_date}</td>"
            f"<td>{trade.budget_multiplier:.0%}</td>"
            f"<td class='{cls._value_class(trade.pnl_amount)}'>{cls._won(trade.pnl_amount)}</td>"
            f"<td class='{cls._value_class(trade.return_pct)}'>{cls._pct(trade.return_pct)}</td>"
            f"<td>{'Y' if trade.winner_reached else 'N'}</td>"
            f"<td>{'Y' if trade.winner_realized else 'N'}</td>"
            f"<td>{html.escape(trade.exit_reason)}</td>"
            "</tr>"
            for trade in sorted(trades, key=lambda item: item.pnl_amount, reverse=True)
        )
        return (
            "<table><thead><tr><th>종목</th><th>매수일</th><th>매도일</th>"
            "<th>예산</th><th>손익</th><th>수익률</th><th>3R 도달</th>"
            "<th>3R 실현</th><th>최종 매도 사유</th></tr></thead>"
            f"<tbody>{body}</tbody></table>"
        )

    @classmethod
    def _metric_card(
        cls,
        label: str,
        value: str,
        signed_value: Optional[float] = None,
        note: str = "",
    ) -> str:
        value_class = cls._value_class(signed_value) if signed_value is not None else ""
        return (
            '<article class="card">'
            f'<div class="label">{html.escape(label)}</div>'
            f'<div class="value {value_class}">{html.escape(value)}</div>'
            f'<div class="note">{html.escape(note)}</div>'
            "</article>"
        )

    @staticmethod
    def _stock_label(trade: MonthlyTrade) -> str:
        return f"{trade.name} ({trade.ticker})" if trade.name else trade.ticker

    @staticmethod
    def _number(value, default: float = 0.0) -> float:
        if value is None or str(value).strip() == "":
            return default
        return float(str(value).replace(",", "").replace("%", "").strip())

    @staticmethod
    def _boolean(value) -> bool:
        return str(value).strip().upper() in {"Y", "YES", "TRUE", "1"}

    @staticmethod
    def _normalize_date(value: str) -> str:
        for date_format in ("%Y-%m-%d", "%Y%m%d"):
            try:
                return datetime.strptime(value.strip(), date_format).strftime("%Y-%m-%d")
            except ValueError:
                continue
        raise ValueError("invalid trade date")

    @staticmethod
    def _month_bounds(year_month: str) -> Tuple[datetime, datetime]:
        try:
            month_start = datetime.strptime(year_month, "%Y%m")
        except ValueError as exc:
            raise ValueError("기준월은 YYYYMM 형식이어야 합니다.") from exc
        if month_start.month == 12:
            next_month = month_start.replace(year=month_start.year + 1, month=1)
        else:
            next_month = month_start.replace(month=month_start.month + 1)
        return month_start, next_month

    @staticmethod
    def _won(value: float) -> str:
        return f"{value:+,.0f}원"

    @staticmethod
    def _pct(value: float) -> str:
        return f"{value:+.2f}%"

    @staticmethod
    def _ratio(value: float) -> str:
        return "∞" if math.isinf(value) else f"{value:.2f}"

    @staticmethod
    def _value_class(value: float) -> str:
        if value > 0:
            return "good"
        if value < 0:
            return "bad"
        return ""
