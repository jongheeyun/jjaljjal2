from contextlib import closing
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
import requests
import sqlite3

from quant import foreign_flow as flow
from quant import foreign_flow_report as report
from sys_trading import ls_security_openapi as ls


def index_row(day, close="5,290.53"):
    return {"BAS_DD": day.strftime("%Y%m%d"), "IDX_NM": "코스피",
            "CLSPRC_IDX": close, "FLUC_RT": "-0.98",
            "ACC_TRDVOL": "310,120", "ACC_TRDVAL": "35,000,000,000"}


def response(status, payload):
    return SimpleNamespace(status_code=status, json=lambda: payload)


def test_krx_uses_auth_header_selects_exact_index_and_retries(monkeypatch):
    day = date(2026, 11, 13)
    row = index_row(day)
    replies = iter([
        response(429, {}),
        response(200, {"OutBlock_1": [{**row, "IDX_NM": "코스피 200"}, row]}),
        response(401, {}),
    ])
    delays = []

    def get(url, **kwargs):
        assert url.endswith("/idx/kospi_dd_trd")
        assert kwargs["params"] == {"basDd": "20261113"}
        assert kwargs["headers"] == {"AUTH_KEY": "dummy"}
        return next(replies)

    monkeypatch.setattr(flow, "sleep", delays.append)
    source = flow.KRXIndexSource("dummy", SimpleNamespace(get=get))
    raw, values = source.get_day(day)
    assert raw == row
    assert values["kospi_close"] == 5290.53
    assert values["kospi_trading_value"] == 350
    assert delays == [1]
    with pytest.raises(flow.FlowDataError, match="인증 실패"):
        source.get_day(day)


def test_krx_empty_bad_field_wrong_date_and_duplicate():
    day = date(2026, 11, 13)
    row = index_row(day)
    assert flow.parse_index(day, []) == ({}, {})
    for malformed in (
        [row, row], [index_row(day, "NaN")], [index_row(date(2026, 11, 12))],
        [{key: value for key, value in row.items() if key != "CLSPRC_IDX"}],
    ):
        with pytest.raises(flow.FlowDataError):
            flow.parse_index(day, malformed)


def test_ls_refresh_and_retry_read_only(monkeypatch):
    broker = ls.LSSecurityOpenAPI.__new__(ls.LSSecurityOpenAPI)
    broker.token_info = {"access_token": "old"}
    broker.config = {"base_url": "https://ls.invalid"}
    calls = []
    replies = iter([
        response(500, {"rsp_cd": "IGW00121"}), response(429, {}),
        response(200, {"rsp_cd": "00000", "t1664OutBlock1": []}),
        response(200, {"rsp_cd": "00000"}),
    ])

    def post(url, headers, json, timeout):
        calls.append((url, headers["authorization"], json, timeout))
        return next(replies)

    monkeypatch.setattr(ls.requests, "post", post)
    monkeypatch.setattr(ls.time, "sleep", lambda _: None)
    monkeypatch.setattr(broker, "_issue_access_token", lambda: broker.token_info.update(access_token="new"))
    assert broker.get_daily_foreign_futures(50)["t1664OutBlock1"] == []
    assert [call[1] for call in calls] == ["Bearer old", "Bearer new", "Bearer new"]
    assert calls[-1][0].endswith("/stock/investor")
    assert calls[-1][2] == {"t1664InBlock": {"mgubun": "3", "vagubun": "2", "bdgubun": "2", "cnt": 50}}
    with pytest.raises(ls.LSInvestorDataError, match="결과 목록"):
        broker.get_daily_foreign_futures(50)


def test_ls_network_error_is_bounded_and_redacted(monkeypatch):
    broker = ls.LSSecurityOpenAPI.__new__(ls.LSSecurityOpenAPI)
    broker.token_info = {"access_token": "dummy"}
    broker.config = {"base_url": "https://ls.invalid"}
    calls = []

    def post(*args, **kwargs):
        calls.append(args)
        raise requests.ConnectionError("secret in network error")

    monkeypatch.setattr(ls.requests, "post", post)
    monkeypatch.setattr(ls.time, "sleep", lambda _: None)
    with pytest.raises(ls.LSInvestorDataError, match="네트워크") as failure:
        broker.get_daily_foreign_spot("20240102", "20240103")
    assert len(calls) == 3
    assert "secret" not in str(failure.value)


