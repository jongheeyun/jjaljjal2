from datetime import date, datetime

from main import _next_strategy2_daily_report_time


def test_scheduler_waits_for_today_at_1530_before_close():
    now = datetime(2026, 8, 24, 10, 0)

    assert _next_strategy2_daily_report_time(now) == datetime(
        2026, 8, 24, 15, 30
    )


def test_scheduler_skips_today_when_started_after_1530():
    now = datetime(2026, 8, 24, 16, 5, 3)

    assert _next_strategy2_daily_report_time(now) == datetime(
        2026, 8, 25, 15, 30
    )


def test_scheduler_moves_to_next_weekday_after_sending():
    friday = datetime(2026, 8, 28, 15, 31)

    assert _next_strategy2_daily_report_time(
        friday,
        {date(2026, 8, 28)},
    ) == datetime(2026, 8, 31, 15, 30)
