"""Public data for the full JSON report. Never uses the brokerage session."""

from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
import re
import statistics
import time
from zipfile import ZipFile

from bs4 import BeautifulSoup
import requests

from quant.foreign_flow import KST, number
from quant.foreign_flow_report import write_text

MASTER = "https://new.real.download.dws.co.kr/common/master/kosdaq_code.mst.zip"
SUMMARY = "https://query2.finance.yahoo.com/v10/finance/quoteSummary/"
FUNDAMENTALS = "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
RATIOS = "https://stockanalysis.com/quote/{exchange}/{ticker}/financials/ratios/"
CONSENSUS = "https://comp.fnguide.com/CompanyInfo/Consensus"
TREND = "https://comp.fnguide.com/CompanyInfo/getCnsTrend"
MONITOR = "https://comp.wisereport.co.kr/company/c1010001.aspx"
QUARTER_RESULTS = "https://comp.fnguide.com/CompanyInfo/getSnpFinancial"
CACHE = Path("data/market_reports/cache")
FIELDS = {
    "TotalRevenue": "revenue",
    "OperatingRevenue": "operating_revenue", "OperatingCashFlow": "operating_cash_flow",
    "CapitalExpenditure": "capex_signed", "FreeCashFlow": "fcf",
    "TotalDebt": "total_debt", "CashAndCashEquivalents": "cash_and_equivalents",
}
YEARS = ("2026", "2027", "2028")


def kosdaq_members(content):
    # KIS stocks_info/kis_kosdaq_code_mst.py: 221-character fixed tail without newline.
    with ZipFile(BytesIO(content)) as z:
        info = z.getinfo("kosdaq_code.mst")
        if info.file_size > 5_000_000:
            raise ValueError("unexpected master size")
        lines = z.read(info).decode("cp949").splitlines()
    names = {}
    for line in lines:
        if len(line) >= 243 and line[-221 + 35] == "Y":
            code, name = line[:9].strip(), line[21:-221].strip()
            if not re.fullmatch("[0-9A-Z]{6}", code) or not name or code in names:
                raise ValueError("invalid master row")
            names[code] = name
    if len(names) != 150:
        raise ValueError("unexpected constituent count")
    return {"names": names, "file_date": date(*info.date_time[:3]).isoformat()}


