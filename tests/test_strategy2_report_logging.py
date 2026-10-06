import asyncio
from datetime import datetime
import json
from unittest.mock import Mock

import pytest

from quant.strategy2_report_logging import ReportDiagnostics


@pytest.mark.asyncio
async def test_heartbeat_records_last_progress_and_flushes_to_disk(tmp_path):
    path = tmp_path / 'scheduler.jsonl'
    diagnostics = ReportDiagnostics(path, now_func=lambda: datetime(2026, 10, 6, 14, 35))
    diagnostics.emit('collection_progress', scheduled_at='2026-10-06T14:30', checked=25)
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 1:
            raise asyncio.CancelledError

    try:
        with pytest.raises(asyncio.CancelledError):
            await diagnostics.heartbeat(sleep_func=sleep)
        # Visible on disk before close, including UTC offset and session ID.
        events = [json.loads(line) for line in path.read_text().splitlines()]
        assert events[-1]['event'] == 'heartbeat'
        assert events[-1]['last_event'] == 'collection_progress'
        assert events[-1]['scheduled_at'] == '2026-10-06T14:30'
        assert events[0]['run_id'] == events[1]['run_id']
        assert datetime.fromisoformat(events[-1]['time']).tzinfo is not None
        assert sleeps == [300, 300]
    finally:
        diagnostics.close()


def test_diagnostics_write_failure_is_nonfatal_and_warns_once(tmp_path, capsys):
    diagnostics = ReportDiagnostics(tmp_path / 'events.jsonl')
    diagnostics.handler.handle = Mock(side_effect=OSError('secret must not be printed'))
    diagnostics.emit('first')
    diagnostics.emit('second')
    diagnostics.close()
    error = capsys.readouterr().err
    assert error.count('진단 로그 저장 실패') == 1
    assert 'secret' not in error


def test_diagnostics_initialization_failure_is_nonfatal(tmp_path, capsys):
    parent = tmp_path / 'not_a_directory'
    parent.write_text('file')
    diagnostics = ReportDiagnostics(parent / 'events.jsonl')
    diagnostics.emit('service_started')
    diagnostics.close()
    assert '진단 로그 저장 실패' in capsys.readouterr().err


def test_log_rotation_preserves_previous_events(tmp_path):
    path = tmp_path / 'events.jsonl'
    diagnostics = ReportDiagnostics(path)
    try:
        diagnostics.handler.maxBytes = 300
        for index in range(12):
            diagnostics.emit('next_run', scheduled_at='2026-10-06T14:30', sequence=index)
    finally:
        diagnostics.close()
    files = list(tmp_path.glob('events.jsonl*'))
    assert 1 < len(files) <= 6
    assert json.loads(path.read_text().splitlines()[-1])['sequence'] == 11
