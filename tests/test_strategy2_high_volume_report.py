import asyncio
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from quant.strategy2_high_volume_report import generate_report, next_report_time, run_scheduler


@pytest.mark.parametrize('now,sent,expected', [
    ('2026-09-30T08:00', (), '2026-09-30T10:00'),
    ('2026-09-30T10:00', (), '2026-09-30T10:00'),
    ('2026-09-30T10:01', (), '2026-09-30T14:30'),
    ('2026-09-30T14:00', (), '2026-09-30T14:30'),
    ('2026-09-30T14:01', (), '2026-09-30T14:30'),
    ('2026-09-30T14:30', (), '2026-09-30T14:30'),
    ('2026-09-30T14:30:01', (), '2026-10-01T10:00'),
    ('2026-09-30T14:00', ('2026-09-30T14:00',), '2026-09-30T14:30'),
    ('2026-09-30T14:30', ('2026-09-30T14:00', '2026-09-30T14:30'), '2026-10-01T10:00'),
    ('2026-10-02T15:00', (), '2026-10-05T10:00'),
    ('2026-10-03T08:00', (), '2026-10-05T10:00'),
    ('2026-09-30T10:00', ('2026-09-30T10:00',), '2026-09-30T14:30'),
])
def test_schedule_boundaries(now, sent, expected):
    assert next_report_time(datetime.fromisoformat(now), sent) == datetime.fromisoformat(expected)


@pytest.fixture
def volume_db(tmp_path):
    import pandas as pd
    path = tmp_path / 'stock.db'
    connection = sqlite3.connect(path)
    connection.execute('CREATE TABLE stock_price (ticker TEXT, date TEXT, volume REAL)')
    dates = pd.bdate_range(end='2026-09-29', periods=11)
    for code in ('000001', '000002', '000003', '000004', '000005'):
        for index, day in enumerate(dates):
            # An older large-volume day must not enter the ten-day baseline.
            volume = 10000 if index == 0 else 100
            if code == '000004' and index == 10:
                continue
            if code == '000005' and index == 5:
                volume = None
            connection.execute('INSERT INTO stock_price VALUES (?, ?, ?)',
                               (code, day.strftime('%Y%m%d'), volume))
        # Today's incomplete bar must never enter the baseline.
        connection.execute('INSERT INTO stock_price VALUES (?, ?, ?)', (code, '20260930', 999999))
    connection.commit()
    connection.close()
    return path


@pytest.mark.asyncio
async def test_report_threshold_ranking_links_and_missing_data(volume_db, tmp_path):
    quotes = {
        '000001': {'price': 2000, 'volume': 150},
        '000002': {'price': 3000, 'volume': 149},
        '000003': {'price': 4000, 'volume': 200},
    }
    quote = Mock(side_effect=quotes.__getitem__)
    sleep = AsyncMock()
    now = datetime(2026, 9, 30, 10)
    tickers = [('000001', '<삼성&전자>'), ('000002', '미달'), ('000003', '최상위'),
               ('000004', '누락'), ('000005', '결측'), ('000001', '<삼성&전자>')]
    before = volume_db.read_bytes()
    path = await generate_report(tickers, quote, now, db_path=volume_db,
                                 output_dir=tmp_path / 'out', now_func=lambda: now, sleep_func=sleep)
    html = path.read_text()
    assert '10거래일 평균' in html
    assert '1.50배' in html
    assert '조건 충족 <b>2종목' in html
    assert '정상 조회 3/5종목' in html
    assert 'stock-info/000001' in html
    assert 'stock-info/000002' not in html
    assert html.index('stock-info/000003') < html.index('stock-info/000001')
    assert '&lt;삼성&amp;전자&gt;' in html
    assert '<삼성&전자>' not in html
    assert '최신 일봉 누락' in html and '과거 거래량 누락' in html
    assert [call.args[0] for call in quote.call_args_list] == ['000001', '000002', '000003']
    assert sleep.await_count == 2
    assert volume_db.read_bytes() == before


