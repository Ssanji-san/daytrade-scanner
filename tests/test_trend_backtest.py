"""Trade handling in the trend backtest, with the entry signal stubbed."""
import pytest

from trend import backtest as bt
from trend import signals


def keys():
    out, m = [], 9 * 60 + 30
    while m <= 15 * 60 + 55:
        out.append(f"{m // 60:02d}:{m % 60:02d}")
        m += 5
    return out


KEYS = keys()


def day(price=100.0, rng=1.0, overrides=None):
    """A flat session: every bar 100 +/- 0.5, so ATR = 1."""
    bars = {k: (price, price + rng / 2, price - rng / 2, price) for k in KEYS}
    bars.update(overrides or {})
    return bars


def at(key):
    return KEYS.index(key)


def stub(fire_at, side=1):
    """A signal that fires once at the given bar of the day."""
    def sig(bars, end, upper, lower):
        return side if bars[end] is MARK[fire_at] else 0
    return sig


MARK = {}


def run(session, fire_at, side=1, mode="simple"):
    bar = session[fire_at]
    MARK[fire_at] = bar
    history = [day() for _ in range(3)]
    return bt.run_day(history, session, mode, sig=stub(fire_at, side))


def test_entry_is_next_bar_open_with_a_two_atr_stop():
    s = day(overrides={"10:05": (100.2, 100.5, 99.5, 100)})
    s["10:00"] = (100, 100.5, 99.5, 100.0001)       # unique object to fire on
    (t,) = run(s, "10:00")
    assert t.entry == pytest.approx(100.2)
    assert t.risk == pytest.approx(2.0)
    assert t.stop == pytest.approx(98.2)
    assert t.entry_key == "10:05"


def test_simple_exit_closes_at_the_1555_open():
    s = day(overrides={"15:55": (101.5, 102, 101, 101.7)})
    s["10:00"] = (100, 100.5, 99.5, 100.0001)
    (t,) = run(s, "10:00")
    assert t.exit == pytest.approx(101.5)
    assert t.reason == "close"
    assert t.r == pytest.approx((101.5 - 100) / 2.0)


def test_a_stop_touch_exits_at_the_stop():
    s = day(overrides={"11:00": (99.0, 99.1, 97.0, 97.5)})
    s["10:00"] = (100, 100.5, 99.5, 100.0001)
    (t,) = run(s, "10:00")
    assert t.exit == pytest.approx(98.0)
    assert t.reason == "stop"
    assert t.r == pytest.approx(-1.0)


def test_a_gap_through_the_stop_fills_at_the_open():
    s = day(overrides={"11:00": (97.0, 97.2, 96.5, 97.0)})
    s["10:00"] = (100, 100.5, 99.5, 100.0001)
    (t,) = run(s, "10:00")
    assert t.exit == pytest.approx(97.0)


def test_shorts_are_mirrored():
    s = day(overrides={"11:00": (101.0, 103.0, 100.9, 102)})
    s["10:00"] = (100, 100.5, 99.5, 100.0001)
    (t,) = run(s, "10:00", side=-1)
    assert t.stop == pytest.approx(102.0)
    assert t.exit == pytest.approx(102.0)
    assert t.r == pytest.approx(-1.0)


def test_the_trail_ratchets_up_behind_the_high():
    over = {"10:30": (100, 106.0, 100, 105.5),   # new high 106
            "11:00": (105, 105.2, 101.0, 101.5)}  # trail = 106 - 3.5*ATR
    s = day(overrides=over)
    s["10:00"] = (100, 100.5, 99.5, 100.0001)
    (t,) = run(s, "10:00", mode="trail")
    assert t.reason == "stop"
    assert t.exit > 98.0                # above the initial stop
    assert t.exit < 106.0


def test_no_signal_bars_after_1500():
    s = day()
    s["15:00"] = (100, 100.5, 99.5, 100.0001)
    assert run(s, "15:00") == []


def test_one_position_at_a_time_then_re_entry_after_the_exit():
    calls = []

    def sig(bars, end, upper, lower):
        calls.append(end)
        return 1
    s = day(overrides={"10:00": (99.0, 99.1, 95.0, 96)})  # stops the 09:40 entry
    trades = bt.run_day([day() for _ in range(3)], s, "simple", sig=sig)
    assert len(trades) == 2
    assert trades[0].reason == "stop"
    assert trades[1].entry_key > trades[0].exit_key


def test_bars_continue_from_previous_sessions_for_the_indicators():
    seen = {}

    def sig(bars, end, upper, lower):
        seen["n"] = end
        return 0
    bt.run_day([day() for _ in range(3)], day(), "simple", sig=sig)
    assert seen["n"] >= 3 * len(KEYS)


def test_without_enough_history_the_noise_band_blocks_everything():
    sessions = {i: day() for i in range(5)}
    assert bt.simulate(sessions, "simple") == []


def test_the_entry_bar_itself_can_stop_out():
    s = day(overrides={"10:05": (100.0, 100.2, 97.5, 98)})
    s["10:00"] = (100, 100.5, 99.5, 100.0001)
    (t,) = run(s, "10:00")
    assert (t.exit_key, t.reason, t.exit) == ("10:05", "stop", pytest.approx(98.0))
