import datetime as dt
from zoneinfo import ZoneInfo

from trend import feed

NY = ZoneInfo("America/New_York")


def raw(day, hhmm, price=1.0):
    t = dt.datetime.combine(day, dt.time.fromisoformat(hhmm), NY)
    return {"t": t.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "o": price, "h": price, "l": price, "c": price}


D = dt.date(2026, 12, 8)


def test_only_regular_hours_candles_that_have_finished():
    now = dt.datetime(2026, 12, 8, 10, 7, tzinfo=NY)
    bars = [raw(D, "09:25"), raw(D, "09:30"), raw(D, "10:00"), raw(D, "10:05")]
    assert list(feed.to_sessions(bars, now)[D]) == ["09:30", "10:00"]


def test_sip_wins_over_iex_for_the_same_candle():
    sip, iex = [raw(D, "09:30", 2.0)], [raw(D, "09:30", 1.0), raw(D, "09:35", 1.0)]
    merged = feed.merge(sip, iex)
    assert [b["o"] for b in merged] == [2.0, 1.0]


def full_day(day):
    out, m = [], 9 * 60 + 30
    while m <= 15 * 60 + 55:
        out.append(raw(day, f"{m // 60:02d}:{m % 60:02d}"))
        m += 5
    return out


def test_history_is_the_last_14_full_sessions_before_today():
    days = [D - dt.timedelta(days=i) for i in range(1, 30)]
    bars = [b for d in sorted(days) for b in full_day(d)]
    bars += full_day(dt.date(2026, 11, 27))[:42]     # an early close, dropped
    now = dt.datetime(2026, 12, 8, 10, 7, tzinfo=NY)
    history, today = feed.split(feed.to_sessions(bars + [raw(D, "09:30")], now), now)
    assert len(history) == 14
    assert all(len(h) == 78 for h in history)
    assert list(today) == ["09:30"]


def test_before_the_open_no_iex_request_is_made():
    """start after end made Alpaca answer 400 (diagnose, 2026-12-18 09:01)."""
    calls = []

    class B:
        def bars(self, symbol, start, end, feed_name):
            calls.append((feed_name, start, end))
            return []
    feed.make_feed(B(), "QQQ")(dt.datetime(2026, 12, 18, 9, 1, tzinfo=NY))
    assert all(f == "sip" for f, _, _ in calls)
