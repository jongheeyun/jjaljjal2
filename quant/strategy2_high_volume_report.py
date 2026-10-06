"""Read-only intraday KOSPI200 volume reports and their weekday schedule."""

import asyncio
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from html import escape
import logging
from pathlib import Path
import sqlite3


VOLUME_MULTIPLIER = Decimal('1.5')
REPORT_ROOT = Path('data/strategy2_high_volume')


def next_report_time(now, sent_slots=()):
    """Skip missed startup slots; retain exact 10:00 and 14:30 boundaries."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    while True:
        if day.weekday() < 5:
            for hour, minute in ((10, 0), (14, 30)):
                target = day.replace(hour=hour, minute=minute)
                if target >= now and target.isoformat(timespec='minutes') not in sent_slots:
                    return target
        day += timedelta(days=1)


async def run_scheduler(send_report, *, sent_path=None, now_func=datetime.now,
                        sleep_func=asyncio.sleep):
    """Record only confirmed uploads; retry a failed slot up to three times."""
    sent_path = Path(sent_path or REPORT_ROOT / 'sent_slots.txt')
    sent = set(sent_path.read_text().splitlines()) if sent_path.exists() else set()
    logger = logging.getLogger(__name__)
    while True:
        now = now_func()
        target = next_report_time(now, sent)
        await sleep_func(max(0, (target - now).total_seconds()))
        for attempt in range(3):
            # Do not present a wake-from-sleep snapshot as an earlier report.
            if not target <= now_func() < target + timedelta(minutes=30):
                break
            try:
                if await send_report(target) is True:
                    key = target.isoformat(timespec='minutes')
                    sent_path.parent.mkdir(parents=True, exist_ok=True)
                    with sent_path.open('a', encoding='utf-8') as stream:
                        stream.write(key + '\n')
                    sent.add(key)
                    break
            except Exception:
                logger.exception('전략2 고거래량 보고서 생성/전송 실패')
            if attempt < 2:
                await sleep_func(300)
        # Prevent an immediate loop if a fake clock or very fast failure stays
        # exactly on the slot boundary. Failed slots are not persisted as sent.
        sent.add(target.isoformat(timespec='minutes'))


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
                          sleep_func=asyncio.sleep):
    """Fetch fresh cumulative volume without writing bars or issuing orders."""
    tickers = list(dict(tickers).items())
    started = now_func()
    if started.date() != scheduled_at.date():
        raise ValueError('보고서 예약일과 조회일이 다릅니다.')
    baselines, excluded, sessions = await asyncio.to_thread(
        load_baselines, tickers, scheduled_at.date(), db_path,
    )
    candidates = []
    valid_count = 0
    requested = False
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
        except Exception:
            excluded[code] = '현재 시세 조회 실패 또는 가격·거래량 오류'
            continue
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
    return path.resolve()
