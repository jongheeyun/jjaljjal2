"""Bounded, credential-free diagnostics for the high-volume report service."""

import asyncio
from datetime import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
from uuid import uuid4


DEFAULT_LOG_PATH = Path('data/strategy2_high_volume/scheduler.jsonl')


class ReportDiagnostics:
    """Flush each event to disk; logging failures must not stop report delivery."""

    def __init__(self, path=DEFAULT_LOG_PATH, *, now_func=datetime.now):
        self.path = Path(path).resolve()
        self.now_func = now_func
        self.run_id = uuid4().hex
        self.last_event = 'created'
        self.last_slot = None
        self.handler = None
        self.warned = False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.handler = RotatingFileHandler(
                self.path, maxBytes=2 * 1024 * 1024, backupCount=5, encoding='utf-8',
            )
            self.handler.setFormatter(logging.Formatter('%(message)s'))
            # Never use logging's fallback traceback, which may expose a record.
            self.handler.handleError = lambda _record: self._warn()
        except OSError:
            self._warn()

    def _warn(self):
        if not self.warned:
            print('고거래량 진단 로그 저장 실패: 로그 폴더 권한과 디스크 공간을 확인하세요.',
                  file=sys.stderr)
            self.warned = True

    def emit(self, event, **fields):
        # Callers supply fixed event/reason codes and safe metadata only, never
        # exception messages, broker responses, credentials or account details.
        if event != 'heartbeat':
            self.last_event = event
            self.last_slot = fields.get('scheduled_at', self.last_slot)
        if self.handler is None:
            return
        try:
            payload = dict(time=self.now_func().astimezone().isoformat(timespec='seconds'),
                           event=event, run_id=self.run_id, pid=os.getpid(), **fields)
            record = logging.LogRecord(__name__, logging.INFO, __file__, 0,
                                       json.dumps(payload, ensure_ascii=False), (), None)
            self.handler.handle(record)
        except Exception:
            self._warn()

    async def heartbeat(self, *, sleep_func=asyncio.sleep):
        while True:
            await sleep_func(300)
            self.emit('heartbeat', last_event=self.last_event, scheduled_at=self.last_slot)

    def close(self):
        if self.handler is not None:
            self.handler.close()
            self.handler = None
