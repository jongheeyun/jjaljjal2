from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sys_trading.telegram_notifier import TelegramNotifier


@pytest.mark.asyncio
async def test_document_returns_confirmed_success(tmp_path):
    notifier = object.__new__(TelegramNotifier)
    notifier.chat_id = 'fake'
    notifier.t_bot = SimpleNamespace(send_document=AsyncMock())
    path = tmp_path / 'report.html'
    path.write_text('<html></html>')
    assert await notifier.send_document(str(path)) is True
    notifier.t_bot.send_document.assert_awaited_once()


@pytest.mark.asyncio
async def test_document_failure_not_treated_as_success(tmp_path, monkeypatch):
    monkeypatch.setattr('sys_trading.telegram_notifier.asyncio.sleep', AsyncMock())
    notifier = object.__new__(TelegramNotifier)
    notifier.chat_id = 'fake'
    notifier.t_bot = SimpleNamespace(send_document=AsyncMock(side_effect=RuntimeError('offline')))
    assert await notifier.send_document(str(tmp_path / 'missing')) is False
    path = tmp_path / 'report.html'
    path.write_text('report')
    assert await notifier.send_document(str(path)) is False
    assert notifier.t_bot.send_document.await_count == 3


@pytest.mark.asyncio
async def test_document_diagnostics_include_retry_type_without_secrets(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr('sys_trading.telegram_notifier.asyncio.sleep', AsyncMock())
    notifier = object.__new__(TelegramNotifier)
    notifier.chat_id = 'fake'
    notifier.t_bot = SimpleNamespace(send_document=AsyncMock(
        side_effect=[TimeoutError('secret-token'), None],
    ))
    path = tmp_path / 'report.html'
    path.write_text('report')
    events = []
    assert await notifier.send_document(
        str(path), event_callback=lambda event, **fields: events.append(dict(event=event, **fields)),
    ) is True
    assert [e['event'] for e in events] == [
        'document_attempt', 'document_attempt_failed', 'document_retry_scheduled',
        'document_attempt', 'document_uploaded',
    ]
    assert events[1]['error_type'] == 'TimeoutError'
    assert 'secret-token' not in str(events) + capsys.readouterr().out


@pytest.mark.asyncio
async def test_diagnostic_callback_failure_does_not_retry_successful_upload(tmp_path):
    notifier = object.__new__(TelegramNotifier)
    notifier.chat_id = 'fake'
    notifier.t_bot = SimpleNamespace(send_document=AsyncMock())
    path = tmp_path / 'report.html'
    path.write_text('report')

    def broken_log(*args, **kwargs):
        raise OSError('disk full')

    assert await notifier.send_document(str(path), event_callback=broken_log) is True
    notifier.t_bot.send_document.assert_awaited_once()
