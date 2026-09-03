from datetime import date, datetime

from main import _next_market_trend_report_time


def test_market_trend_scheduler_waits_for_today_at_1600():
    now = datetime(2026, 8, 24, 10, 0)

    assert _next_market_trend_report_time(now) == datetime(
        2026, 8, 24, 16, 0
    )


def test_market_trend_scheduler_skips_today_when_started_after_1600():
    now = datetime(2026, 8, 24, 16, 5, 3)

    assert _next_market_trend_report_time(now) == datetime(
        2026, 8, 25, 16, 0
    )


def test_market_trend_scheduler_moves_to_next_weekday_after_sending():
    friday = datetime(2026, 8, 28, 16, 1)

    assert _next_market_trend_report_time(
        friday,
        {date(2026, 8, 28)},
    ) == datetime(2026, 8, 31, 16, 0)