def test_ls_rows_validate_scope_and_reject_all_duplicate_rows():
    start, end = date(2026, 11, 9), date(2026, 11, 13)
    payload = {
        "t1665OutBlock": {"ex_upcode": "001"},
        "t1665OutBlock1": [
            {"date": "20261109", "sa_17": "-5,419"},
            {"date": "20261110", "sa_17": "1"},
            {"date": "20261110", "sa_17": "2"},
            {"date": "20261110", "sa_17": "3"},
            {"date": "20261111", "sv_17": 12},
            {"date": "20261112", "sa_17": "12,3"},
            {"date": "20261113", "sa_17": "0"},
        ],
    }
    rows, invalid = flow.parse_ls_rows(payload, "spot", start, end)
    assert set(rows) == {start, end}
    assert rows[start][1]["foreign_spot_net"] == -5419
    assert rows[start][1]["foreign_spot_buy"] is None
    assert rows[end][1]["foreign_spot_net"] == 0
    assert len(invalid) == 4
    payload["t1665OutBlock"] = {"ex_upcode": "101"}
    with pytest.raises(flow.FlowDataError, match="업종코드"):
        flow.parse_ls_rows(payload, "spot", start, end)
    day = date(2026, 11, 13)
    index = {
        "t8429OutBlock": {"shcode": "101"},
        "t8429OutBlock1": [{"date": "20261113", "close": "824.78"}],
    }
    rows, invalid = flow.parse_ls_rows(index, "kospi200", day, day)
    assert rows[day][1] == {"kospi200_close": 824.78}
    assert not invalid
    index["t8429OutBlock"]["shcode"] = "001"
    with pytest.raises(flow.FlowDataError, match="지수코드"):
        flow.parse_ls_rows(index, "kospi200", day, day)


