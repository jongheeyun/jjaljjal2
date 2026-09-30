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
