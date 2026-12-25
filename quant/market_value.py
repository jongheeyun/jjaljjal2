"""Additional, JSON-only market research. The shared trading database is read-only."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import time

import pandas as pd

from quant import qullamaggie as qm
from quant.foreign_flow import KST, number
from quant.ma200_screening import screen_stock
from quant.value_fundamentals import CACHE, YEARS, cached, collect_public, universe

PRICE_COLUMNS = ["open", "high", "low", "close", "volume", "value", "market_cap",
                 "foreign_investor_volume", "institution_volume"]


def prepare_public(kospi, kosdaq, stop):
    today = datetime.now(KST).date()
    names, membership = universe(kosdaq, today)
    try:
        public = collect_public(dict(kospi), names, today, stop=stop)
    except Exception as exc:
        public = {}
        membership["fundamentals_error"] = type(exc).__name__
    return names, membership, public


def flow_amounts(trends, dates):
    """Require all ten signed daily amounts independently for each investor class."""
    result = {}
    for field in ("foreign_total", "institution"):
        try:
            values = [number(trends[day][field]) for day in dates]
            if len(values) != 10 or any(not v.is_integer() or abs(v) >= 10**12 for v in values):
                raise ValueError
            result[field] = sum(map(int, values))
        except (KeyError, TypeError, ValueError, OverflowError):
            result[field] = None
    return result


def _db_history(names, end, db_path):
    start = end - pd.Timedelta(days=810)
    params = (start.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        sessions = db.execute("SELECT DISTINCT date FROM stock_price WHERE date BETWEEN ? AND ? ORDER BY date",
                              params).fetchall()
        prices = pd.read_sql_query(
            f"SELECT ticker,date,{','.join(PRICE_COLUMNS)} FROM stock_price WHERE date BETWEEN ? AND ? "
            f"AND ticker IN ({','.join('?' for _ in names)}) ORDER BY date", db, params=(*params, *names))
    calendar = pd.to_datetime([str(day) for day, in sessions], format="%Y%m%d")
    prices["date"] = pd.to_datetime(prices.date.astype(str), format="%Y%m%d")
    return calendar, {ticker: frame.set_index("date")[PRICE_COLUMNS] for ticker, frame in prices.groupby("ticker")}


def _supplement(broker, ticker, name, frame, end, need_long, cache):
    """Keep the extra LS rows separate from stock_price and from live strategy state."""
    if not frame.empty and end in frame.index and not need_long:
        return frame
    count = 420 if need_long or frame.empty else max(3, min(420, (end - frame.index[-1]).days + 2))

    def fetch():
        result = broker.get_historical_stock_data(ticker, name, count)
        if result.get("ticker") != ticker:
            raise ValueError("unexpected security")
        rows = [{k: row.get(k) for k in ["date", *PRICE_COLUMNS]} for row in result["data"]]
        if not rows or not any(str(r["date"]) == end.strftime("%Y%m%d") for r in rows):
            raise ValueError("evaluation date unavailable")
        return rows

    path = cache / "daily" / f"{ticker}_{'long' if need_long else 'recent'}.json"
    rows = cached(path, end.date(), 1, fetch)["value"]
    extra = pd.DataFrame(rows)
    extra["date"] = pd.to_datetime(extra.date.astype(str), format="%Y%m%d")
    extra = extra.set_index("date").loc[lambda x: x.index <= end]
    if not extra.index.is_unique:
        raise ValueError("duplicate daily bar")
    if frame.empty:
        return extra.sort_index()
    return pd.concat([frame.loc[~frame.index.isin(extra.index)], extra]).sort_index()


def _price_metrics(frame, sessions, end, amounts):
    result = {"close": None, "high_52w": None, "drawdown_52w_pct": None, "market_cap": None,
              "foreign_net": amounts.get("foreign_total"), "institution_net": amounts.get("institution"),
              "foreign_net_pct_cap": None, "institution_net_pct_cap": None}
    if end not in frame.index:
        return result
    close, cap = frame.at[end, "close"], frame.at[end, "market_cap"]
    if pd.notna(cap) and cap > 0:
        result["market_cap"] = float(cap)
        for investor in ("foreign", "institution"):
            amount = result[investor + "_net"]
            if amount is not None:
                result[investor + "_net_pct_cap"] = round(100 * amount / float(cap), 6)
    if pd.isna(close) or close <= 0:
        return result
    result["close"] = float(close)
    start = end - pd.Timedelta(weeks=52)
    window = sessions[(sessions > start) & (sessions <= end)]
    highs = frame.high.reindex(window)
    if len(sessions) and sessions[0] <= start and len(window) >= 200 and highs.notna().all() and highs.min() > 0:
        high = float(highs.max())
        if high >= close:
            result.update(high_52w=high, drawdown_52w_pct=round(100 * (float(close) / high - 1), 4))
    return result


def _diagnose(ticker, name, frame, benchmark, sessions, membership):
    """Use the existing rules and KOSPI RS benchmark without emitting any orders or rankings."""
    if len(sessions) < 2 or sessions[-1] not in frame.index:
        return {"status": "UNKNOWN", "reason": "MISSING_EVALUATION_DATE"}
    ma = screen_stock(ticker, name, frame, benchmark, sessions, sessions[-1])
    bars = frame.assign(turnover_krw=frame.value * 1_000_000)
    setup = qm.evaluate_stock(ticker, name, bars, benchmark, sessions)
    conditions = []
    for item in setup["conditions"]:
        # U01 in the original evaluator assumes its KOSPI-only caller selected the universe.
        threshold = membership if item["rule_id"] == "U01" else item["threshold"]
        conditions.append([item["asof"], item["rule_id"], item["status"], item["value"],
                           threshold, item["reason_codes"]])
    return qm.serialise({
        "status": "evaluated", "ma200": ma,
        "first_base": {**{key: setup[key] for key in ("display_state", "watch_status", "prebreakout_status",
                       "signal_status", "candidate_status", "price_levels", "reasons", "order_eligible")},
                       "conditions": conditions},
    })


def _issues(row):
    issues = row["issues"]
    for year in YEARS:
        item = row["eps_consensus"].get(year)
        if not item or item["eps"] is None:
            issues.append("NO_EPS_" + year)
        elif item["revision_1m_pct"] is None or item["revision_3m_pct"] is None:
            issues.append("REVISION_BASE_MISSING_OR_NONPOSITIVE_" + year)
    if row["forward"].get("estimated_per_12m") is None:
        issues.append("NO_ESTIMATED_PER_12M")
    if row["forward"].get("per_12m") is None:
        issues.append("NO_FORWARD_PER_12M")
    if row["forward"].get("pbr_12m") is None:
        issues.append("NO_FORWARD_PBR_12M")
    if not row["quarters"]:
        issues.append("NO_QUARTERLY_DATA")
    elif any(row["quarters"][0].get(key) is None for key in
             ("operating_margin_pct", "operating_cash_flow", "capex", "fcf", "net_cash")):
        issues.append("LATEST_QUARTER_INCOMPLETE")
    if any(row["ratios"].get(k, {}).get("n", 0) < 5 for k in ("per", "pbr")):
        issues.append("LESS_THAN_FIVE_FISCAL_OBSERVATIONS")
    if row["market"]["drawdown_52w_pct"] is None:
        issues.append("INCOMPLETE_52W_HIGH_OR_CLOSE")
    if any(row["market"][k] is None for k in ("foreign_net_pct_cap", "institution_net_pct_cap")):
        issues.append("INCOMPLETE_10D_FLOW_OR_MATCHING_CAP")
    if row.get("diagnostics", {}).get("status") == "UNKNOWN":
        issues.append("DIAGNOSTICS_UNAVAILABLE")


def coverage(rows):
    """Counts refer to usable values, not just successful HTTP requests."""
    counts = {}
    for year in YEARS:
        estimates = [r["eps_consensus"][year] or {} for r in rows]
        for key in ("eps", "revision_1m_pct", "revision_3m_pct"):
            counts[f"{key}_{year}"] = sum(item.get(key) is not None for item in estimates)
    for key in ("pbr_12m", "per_12m", "estimated_per_12m"):
        counts[key] = sum(r["forward"].get(key) is not None for r in rows)
    for key in ("per", "pbr"):
        counts[key + "_5_fy"] = sum(r["ratios"].get(key, {}).get("n", 0) == 5 for r in rows)
    for key in ("operating_margin_pct", "operating_cash_flow", "capex", "fcf", "net_cash", "net_debt"):
        counts["latest_quarter_" + key] = sum(bool(r["quarters"]) and r["quarters"][0].get(key) is not None
                                              for r in rows)
    for key in ("foreign_net_pct_cap", "institution_net_pct_cap", "drawdown_52w_pct"):
        counts[key] = sum(r["market"][key] is not None for r in rows)
    return counts


def collect_value(kospi, prepared, flow, benchmark, broker, *, db_path="db/stock.db", cache=CACHE, now=None):
    kosdaq, membership, public = prepared
    names = dict(kospi) | kosdaq
    today = pd.Timestamp(now or datetime.now(KST).date()).normalize()
    dates = flow.get("dates", [])
    end = pd.Timestamp(dates[-1]) if dates else today - pd.Timedelta(days=1)
    errors = [membership["warning"]] if membership.get("warning") else []
    try:
        calendar, histories = _db_history(names, end, db_path)
    except (sqlite3.Error, pd.errors.DatabaseError, ValueError, OSError):
        calendar, histories = pd.DatetimeIndex([]), {}
        errors.append("DB_UNAVAILABLE")
    if not dates:
        errors.append("FLOW_CALENDAR_UNAVAILABLE")
        if len(calendar):
            end = calendar[-1]
    if benchmark is None or benchmark.dropna().empty:
        benchmark = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
        errors.append("BENCHMARK_UNAVAILABLE")
    benchmark = benchmark.dropna().copy()
    benchmark.index = pd.DatetimeIndex(benchmark.index).tz_localize(None).normalize()
    sessions = calendar.union(benchmark.index).union(pd.DatetimeIndex(pd.to_datetime(dates)))
    sessions = sessions[sessions <= end].unique().sort_values()
    diagnostic_days = sessions[sessions < today][-401:]
    high_days = sessions[sessions > end - pd.Timedelta(weeks=52)]
    kosdaq_days = high_days.union(diagnostic_days)
    empty = pd.DataFrame(columns=PRICE_COLUMNS, index=pd.DatetimeIndex([]))
    rows = []
    for i, (ticker, name) in enumerate(names.items(), 1):
        row = {"ticker": ticker, "name": name, "market_code": "KOSDAQ" if ticker in kosdaq else "KOSPI",
               "eps_consensus": {}, "forward": {},
               "quarters": [], "ratios": {}, "issues": [], **public.get(ticker, {})}
        row["issues"] = list(row["issues"])
        if ticker not in public:
            row["issues"].append("PUBLIC_DATA_UNAVAILABLE")
        for year in YEARS:
            row["eps_consensus"].setdefault(year, None)
        for field in ("estimated_per_12m", "per_12m", "pbr_12m", "eps_12m", "bps_12m"):
            row["forward"].setdefault(field, None)
        frame = histories.get(ticker, empty)
        # A short update covers recent dates only. Use a full fetch for older gaps.
        required = kosdaq_days if ticker in kosdaq else high_days
        need_long = len(frame) < (320 if ticker in kosdaq else 210)
        if not need_long:
            need_long = not required[required <= frame.index[-1]].isin(frame.index).all()
        if broker is not None and (dates or len(calendar)):
            try:
                frame = _supplement(broker, ticker, name, frame, end, need_long, cache)
            except Exception as exc:
                row["issues"].append("DAILY:" + type(exc).__name__)
        frame = frame.apply(pd.to_numeric, errors="coerce").replace([float("inf"), -float("inf")], float("nan"))
        amounts = flow.get("amounts", {}).get(ticker)
        if dates and amounts is None and broker is not None:
            try:
                trends = broker.get_investor_trade_trends2(
                    ticker, dates[0], dates[-1], volvalgb="0", msmdgb="0", nujukgb="0", marketgb="K")
                amounts = flow_amounts(trends, dates)
            except Exception as exc:
                row["issues"].append("FLOW:" + type(exc).__name__)
            time.sleep(0.3)
        row["market"] = _price_metrics(frame, sessions, end, amounts or {})
        if ticker in kosdaq:
            try:
                row["diagnostics"] = _diagnose(ticker, name, frame, benchmark, diagnostic_days, membership["source"])
            except Exception as exc:
                row["diagnostics"] = {"status": "UNKNOWN", "reason": type(exc).__name__}
        _issues(row)
        rows.append(row)
        if i % 50 == 0:
            print(f"가치 분석 수급·일봉·기술 조건 {i}/{len(names)}종목 처리")

    return {
        "status": "partial" if errors or any(r["issues"] for r in rows) else "ok",
        "errors": errors, "kosdaq_universe": membership, "stock_count": len(rows), "coverage": coverage(rows),
        "market_date": str(end.date()), "flow_dates": dates,
        "diagnostic_date": str(diagnostic_days[-1].date()) if len(diagnostic_days) else None,
        "diagnosed_count": sum(r.get("diagnostics", {}).get("status") == "evaluated" for r in rows),
        "definitions": {
            "eps_consensus": "결산연도별 EPS(원/주). Yahoo 미제공 연도는 FnGuide 연간 추정치(E) 사용. 변화율(%)은 같은 출처·결산기 기준으로 Yahoo는 30·90일 전, FnGuide는 2028년의 1·3개월 전 추정치 대비 계산. 과거값이 0 이하면 미산출.",
            "forward": "per_12m·pbr_12m(배), eps_12m·bps_12m(원/주)는 FnGuide 기업모니터의 익월부터 12개월 컨센서스. quote_date는 해당 페이지의 시세일. estimated_*는 Yahoo 가격일(price_date) 기준 두 연간 EPS의 잔여 일수 가중 근사치로 양수 EPS만 PER 계산.",
            "quarters": "Yahoo 분기 실적, 원. 영업이익률(%)은 영업이익/매출액, 매출액 누락 시 영업수익 사용. CAPEX는 지출 양수, FCF 미제공 시 영업현금흐름-CAPEX. 순현금=현금및현금성자산-총차입금, 순차입금은 반대 부호.",
            "ratios": "Stock Analysis 또는 Yahoo 중 유효값이 많은 단일 출처의 과거 5년 결산일 PER·PBR(배) 표본, n은 유효 관측 수. 일별 분포가 아님.",
            "market": "LS t1305 종가 및 52주 고가(원), 하락률=(종가/고가-1)×100. LS t1702 KRX 외인계·기관 10거래일 누적 순매수와 마지막 날 시총(백만원), 비율(%). 기업행동 수정 기준 미검증.",
            "diagnostics": "코스닥 별도 관측 진단. KOSPI 대비 RS, 기존 MA200 및 쿨라매기 완화 조건. 매매 신호 없음. 판정 불가 포함.",
            "first_base_columns": ["기준일", "규칙", "상태", "실제값", "기준값", "사유"],
            "first_base_rules": {k: ("코스닥 분석 대상 목록" if k == "U01" else v[0]) for k, v in qm.RULES.items()},
            "source_dates": "공개자료 조회일(KST). 결측은 null 또는 빈 배열. 실제 공시일과 다를 수 있음.",
        },
        "stocks": rows,
    }
