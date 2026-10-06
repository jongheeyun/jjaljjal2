"""Read-only intraday KOSPI200 volume reports and their weekday schedule."""

import asyncio
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from html import escape
from pathlib import Path
import sqlite3

from quant.strategy2_report_logging import ReportDiagnostics


VOLUME_MULTIPLIER = Decimal('1.5')
REPORT_ROOT = Path('data/strategy2_high_volume')
REPORT_TIMES = ((10, 0), (14, 30))


def next_report_time(now, sent_slots=()):
    """Skip missed startup slots; retain exact 10:00 and 14:30 boundaries."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    while True:
        if day.weekday() < 5:
            for hour, minute in REPORT_TIMES:
                target = day.replace(hour=hour, minute=minute)
                if target >= now and target.isoformat(timespec='minutes') not in sent_slots:
                    return target
        day += timedelta(days=1)


async def run_scheduler(send_report, *, sent_path=None, now_func=datetime.now,
                        sleep_func=asyncio.sleep, diagnostics=None):
    """Record attempts, skips and confirmed uploads without exposing credentials."""
    sent_path = Path(sent_path or REPORT_ROOT / 'sent_slots.txt')
    owns_diagnostics = diagnostics is None
    diagnostics = diagnostics or ReportDiagnostics(sent_path.parent / 'scheduler.jsonl',
                                                   now_func=now_func)
    emit = diagnostics.emit
    heartbeat = asyncio.create_task(diagnostics.heartbeat())
    phase = 'load_sent_records'
    emit('scheduler_started', schedule=[f'{hour:02d}:{minute:02d}' for hour, minute in REPORT_TIMES],
         working_directory=str(Path.cwd()), sent_file=str(sent_path.resolve()))
    try:
        sent = set(sent_path.read_text().splitlines()) if sent_path.exists() else set()
        now = now_func()
        noted_skips = set()
        if now.weekday() < 5:
            for hour, minute in REPORT_TIMES:
                target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                key = target.isoformat(timespec='minutes')
                if key in sent or target < now:
                    noted_skips.add(key)
                    emit('slot_skipped', scheduled_at=key,
                         reason='already_sent' if key in sent else 'started_after_schedule')
        else:
            emit('weekend_wait')
        while True:
            now = now_func()
            if now.weekday() < 5:
                for hour, minute in REPORT_TIMES:
                    missed = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                    missed_key = missed.isoformat(timespec='minutes')
                    if missed < now and missed_key not in sent and missed_key not in noted_skips:
                        emit('slot_skipped', scheduled_at=missed_key,
                             reason='previous_activity_delayed',
                             delay_seconds=(now - missed).total_seconds())
                        noted_skips.add(missed_key)
            target = next_report_time(now, sent)
            key = target.isoformat(timespec='minutes')
            phase = 'waiting'
            emit('next_run', scheduled_at=key, wait_seconds=max(0, (target - now).total_seconds()))
            await sleep_func(max(0, (target - now).total_seconds()))
            for attempt in range(1, 4):
                current = now_func()
                if not target <= current < target + timedelta(minutes=30):
                    emit('slot_skipped', scheduled_at=key,
                         reason='wake_too_late' if current >= target else 'clock_moved_back',
                         delay_seconds=(current - target).total_seconds())
                    break
                phase = 'report_attempt'
                emit('attempt_started', scheduled_at=key, attempt=attempt,
                     delay_seconds=(current - target).total_seconds())
                try:
                    uploaded = await send_report(target) is True
                except Exception as exc:
                    uploaded = False
                    emit('attempt_failed', scheduled_at=key, attempt=attempt,
                         error_type=type(exc).__name__)
                else:
                    emit('upload_confirmed' if uploaded else 'attempt_failed',
                         scheduled_at=key, attempt=attempt,
                         reason='telegram_acknowledged' if uploaded else 'upload_not_confirmed')
                if uploaded:
                    # A record-write failure is distinct from an upload failure:
                    # never retry a confirmed upload just to repair bookkeeping.
                    sent.add(key)
                    try:
                        sent_path.parent.mkdir(parents=True, exist_ok=True)
                        with sent_path.open('a', encoding='utf-8') as stream:
                            stream.write(key + '\n')
                    except OSError as exc:
                        emit('sent_record_failed', scheduled_at=key, error_type=type(exc).__name__)
                    else:
                        emit('sent_record_saved', scheduled_at=key)
                    break
                if attempt < 3:
                    phase = 'retry_wait'
                    emit('retry_scheduled', scheduled_at=key, next_attempt=attempt + 1,
                         wait_seconds=300)
                    await sleep_func(300)
                else:
                    emit('slot_failed', scheduled_at=key, attempts=attempt)
            sent.add(key)
    except asyncio.CancelledError:
        emit('scheduler_stopped', reason='cancelled', phase=phase)
        raise
    except Exception as exc:
        emit('scheduler_stopped', reason='error', phase=phase, error_type=type(exc).__name__)
        raise
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass
        if owns_diagnostics:
            diagnostics.close()


def _number(value, *, positive=False):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError('숫자 누락 또는 오류') from None
    if not number.is_finite() or number < 0 or (positive and number == 0):
        raise ValueError('유효하지 않은 가격 또는 거래량')
    return number


def load_baselines(tickers, report_date, db_path='db/stock.db'):
    """Use the latest 10 shared observed sessions strictly before today."""
    codes = list(dict.fromkeys(code for code, _ in tickers))
    if not codes:
        return {}, {}, []
    connection = sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)
    try:
        placeholders = ','.join('?' for _ in codes)
        sessions = [row[0] for row in connection.execute(
            f'SELECT DISTINCT date FROM stock_price WHERE ticker IN ({placeholders}) '
            'AND date < ? ORDER BY date DESC LIMIT 10',
            (*codes, report_date.strftime('%Y%m%d')),
        )]
        baselines, excluded = {}, {}
        for code in codes:
            if len(sessions) < 10:
                excluded[code] = '직전 10거래일 데이터 부족'
                continue
            rows = connection.execute(
                'SELECT date, volume FROM stock_price WHERE ticker = ? '
                'AND date >= ? AND date <= ? ORDER BY date DESC',
                (code, sessions[-1], sessions[0]),
            ).fetchall()
            if [row[0] for row in rows] != sessions:
                excluded[code] = '공통 10거래일 구간 결측 또는 최신 일봉 누락'
                continue
            try:
                volumes = [_number(row[1], positive=True) for row in rows]
                baselines[code] = sum(volumes) / 10
            except ValueError:
                excluded[code] = '과거 거래량 누락·오류·0'
        return baselines, excluded, sessions
    finally:
        connection.close()


async def generate_report(tickers, quote_func, scheduled_at, *, db_path='db/stock.db',
                          output_dir=None, now_func=datetime.now,
                          sleep_func=asyncio.sleep, event_callback=None):
    """Fetch fresh cumulative volume without writing bars or issuing orders."""
    emit = event_callback or (lambda _event, **_fields: None)
    tickers = list(dict(tickers).items())
    started = now_func()
    if started.date() != scheduled_at.date():
        raise ValueError('보고서 예약일과 조회일이 다릅니다.')
    emit('collection_started', total=len(tickers))
    baselines, excluded, sessions = await asyncio.to_thread(
        load_baselines, tickers, scheduled_at.date(), db_path,
    )
    emit('baselines_loaded', eligible=len(baselines), excluded=len(excluded),
         baseline_start=str(sessions[-1]) if sessions else None,
         baseline_end=str(sessions[0]) if sessions else None)
    candidates = []
    valid_count = 0
    requested = False
    checked = 0
    for code, name in tickers:
        if code not in baselines:
            continue
        if requested:
            await sleep_func(1.0)
        requested = True
        try:
            quote = await asyncio.to_thread(quote_func, code)
            volume = _number(quote['volume'])
            price = _number(quote['price'], positive=True)
        except Exception as exc:
            excluded[code] = '현재 시세 조회 실패 또는 가격·거래량 오류'
            emit('quote_failed', ticker=code, error_type=type(exc).__name__)
            continue
        finally:
            checked += 1
            if checked % 25 == 0 or checked == len(baselines):
                emit('collection_progress', checked=checked, total=len(baselines))
        observed_at = now_func()
        if observed_at.date() != scheduled_at.date() or observed_at.hour >= 15:
            raise ValueError('조회가 장중 보고서 시간 범위를 벗어났습니다.')
        valid_count += 1
        average = baselines[code]
        if volume >= average * VOLUME_MULTIPLIER:
            candidates.append(dict(code=code, name=name, price=price, volume=volume,
                                   average=average, ratio=volume / average,
                                   observed=observed_at.strftime('%H:%M:%S')))
    candidates.sort(key=lambda row: (-row['ratio'], row['code']))
    finished = now_func()
    rows = []
    for rank, row in enumerate(candidates, 1):
        code = escape(row['code'], quote=True)
        url = f'https://stockeasy.intellio.kr/stock-analysis/stock-info/{code}'
        rows.append(f'''<tr><td>{rank}</td><td><a href="{url}" target="_blank" rel="noopener noreferrer">{escape(row['name'])}</a><small>{code}</small></td>
<td>{row['price']:,.0f}</td><td>{row['volume']:,.0f}</td><td>{row['average']:,.1f}</td><td><b>{row['ratio']:.2f}배</b></td><td>{row['observed']}</td></tr>''')
    if not rows:
        message = '조건 충족 종목이 없습니다.' if valid_count else '유효한 데이터가 없어 판정할 수 없습니다.'
        rows.append(f'<tr><td colspan="7">{message}</td></tr>')
    names = dict(tickers)
    diagnostics = ''.join(f'<li>{escape(code)} {escape(names[code])}: {escape(reason)}</li>'
                          for code, reason in excluded.items()) or '<li>없음</li>'
    period = f'{sessions[-1]} ~ {sessions[0]}' if sessions else '없음'
    content = f'''<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>KOSPI200 고거래량 보고서</title>
<style>body{{font-family:system-ui,sans-serif;margin:0;background:#f1f5f9;color:#17253c}}main{{max-width:1100px;margin:32px auto;padding:24px;background:white;border-radius:16px}}h1{{font-size:26px}}p,li{{line-height:1.7}}.table{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;white-space:nowrap}}th,td{{padding:13px;text-align:right;border-bottom:1px solid #dbe3ed}}th{{background:#eaf0f7}}td:nth-child(2),th:nth-child(2){{text-align:left}}a{{color:#1261aa}}small{{display:block;color:#64748b}}.summary{{padding:16px;background:#edf5ff;border-radius:8px}}details{{margin-top:24px}}</style></head>
<body><main><h1>KOSPI200 고거래량 보고서</h1>
<p>예약 {scheduled_at:%Y-%m-%d %H:%M} · 조회 {started:%H:%M:%S} ~ {finished:%H:%M:%S} (실행 컴퓨터 시간)</p>
<p class="summary">조건 충족 <b>{len(candidates)}종목</b> · 정상 조회 {valid_count}/{len(tickers)}종목 · 제외 {len(excluded)}종목</p>
<p>당일 누적 거래량이 직전 10거래일 평균의 <b>{VOLUME_MULTIPLIER}배 이상</b>인 종목을 거래량 배수 순으로 표시합니다. 종목명을 누르면 스탁이지로 이동합니다.</p>
<p>평균 산정 구간: {period}. 당일 일봉은 평균에서 제외합니다. 하루 전체 평균과 현재 누적 거래량을 비교하며 시간 비례 환산은 하지 않습니다. 종목별 조회 시각은 다릅니다.</p>
<div class="table"><table><thead><tr><th>순위</th><th>종목 / 스탁이지</th><th>현재가 (원)</th><th>누적 거래량 (주)</th><th>10일 평균 (주)</th><th>배수</th><th>조회 시각</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<details><summary>제외 종목과 사유 ({len(excluded)}개)</summary><ul>{diagnostics}</ul></details>
<p><small>DB에서 관측된 공통 거래일을 사용합니다. 공식 휴장일·당일 시세 거래일·수정주가 기준은 검증하지 않습니다. 평균 산정 구간을 확인하세요. 이 목록은 거래량 관찰용이며 전략2 매수 신호가 아닙니다.</small></p>
</main></body></html>'''
    directory = Path(output_dir or REPORT_ROOT / 'reports')
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'kospi200_high_volume_{scheduled_at:%Y%m%d_%H%M}.html'
    path.write_text(content, encoding='utf-8')
    emit('report_created', report_file=path.name, matched=len(candidates),
         valid=valid_count, excluded=len(excluded), total=len(tickers),
         duration_seconds=(now_func() - started).total_seconds())
    return path.resolve()