def _number(value):
    if isinstance(value, dict):
        value = value.get("raw")
    try:
        return number(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _revision(current, previous):
    if current is None or previous is None or previous <= 0:
        return None
    return round((current / previous - 1) * 100, 4)


def estimates(payload, symbol):
    result = payload["quoteSummary"]["result"][0]
    quote = result["price"]
    if quote["symbol"] != symbol or quote["currency"] != "KRW":
        raise ValueError("wrong security or currency")
    price = _number(quote.get("regularMarketPrice"))
    asof = datetime.fromtimestamp(quote["regularMarketTime"], KST).date()
    years = {}
    for row in result.get("earningsTrend", {}).get("trend", []):
        if not re.fullmatch(r"\+?\d+y", row.get("period", "")):
            continue
        trend, estimate = row.get("epsTrend", {}), row.get("earningsEstimate", {})
        if trend.get("epsTrendCurrency", estimate.get("earningsCurrency")) != "KRW":
            continue
        end = date.fromisoformat(row["endDate"])
        current = _number(trend.get("current"))
        old1, old3 = (_number(trend.get(k)) for k in ("30daysAgo", "90daysAgo"))
        years[str(end.year)] = {
            "period_end": end.isoformat(), "eps": current, "analysts": _number(estimate.get("numberOfAnalysts")),
            "eps_30d_ago": old1, "eps_90d_ago": old3,
            "revision_1m_pct": _revision(current, old1), "revision_3m_pct": _revision(current, old3),
        }

    # Linear annual EPS blend. Explicitly distinct from the vendor's next-FY forward PE.
    forward = {"price_date": asof.isoformat(), "price": price, "estimated_eps_12m": None,
               "estimated_per_12m": None, "pbr_12m": None}
    future = sorted((date.fromisoformat(r["period_end"]), r["eps"]) for r in years.values()
                    if r["period_end"] > asof.isoformat())
    if len(future) >= 2:
        (end, eps), (next_end, next_eps) = future[:2]
        span = (next_end - end).days
        if eps is not None and next_eps is not None and 364 <= span <= 366 and (end - asof).days <= span:
            weight = (end - asof).days / span
            blended = weight * eps + (1 - weight) * next_eps
            forward.update(estimated_eps_12m=round(blended, 4), first_fy=end.year, first_weight=round(weight, 6))
            if price and price > 0 and blended > 0:
                forward["estimated_per_12m"] = round(price / blended, 4)
    if forward["estimated_per_12m"] is None:
        forward["per_reason"] = "NO_MATCHING_FY_PAIR_OR_NONPOSITIVE_EPS_OR_PRICE"
    return {"eps_consensus": {y: years.get(y) for y in sorted(set(YEARS) | years.keys())}, "forward": forward}


def _table_date(table):
    day = next((h["NM"] for h in table["header"] if h["ID"] == "ACC_NM"), None)
    return datetime.strptime(day, "%Y/%m/%d").date().isoformat() if day else None


def fnguide_estimates(html, ticker):
    """Read the JSON tables embedded in the annual consensus page without executing JS."""
    init = re.search(r"""consensus\.init\(\{\s*cmp_cd:\s*['"]([0-9A-Z]+)['"],\s*
                        consol_typ:\s*['"]([CP])['"]""", html, re.X)
    if not init or init[1] != ticker:
        raise ValueError("unexpected FnGuide security")

    def table(name):
        match = re.search(r"\b" + name + r"\s*:\s*", html[init.end():])
        if not match:
            raise ValueError("missing FnGuide table")
        return json.JSONDecoder().raw_decode(html, init.end() + match.end())[0]

    annual = table("perforTrend")
    eps = next((r for r in annual["data"] if r["NAME"] == "EPS" and r["UNIT"] == "(원)"), {})
    if not eps:
        return {}
    # A missing revision table must only disable the cross-table comparison.
    try:
        as_of = _table_date(table("cnsTrend"))
    except (KeyError, TypeError, ValueError):
        as_of = None
    years = {}
    for h in annual["header"]:
        if h["EP_CHK"] != "E" or not re.fullmatch(r"VAL\d+", h["CD"]):
            continue
        period = datetime.strptime(h["YYMM"], "%Y/%m")
        year = str(period.year)
        current = _number(eps.get(h["CD"]))
        if year in YEARS and current is not None:
            end = date(period.year, period.month, monthrange(period.year, period.month)[1])
            years[year] = {
                "source": "FnGuide", "as_of": as_of, "accounting": "연결" if init[2] == "C" else "별도",
                "period_end": end.isoformat(), "eps": current, "analysts": None,
                "eps_30d_ago": None, "eps_90d_ago": None,
                "revision_1m_pct": None, "revision_3m_pct": None,
            }
    return years


def fnguide_revisions(table, forecast):
    eps = next((r for r in table["data"] if r["ACC_NM"] == "EPS" and r["UNIT"] == "(원)"), {})
    # This response does not echo the fiscal period. Check both snapshots before joining.
    if (not forecast["as_of"] or _table_date(table) != forecast["as_of"]
            or _number(eps.get("VAL1")) != forecast["eps"]):
        raise ValueError("inconsistent FnGuide snapshots")
    columns = {h["NM"]: h["ID"] for h in table["header"]}
    result = {}
    for months in (1, 3):
        old = _number(eps.get(columns.get(f"{months}개월전")))
        result[f"eps_{months}m_ago"] = old
        result[f"revision_{months}m_pct"] = _revision(forecast["eps"], old)
    return result


def fnguide_forward(html, ticker):
    page = BeautifulSoup(html, "html.parser")
    security = page.select_one("#hd_cmp_cd")
    if not security or security.get("value") != ticker:
        raise ValueError("unexpected company monitor security")
    for table in page.select("table.gHead03"):
        headers = [re.sub(r"\s+", "", h.get_text()) for h in table.select("thead th")]
        if "Fwd.12M(E)" not in headers:
            continue
        index = headers.index("Fwd.12M(E)")
        data = {}
        for tr in table.select("tbody tr"):
            cells = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
            if len(cells) == len(headers):
                data[cells[0]] = cells[index]
        if not {"PER", "PBR"}.intersection(data):
            raise ValueError("missing forward multiples")
        quote = page.select_one("#cTB11")
        stamp = quote.find_previous("p") if quote else None
        day = re.search(r"기준\s*:\s*(\d{4}\.\d\d\.\d\d)", stamp.get_text()) if stamp else None
        return {
            "source": "FnGuide 기업모니터", "accounting": data.get("회계기준"),
            "quote_date": date.fromisoformat(day[1].replace(".", "-")).isoformat() if day else None,
            "per_12m": _number(data.get("PER")), "pbr_12m": _number(data.get("PBR")),
            "eps_12m": _number(data.get("EPS", "").removesuffix("원")),
            "bps_12m": _number(data.get("BPS", "").removesuffix("원")),
        }
    raise ValueError("missing forward column")


def reported_quarters(payload, basis, today):
    """FnGuide Financial Highlight, frequency Q. The two statement rows are in KRW 100M."""
    table = payload["dataset"]
    fields = {item["NAME"]: item for item in table["data"]}
    income = fields["영업이익(발표기준)"]
    sales = fields.get("매출액", {})
    if any(row.get("UNIT") not in (None, "", "억원", "(억원)") for row in (income, sales)):
        raise ValueError("unexpected income statement unit")
    accounting = {"C": "연결", "P": "별도"}[basis]

    def won(value):
        amount = _number(value)
        return None if amount is None else int(Decimal(str(amount)) * 100_000_000)

    results = {}
    for column in table["header"]:
        if column.get("CONSOL_TYPE") != accounting or (column["EP_CHK"] or "").strip():
            continue
        key = column["CD"]
        if not re.fullmatch(r"VAL\d+", key):
            continue
        period = datetime.strptime(column["YYMM"], "%Y/%m")
        end = date(period.year, period.month, monthrange(period.year, period.month)[1])
        earnings, revenue = won(income.get(key)), won(sales.get(key))
        if end > today or earnings is None:
            continue
        results[end.isoformat()] = {
            "operating_income": earnings, "revenue": revenue, "income_accounting": accounting,
            "operating_income_source": "FnGuide 영업이익(발표기준)",
            "margin_denominator": "revenue",
            "operating_margin_pct": round(100 * earnings / revenue, 4) if revenue and revenue > 0 else None,
        }
    return results


def merge_quarters(quarters, reported):
    """Never promote an unverified Yahoo operating income, including from a legacy cache."""
    by_day = {row["period_end"]: row.copy() for row in quarters}
    for day in reported:
        by_day.setdefault(day, {"period_end": day, "operating_revenue": None,
                                "operating_cash_flow": None, "capex": None, "fcf": None,
                                "total_debt": None, "cash_and_equivalents": None,
                                "net_cash": None, "net_debt": None})
    for day, row in by_day.items():
        row.update(operating_income=None, operating_margin_pct=None, margin_denominator=None,
                   operating_income_source=None, income_accounting=None)
        if day in reported:
            row.update(reported[day])
    return [by_day[day] for day in sorted(by_day, reverse=True)]


def quarterly(payload, symbol, today):
    periods = {}
    for group in payload["timeseries"]["result"]:
        meta = group["meta"]
        key = meta["type"][0]
        if meta["symbol"] != [symbol] or not key.startswith("quarterly"):
            continue
        field = FIELDS.get(key.removeprefix("quarterly"))
        if not field:
            continue
        for item in group.get(key, []):
            if not item or item.get("currencyCode") != "KRW" or item.get("periodType") != "3M":
                continue
            day = item["asOfDate"]
            if date.fromisoformat(day) <= today:
                periods.setdefault(day, {})[field] = _number(item.get("reportedValue"))
    rows = []
    for day, raw in sorted(periods.items(), reverse=True):
        row = {field: raw.get(field) for field in FIELDS.values()}
        cash, debt = row["cash_and_equivalents"], row["total_debt"]
        capex, ocf = row.pop("capex_signed"), row["operating_cash_flow"]
        row.update(period_end=day,
                   capex=-capex if capex is not None else None, net_cash=None, net_debt=None)
        if cash is not None and debt is not None:
            row.update(net_cash=cash - debt, net_debt=debt - cash)
        if row["fcf"] is None and ocf is not None and capex is not None:
            row.update(fcf=ocf + capex, fcf_calculated=True)
        rows.append(row)
    return rows


def _distribution(history, source):
    history = sorted(history, key=lambda r: r["date"], reverse=True)[:5]
    result = {"source": source, "fiscal_year_ends": history}
    for metric in ("per", "pbr"):
        values = [row[metric] for row in history if row[metric] is not None]
        result[metric] = {"n": len(values)}
        if values:
            result[metric].update(min=min(values), median=statistics.median(values), max=max(values))
    return result


def yahoo_history(payload, symbol, today):
    history = {}
    for group in payload["timeseries"]["result"]:
        key = group["meta"]["type"][0]
        metric = {"annualPeRatio": "per", "annualPbRatio": "pbr"}.get(key)
        if metric is None or group["meta"]["symbol"] != [symbol]:
            continue
        for item in group.get(key, []):
            if not item or item.get("periodType") != "12M":
                continue
            day = item["asOfDate"]
            if today - timedelta(days=1827) < date.fromisoformat(day) <= today:
                row = history.setdefault(day, {"date": day, "per": None, "pbr": None})
                row[metric] = _number(item.get("reportedValue"))
    return _distribution(history.values(), "Yahoo")


def valuation_history(html, exchange, ticker, today):
    """Only dated fiscal-year observations, excluding Current, TTM and forecasts."""
    page = BeautifulSoup(html, "html.parser")
    if not page.title or f"({exchange.upper()}:{ticker})" not in page.title.get_text():
        raise ValueError("unexpected stock page")
    for table in page.find_all("table"):
        rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])] for tr in table.find_all("tr")]
        data = {row[0]: row[1:] for row in rows if row}
        if "Fiscal Year" not in data or not {"PE Ratio", "PB Ratio"}.intersection(data):
            continue
        history = []
        for i, label in enumerate(data["Fiscal Year"]):
            if not re.fullmatch(r"FY [0-9]{4}", label):
                continue
            period = data["Period Ending"][i]
            match = re.search(r"([A-Z][a-z]{2} \d{1,2}, \d{4})$", period)
            if not match:
                continue
            end = datetime.strptime(match[1], "%b %d, %Y").date()
            if not today - timedelta(days=1827) < end <= today:
                continue
            history.append({"date": end.isoformat(), **{
                key: _number(data[field][i]) if field in data else None
                for key, field in (("per", "PE Ratio"), ("pbr", "PB Ratio"))
            }})
        return _distribution(history, "Stock Analysis")
    raise ValueError("ratios not found")


