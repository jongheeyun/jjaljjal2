from contextlib import closing
from datetime import date
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock
import zipfile

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_chart", [False, True])
async def test_all_menu_dashboard_and_sent_zip(tmp_path, monkeypatch, fail_chart):
    from quant import foreign_flow, foreign_flow_report
    from quant.market_trend import MarketTrend

    # Isolate report cleanup and replace every data source and notification.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("quant.market_value.prepare_public", lambda *args: (
        {"000001": "코스닥"}, {"source": "PROJECT_LIST", "count": 1}, {},
    ))
    market = MarketTrend.__new__(MarketTrend)
    market.ls_openapi = Mock()
    day = date(2026, 11, 13)
    monkeypatch.setattr(foreign_flow_report, "DEFAULT_START", day)
    monkeypatch.setattr(foreign_flow_report, "yesterday_kst", lambda: day)
    monkeypatch.setattr(foreign_flow, "yesterday_kst", lambda: day)
    monkeypatch.setattr(foreign_flow, "krx_key", Mock(side_effect=AssertionError("Unexpected KRX lookup")))
    monkeypatch.setattr(foreign_flow, "LSSecurityOpenAPI", Mock(side_effect=AssertionError("Unexpected broker creation")))
    market.ls_openapi.get_daily_foreign_spot.return_value = {
        "t1665OutBlock": {"ex_upcode": "001"},
        "t1665OutBlock1": [{"date": "20261113", "sa_17": "1200"}],
    }
    market.ls_openapi.get_daily_foreign_futures.return_value = {
        "t1664OutBlock1": [{"dt": "20261113", "tjj17": "-100"}],
    }
    market.ls_openapi.get_daily_kospi200.return_value = {
        "t8429OutBlock": {"shcode": "101"},
        "t8429OutBlock1": [{"date": "20261113", "close": "824.78"}],
    }
    market.ls_openapi.get_daily_kospi200_spot.return_value = {
        "t1665OutBlock": {"ex_upcode": "101"},
        "t1665OutBlock1": [{"date": "20261113", "sa_17": "1200"}],
    }
    market.ls_openapi.get_daily_stock_foreign_spot.side_effect = lambda ticker, *_: {
        "t1702OutBlock1": [{"date": "20261113", "tjj0016": {"005930": 25000, "000660": -10000}[ticker]}],
    }
    if fail_chart:
        monkeypatch.setattr(foreign_flow_report, "make_report", Mock(side_effect=OSError))
    for method in [
        'generate_high_volume_report', 'generate_52_week_high_report',
        'generate_40w_ma_breakout_report', 'generate_40d_ma_breakout_report',
        'generate_daily_bullish_alignment_report',
        'generate_weekly_bullish_alignment_report', 'generate_etf_profit_report',
        'generate_consecutive_buy_report', 'generate_top_foreign_net_buy_report',
        'generate_strategy3_candidates_report', 'evaluate_bullish_alignment',
    ]:
        monkeypatch.setattr(market, method, Mock(return_value=None))
    monkeypatch.setattr('quant.market_trend.asyncio.sleep', AsyncMock())
    reports = tmp_path / 'reports'
    reports.mkdir()
    breadth = reports / 'breadth.html'
    breadth.write_text('existing breadth report')
    (reports / 'old.html').write_text('unrelated older report')
    (reports / 'market_report.json').write_text('outdated export')

    def generate_breadth(*, export):
        from quant.market_breadth import assess_breadth
        series = [dict(date="2026-11-13", kospi=2000, kospi_norm=100, ewi=120, ewi_norm=100,
                       ewi_ma200_norm=90, breadth_ratio=55)]
        export.update(series=series, metrics=assess_breadth(series), screening=dict(
            error="분석할 종목이 없습니다.", limitations=[], stale_sessions=None,
            recommendations=[], results=[], reason_counts={}, status_counts={},
        ))
        return str(breadth)

    monkeypatch.setattr('quant.market_breadth.calculate_market_breadth', generate_breadth)

    report = reports / 'qullamaggie_2026-09-23.html'
    archive = tmp_path / 'data' / 'qullamaggie' / 'snapshot.json'

    def generate(names):
        report.write_text('<h1>쿨라매기 종목 추천</h1>', encoding='utf-8')
        archive.parent.mkdir(parents=True)
        archive.write_text('{}')
        return str(report)

    generate_mock = Mock(side_effect=generate)
    monkeypatch.setattr('quant.qullamaggie_report.generate_qullamaggie_report', generate_mock)
    sent = {}

    async def capture_zip(path):
        with zipfile.ZipFile(path) as bundle:
            sent.update({name: bundle.read(name).decode('utf-8') for name in bundle.namelist()})

    send_document = AsyncMock(side_effect=capture_zip)
    send_image, send_message = AsyncMock(), AsyncMock()
    options = iter(['a', 'q'])
    monkeypatch.setattr('builtins.input', lambda _: next(options))
    kospi, kosdaq = [('005930', '삼성전자')], [('000001', '코스닥')]
    await market.display_market_trend_menu(kospi, kosdaq, send_message, send_image, send_document)

    generate_mock.assert_called_once_with(kospi)
    send_document.assert_awaited_once()
    send_image.assert_not_awaited()
    send_message.assert_not_awaited()
    assert '쿨라매기 종목 추천 (KOSPI200)' in sent['reports/index.html']
    assert '40주 이동평균선 돌파 종목' in sent['reports/index.html']
    assert '40일 이동평균선 돌파 종목' in sent['reports/index.html']
    assert '60주 이동 평균선 돌파 종목' not in sent['reports/index.html']
    assert f'href="./{report.name}"' in sent['reports/index.html']
    assert sent[f'reports/{report.name}'] == '<h1>쿨라매기 종목 추천</h1>'
    assert sent['reports/breadth.html'] == 'existing breadth report'
    dashboard = sent['reports/index.html']
    for name in ["market_report.json", "market_report.md"]:
        assert f'href="./{name}"' in dashboard
        saved, = Path("data/market_reports").glob(f"*/{name}")
        assert saved.read_text(encoding="utf-8") == sent[f"reports/{name}"]
    exported = sent["reports/market_report.json"]
    md = sent["reports/market_report.md"]
    assert "unrelated older report" not in exported and "Plotly.newPlot" not in exported
    document = json.loads(exported)
    sections = document["reports"]
    assert document["schema_version"] == 2
    assert [r["ticker"] for r in document["value_analysis"]["stocks"]] == ["005930", "000001"]
    assert document["value_analysis"]["stocks"][1]["diagnostics"]["status"] == "UNKNOWN"
    assert len(sections) == 15
    assert "breakout_40w" in sections and "breakout_40d" in sections
    assert "breakout_60w" not in sections
    assert not any(item["status"] == "export_error" for item in sections.values())
    assert "BULLISH" in md and "분석할 종목이 없습니다." in md
    assert sections["high_volume"]["status"] == "unavailable"
    assert sections["qullamaggie"]["blocks"] == [{"heading": "쿨라매기 종목 추천"}]
    spot = sections["kospi200_spot"]
    assert spot["series"]["rows"] == [["2026-11-13", 1200, 1050, None, None, None, None]]
    summary = spot["blocks"][0]
    assert "2026-11-13" in summary["caption"]
    assert summary["rows"][1] == ["삼성전자·SK하이닉스 제외", "+1,100", "—", "—"]
    assert "+1,100" in md and "1050.0" in md
    flow = sections["foreign_flow"]
    if fail_chart:
        assert flow["status"] == "unavailable" and "series" not in flow
    else:
        assert flow["series"]["rows"] == [["2026-11-13", 824.78, 1200, -100, 1100, None, None, None]]
    assert dashboard.index("쿨라매기 종목 추천") < dashboard.index("KOSPI200 외국인 현물 순매수")
    assert dashboard.index("KOSPI200 외국인 현물 순매수") < dashboard.index("오늘의 고거래량 종목")
    assert 'href="./kospi200_foreign_spot.html"' in dashboard
    spot_report = sent["reports/kospi200_foreign_spot.html"]
    assert '<td>+1,100</td>' in spot_report
    assert "5거래일 합계" in spot_report and "20거래일 합계" in spot_report
    decoder = json.JSONDecoder()
    plot_call = spot_report.rsplit("Plotly.newPlot(", 1)[1].lstrip()
    _, end = decoder.raw_decode(plot_call)
    plot_args = plot_call[end:].lstrip().removeprefix(",").lstrip()
    traces, end = decoder.raw_decode(plot_args)
    layout, _ = decoder.raw_decode(plot_args[end:].lstrip().removeprefix(",").lstrip())
    assert [trace["yaxis"] for trace in traces] == ["y", "y", "y2", "y2", "y3", "y3"]
    assert all(trace["visible"] for trace in traces)
    assert traces[0]["y"] == [1200.0] and traces[1]["y"] == [1050.0]
    assert traces[1]["customdata"] == ["1,100"]
    assert traces[1]["hovertemplate"].startswith("%{customdata}억원")
    for axis in ("yaxis", "yaxis2", "yaxis3"):
        assert layout[axis]["zerolinewidth"] == 3
        assert layout[axis]["rangemode"] == "tozero"
    assert layout["yaxis"]["range"][0] < 0 < layout["yaxis"]["range"][1]
    assert '<h2>외국인 선현물 동향</h2>' in dashboard
    if fail_chart:
        assert 'reports/foreign_flow.html' not in sent
        assert 'src="./foreign_flow.html"' not in dashboard
    else:
        assert 'src="./foreign_flow.html"' in dashboard
        assert 'href="./foreign_flow.html"' in dashboard
        chart = sent['reports/foreign_flow.html']
        assert "Plotly.newPlot" in chart
        assert "외국인 현선물 수급과 KOSPI200 추이" in chart
        assert "824.78" in chart
    market.ls_openapi.get_daily_foreign_spot.assert_called_once_with("20261113", "20261113")
    market.ls_openapi.get_daily_kospi200.assert_called_once_with("20261113", "20261113")
    market.ls_openapi.get_daily_foreign_futures.assert_called_once()
    market.ls_openapi.get_daily_kospi200_spot.assert_called_once_with("20261113", "20261113")
    assert [call.args[0] for call in market.ls_openapi.get_daily_stock_foreign_spot.call_args_list] == [
        "005930", "000660",
    ]
    assert not reports.exists()
    assert not list(Path('.').glob('reports_*.zip'))
    assert archive.exists()
    with closing(foreign_flow.open_db(foreign_flow.DEFAULT_DB)) as db:
        assert foreign_flow.load_series(db, day, day).iloc[0]["is_complete"]
