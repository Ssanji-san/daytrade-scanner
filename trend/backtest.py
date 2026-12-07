"""Replays the trend rules over regular-hours 5-minute sessions.

A session is {"HH:MM": (o, h, l, c)} for 09:30..15:55. Indicators run on the
bars of the previous sessions followed by today's, regular hours only.
"""
import math
from dataclasses import dataclass

from . import signals as s


@dataclass
class Trade:
    date: object
    side: int
    entry: float
    stop: float
    risk: float
    entry_key: str
    exit: float = None
    exit_key: str = None
    reason: str = None

    @property
    def r(self):
        return self.side * (self.exit - self.entry) / self.risk


def ordered(session):
    return [k for k in sorted(session) if "09:30" <= k <= s.FLAT_AT]


def run_day(history, session, mode, sig=s.signal, flip=None, date=None):
    """Trades for one session. mode: "simple" (stop + 15:55) or "trail"."""
    bars = [d[k] for d in history for k in ordered(d)]
    first = len(bars)
    keys = ordered(session)
    bars += [session[k] for k in keys]
    prev_close = history[-1][ordered(history[-1])[-1]][3] if history else None
    today_open = session[keys[0]][0] if keys and keys[0] == "09:30" else None

    trades, pos, trail_high = [], None, None
    for j, key in enumerate(keys):
        i = first + j
        o, h, l, c = bars[i]
        if pos:
            if key == s.FLAT_AT:
                pos.exit, pos.exit_key, pos.reason = o, key, "close"
            else:
                hit = l <= pos.stop if pos.side > 0 else h >= pos.stop
                if hit:
                    gapped = o <= pos.stop if pos.side > 0 else o >= pos.stop
                    pos.exit = o if gapped else pos.stop
                    pos.exit_key, pos.reason = key, "stop"
                elif mode == "trail":
                    trail_high = max(trail_high, h) if pos.side > 0 else min(trail_high, l)
                    level = trail_high - pos.side * s.TRAIL_ATR * s.atr(bars, s.ATR_N, i)
                    pos.stop = max(pos.stop, level) if pos.side > 0 else min(pos.stop, level)
            if pos.exit is not None:
                trades.append(pos)
                pos = None
        if pos or not s.in_entry_window(key) or j + 1 >= len(keys) or i < s.warmup():
            continue
        sigma = s.noise_sigma(history, key)
        if sigma is None or today_open is None or prev_close is None:
            upper, lower = math.inf, -math.inf
        else:
            upper, lower = s.bands(today_open, prev_close, sigma)
        side = sig(bars, i, upper, lower)
        if not side:
            continue
        if flip:
            side = flip(side)
        risk = s.STOP_ATR * s.atr(bars, s.ATR_N, i)
        nxt = keys[j + 1]
        entry = session[nxt][0]
        pos = Trade(date, side, entry, entry - side * risk, risk, nxt)
        trail_high = entry
        # the entry bar itself is checked on the next pass of the loop
    if pos:
        last = keys[-1]
        pos.exit, pos.exit_key, pos.reason = session[last][3], last, "close"
        trades.append(pos)
    return trades


def simulate(sessions, mode, sig=s.signal, flip=None):
    dates = sorted(sessions)
    out = []
    for n, d in enumerate(dates):
        history = [sessions[x] for x in dates[max(0, n - s.NOISE_DAYS):n]]
        out += run_day(history, sessions[d], mode, sig=sig, flip=flip, date=d)
    return out