def cached(path, today, ttl, fetch):
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if 0 <= (today - date.fromisoformat(saved["retrieved"])).days < ttl and "value" in saved:
            return saved
    except (OSError, ValueError, KeyError, TypeError):
        pass
    saved = {"retrieved": today.isoformat(), "value": fetch()}
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        write_text(path, json.dumps(saved, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    except OSError:
        pass
    return saved


def universe(kosdaq, today, cache=CACHE):
    def fetch():
        response = requests.get(MASTER, timeout=10)
        response.raise_for_status()
        return kosdaq_members(response.content)
    try:
        master = cached(cache / "kosdaq150.json", today, 1, fetch)["value"]
        return master["names"], {"source": "KIS", "file_date": master["file_date"], "count": len(master["names"])}
    except Exception as exc:
        return dict(kosdaq), {"source": "PROJECT_LIST", "count": len(dict(kosdaq)),
                              "warning": "KIS_MASTER_UNAVAILABLE", "error": type(exc).__name__}


def collect_public(kospi, kosdaq, today, cache=CACHE, *, stop=None):
    """One request at a time, with a per-feed circuit breaker and dated parsed-data cache."""
    from yfinance.data import YfData

    yahoo = YfData()
    failures = {}
    last_guide_request = 0.0
    fields = ",".join("quarterly" + k for k in FIELDS) + ",annualPeRatio,annualPbRatio"
    end = datetime.combine(today + timedelta(days=1), datetime.min.time(), KST)
    periods = dict(period1=int((end - timedelta(days=1828)).timestamp()), period2=int(end.timestamp()))
    results = {}
    with requests.Session() as session:
        for i, ticker in enumerate(dict(kospi) | dict(kosdaq), 1):
            if stop is not None and stop.is_set():
                break
            if not re.fullmatch("[0-9A-Z]{6}", ticker):
                continue
            exchange = "kosdaq" if ticker in kosdaq else "krx"
            symbol = ticker + (".KQ" if exchange == "kosdaq" else ".KS")
            row = results[ticker] = {"source_dates": {}, "issues": []}

            def load(source, request, *, ttl=1, cache_key=symbol):
                def fetch():
                    if failures.get(source, 0) >= 5:
                        raise ConnectionError("source paused")
                    if not source.startswith("fn_"):
                        time.sleep(0.5)
                    value = request()
                    # A cache hit says nothing about the provider's availability.
                    failures[source] = 0
                    return value

                if stop is not None and stop.is_set():
                    return {}
                try:
                    saved = cached(cache / source / (cache_key + ".json"), today, ttl, fetch)
                    row["source_dates"][source] = saved["retrieved"]
                    return saved["value"]
                except Exception as exc:
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                    if status == 429 or type(exc).__name__ == "YFRateLimitError":
                        failures[source] = 5
                    elif status != 404 and not isinstance(exc, (ValueError, KeyError)):
                        failures[source] = failures.get(source, 0) + 1
                    reason = "PAUSED" if failures.get(source, 0) >= 5 else type(exc).__name__
                    row["issues"].append(source + ":" + reason)
                    return {}

            def guide(url, **params):
                nonlocal last_guide_request
                # Time spent fetching other feeds also counts towards the FnGuide interval.
                time.sleep(max(0, last_guide_request + 0.5 - time.monotonic()))
                last_guide_request = time.monotonic()
                response = session.get(url, params=dict(cmp_cd=ticker, **params),
                                       headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
                response.raise_for_status()
                return response.content.decode("utf-8-sig")

            def get_estimates():
                params = dict(modules="earningsTrend,price", symbol=symbol, formatted="false")
                return estimates(yahoo.get_raw_json(SUMMARY + symbol, params=params, timeout=10), symbol)

            def get_quarters():
                payload = yahoo.get_raw_json(FUNDAMENTALS + symbol, params=dict(
                    symbol=symbol, type=fields, **periods), timeout=10)
                return {"quarters": quarterly(payload, symbol, today),
                        "annual_ratios": yahoo_history(payload, symbol, today)}

            def get_ratios():
                response = session.get(RATIOS.format(exchange=exchange, ticker=ticker), timeout=10)
                response.raise_for_status()
                return valuation_history(response.content, exchange, ticker, today)

            row.update(load("estimates", get_estimates))
            row.update(load("quarters", get_quarters))
            row["ratios"] = load("ratios", get_ratios, ttl=7)
            years = row.setdefault("eps_consensus", {})
            for item in years.values():
                if item:
                    item["source"] = "Yahoo"
            missing = [y for y in YEARS if (years.get(y) or {}).get("eps") is None]
            if missing:
                extra = load("fn_consensus", lambda: fnguide_estimates(guide(CONSENSUS), ticker))
                for year in missing:
                    if year in extra:
                        years[year] = extra[year]
            forward = row.setdefault("forward", {"estimated_per_12m": None})
            forward.update(load("fn_forward", lambda: fnguide_forward(guide(MONITOR, cn=""), ticker)))
            accounting = forward.get("accounting")
            if accounting not in ("연결", "별도"):
                accounting = next((item["accounting"] for item in years.values()
                                   if item and item.get("source") == "FnGuide"), None)
            income_basis = "P" if accounting == "별도" else "C"

            def get_reported():
                payload = guide(QUARTER_RESULTS, consol_typ=income_basis, freq_typ="Q")
                return reported_quarters(json.loads(payload), income_basis, today)

            reported = load("fn_reported", get_reported, cache_key=f"{symbol}.{income_basis}")
            row["quarters"] = merge_quarters(row.get("quarters", []), reported)
            if not reported:
                row["issues"].append("NO_REPORTED_OPERATING_INCOME")
            forecast = years.get("2028") or {}
            if forecast.get("source") == "FnGuide" and not forecast["as_of"]:
                row["issues"].append("fn_trend_2028:MISSING_SNAPSHOT_DATE")
            if forecast.get("source") == "FnGuide" and forecast["as_of"]:
                basis = "C" if forecast["accounting"] == "연결" else "P"
                period = forecast["period_end"][:7].replace("-", "")

                def get_revisions():
                    payload = guide(TREND, consol_typ=basis, freq_typ="Y", select_gsym=period, data_typ="1")
                    table = json.loads(payload)["dataset"]
                    return {"header": table["header"], "data": [r for r in table["data"] if r["ACC_NM"] == "EPS"],
                            "basis": basis, "period": period}

                trend = load("fn_trend_2028", get_revisions)
                if trend:
                    try:
                        if trend["basis"] != basis or trend["period"] != period:
                            raise ValueError("inconsistent FnGuide reporting period")
                        forecast.update(fnguide_revisions(trend, forecast))
                    except (KeyError, TypeError, ValueError):
                        row["issues"].append("fn_trend_2028:INCONSISTENT_SNAPSHOT")
            forward.pop("pbr_reason", None)  # Older Yahoo cache entries predate FnGuide.
            if forward.setdefault("pbr_12m", None) is None:
                forward["pbr_reason"] = "NO_FORWARD_PBR_12M"
            # Retain one provider's internally consistent series, never splice different ratios.
            annual = row.pop("annual_ratios", None)
            def observations(series):
                return sum(series.get(k, {}).get("n", 0) for k in ("per", "pbr"))
            if annual and observations(annual) > observations(row.get("ratios", {})):
                row["ratios"] = annual
                row["source_dates"]["ratios"] = row["source_dates"]["quarters"]
            if i % 50 == 0:
                print(f"가치 분석 공개 재무자료 {i}종목 처리")
    return results
