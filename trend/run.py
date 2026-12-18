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

from . import signals as s
from .bot import Bot, SYMBOL
from .broker import Broker
from .feed import make_feed

NY = ZoneInfo("America/New_York")
STATE = pathlib.Path(__file__).resolve().parent.parent / "docs" / "data" / "trend.json"


def next_wake(now):
    """20 seconds past the next 5-minute mark, so the candle has settled."""
    base = now.replace(second=0, microsecond=0) - dt.timedelta(minutes=now.minute % 5)
    wake = base + dt.timedelta(seconds=20)
    return wake if wake > now else wake + dt.timedelta(minutes=5)


def in_close_out_window(hhmm):
    """The safety net sells only 15:50-16:00 ET; after the close a market sell
    would sit queued for the next open."""
    return "15:50" <= hhmm < "16:00"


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
    ap.add_argument("--check", action="store_true",
                    help="read-only: account, data and the latest signal check; no orders")
    args = ap.parse_args()
    broker = Broker()
    state = load()
    today = dt.datetime.now(NY).date().isoformat()
    if state.get("day") != today:
        state.update(day=today, last_check=None, errors=[])
    bot = Bot(broker, make_feed(broker, SYMBOL), state)
    if args.check:
        acct = broker.account()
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
        if in_close_out_window(now.strftime("%H:%M")) and (
                broker.position(SYMBOL) or state.get("open") or broker.open_orders(SYMBOL)):
            print("[trend] close-out: closing what is still open")
            bot.flatten(now)
        save(state, broker)
        return
    print(f"[trend] {today}: running until {args.until} ET, open={state.get('open')}")
    while True:
        now = dt.datetime.now(NY)
        if now.strftime("%H:%M") >= args.until or now.weekday() >= 5:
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
        if now.strftime("%H:%M") >= s.FLAT_AT and not state.get("open"):
            break
        if now.strftime("%H:%M") >= s.FLAT_AT and state.get("open"):
            time.sleep(20)          # the close did not go through: try again soon
            continue
        time.sleep(max(1.0, (next_wake(dt.datetime.now(NY)) - dt.datetime.now(NY)).total_seconds()))
    save(state, broker)
    print(f"[trend] done: {summary(state)}")


if __name__ == "__main__":
    main()