@pytest.mark.asyncio
@pytest.mark.parametrize('quote_value,expected', [
    ({'price': 100, 'volume': 0}, '조건 충족 종목이 없습니다.'),
    ({'price': 100, 'volume': float('nan')}, '판정할 수 없습니다.'),
    (None, '판정할 수 없습니다.'),
    ({'price': 0, 'volume': 200}, '판정할 수 없습니다.'),
])
async def test_empty_and_invalid_quotes(volume_db, tmp_path, quote_value, expected):
    now = datetime(2026, 9, 30, 14)
    path = await generate_report([('000001', 'A')], lambda _: quote_value, now,
                                 db_path=volume_db, output_dir=tmp_path / 'out', now_func=lambda: now)
    assert expected in path.read_text()


@pytest.mark.asyncio
async def test_scheduler_upload_failure_retry_persistence_and_both_slots(tmp_path):
    now = datetime(2026, 9, 30, 9)
    calls = []
    results = iter([False, True, True])

    async def sleep(seconds):
        nonlocal now
        now += timedelta(seconds=seconds)
        if now.date().day != 30:
            raise asyncio.CancelledError

    async def send(target):
        calls.append(target.strftime('%H:%M'))
        return next(results)

    path = tmp_path / 'sent.txt'
    with pytest.raises(asyncio.CancelledError):
        await run_scheduler(send, sent_path=path, now_func=lambda: now, sleep_func=sleep)
    assert calls == ['10:00', '10:00', '14:30']
    assert path.read_text().splitlines() == [
        '2026-09-30T10:00', '2026-09-30T14:30',
    ]


@pytest.mark.asyncio
async def test_failed_slot_never_marked_sent_and_restart_skips_sent_slot(tmp_path):
    now = datetime(2026, 9, 30, 10)
    path = tmp_path / 'sent.txt'
    path.write_text('2026-09-30T10:00\n')
    send = AsyncMock(side_effect=RuntimeError('offline'))

    async def sleep(seconds):
        nonlocal now
        now += timedelta(seconds=seconds)
        if now.date().day != 30:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await run_scheduler(send, sent_path=path, now_func=lambda: now, sleep_func=sleep)
    assert [call.args[0].strftime('%H:%M') for call in send.await_args_list] == [
        '14:30', '14:30', '14:30',
    ]
    assert path.read_text() == '2026-09-30T10:00\n'


@pytest.mark.asyncio
async def test_sleep_past_slot_does_not_send_stale_snapshot(tmp_path):
    now = datetime(2026, 9, 30, 9)
    send = AsyncMock()
    sleep_count = 0

    async def sleep(seconds):
        nonlocal now, sleep_count
        sleep_count += 1
        if sleep_count > 1:
            raise asyncio.CancelledError
        now = datetime(2026, 9, 30, 12)

    with pytest.raises(asyncio.CancelledError):
        await run_scheduler(send, sent_path=tmp_path / 'sent.txt', now_func=lambda: now, sleep_func=sleep)
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_main_scheduler_wires_kospi_only_and_confirmed_document(monkeypatch, tmp_path):
    import main
    import quant.strategy2_high_volume_report as report

    monkeypatch.chdir(tmp_path)
    # Fake config values only: no real credentials or network clients.
    (tmp_path / 'config.ini').write_text('[telegram]\nT_BOT_TOKEN=fake\nT_CHAT_ID=fake\n')
    notifier = SimpleNamespace(send_document=AsyncMock(return_value=True))
    monkeypatch.setattr(main, 'TelegramNotifier', Mock(return_value=notifier))
    broker = SimpleNamespace(get_current_stock_data=Mock())
    monkeypatch.setattr(main.ls_api, 'LSSecurityOpenAPI', Mock(return_value=broker))
    kospi = [('005930', '삼성전자')]
    monkeypatch.setattr(main, 'StockScreener', Mock(return_value=SimpleNamespace(
        get_kospi200_tickers=Mock(return_value=kospi))))
    generate = AsyncMock(return_value=Path('volume.html'))
    monkeypatch.setattr(report, 'generate_report', generate)
    target = datetime(2026, 9, 30, 10)

    async def run(send):
        assert await send(target) is True

    monkeypatch.setattr(report, 'run_scheduler', run)
    await main.strategy2_high_volume_report_scheduler()
    generate.assert_awaited_once_with(kospi, broker.get_current_stock_data, target)
    notifier.send_document.assert_awaited_once_with('volume.html')
