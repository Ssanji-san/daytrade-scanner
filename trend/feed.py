"""QQQ 5-minute candles for the bot, shaped like the backtest's sessions.

Alpaca's free plan serves the consolidated (SIP) tape only once it is 15
minutes old, so the last stretch comes from IEX; SIP wins wherever both exist.
"""
import datetime as dt
from zoneinfo import ZoneInfo

from . import signals as s

NY = ZoneInfo("America/New_York")


def _start(bar):
    return dt.datetime.fromisoformat(bar["t"].replace("Z", "+00:00")).astimezone(NY)


def merge(sip, iex):
    by_t = {_start(b): b for b in iex}
    by_t.update({_start(b): b for b in sip})
    return [by_t[t] for t in sorted(by_t)]


def to_sessions(bars, now):
    days = {}
    for b in bars:
        t = _start(b)
        k = t.strftime("%H:%M")
        if "09:30" <= k <= s.FLAT_AT and t + dt.timedelta(minutes=5) <= now:
            days.setdefault(t.date(), {})[k] = (b["o"], b["h"], b["l"], b["c"])
    return days


def split(sessions, now):
    """(last NOISE_DAYS full sessions before today, today's candles so far).
    Full means it has 09:30 and 15:55 and 70+ candles, as in the backtest."""
    full = [sessions[d] for d in sorted(sessions)
            if d < now.date() and "09:30" in sessions[d]
            and s.FLAT_AT in sessions[d] and len(sessions[d]) >= 70]
    return full[-s.NOISE_DAYS:], sessions.get(now.date(), {})


def make_feed(broker, symbol):
    def feed(now):
        utc = dt.timezone.utc
        sip_end = (now - dt.timedelta(minutes=16)).astimezone(utc)
        start = (now - dt.timedelta(days=35)).astimezone(utc)
        sip = broker.bars(symbol, start.isoformat(), sip_end.isoformat(), "sip")
        open_ = dt.datetime.combine(now.date(), dt.time(9, 30), NY).astimezone(utc)
        iex = []
        if now.astimezone(utc) > open_:
            iex = broker.bars(symbol, open_.isoformat(), now.astimezone(utc).isoformat(), "iex")
        return split(to_sessions(merge(sip, iex), now), now)
    return feed
