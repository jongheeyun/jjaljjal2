"""Collect and align daily foreign-investor flows without touching the trading DB."""

import configparser
from datetime import date, datetime, timedelta, timezone
from functools import partial
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from time import sleep
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from pykrx_openapi.constants import BASE_URL
from pykrx_openapi.rate_limiter import RateLimiter

from sys_trading.ls_security_openapi import LSSecurityOpenAPI, LSInvestorDataError


DEFAULT_START = date(2024, 1, 1)
DEFAULT_DB = Path("data/foreign_flow/foreign_flow.db")
DEFAULT_OUTPUT = Path("data/foreign_flow")
KST = ZoneInfo("Asia/Seoul")
LS_MAX_FUTURES_COUNT = 999

# KRX domestic market holiday table, 2024–2026 snapshot (2026-11-15).
# https://open.krx.co.kr/contents/MKD/01/0110/01100305/MKD01100305.jsp
KRX_CONFIRMED_CLOSURES = frozenset(date.fromisoformat(day) for day in """
2024-01-01 2024-02-09 2024-02-12 2024-03-01 2024-04-10 2024-05-01
2024-05-06 2024-05-15 2024-06-06 2024-08-15 2024-09-16 2024-09-17
2024-09-18 2024-10-01 2024-10-03 2024-10-09 2024-12-25 2024-12-31

2025-01-01 2025-01-27 2025-01-28 2025-01-29 2025-01-30 2025-03-03
2025-05-01 2025-05-05 2025-05-06 2025-06-03 2025-06-06 2025-08-15
2025-10-03 2025-10-06 2025-10-07 2025-10-08 2025-10-09 2025-12-25
2025-12-31

2026-01-01 2026-02-16 2026-02-17 2026-02-18 2026-03-02 2026-05-01
2026-05-05 2026-05-25 2026-06-03 2026-07-17 2026-08-17 2026-09-24
2026-09-25 2026-10-05 2026-10-09 2026-12-25 2026-12-31
""".split())

INDEX_COLUMNS = {
    "CLSPRC_IDX": "kospi_close",
    "CMPPREVDD_IDX": "kospi_change",
    "FLUC_RT": "kospi_change_pct",
    "ACC_TRDVOL": "kospi_volume",
    "ACC_TRDVAL": "kospi_trading_value",
}
KOSPI200_EXCLUDED_STOCKS = {
    "samsung_spot": ("삼성전자", "005930"),
    "sk_hynix_spot": ("SK하이닉스", "000660"),
}
KOSPI200_SPOT_SOURCES = ("kospi200_spot", *KOSPI200_EXCLUDED_STOCKS)
SOURCES = {
    "kospi": "KRX idx/kospi_dd_trd • KOSPI 종합지수",
    "kospi200": "LS t8429 • KOSPI200 현물 지수 종가",
    "spot": "LS t1665 • KRX KOSPI 전체 • 외인계 순매수",
    "futures": "LS t1664 • 선물(3) • 외국인 순매수",
    "kospi200_spot": "LS t1665 • KRX KOSPI200 전체 • 외인계 순매수",
    **{source: f"LS t1702 • KRX {name} ({ticker}) • 외인계 순매수"
       for source, (name, ticker) in KOSPI200_EXCLUDED_STOCKS.items()},
}
FUTURES_SCOPE = (
    "정규 KOSPI200 선물 (LS t1664 시장 코드 3). "
    "만기별·세션별 상세 범위는 응답에서 확인할 수 없습니다."
)


class FlowDataError(RuntimeError):
    """An expected source or input failure with a safe, user-facing message."""


class KRXAuthenticationError(FlowDataError):
    """The configured KRX key lacks access to the daily index service."""


def yesterday_kst():
    return datetime.now(KST).date() - timedelta(days=1)


