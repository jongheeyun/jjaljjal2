"""연도별 주가 수익률을 공통 일봉 DB에서 계산한다."""

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, timedelta
from math import isfinite
from pathlib import Path
import sqlite3

from quant.foreign_flow import FlowDataError, KRX_CONFIRMED_CLOSURES, parse_day, parse_ls_rows, weekdays
from sys_trading.ls_security_openapi import LSInvestorDataError


@dataclass
class AnnualReturns:
    end: date | None = None
    returns: dict[str, float] = field(default_factory=dict)
    warning: str = ""


def _price_return(rows):
    """전년 마지막 종가부터 해당 연도 마지막 종가까지의 수익률."""
    if any(not isinstance(c, (int, float)) or not isfinite(c) or c <= 0 for c, _ in rows):
        return None
    base = previous = rows[0][0]
    correction = 1.0
    for close, change_pct in rows[1:]:
        if not isinstance(change_pct, (int, float)) or not isfinite(change_pct) or change_pct <= -100:
            return None
        ratio = close / previous
        # LS 등락률은 0.01%p 단위다. 주식 분할·병합 등으로 전일 종가와
        # 당일 기준가가 달라진 날만 종가 비율 대신 LS가 제공한 등락률을 쓴다.
        if abs((ratio - 1) * 100 - change_pct) > 0.005 + 1e-10:
            correction *= (1 + change_pct / 100) / ratio
        previous = close
    return previous / base * correction - 1


def _extend_to_latest(period, prices, names, start, cutoff, broker):
    """DB 이후 거래일을 확인하고 누락된 LS 일봉을 메모리에서만 보완한다."""
    if not any(day not in KRX_CONFIRMED_CLOSURES for day in weekdays(start, cutoff)):
        return 0
    if broker is None:
        period.warning = "최신 거래일을 확인하지 못해 DB 기준으로 표시합니다."
        return 0
    try:
        payload = broker.get_daily_kospi200(f"{start:%Y%m%d}", f"{cutoff:%Y%m%d}")
        sessions, invalid = parse_ls_rows(payload, "kospi200", start, cutoff)
        if invalid or not sessions:
            raise FlowDataError("거래일 확인 실패")
    except (FlowDataError, LSInvestorDataError):
        period.warning = "최신 거래일을 확인하지 못해 DB 기준으로 표시합니다."
        return 0

    days = sorted(sessions)
    extra = {}
    print(f"최근 거래일 {days[-1]}까지 종목별 일봉을 조회합니다.")
    for index, ticker in enumerate(prices, 1):
        if index % 25 == 0 or index == len(prices):
            print(f"일봉 조회 중 {index}/{len(prices)}")
        try:
            # 장중 조회 시 아직 마감하지 않은 오늘 일봉이 포함될 수 있다.
            response = broker.get_historical_stock_data(ticker, names[ticker], len(days) + 1)
            rows = {parse_day(str(row["date"])): row for row in response["data"]}
            values = [(float(rows[d]["close"]), float(rows[d]["diff"])) for d in days]
            if all(isfinite(c) and c > 0 and isfinite(r) and r > -100 for c, r in values):
                extra[ticker] = values
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if not extra:
        period.warning = "최신 일봉을 가져오지 못해 DB 기준으로 표시합니다."
        return 0
    if len(extra) < len(prices):
        period.warning = f"최신 일봉이 부족한 {len(prices) - len(extra)}개 종목을 제외했습니다."
    for ticker, rows in extra.items():
        prices[ticker].extend(rows)
    period.end = days[-1]
    return len(days)


def load_annual_returns(names, now, db_path="db/stock.db", *, broker=None):
    """한국 시각 현재 연도와 직전 두 연도에 공통 관측일이 모두 있는 종목만 비교한다."""
    results = {year: AnnualReturns() for year in range(now.year, now.year - 3, -1)}
    codes = sorted(names)
    if not codes:
        return results
    cutoff = now.date()
    if (now.hour, now.minute) < (15, 30):
        cutoff -= timedelta(days=1)
    placeholders = ",".join("?" for _ in codes)
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for year, period in results.items():
            current = year == now.year
            end = cutoff if current else date(year, 12, 31)
            if end.year != year:
                continue
            base_day, = db.execute(
                "SELECT MAX(date) FROM stock_price WHERE date BETWEEN ? AND ?",
                (f"{year - 1}1201", f"{year - 1}1231"),
            ).fetchone()
            first, last, count = db.execute(
                "SELECT MIN(date), MAX(date), COUNT(DISTINCT date) FROM stock_price WHERE date BETWEEN ? AND ?",
                (f"{year}0101", f"{end:%Y%m%d}"),
            ).fetchone()
            if not base_day or (count and str(first)[:6] != f"{year}01"):
                continue
            if not current and (not count or str(last)[:6] != f"{year}12"):
                continue
            period.end = parse_day(str(last)) if last else None
            prices = defaultdict(list)
            for ticker, close, change_pct in db.execute(
                f"""SELECT ticker, close, diff FROM stock_price
                    WHERE ticker IN ({placeholders}) AND date BETWEEN ? AND ?
                    ORDER BY ticker, date""",
                (*codes, base_day, f"{end:%Y%m%d}"),
            ):
                prices[ticker].append((close, change_pct))
            # 기본키가 (ticker, date)이므로 관측일 수로 누락을 확인할 수 있다.
            prices = {code: rows for code, rows in prices.items() if len(rows) == count + 1}
            if current:
                start = period.end + timedelta(days=1) if period.end else date(year, 1, 1)
                count += _extend_to_latest(period, prices, names, start, end, broker)
            for ticker, rows in prices.items():
                if count and len(rows) == count + 1:
                    result = _price_return(rows)
                    if result is not None:
                        period.returns[ticker] = result
    return results
