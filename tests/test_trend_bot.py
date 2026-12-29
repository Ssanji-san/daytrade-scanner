"""The trend bot's decisions, against a fake broker and a fixed clock."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from trend.bot import Bot, closed_bar_key

NY = ZoneInfo("America/New_York")


def et(h, m, s=20):
    return dt.datetime(2026, 12, 8, h, m, s, tzinfo=NY)


class FakeBroker:
    def __init__(self, bp=10_000.0, shorting=True):
        self.acct = {"buying_power": str(bp), "shorting_enabled": shorting,
                     "equity": "2000"}
        self.pos = None
        self.entries, self.closed, self.cancelled = [], 0, 0
        self.orders = {}

    def account(self):
        return self.acct

    def position(self, symbol):
        return self.pos

    def enter(self, symbol, side, qty, stop):
        self.entries.append((symbol, side, qty, stop))
        oid = f"o{len(self.entries)}"
        self.orders[oid] = {"id": oid, "status": "filled",
                            "filled_avg_price": "600.10", "legs": [
                                {"status": "new", "filled_avg_price": None}]}
        self.pos = {"qty": str(qty * side), "avg_entry_price": "600.10"}
        return self.orders[oid]

    def order(self, oid):
        return self.orders[oid]

    def open_orders(self, symbol):
        return []

    def cancel_all(self, symbol, settle=10.0):
        self.cancelled += 1

    def close(self, symbol):
        self.closed += 1
        self.pos = None
        self.orders["c1"] = {"id": "c1", "status": "filled",
                             "filled_avg_price": "603.10"}
        return self.orders["c1"]


def flat_session(price=600.0):
    keys, m = [], 9 * 60 + 30
    while m <= 15 * 60 + 55:
        keys.append(f"{m // 60:02d}:{m % 60:02d}")
        m += 5
    return {k: (price, price + 0.5, price - 0.5, price) for k in keys}


def feed_until(key):
    def feed(now):
        today = {k: v for k, v in flat_session().items() if k <= key}
        return [flat_session() for _ in range(14)], today
    return feed


def bot(broker, side=1, key="10:00"):
    return Bot(broker, feed_until(key), state={}, risk_dollars=20,
               sig=lambda bars, end, up, lo: side, sleep=lambda s: None)


def test_closed_bar_key_is_the_bar_that_just_finished():
    assert closed_bar_key(et(10, 5, 20)) == "10:00"
    assert closed_bar_key(et(9, 40, 3)) == "09:35"


def test_a_signal_enters_with_twenty_dollars_of_risk():
    b = FakeBroker()
    bot(b).cycle(et(10, 5))
    # ATR of the flat bars is 1.0, so the stop is 2.00 away: 20 / 2 = 10 shares
    assert b.entries == [("QQQ", 1, 10, pytest.approx(598.0))]


def test_size_is_capped_by_buying_power():
    b = FakeBroker(bp=3_000.0)
    bot(b).cycle(et(10, 5))
    assert b.entries[0][2] == 4      # 0.9 * 3000 / 600


def test_no_order_when_not_even_one_share_fits():
    b = FakeBroker(bp=100.0)
    bot(b).cycle(et(10, 5))
    assert b.entries == []


def test_no_short_when_the_account_cannot_short():
    b = FakeBroker(shorting=False)
    bot(b, side=-1).cycle(et(10, 5))
    assert b.entries == []


def test_a_short_puts_the_stop_above():
    b = FakeBroker()
    bot(b, side=-1).cycle(et(10, 5))
    assert b.entries == [("QQQ", -1, 10, pytest.approx(602.0))]


def test_no_second_position_while_one_is_open():
    b = FakeBroker()
    t = bot(b)
    t.cycle(et(10, 5))
    t.feed = feed_until("10:05")
    t.cycle(et(10, 10))
    assert len(b.entries) == 1


def test_no_entry_after_1500():
    b = FakeBroker()
    bot(b, key="15:00").cycle(et(15, 5))
    assert b.entries == []


def test_everything_is_closed_at_1555_and_journaled():
    b = FakeBroker()
    t = bot(b)
    t.cycle(et(10, 5))
    t.feed = feed_until("15:50")
    t.cycle(et(15, 55))
    assert b.cancelled == 1 and b.closed == 1
    (trade,) = t.state["trades"]
    assert trade["reason"] == "close"
    assert trade["entry"] == pytest.approx(600.10)
    assert trade["exit"] == pytest.approx(603.10)
    assert trade["r"] == pytest.approx(3.0 / 2.0)
    assert t.state.get("open") is None


def test_a_stop_fill_is_journaled_when_the_position_disappears():
    b = FakeBroker()
    t = bot(b)
    t.cycle(et(10, 5))
    b.pos = None
    b.orders["o1"]["legs"][0] = {"status": "filled", "filled_avg_price": "598.00"}
    t.sig = lambda *a: 0
    t.feed = feed_until("10:05")
    t.cycle(et(10, 10))
    (trade,) = t.state["trades"]
    assert trade["reason"] == "stop"
    assert trade["r"] == pytest.approx((598.0 - 600.10) / 2.0)


def test_a_broker_position_the_state_does_not_know_is_adopted():
    b = FakeBroker()
    b.pos = {"qty": "-5", "avg_entry_price": "600"}
    b.open_orders = lambda s: [{"status": "filled", "legs": [
        {"status": "new", "stop_price": "602.00"}]}]
    t = bot(b)
    t.cycle(et(10, 5))
    assert b.entries == []
    assert t.state["open"]["side"] == -1
    assert t.state["open"]["qty"] == 5
    assert t.state["open"]["stop"] == 602.0


def test_every_check_is_logged_for_the_status_page():
    b = FakeBroker()
    t = bot(b, side=0)
    t.cycle(et(10, 5))
    assert t.state["last_check"]["bar"] == "10:00"
    assert t.state["last_check"]["signal"] == 0


def cheap_feed(now):
    """QQQ at $100 so buying power never binds; ATR is still 1.0."""
    return [flat_session(100.0) for _ in range(14)], {
        k: v for k, v in flat_session(100.0).items() if k <= "10:00"}


def sized(equity, bp=100_000.0, feed=cheap_feed):
    b = FakeBroker(bp=bp)
    b.acct["equity"] = str(equity)
    Bot(b, feed, state={}, sig=lambda *a: 1, sleep=lambda s: None).cycle(et(10, 5))
    return b.entries[0][2]


def test_size_stays_on_a_2000_dollar_base_when_the_account_grows():
    assert sized(7800) == 20          # 2% of $2,000 = $40 over a $2.00 stop


def test_size_shrinks_with_the_account_below_2000():
    assert sized(1500) == 15          # 2% of $1,500 = $30


def test_buying_power_is_also_counted_on_the_2000_base():
    # at $600 a share: 4 x $2,000 x 0.9 / 600 = 12, however rich the account
    assert sized(7800, feed=feed_until("10:00")) == 12


class StickyBroker(FakeBroker):
    """Refuses the close while the stop leg still holds the shares."""
    def __init__(self, refusals, **kw):
        super().__init__(**kw)
        self.refusals = refusals

    def close(self, symbol):
        if self.refusals:
            self.refusals -= 1
            raise RuntimeError("403 insufficient qty available (held_for_orders)")
        return super().close(symbol)


def opened(broker, key="10:00"):
    t = bot(broker, key=key)
    t.cycle(et(10, 5))
    t.sig = lambda *a: 0
    return t


def test_a_refused_close_is_retried_until_it_goes_through():
    b = StickyBroker(refusals=2)
    t = opened(b)
    t.feed = feed_until("15:50")
    t.cycle(et(15, 55))
    assert b.pos is None
    (trade,) = t.state["trades"]
    assert trade["exit"] == pytest.approx(603.10)


def test_a_close_that_never_goes_through_keeps_the_trade_open():
    b = StickyBroker(refusals=99)
    t = opened(b)
    t.feed = feed_until("15:50")
    t.cycle(et(15, 55))
    assert t.state["trades"] == []
    assert t.state["open"] is not None
    assert any("could not close" in e for e in t.state.get("errors", []))


def test_a_position_left_from_yesterday_is_sold_at_the_open():
    b = FakeBroker()
    b.pos = {"qty": "2", "avg_entry_price": "600"}
    t = bot(b, side=0)
    t.state["open"] = {"date": "2026-12-07", "side": 1, "qty": 2, "entry": 600.0,
                       "stop": 598.0, "risk": 2.0, "entry_id": None, "entry_time": "09:40"}
    t.cycle(et(9, 30, 20))
    assert b.closed == 1
    (trade,) = t.state["trades"]
    assert trade["reason"] == "leftover"
    assert trade["exit"] == pytest.approx(603.10)


def test_nothing_is_sold_before_the_market_opens():
    b = FakeBroker()
    b.pos = {"qty": "2", "avg_entry_price": "600"}
    t = bot(b, side=0)
    t.cycle(et(8, 0))
    assert b.closed == 0


def test_a_position_with_no_known_stop_is_closed_rather_than_held():
    b = FakeBroker()
    b.pos = {"qty": "2", "avg_entry_price": "600"}
    t = bot(b, side=0)
    t.cycle(et(10, 5))
    assert b.closed == 1
    assert t.state["trades"][0]["reason"] == "leftover"


def test_while_holding_the_status_says_so():
    b = FakeBroker()
    t = opened(b)
    t.feed = feed_until("10:05")
    t.cycle(et(10, 10))
    assert t.state["last_check"]["bar"] == "10:05"
    assert "holding" in t.state["last_check"]["note"]


class SlowFillBroker(FakeBroker):
    """The market sell is accepted, but fills only after `polls` look-ups
    (43 seconds on 2026-12-18)."""
    def __init__(self, polls, **kw):
        super().__init__(**kw)
        self.polls = polls

    def close(self, symbol):
        self.closed += 1
        self.orders["c1"] = {"id": "c1", "status": "new", "filled_avg_price": None}
        return self.orders["c1"]

    def order(self, oid):
        if oid == "c1":
            self.polls -= 1
            if self.polls <= 0:
                self.pos = None
                self.orders["c1"] = {"id": "c1", "status": "filled",
                                     "filled_avg_price": "603.10"}
        return self.orders[oid]


def test_a_sell_that_takes_a_while_to_fill_still_gets_its_price():
    b = SlowFillBroker(polls=45)
    t = opened(b)
    t.cycle(et(15, 55))
    (trade,) = t.state["trades"]
    assert trade["exit"] == pytest.approx(603.10)
    assert trade["reason"] == "close"


def test_an_unfilled_sell_is_not_journaled_nor_sent_twice():
    b = SlowFillBroker(polls=100)
    t = opened(b)
    t.cycle(et(15, 55))
    assert t.state["trades"] == [] and t.state["open"]
    cancelled = b.cancelled
    t.cycle(et(15, 57))
    assert b.closed == 1 and b.cancelled == cancelled
    assert t.state["trades"][0]["exit"] == pytest.approx(603.10)
    assert t.state["trades"][0]["reason"] == "close"


def test_a_sell_that_filled_between_cycles_uses_the_sell_price():
    b = SlowFillBroker(polls=100)
    t = opened(b)
    t.cycle(et(15, 55))
    b.polls = 0
    b.order("c1")
    t.cycle(et(15, 57))
    assert t.state["trades"][0]["exit"] == pytest.approx(603.10)
    assert t.state["trades"][0]["reason"] == "close"


def test_a_full_short_trade_from_entry_to_the_close():
    b = FakeBroker()
    t = bot(b, side=-1)
    t.cycle(et(10, 5))
    assert b.pos["qty"] == "-10"
    t.cycle(et(15, 55))
    (trade,) = t.state["trades"]
    assert trade["side"] == -1
    assert trade["pnl"] == pytest.approx(-30.0)     # sold 600.10, bought back 603.10
    assert trade["r"] == pytest.approx(-1.5)


def test_a_rejected_sell_is_sent_again():
    b = SlowFillBroker(polls=100)
    t = opened(b)
    t.cycle(et(15, 55))
    b.orders["c1"] = {"id": "c1", "status": "rejected", "filled_avg_price": None}
    b.order = lambda oid: b.orders[oid]
    t.cycle(et(15, 57))
    assert b.closed == 2


# ---- short days: the market closes at 13:00 (2026-12-24, 2027-11-26)
def short_day(broker, side=1, key="10:00"):
    return Bot(broker, feed_until(key), state={}, risk_dollars=20, close_at="13:00",
               sig=lambda bars, end, up, lo: side, sleep=lambda s: None)


def test_a_short_day_sells_five_minutes_before_the_early_close():
    b = FakeBroker()
    t = short_day(b)
    t.cycle(et(10, 5))
    t.cycle(et(12, 50))
    assert b.closed == 0
    t.cycle(et(12, 55))
    assert b.closed == 1 and t.state["open"] is None
    assert t.state["trades"][0]["reason"] == "close"


def test_a_short_day_takes_no_entry_in_its_last_hour():
    b = FakeBroker()
    short_day(b, key="11:55").cycle(et(12, 0))
    assert len(b.entries) == 1              # like 15:00 on a normal day
    b = FakeBroker()
    short_day(b, key="12:00").cycle(et(12, 5))
    assert b.entries == []


def test_nothing_is_sent_after_the_early_close():
    """A market sell after the close only queues for the next open."""
    b = FakeBroker()
    t = short_day(b)
    t.cycle(et(10, 5))
    t.cycle(et(13, 0))
    assert b.closed == 0 and t.state["open"]


def test_a_normal_day_still_closes_at_1555():
    b = FakeBroker()
    t = bot(b)
    t.cycle(et(10, 5))
    t.cycle(et(15, 50))
    assert b.closed == 0
    t.cycle(et(15, 55))
    assert b.closed == 1
