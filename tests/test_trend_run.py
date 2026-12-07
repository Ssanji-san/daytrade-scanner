import datetime as dt
from zoneinfo import ZoneInfo

from trend import run

NY = ZoneInfo("America/New_York")


def test_next_wake_is_twenty_seconds_after_the_next_five_minute_mark():
    now = dt.datetime(2026, 12, 8, 10, 2, 11, tzinfo=NY)
    assert run.next_wake(now) == dt.datetime(2026, 12, 8, 10, 5, 20, tzinfo=NY)


def test_just_after_a_mark_still_waits_for_the_candle_to_settle():
    now = dt.datetime(2026, 12, 8, 10, 5, 5, tzinfo=NY)
    assert run.next_wake(now) == dt.datetime(2026, 12, 8, 10, 5, 20, tzinfo=NY)


def test_summary_totals_the_journal():
    state = {"trades": [{"r": 1.5, "pnl": 30.0}, {"r": -1.0, "pnl": -20.0},
                        {"r": None, "pnl": None}]}
    assert run.summary(state) == {"trades": 3, "total_r": 0.5, "total_pnl": 10.0,
                                  "wins": 1, "losses": 1}
