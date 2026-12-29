import datetime as dt
import pytest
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


@pytest.mark.parametrize("hhmm,ok", [("15:49", False), ("15:50", True),
                                     ("15:59", True), ("16:00", False), ("19:00", False)])
def test_the_close_out_only_acts_while_the_market_is_open(hhmm, ok):
    """At 19:00 a sell is queued for the next open instead (2026-12-17)."""
    assert run.in_close_out_window(hhmm) is ok


@pytest.mark.parametrize("hhmm,ok", [("12:49", False), ("12:50", True),
                                     ("12:59", True), ("13:00", False), ("15:52", False)])
def test_the_close_out_window_follows_an_early_close(hhmm, ok):
    assert run.in_close_out_window(hhmm, "13:00") is ok


@pytest.mark.parametrize("until,close,end", [
    ("12:30", "16:00", "12:30"), ("15:59", "16:00", "15:59"),
    ("12:30", "13:00", "12:30"), ("15:59", "13:00", "12:59")])
def test_a_run_never_outlives_the_market(until, close, end):
    assert run.end_of_run(until, close) == end


class Calendar:
    def __init__(self, answer):
        self.answer = answer

    def market_close(self, day):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_an_unreachable_calendar_means_a_normal_day_and_is_logged():
    state = {}
    assert run.closing_time(Calendar(RuntimeError("down")), "2026-12-29", state) == "16:00"
    assert "down" in state["errors"][0]


def test_the_calendar_answer_is_used():
    assert run.closing_time(Calendar("13:00"), "2027-11-26", {}) == "13:00"
    assert run.closing_time(Calendar(None), "2026-12-25", {}) is None


class HeldBot:
    """Holds shares until `works` sell attempts have been made."""
    def __init__(self, works=1, held=True):
        self.held, self.works, self.calls = held, works, []
        self.broker, self.symbol, self.state = self, "QQQ", {"open": None}

    def position(self, symbol):
        return {"qty": "2"} if self.held else None

    def open_orders(self, symbol):
        return []

    def flatten(self, now, reason="close"):
        self.calls.append(reason)
        self.held = len(self.calls) < self.works
        return not self.held


def at(h, m):
    return lambda: dt.datetime(2026, 12, 29, h, m, 0, tzinfo=NY)


def test_a_bot_that_stops_early_sells_and_keeps_trying():
    b = HeldBot(works=3)
    assert run.sell_now(b, "16:00", clock=at(14, 0), sleep=lambda s: None) is True
    assert b.calls == ["offline"] * 3


def test_nothing_to_sell_sends_nothing():
    b = HeldBot(held=False)
    assert run.sell_now(b, "16:00", clock=at(14, 0), sleep=lambda s: None) is True
    assert b.calls == []


@pytest.mark.parametrize("h,m,close", [(16, 0, "16:00"), (13, 0, "13:00"), (9, 0, "16:00"),
                                       (12, 0, None)])
def test_a_closed_market_gets_no_sell(h, m, close):
    b = HeldBot()
    assert run.sell_now(b, close, clock=at(h, m), sleep=lambda s: None) is False
    assert b.calls == []


class PendingBuyBot(HeldBot):
    """No shares yet, but a buy order is still working; it may fill while it
    is being cancelled."""
    def __init__(self, fills):
        super().__init__(held=False)
        self.pending, self.fills = True, fills

    def open_orders(self, symbol):
        return [{"id": "o1"}] if self.pending else []

    def cancel_all(self, symbol):
        self.pending, self.held = False, self.fills


@pytest.mark.parametrize("fills,sells", [(False, []), (True, ["offline"])])
def test_a_buy_still_working_is_cancelled_too(fills, sells):
    b = PendingBuyBot(fills)
    assert run.sell_now(b, "16:00", clock=at(14, 0), sleep=lambda s: None) is True
    assert not b.pending and not b.held and b.calls == sells
