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
DEAD = ("canceled", "expired", "rejected")      # an order that will never fill


def closed_bar_key(now):
    """The 'HH:MM' start of the 5-minute candle that finished most recently."""
    m = now.hour * 60 + now.minute
    m = m - m % 5 - 5
    return f"{m // 60:02d}:{m % 60:02d}"


def minutes_before(hhmm, n):
    h, m = map(int, hhmm.split(":"))
    m = h * 60 + m - n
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
                 sig=s.signal, sleep=None, symbol=SYMBOL, close_at="16:00"):
        self.broker, self.feed, self.state = broker, feed, state
        # risk per trade: a share of the account (grows with it), or fixed dollars
        self.risk_pct, self.risk_dollars = risk_pct, risk_dollars
        self.sig, self.symbol = sig, symbol
        # 16:00, or 13:00 on a short day: the last entry (an hour before) and
        # the close-out (five minutes before) move with it
        self.close_at = close_at
        self.flat_at = minutes_before(close_at, 5)
        self.last_signal = minutes_before(close_at, 65)
        self.sleep = sleep or __import__("time").sleep
        state.setdefault("trades", [])
        state.setdefault("open", None)

    # ---- one cycle ----
    def cycle(self, now):
        key = closed_bar_key(now)
        hhmm = now.strftime("%H:%M")
        market_open = "09:30" <= hhmm < self.close_at
        pos = self.broker.position(self.symbol)
        self._reconcile(pos, now)
        trade = self.state["open"]
        if market_open and pos and trade and (
                trade["date"] != now.date().isoformat() or trade.get("stop") is None):
            # not a position this day's rules opened, or one with no stop:
            # never carry it, sell at the first chance
            self.flatten(now, reason="leftover")
            return
        if hhmm >= self.flat_at:
            if market_open and (pos or trade):
                self.flatten(now)
            return
        if pos or trade:
            self.state["last_check"] = {
                "time": now.strftime("%Y-%m-%d %H:%M:%S"), "bar": key, "signal": 0,
                "note": f"holding {'long' if trade and trade['side'] > 0 else 'short'}"
                        f" {trade['qty'] if trade else ''}, stop "
                        f"{trade.get('stop') if trade else '?'}"}
            return
        self._check(now, key)

    def _reconcile(self, pos, now):
        trade = self.state["open"]
        if trade and trade.get("entry") is None and trade.get("entry_id"):
            trade["entry"] = _fill(self.broker.order(trade["entry_id"]))
        if trade and not pos:
            exit_, reason = None, "stop"
            if trade.get("exit_id"):        # our own sell, sent in an earlier cycle
                exit_ = _fill(self._await_fill(self.broker.order(trade["exit_id"])))
                reason = trade.get("exit_reason") or "close"
            if exit_ is None and trade.get("entry_id"):
                leg = _leg_fill(self.broker.order(trade["entry_id"]))
                if leg is not None:
                    exit_, reason = leg, "stop"
            self._close_trade(trade, exit_, reason, now)
        elif pos and not trade:
            qty = float(pos["qty"])
            stop = None
            for o in self.broker.open_orders(self.symbol):
                for x in [o] + list(o.get("legs") or []):
                    if x.get("stop_price") and x.get("status") not in ("filled", "canceled", "expired"):
                        stop = float(x["stop_price"])
            entry = float(pos["avg_entry_price"])
            self.state["open"] = {
                "date": now.date().isoformat(), "side": 1 if qty > 0 else -1,
                "qty": int(abs(qty)), "entry": entry, "stop": stop,
                "risk": abs(entry - stop) if stop else None, "entry_id": None,
                "entry_time": now.strftime("%H:%M"), "adopted": True}

    def _check(self, now, key):
        check = {"time": now.strftime("%Y-%m-%d %H:%M:%S"), "bar": key, "signal": 0}
        self.state["last_check"] = check
        if not s.in_entry_window(key) or key > self.last_signal:
            check["note"] = f"outside the 09:40-{minutes_before(self.close_at, 60)} entry window"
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

    def flatten(self, now, reason="close", attempts=6):
        """Cancel the stop (legs included), then sell at market. Alpaca refuses
        the sell until the cancel has gone through, so it is retried. The sell
        is remembered on the trade, so a slow fill is waited for in the next
        cycle rather than sold twice; only a filled sell is journaled."""
        trade = self.state["open"]
        if trade and trade.get("exit_id"):
            order = self._await_fill(self.broker.order(trade["exit_id"]))
            if _fill(order):
                self._close_trade(trade, _fill(order), trade.get("exit_reason") or reason, now)
                return True
            if order.get("status") not in DEAD:
                return False
            trade["exit_id"] = None         # it will never fill: sell again
        order = None
        for _ in range(attempts):
            if not self.broker.position(self.symbol):
                break
            self.broker.cancel_all(self.symbol)
            try:
                order = self.broker.close(self.symbol)
                break
            except RuntimeError as e:
                last = str(e)
                self.sleep(3)
        else:
            self.state.setdefault("errors", []).append(
                f"{now:%H:%M} could not close {self.symbol}: {last}"[:300])
            return False
        if order is None:                   # the position went away by itself
            self._reconcile(None, now)
            return True
        if trade:
            trade["exit_id"], trade["exit_reason"] = order["id"], reason
        order = self._await_fill(order)
        if not _fill(order):
            return False
        if trade:
            self._close_trade(trade, _fill(order), reason, now)
        return True

    def _await_fill(self, order, tries=60):
        """Poll an order once a second until it fills, dies, or time is up."""
        for _ in range(tries):
            if _fill(order) or order.get("status") in DEAD:
                break
            self.sleep(1)
            order = self.broker.order(order["id"])
        return order

    def _close_trade(self, trade, exit_, reason, now):
        trade.update(exit=exit_, reason=reason, exit_time=now.strftime("%H:%M"))
        if exit_ is not None and trade.get("entry") is not None:
            move = trade["side"] * (exit_ - trade["entry"])
            trade["pnl"] = round(move * trade["qty"], 2)
            trade["r"] = round(move / trade["risk"], 3) if trade.get("risk") else None
        self.state["trades"].append(trade)
        self.state["open"] = None
