from pathlib import Path
from unittest.mock import AsyncMock, Mock
import zipfile

import pytest


@pytest.mark.asyncio
async def test_all_menu_includes_qullamaggie_in_dashboard_and_sent_zip(tmp_path, monkeypatch):
    from quant.market_trend import MarketTrend

    # Isolate report cleanup and replace every data source and notification.
    monkeypatch.chdir(tmp_path)
    market = MarketTrend.__new__(MarketTrend)
    for method in [
        'generate_high_volume_report', 'generate_52_week_high_report',
        'generate_60w_ma_breakout_report', 'generate_daily_bullish_alignment_report',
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
    monkeypatch.setattr('quant.market_breadth.calculate_market_breadth', Mock(return_value=str(breadth)))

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
    assert f'href="./{report.name}"' in sent['reports/index.html']
    assert sent[f'reports/{report.name}'] == '<h1>쿨라매기 종목 추천</h1>'
    assert sent['reports/breadth.html'] == 'existing breadth report'
    assert not reports.exists()
    assert not list(Path('.').glob('reports_*.zip'))
    assert archive.exists()