def test_existing_observations_are_preserved_when_adding_kospi200(tmp_path):
    path = tmp_path / "existing.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            CREATE TABLE observations (
                source TEXT NOT NULL CHECK (source IN ('kospi', 'spot', 'futures')),
                date TEXT NOT NULL, raw_json TEXT NOT NULL, values_json TEXT NOT NULL,
                fetched_at TEXT NOT NULL, PRIMARY KEY (source, date)
            )
        """)
        old = ("spot", "2026-11-13", '{"sa_17":"-5419"}', '{"foreign_spot_net":-5419}', "2026-11-14")
        db.execute("INSERT INTO observations VALUES (?, ?, ?, ?, ?)", old)
    day = date(2026, 11, 13)
    with closing(flow.open_db(path)) as db:
        assert db.execute("SELECT * FROM observations").fetchall() == [old]
        flow.save_rows(db, "kospi200", {day: ({"close": "824.78"}, {"kospi200_close": 824.78})})
    with closing(flow.open_db(path)) as db:
        assert db.execute("SELECT * FROM observations WHERE source = 'spot'").fetchall() == [old]
        assert flow.load_series(db, day, day).iloc[0]["kospi200_close"] == 824.78


def test_kospi200_spot_comparison_keeps_windows_and_missing_component_dates(tmp_path):
    start, end = date(2026, 10, 1), date(2026, 11, 13)
    days = [day for day in flow.weekdays(start, end) if day not in flow.KRX_CONFIRMED_CLOSURES]
    omitted = days[5]
    broker = Mock()
    broker.get_daily_kospi200_spot.return_value = {
        "t1665OutBlock": {"ex_upcode": "101"},
        "t1665OutBlock1": [{"date": f"{day:%Y%m%d}", "sa_17": 1200} for day in days],
    }

    def stock(ticker, *_):
        return {"t1702OutBlock1": [
            {"date": f"{day:%Y%m%d}", "tjj0016": 25000 if ticker == "005930" else -10000}
            for day in days if ticker == "005930" or day != omitted
        ]}

    broker.get_daily_stock_foreign_spot.side_effect = stock
    with closing(flow.open_db(tmp_path / "spots.db")) as db:
        frame, problems, closed = flow.kospi200_spot_series(db, start, end, broker=broker)
        assert closed == ["2026-10-05", "2026-10-09"]
        assert frame["kospi200_spot_5d"].first_valid_index() == pd.Timestamp(days[4])
        assert frame["kospi200_spot_20d"].first_valid_index() == pd.Timestamp(days[19])
        assert frame.iloc[4]["excluded_spot_5d"] == 5250
        assert pd.isna(frame.iloc[9]["excluded_spot_5d"])
        assert frame["excluded_spot_20d"].first_valid_index() == pd.Timestamp(days[25])
        assert frame.iloc[-1]["kospi200_spot_20d"] == 24000
        assert frame.iloc[-1]["excluded_spot_20d"] == 21000
        assert len(problems) == 1 and "SK하이닉스" in problems[0]
        broker.reset_mock()
        flow.kospi200_spot_series(db, start, end, broker=broker)
        broker.get_daily_kospi200_spot.assert_not_called()
        broker.get_daily_stock_foreign_spot.assert_called_once_with(
            "000660", f"{omitted:%Y%m%d}", f"{omitted:%Y%m%d}",
        )


def test_update_resumes_only_gaps_and_preserves_old_data_on_failed_refresh(tmp_path, monkeypatch):
    start, end = date(2025, 8, 4), date(2025, 8, 8)
    calls = []
    monkeypatch.setattr(flow, "krx_key", lambda: "dummy")
    monkeypatch.setattr(flow, "sleep", lambda _: None)
    missing = date(2025, 8, 6)
    closed = date(2025, 8, 5)

    class FakeIndex:
        def __init__(self, *_):
            pass

        def get_day(self, day):
            calls.append(("kospi", day))
            return flow.parse_index(day, [] if day == closed else [index_row(day)])

    class FakeBroker:
        fetch_count = 0

        def get_daily_kospi200(self, start, end):
            calls.append(("kospi200", start, end))
            return {
                "t8429OutBlock": {"shcode": "101"},
                "t8429OutBlock1": [
                    {"date": day.strftime("%Y%m%d"), "close": "420.15"}
                    for day in flow.weekdays(flow.parse_day(start), flow.parse_day(end)) if day != closed
                ],
            }

        def get_daily_foreign_spot(self, start, end):
            calls.append(("spot", start, end))
            if self.fetch_count == 2:
                raise ls.LSInvestorDataError("조회 실패")
            rows = [
                {"date": day.strftime("%Y%m%d"), "sa_17": "-100"}
                for day in flow.weekdays(flow.parse_day(start), flow.parse_day(end)) if day != closed
            ]
            return {"t1665OutBlock": {"ex_upcode": "001"}, "t1665OutBlock1": rows}

        def get_daily_foreign_futures(self, count):
            calls.append(("futures", count))
            rows = [
                {"dt": day.strftime("%Y%m%d"), "tjj17": "+20"}
                for day in flow.weekdays(start, end)
                if day != closed and (self.fetch_count == 1 or day != missing)
            ]
            return {"t1664OutBlock1": rows}

    broker = FakeBroker()
    monkeypatch.setattr(flow, "KRXIndexSource", FakeIndex)
    monkeypatch.setattr(flow, "LSSecurityOpenAPI", lambda: broker)
    with closing(flow.open_db(tmp_path / "flows.db")) as db:
        flow.update_data(db, start, end, progress=lambda _: None)
        frame = flow.load_series(db, start, end)
        assert len(frame) == 4
        assert pd.isna(frame.at[pd.Timestamp(missing), "foreign_total_net"])
        assert not frame.at[pd.Timestamp(missing), "is_complete"]
        assert frame.at[pd.Timestamp(start), "foreign_total_net"] == -80
        assert frame.at[pd.Timestamp(start), "is_complete"]
        assert frame.at[pd.Timestamp(start), "kospi200_close"] == 420.15
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 16

        calls.clear()
        broker.fetch_count = 1
        flow.update_data(db, start, end, progress=lambda _: None)
        assert [call[0] for call in calls] == ["futures"]
        calls.clear()
        frame = flow.load_series(db, start, end)
        assert frame["is_complete"].all()
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 17
        assert flow.update_data(db, start, end, progress=lambda _: None) == []
        assert calls == []

        broker.fetch_count = 2
        assert flow.update_data(db, start, end, refresh_recent=True, progress=lambda _: None)
        assert flow.load_series(db, start, end)["is_complete"].all()


def test_unknown_weekday_between_observations_breaks_moving_average(tmp_path):
    days = pd.bdate_range("2025-07-01", periods=25).date
    omitted = days[19]
    with closing(flow.open_db(tmp_path / "flows.db")) as db:
        for source in ("spot", "futures"):
            flow.save_rows(db, source, {
                day: ({}, {f"foreign_{source}_net": 10}) for day in days if day != omitted
            })
        frame = flow.load_series(db, days[0], days[-1])
        assert len(frame) == 25
        assert frame["foreign_total_20ma"].isna().all()
        assert pd.isna(frame.loc[pd.Timestamp(omitted), "updated_at"])


@pytest.mark.parametrize(("start_day", "end_day", "closed_days", "month_sessions"), [
    ("2024-08-01", "2024-09-30", ["2024-08-15", "2024-09-16", "2024-09-17", "2024-09-18"], 18),
    ("2025-09-01", "2025-10-31", ["2025-10-03", "2025-10-06", "2025-10-07", "2025-10-08", "2025-10-09"], 18),
    ("2026-04-01", "2026-05-29", ["2026-05-01", "2026-05-05", "2026-05-25"], 18),
    ("2026-09-01", "2026-10-30", ["2026-09-24", "2026-09-25", "2026-10-05", "2026-10-09"], 20),
])
def test_confirmed_holidays_do_not_break_moving_average_without_krx_index(
    tmp_path, monkeypatch, start_day, end_day, closed_days, month_sessions,
):
    start, end = flow.parse_day(start_day), flow.parse_day(end_day)
    holidays = {flow.parse_day(day) for day in closed_days}
    dates = set(flow.weekdays(start, end)) - holidays
    monkeypatch.setattr(flow, "yesterday_kst", lambda: end)
    monkeypatch.setattr(flow, "krx_key", lambda: "")
    monkeypatch.setattr(flow, "LSSecurityOpenAPI", lambda: pytest.fail("Stored LS rows should be reused"))
    with closing(flow.open_db(tmp_path / "flows.db")) as db:
        for source in ("spot", "futures"):
            flow.save_rows(db, source, {
                day: ({}, {f"foreign_{source}_net": 10}) for day in dates
            })
        flow.save_rows(db, "kospi200", {day: ({}, {"kospi200_close": 420}) for day in dates})
        frame = flow.load_series(db, start, end)
        month = frame.loc[end_day[:7]]
        assert len(month) == month_sessions
        assert month["foreign_total_20ma"].eq(20).all()
        assert month["kospi_close"].isna().all()
        messages, closed = report.validation_messages(db, frame, start, end)
        assert set(closed) == {day.isoformat() for day in holidays}
        assert all("미확인" not in message for message in messages)
        assert flow.update_data(db, start, end, progress=lambda _: None)[0].startswith("KRX API 키")


def series():
    days = pd.bdate_range("2025-01-02", periods=150)
    return pd.DataFrame({
        "kospi200_close": 450 + pd.RangeIndex(len(days)),
        "foreign_spot_net": [-100] * 25 + [200] * 125,
        "foreign_futures_net": 50,
        "updated_at": "2025-09-01T07:00:00+00:00",
    }, index=days.rename("date"))


def test_cascaded_moving_averages_use_full_windows_and_no_future():
    data = series()
    result = flow.calculate_indicators(data)
    assert result.iloc[0]["foreign_total_net"] == -50
    for label, offset in (("20ma", 19), ("20sum", 19), ("60ma", 78), ("120ma", 138)):
        values = result[f"foreign_total_{label}"]
        assert values.first_valid_index() == data.index[offset]
    assert result.iloc[19]["foreign_total_20ma"] == -50
    assert result.iloc[19]["foreign_total_20sum"] == -1000
    assert result.iloc[78]["foreign_total_60ma"] == pytest.approx(result["foreign_total_20ma"].iloc[19:79].mean())
    assert result.iloc[138]["foreign_total_120ma"] == pytest.approx(result["foreign_total_20ma"].iloc[19:139].mean())
    pd.testing.assert_frame_equal(flow.calculate_indicators(data.iloc[:90]), result.iloc[:90])
    data.iloc[25, data.columns.get_loc("foreign_futures_net")] = None
    result = flow.calculate_indicators(data)
    assert result.iloc[25:45]["foreign_total_20ma"].isna().all()
    assert result.iloc[45]["foreign_total_20ma"] == 250


def test_plotly_axes_colors_hover_presets_and_offline_exports(tmp_path):
    frame = flow.calculate_indicators(series())
    figure = report.build_chart(frame, visible_end=date(2025, 7, 1))
    assert figure.data[0].type == "bar"
    assert figure.data[0].marker.color[19] == "#2857a8"
    assert figure.data[0].marker.color[100] == "#c33645"
    assert figure.data[-1].name == "KOSPI200"
    assert figure.data[-1].yaxis == "y2"
    assert figure.layout.yaxis2.side == "right"
    assert figure.layout.xaxis.range[0].startswith("2025-03-31")
    assert figure.layout.yaxis.range == (-12.5, 262.5)
    assert figure.layout.yaxis2.range[0] > 500
    assert "외국인 선물" in figure.data[0].customdata[0]
    assert set(button.label for button in figure.layout.xaxis.rangeselector.buttons) == {
        "3개월", "6개월", "1년", "2년", "전체",
    }
    assert report.build_chart(frame, split=True).data[3].visible
    path = report.make_report(frame, tmp_path, csv=True, problems=["<unsafe>"])
    page = path.read_text()
    assert "Plotly.newPlot" in page and "foreign_flow" in page and "toImageButtonOptions" in page
    assert "plotly_relayout" in page and "LS t8429" in page
    assert "&lt;unsafe&gt;" in page and "LS t1664" in page
    assert (tmp_path / "foreign_flow.csv").read_text().startswith("date,")
    assert report.build_chart(frame.iloc[:0]).layout.annotations
    partial = frame.iloc[:10].assign(kospi200_close=float("nan"))
    figure = report.build_chart(partial)
    assert figure.layout.annotations
    assert not figure.layout.yaxis2.visible
    assert not figure.data[-1].visible
    assert figure.layout.updatemenus[0].buttons[1].args[1]["annotations"] == []
    assert "Plotly.newPlot" in figure.to_html(full_html=False, include_plotlyjs=False)


@pytest.mark.asyncio
async def test_menu_entry_updates_then_opens_chart(monkeypatch):
    import main

    calls = []
    monkeypatch.setattr(report, "cli", calls.append)
    await main._execute_menu_choice("15", None)
    assert calls == [["update", "--open"]]


@pytest.mark.asyncio
async def test_menu_15_opens_one_report_with_both_charts(tmp_path, monkeypatch):
    import main

    day = date(2026, 11, 13)
    db_path = tmp_path / "flows.db"
    monkeypatch.setattr(report, "DEFAULT_START", day)
    monkeypatch.setattr(report, "DEFAULT_DB", db_path)
    monkeypatch.setattr(report, "DEFAULT_OUTPUT", tmp_path)
    monkeypatch.setattr(report, "yesterday_kst", lambda: day)
    monkeypatch.setattr(flow, "yesterday_kst", lambda: day)
    monkeypatch.setattr(flow, "krx_key", lambda: "")
    browser_open = Mock()
    monkeypatch.setattr(report.webbrowser, "open", browser_open)
    with closing(flow.open_db(db_path)) as db:
        for source, field, value in (
            ("spot", "foreign_spot_net", 100),
            ("futures", "foreign_futures_net", 20),
            ("kospi200", "kospi200_close", 800),
        ):
            flow.save_rows(db, source, {day: ({}, {field: value})})
    broker = Mock()
    broker.get_daily_kospi200_spot.return_value = {
        "t1665OutBlock": {"ex_upcode": "101"},
        "t1665OutBlock1": [{"date": "20261113", "sa_17": -12902}],
    }
    broker.get_daily_stock_foreign_spot.return_value = {
        "t1702OutBlock1": [{"date": "20261113", "tjj0016": 1500}],
    }
    create_broker = Mock(return_value=broker)
    monkeypatch.setattr(flow, "LSSecurityOpenAPI", create_broker)

    await main._execute_menu_choice("15", None)

    path = tmp_path / "foreign_flow.html"
    browser_open.assert_called_once_with(path.as_uri())
    create_broker.assert_called_once()
    broker.get_daily_kospi200_spot.assert_called_once_with("20261113", "20261113")
    assert broker.get_daily_stock_foreign_spot.call_count == 2
    page = path.read_text()
    assert f"<title>{report.TITLE}</title>" in page
    assert 'href="#kospi200-spot"' in page and 'id="kospi200-spot"' in page
    assert "<td>-12,900</td>" in page
    assert page.count('class="plotly-graph-div"') == 2
    assert page.count("plotly.js v") == 1
