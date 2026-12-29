"""Run the trend bot for part of a trading day (GitHub Actions entry point).

    python -m trend.run --until 12:30     # first job: waits for 09:40, trades
    python -m trend.run --until 15:58     # second job: trades, closes at 15:55

The journal and status live in docs/data/trend.json (served by GitHub Pages).
"""
import argparse
import datetime as dt
import json
import pathlib
import time
import traceback
from zoneinfo import ZoneInfo

from .bot import Bot, SYMBOL, minutes_before
from .broker import Broker
from .feed import make_feed

NY = ZoneInfo("America/New_York")
STATE = pathlib.Path(__file__).resolve().parent.parent / "docs" / "data" / "trend.json"


def next_wake(now):
    """20 seconds past the next 5-minute mark, so the candle has settled."""
    base = now.replace(second=0, microsecond=0) - dt.timedelta(minutes=now.minute % 5)
    wake = base + dt.timedelta(seconds=20)
    return wake if wake > now else wake + dt.timedelta(minutes=5)


def in_close_out_window(hhmm, close_at="16:00"):
    """The safety net sells only in the last ten minutes; after the close a
    market sell would sit queued for the next open."""
    return minutes_before(close_at, 10) <= hhmm < close_at


def closing_time(broker, day, state):
    """Today's close from Alpaca's calendar; None on a holiday."""
    try:
        return broker.market_close(day)
    except RuntimeError as e:
        state.setdefault("errors", []).append(f"no calendar, assuming 16:00: {e}"[:300])
        return "16:00"


def end_of_run(until, close_at):
    return min(until, minutes_before(close_at, 1))


def sell_now(bot, close_at, clock=lambda: dt.datetime.now(NY), sleep=time.sleep, tries=15):
    """The bot is going offline: sell whatever it still holds, while the
    market is open. True when nothing is held any more."""
    for _ in range(tries):
        held = bot.broker.position(bot.symbol) or bot.state.get("open")
        if not held and not bot.broker.open_orders(bot.symbol):
            return True
        now = clock()
        if not close_at or not "09:30" <= now.strftime("%H:%M") < close_at:
            return False
        print("[trend] going offline: selling what is still held", flush=True)
        if not held:
            bot.broker.cancel_all(bot.symbol)       # an entry that has not filled yet
        elif not bot.flatten(now, reason="offline"):
            sleep(20)
    return False


def summary(state):
    done = [t for t in state.get("trades", []) if t.get("r") is not None]
    return {"trades": len(state.get("trades", [])),
            "total_r": round(sum(t["r"] for t in done), 3),
            "total_pnl": round(sum(t.get("pnl") or 0 for t in done), 2),
            "wins": sum(t["r"] > 0 for t in done),
            "losses": sum(t["r"] <= 0 for t in done)}


def load():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def save(state, broker):
    state["updated"] = dt.datetime.now(NY).strftime("%Y-%m-%d %H:%M:%S ET")
    try:
        state["equity"] = float(broker.account()["equity"])
    except Exception:  # noqa: BLE001 - the status page must not kill the bot
        pass
    state["summary"] = summary(state)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1, default=str))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--until", default="15:58", help="ET time to stop this run")
    ap.add_argument("--close-out", action="store_true",
                    help="safety net: after 15:50 ET close anything still open")
    ap.add_argument("--sell-now", action="store_true",
                    help="the bot is going offline: sell what it still holds")
    ap.add_argument("--check", action="store_true",
                    help="read-only: account, data and the latest signal check; no orders")
    args = ap.parse_args()
    broker = Broker()
    state = load()
    today = dt.datetime.now(NY).date().isoformat()
    if state.get("day") != today:
        state.update(day=today, last_check=None, errors=[])
    close_at = closing_time(broker, today, state)
    bot = Bot(broker, make_feed(broker, SYMBOL), state, close_at=close_at or "16:00")
    if args.check:
        acct = broker.account()
        print("market closes today at:", close_at or "closed all day")
        print({k: acct.get(k) for k in ("status", "equity", "buying_power",
                                        "daytrading_buying_power", "multiplier",
                                        "shorting_enabled", "pattern_day_trader")})
        print("position:", broker.position(SYMBOL), "open orders:", broker.open_orders(SYMBOL))
        for o in broker.closed_orders(SYMBOL):
            for x in [o] + list(o.get("legs") or []):
                if x.get("filled_at"):
                    print(f"filled: {x['filled_at']} {x['side']} {x['filled_qty']} "
                          f"@ {x['filled_avg_price']} ({x['type']})")
        now = dt.datetime.now(NY)
        history, today = bot.feed(now)
        print(f"history sessions: {len(history)}, today candles: {len(today)}")
        if today:
            class ReadOnly:          # the check must never send an order
                def __getattr__(self, name):
                    return getattr(broker, name) if name in ("account", "position",
                                                             "open_orders") else None
            probe = Bot(ReadOnly(), lambda n: (history, today), {},
                        sig=lambda *a: 0)
            last = max(today)
            h, m = map(int, last.split(":"))
            probe._check(now.replace(hour=h, minute=m) + dt.timedelta(minutes=5), last)
            print("latest check:", probe.state["last_check"])
        return
    if args.close_out:
        now = dt.datetime.now(NY)
        if close_at and in_close_out_window(now.strftime("%H:%M"), close_at) and (
                broker.position(SYMBOL) or state.get("open") or broker.open_orders(SYMBOL)):
            print("[trend] close-out: closing what is still open")
            bot.flatten(now)
        save(state, broker)
        return
    if args.sell_now:
        if not sell_now(bot, close_at):
            state.setdefault("errors", []).append("went offline with shares still held")
        save(state, broker)
        return
    if not close_at:
        state["last_check"] = {"note": "market closed today"}
        save(state, broker)
        print(f"[trend] {today}: market closed today")
        return
    until = end_of_run(args.until, close_at)
    print(f"[trend] {today}: market closes {close_at}, running until {until} ET, "
          f"open={state.get('open')}")
    while True:
        now = dt.datetime.now(NY)
        if now.strftime("%H:%M") >= until or now.weekday() >= 5:
            break
        try:
            bot.cycle(now)
            check = state.get("last_check") or {}
            print(f"[trend] {now:%H:%M:%S} bar {check.get('bar')} "
                  f"close {check.get('close')} signal {check.get('signal')} "
                  f"{check.get('note', '')} open={bool(state.get('open'))}", flush=True)
        except Exception as e:  # noqa: BLE001 - log, keep going; the stop is at the broker
            traceback.print_exc()
            state.setdefault("errors", []).append(f"{now:%H:%M} {e}"[:300])
        save(state, broker)
        if now.strftime("%H:%M") >= bot.flat_at and not state.get("open"):
            break
        if now.strftime("%H:%M") >= bot.flat_at and state.get("open"):
            time.sleep(20)          # the close did not go through: try again soon
            continue
        time.sleep(max(1.0, (next_wake(dt.datetime.now(NY)) - dt.datetime.now(NY)).total_seconds()))
    save(state, broker)
    print(f"[trend] done: {summary(state)}")


if __name__ == "__main__":
    main()
