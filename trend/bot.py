"""The trend bot: one decision per completed 5-minute QQQ candle.

Each cycle it reconciles with the broker (a stop that filled, a position
it did not know about), closes everything from 15:55, and otherwise checks
the just-closed candle for a signal while flat. Entries go out as one OTO
market order with the stop attached, so the broker holds the stop even if
this process dies.
"""
import datetime as dt
import math

from . import signals as s

SYMBOL = "QQQ"
RISK_PCT = 0.02     # share of the trading base risked per trade (user, 2026-12-07)
BASE_CAPITAL = 2000.0   # size as if the account were at most this (user, 2026-12-07):
                        # gains do not grow the trades; losses do shrink them
MARGIN = 4.0            # buying power per dollar of base


def closed_bar_key(now):
    """The 'HH:MM' start of the 5-minute candle that finished most recently."""
    m = now.hour * 60 + now.minute
    m = m - m % 5 - 5
    return f"{m // 60:02d}:{m % 60:02d}"


def _fill(order):
    """Average fill price of the order itself, or None."""
    if order and order.get("status") == "filled" and order.get("filled_avg_price"):
        return float(order["filled_avg_price"])
    return None


def _leg_fill(order):
    """Fill price of the attached stop leg, or None."""
    for leg in (order or {}).get("legs") or []:
        if _fill(leg):
            return _fill(leg)
    return None


class Bot:
    def __init__(self, broker, feed, state, risk_pct=RISK_PCT, risk_dollars=None,
                 sig=s.signal, sleep=None, symbol=SYMBOL):
        self.broker, self.feed, self.state = broker, feed, state
        # risk per trade: a share of the account (grows with it), or fixed dollars
        self.risk_pct, self.risk_dollars = risk_pct, risk_dollars
        self.sig, self.symbol = sig, symbol
        self.sleep = sleep or __import__("time").sleep
        state.setdefault("trades", [])
        state.setdefault("open", None)

    # ---- one cycle ----
    def cycle(self, now):
        key = closed_bar_key(now)
        pos = self.broker.position(self.symbol)
        self._reconcile(pos, now)
        if now.strftime("%H:%M") >= s.FLAT_AT:
            if pos or self.state["open"]:
                self.flatten(now)
            return
        if pos or self.state["open"]:
            return
        self._check(now, key)

    def _reconcile(self, pos, now):
        trade = self.state["open"]
        if trade and trade.get("entry") is None and trade.get("entry_id"):
            trade["entry"] = _fill(self.broker.order(trade["entry_id"]))
        if trade and not pos:
            exit_ = None
            if trade.get("entry_id"):
                exit_ = _leg_fill(self.broker.order(trade["entry_id"]))
            self._close_trade(trade, exit_, "stop", now)
        elif pos and not trade:
            qty = float(pos["qty"])
            stop = None
            for o in self.broker.open_orders(self.symbol):
                if o.get("stop_price"):
                    stop = float(o["stop_price"])
            entry = float(pos["avg_entry_price"])
            self.state["open"] = {
                "date": now.date().isoformat(), "side": 1 if qty > 0 else -1,
                "qty": int(abs(qty)), "entry": entry, "stop": stop,
                "risk": abs(entry - stop) if stop else None, "entry_id": None,
                "entry_time": now.strftime("%H:%M"), "adopted": True}

    def _check(self, now, key):
        check = {"time": now.strftime("%Y-%m-%d %H:%M:%S"), "bar": key, "signal": 0}
        self.state["last_check"] = check
        if not s.in_entry_window(key):
            check["note"] = "outside the 09:40-15:00 entry window"
            return
        history, today = self.feed(now)
        keys = sorted(k for k in today if k <= key)
        if not history or not keys or keys[-1] != key:
            check["note"] = f"no {key} candle yet"
            return
        bars = [d[k] for d in history for k in sorted(d)] + [today[k] for k in keys]
        end = len(bars) - 1
        sigma = s.noise_sigma(history, key)
        prev_close = history[-1][max(history[-1])][3]
        if sigma is None or "09:30" not in today:
            upper, lower = math.inf, -math.inf
        else:
            upper, lower = s.bands(today["09:30"][0], prev_close, sigma)
        closes = [b[3] for b in bars]
        close = closes[-1]
        check.update(close=close, upper=round(upper, 2), lower=round(lower, 2),
                     sma=round(s.sma(closes, s.SMA_N, end), 2),
                     er=round(s.efficiency_ratio(closes, s.ER_N, end), 2))
        side = self.sig(bars, end, upper, lower)
        check["signal"] = side
        if not side:
            return
        acct = self.broker.account()
        if side < 0 and not acct.get("shorting_enabled"):
            check["note"] = "short signal, but the account cannot short"
            return
        risk = s.STOP_ATR * s.atr(bars, s.ATR_N, end)
        base = min(float(acct["equity"]), BASE_CAPITAL)
        budget = self.risk_dollars or self.risk_pct * base
        power = min(float(acct["buying_power"]), MARGIN * base)
        qty = min(math.floor(budget / risk), math.floor(0.9 * power / close))
        if qty < 1:
            check["note"] = "signal, but not one share fits"
            return
        stop = round(close - side * risk, 2)
        order = self.broker.enter(self.symbol, side, qty, stop)
        entry = None
        for _ in range(10):
            entry = _fill(order)
            if entry:
                break
            self.sleep(1)
            order = self.broker.order(order["id"])
        self.state["open"] = {
            "date": now.date().isoformat(), "side": side, "qty": qty,
            "entry": entry, "stop": stop, "risk": risk, "entry_id": order["id"],
            "entry_time": now.strftime("%H:%M"), "signal_close": close}
        check["note"] = f"{'BUY' if side > 0 else 'SHORT'} {qty} with stop {stop:.2f}"

    def flatten(self, now):
        self.broker.cancel_all(self.symbol)
        exit_ = None
        order = self.broker.close(self.symbol) if self.broker.position(self.symbol) else None
        for _ in range(15):
            if not order:
                break
            exit_ = _fill(order)
            if exit_:
                break
            self.sleep(1)
            order = self.broker.order(order["id"])
        if self.state["open"]:
            self._close_trade(self.state["open"], exit_, "close", now)

    def _close_trade(self, trade, exit_, reason, now):
        trade.update(exit=exit_, reason=reason, exit_time=now.strftime("%H:%M"))
        if exit_ is not None and trade.get("entry") is not None:
            move = trade["side"] * (exit_ - trade["entry"])
            trade["pnl"] = round(move * trade["qty"], 2)
            trade["r"] = round(move / trade["risk"], 3) if trade.get("risk") else None
        self.state["trades"].append(trade)
        self.state["open"] = None