def parse_day(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{8}", value):
        value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("날짜는 YYYY-MM-DD 또는 YYYYMMDD 형식으로 입력하세요.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("달력에 없는 날짜입니다.") from None


def number(value):
    if isinstance(value, bool):
        raise ValueError("숫자 필드에 불리언 값이 포함되었습니다.")
    if isinstance(value, str):
        value = value.strip()
        if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", value):
            raise ValueError("숫자 형식 오류")
        value = value.replace(",", "")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("유한한 숫자가 필요합니다.")
    return result


class KRXIndexSource:
    """Use the existing KRX endpoint and limiter with the documented AUTH_KEY header."""

    def __init__(self, api_key, session):
        self.session = session
        self.api_key = api_key
        self.limiter = RateLimiter(max_calls=5, period=1)

    def get_day(self, day):
        for attempt in range(3):
            self.limiter.wait_if_needed()
            try:
                response = self.session.get(
                    f"{BASE_URL}/idx/kospi_dd_trd",
                    params={"basDd": day.strftime("%Y%m%d")},
                    headers={"AUTH_KEY": self.api_key},
                    timeout=10,
                    allow_redirects=False,
                )
            except requests.RequestException:
                reason = "KRX 네트워크 연결 실패"
            else:
                status = response.status_code
                if status in (401, 403):
                    raise KRXAuthenticationError("KRX 인증 실패. KOSPI 시리즈 일별시세정보 이용 승인을 확인하세요.")
                if status == 200:
                    try:
                        rows = response.json()["OutBlock_1"]
                    except (ValueError, KeyError, TypeError):
                        raise FlowDataError("KRX 지수 응답 형식 오류") from None
                    return parse_index(day, rows)
                if status == 429:
                    reason = "KRX 호출 한도 초과"
                elif 500 <= status < 600:
                    reason = "KRX 서버 오류"
                else:
                    raise FlowDataError(f"KRX 지수 요청 실패 (HTTP {status})")
            if attempt < 2:
                sleep(2 ** attempt)
        raise FlowDataError(reason)


def parse_index(day, rows):
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise FlowDataError("KRX 지수 응답 목록 오류")
    if not rows:
        return {}, {}
    kospi = [row for row in rows if str(row.get("IDX_NM", "")).strip().upper() in {"코스피", "KOSPI"}]
    if len(kospi) != 1:
        raise FlowDataError("KRX 응답에 KOSPI 종합지수가 없거나 중복되었습니다.")
    row = kospi[0]
    try:
        if parse_day(row.get("BAS_DD")) != day:
            raise ValueError
        values = {
            name: number(row[field]) if row.get(field) not in (None, "", "-") else None
            for field, name in INDEX_COLUMNS.items()
        }
        if not values["kospi_close"] or values["kospi_close"] <= 0:
            raise ValueError
        if any(values[field] is not None and values[field] < 0
               for field in ("kospi_volume", "kospi_trading_value")):
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        raise FlowDataError("KRX 지수 날짜 또는 숫자 검증 실패") from None
    if values["kospi_trading_value"] is not None:
        values["kospi_trading_value"] /= 100_000_000
    return row, values


def parse_ls_rows(payload, source, start, end):
    if source in ("spot", "kospi200_spot"):
        tr, date_field, amount_field = "t1665", "date", "sa_17"
        index_code = "001" if source == "spot" else "101"
        if payload[f"{tr}OutBlock1"]:
            market = payload.get(f"{tr}OutBlock")
            if not isinstance(market, dict) or str(market.get("ex_upcode", "")).strip() != index_code:
                raise FlowDataError(f"LS증권 t1665 업종코드({index_code}) 불일치")
    elif source == "kospi200":
        tr, date_field, amount_field = "t8429", "date", "close"
        if payload[f"{tr}OutBlock1"]:
            market = payload.get(f"{tr}OutBlock")
            if not isinstance(market, dict) or str(market.get("shcode", "")).strip() != "101":
                raise FlowDataError("LS증권 t8429 KOSPI200 지수코드(101) 불일치")
    elif source in KOSPI200_EXCLUDED_STOCKS:
        tr, date_field, amount_field = "t1702", "date", "tjj0016"
    else:
        tr, date_field, amount_field = "t1664", "dt", "tjj17"
    accepted = {}
    seen = set()
    invalid = []
    for row in payload[f"{tr}OutBlock1"]:
        day = None
        try:
            day = parse_day(row[date_field])
            if day < start or day > end:
                continue
            if day in seen:
                accepted.pop(day, None)
                raise ValueError("duplicate")
            seen.add(day)
            if day.weekday() >= 5:
                raise ValueError("weekend")
            net = number(row[amount_field])
            if source == "kospi200" and net <= 0:
                raise ValueError("index close")
            if source != "kospi200" and (not net.is_integer() or abs(net) >= 10 ** 12):
                raise ValueError("amount")
        except (TypeError, KeyError, ValueError, OverflowError):
            invalid.append(day.isoformat() if day else "날짜 형식 오류")
            continue
        values = {"kospi200_close": net} if source == "kospi200" else {
            f"foreign_{source}_net": net, f"foreign_{source}_buy": None, f"foreign_{source}_sell": None,
        }
        if source in KOSPI200_SPOT_SOURCES:
            # t1702 reports million won; t1665 already reports 100 million won.
            values = {source: net / 100 if source in KOSPI200_EXCLUDED_STOCKS else net}
        accepted[day] = (row, values)
    return accepted, invalid


def open_db(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'observations'"
        ).fetchone()
        upgrade = schema is not None and any(repr(source) not in schema[0] for source in SOURCES)
        if upgrade:
            connection.execute("ALTER TABLE observations RENAME TO prior_observations")
        allowed_sources = ", ".join(map(repr, SOURCES))
        connection.execute(f"""
            CREATE TABLE IF NOT EXISTS observations (
                source TEXT NOT NULL CHECK (source IN ({allowed_sources})),
                date TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                values_json TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (source, date)
            )
        """)
        if upgrade:
            connection.execute("INSERT INTO observations SELECT * FROM prior_observations")
            connection.execute("DROP TABLE prior_observations")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS source_metadata (
                source TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                amount_unit TEXT NOT NULL,
                scope TEXT NOT NULL
            )
        """)
        with connection:
            connection.executemany("""
                INSERT OR IGNORE INTO source_metadata VALUES (?, ?, ?, ?)
            """, [
                ("kospi", SOURCES["kospi"], "억원", "KRX KOSPI 종합지수"),
                ("kospi200", SOURCES["kospi200"], "pt", "KOSPI200 현물 지수 (101)"),
                ("spot", SOURCES["spot"], "억원", "KRX KOSPI 전체, 등록·미등록 외국인 합계"),
                ("futures", SOURCES["futures"], "억원", FUTURES_SCOPE),
                *((source, SOURCES[source], "억원", "KRX 현물, 등록·미등록 외국인 합계")
                  for source in KOSPI200_SPOT_SOURCES),
            ])
        return connection
    except sqlite3.Error:
        connection.close()
        raise


def save_rows(connection, source, rows):
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with connection:
        connection.executemany("""
            INSERT INTO observations (source, date, raw_json, values_json, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source, date) DO UPDATE SET
                raw_json = excluded.raw_json, values_json = excluded.values_json,
                fetched_at = excluded.fetched_at
            WHERE excluded.values_json != '{}' OR observations.values_json = '{}'
        """, (
            (source, day.isoformat(), json.dumps(raw, ensure_ascii=False),
             json.dumps(values, allow_nan=False), fetched_at)
            for day, (raw, values) in rows.items()
        ))


def load_observations(connection, start, end):
    return {
        (source, parse_day(day)): (json.loads(values), fetched_at)
        for source, day, values, fetched_at in connection.execute("""
            SELECT source, date, values_json, fetched_at
            FROM observations WHERE date BETWEEN ? AND ? ORDER BY date
        """, (start.isoformat(), end.isoformat()))
    }


def weekdays(start, end):
    return [
        day for offset in range((end - start).days + 1)
        if (day := start + timedelta(days=offset)).weekday() < 5
    ]


def krx_key():
    config = configparser.ConfigParser(interpolation=None)
    config.read("config.ini", encoding="utf-8")
    return (os.getenv("KRX_API_KEY") or os.getenv("KRX_OPENAPI_KEY")
            or config.get("pykrx-openapi", "API_KEY", fallback="")).strip()


def collect_ls_dates(connection, source, label, dates, fetch, *, max_days, progress):
    problems = []
    pending_dates = sorted(dates)
    while pending_dates:
        chunk_end = pending_dates[-1]
        first = chunk_end - timedelta(days=max_days - 1)
        chunk = {day for day in pending_dates if day >= first}
        pending_dates = [day for day in pending_dates if day < first]
        chunk_start = min(chunk)
        progress(f"LS {label} 조회 {chunk_start} ~ {chunk_end}")
        try:
            payload = fetch(chunk_start.strftime("%Y%m%d"), chunk_end.strftime("%Y%m%d"))
            rows, invalid = parse_ls_rows(payload, source, chunk_start, chunk_end)
        except (FlowDataError, LSInvestorDataError) as exc:
            problems.append(f"{chunk_start} ~ {chunk_end}: {exc}")
            break
        save_rows(connection, source, {day: row for day, row in rows.items() if day in chunk})
        if not rows:
            problems.append(f"LS {label} {chunk_start} ~ {chunk_end} 구간의 관측값이 없습니다.")
        problems.extend(f"LS {label} 행 검증 실패: {day}" for day in invalid)
    return problems


def collect_kospi200_spot(connection, needed, broker, progress):
    sources = [
        ("kospi200_spot", "KOSPI200 현물", broker.get_daily_kospi200_spot),
        *((source, name, partial(broker.get_daily_stock_foreign_spot, ticker))
          for source, (name, ticker) in KOSPI200_EXCLUDED_STOCKS.items()),
    ]
    problems = []
    for source, label, fetch in sources:
        problems.extend(collect_ls_dates(
            connection, source, label, needed[source], fetch, max_days=240, progress=progress,
        ))
    return problems


def update_data(connection, start, end, *, refresh_recent=False, progress=print,
                broker=None, include_kospi=True, include_kospi200_spot=False):
    """Append missing dates, keeping validated observations when a refresh fails."""
    cutoff = yesterday_kst()
    if not start <= end <= cutoff:
        raise FlowDataError("수집 기간은 시작일부터 한국 시각 어제까지 지정하세요.")
    dates = weekdays(start, end)
    stored = load_observations(connection, start, end)
    observed = {day for (_, day), (values, _) in stored.items() if values}
    dates = [day for day in dates if day not in KRX_CONFIRMED_CLOSURES or day in observed]
    refresh = set((sorted(observed) or dates)[-5:]) if refresh_recent else set()

    def pending(source, day):
        existing = stored.get((source, day))
        if day in refresh:
            return True
        if existing and existing[0]:
            return False
        closure = stored.get(("kospi", day))
        if not closure or closure[0]:
            return True
        return any((name, day) in stored for name in SOURCES if name != "kospi")

    problems = []
    key = ""
    kospi_dates = [day for day in dates if pending("kospi", day)] if include_kospi else []
    if kospi_dates:
        try:
            key = krx_key()
        except (OSError, configparser.Error):
            problems.append("KRX 인증 설정 파일을 읽지 못했습니다.")
        else:
            if not key:
                problems.append("KRX API 키가 없습니다. KRX_API_KEY 또는 [pykrx-openapi] API_KEY를 설정하세요.")
    if kospi_dates and key:
        progress(f"KRX 지수 {len(kospi_dates):,}일 조회")
        with requests.Session() as session:
            krx = KRXIndexSource(key, session)
            consecutive_errors = 0
            for index, day in enumerate(reversed(kospi_dates), 1):
                try:
                    raw, values = krx.get_day(day)
                except FlowDataError as exc:
                    problems.append(f"{day}: {exc}")
                    consecutive_errors += 1
                    if isinstance(exc, KRXAuthenticationError) or consecutive_errors == 3:
                        break
                    continue
                consecutive_errors = 0
                # Recent empty responses may mean that the daily file is unpublished.
                if values or (cutoff - day).days >= 7:
                    save_rows(connection, "kospi", {day: (raw, values)})
                if index % 50 == 0 or index == len(kospi_dates):
                    progress(f"KRX 지수 조회 {index:,}/{len(kospi_dates):,}")

    if kospi_dates and key:
        stored = load_observations(connection, start, end)
    ls_sources = ("spot", "futures", "kospi200")
    if include_kospi200_spot:
        ls_sources += KOSPI200_SPOT_SOURCES
    needed = {source: {day for day in dates if pending(source, day)} for source in ls_sources}
    if not any(needed.values()):
        return problems

    try:
        ls = broker if broker is not None else LSSecurityOpenAPI()
    except (OSError, ValueError, KeyError, configparser.Error):
        return [*problems, "LS증권 config.ini에서 자격증명을 읽지 못했습니다."]

    for source, label, max_days, fetch in (
        ("spot", "현물", 90, ls.get_daily_foreign_spot),
        ("kospi200", "KOSPI200", 500, ls.get_daily_kospi200),
    ):
        problems.extend(collect_ls_dates(
            connection, source, label, needed[source], fetch, max_days=max_days, progress=progress,
        ))

    if needed["futures"]:
        first = min(needed["futures"])
        # t1664 returns the most recent rows and has no date cursor.
        count = min(LS_MAX_FUTURES_COUNT, (cutoff - first).days + 4)
        progress(f"LS 선물 최근 {count:,}건 조회")
        try:
            payload = ls.get_daily_foreign_futures(count)
            rows, invalid = parse_ls_rows(payload, "futures", start, end)
            if rows and min(rows) > first and count == LS_MAX_FUTURES_COUNT:
                problems.append(f"LS 선물 {first} ~ {min(rows) - timedelta(days=1)} 구간은 조회 범위를 확인하세요.")
            if not rows:
                problems.append("LS 선물 응답에 요청 구간의 일별 자료가 없습니다.")
            save_rows(connection, "futures", {
                day: row for day, row in rows.items() if day in needed["futures"]
            })
            problems.extend(f"LS 선물 행 검증 실패: {day}" for day in invalid)
        except LSInvestorDataError as exc:
            problems.append(str(exc))
    if include_kospi200_spot:
        problems.extend(collect_kospi200_spot(connection, needed, ls, progress))
    return problems


def kospi200_spot_series(connection, start, end, *, broker=None, progress=print):
    """Load the comparison on a KRX date axis, refreshing when a broker is supplied."""
    stored = load_observations(connection, start, end)
    observed = {day for (_, day), (values, _) in stored.items() if values}
    closed = KRX_CONFIRMED_CLOSURES | {
        day for (source, day), (values, _) in stored.items() if source == "kospi" and not values
    }
    closed = {day for day in closed - observed if start <= day <= end}
    days = [day for day in weekdays(start, end) if day not in closed]
    problems = []
    if broker is not None:
        needed = {
            source: [day for day in days if not stored.get((source, day), ({}, None))[0]]
            for source in KOSPI200_SPOT_SOURCES
        }
        if any(needed.values()):
            problems.extend(collect_kospi200_spot(connection, needed, broker, progress))
            stored = load_observations(connection, start, end)
    frame = pd.DataFrame({
        source: [stored.get((source, day), ({}, None))[0].get(source) for day in days]
        for source in KOSPI200_SPOT_SOURCES
    }, index=pd.DatetimeIndex(days, name="date"), dtype=float)
    frame["excluded_spot"] = frame["kospi200_spot"] - frame[list(KOSPI200_EXCLUDED_STOCKS)].sum(axis=1, skipna=False)
    for source in ("kospi200_spot", "excluded_spot"):
        for count in (5, 20):
            frame[f"{source}_{count}d"] = frame[source].rolling(count, min_periods=count).sum()
    for source in KOSPI200_SPOT_SOURCES:
        missing_count = int(frame[source].isna().sum())
        if missing_count:
            problems.append(f"{SOURCES[source]} 자료 누락 {missing_count:,}일")
    return frame, problems, sorted(day.isoformat() for day in closed)


def calculate_indicators(frame):
    result = frame.copy().sort_index()
    result["foreign_total_net"] = result["foreign_spot_net"] + result["foreign_futures_net"]
    daily = result["foreign_total_net"]
    result["foreign_total_20sum"] = daily.rolling(20, min_periods=20).sum()
    result["foreign_total_20ma"] = ma20 = daily.rolling(20, min_periods=20).mean()
    for window in (60, 120):
        result[f"foreign_total_{window}ma"] = ma20.rolling(window, min_periods=window).mean()
    result["is_complete"] = result[["kospi200_close", "foreign_spot_net", "foreign_futures_net"]].notna().all(axis=1)
    return result


def load_series(connection, start, end):
    stored = load_observations(connection, start, end)
    by_date = {}
    for (source, day), (values, fetched_at) in stored.items():
        if not values or source in KOSPI200_SPOT_SOURCES:
            continue
        record = by_date.setdefault(day, {"updated_at": fetched_at})
        record.update(values)
        record["updated_at"] = max(record["updated_at"], fetched_at)
    if by_date:
        for day in weekdays(min(by_date), max(by_date)):
            if day not in KRX_CONFIRMED_CLOSURES and ("kospi", day) not in stored:
                by_date.setdefault(day, {"updated_at": None})
    fields = [*INDEX_COLUMNS.values(), "kospi200_close", *(
        f"foreign_{source}_{field}" for source in ("spot", "futures")
        for field in ("buy", "sell", "net")
    )]
    frame = pd.DataFrame.from_dict(by_date, orient="index").reindex(columns=[*fields, "updated_at"])
    frame.index = pd.DatetimeIndex(frame.index, name="date")
    frame[fields] = frame[fields].astype(float)
    return calculate_indicators(frame)
