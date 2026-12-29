"""Minimal Alpaca client for the trend bot, hard-locked to PAPER trading.

Construction raises unless the base URL is the paper API. Do not remove that.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

PAPER = "https://paper-api.alpaca.markets"
DATA = "https://data.alpaca.markets"


class PaperOnlyError(RuntimeError):
    pass


class Broker:
    def __init__(self, key=None, secret=None, base=PAPER):
        if "paper-api" not in base:
            raise PaperOnlyError(f"paper endpoint only, got {base!r}")
        self.base = base
        self.headers = {"APCA-API-KEY-ID": key or os.environ.get("ALPACA_KEY", ""),
                        "APCA-API-SECRET-KEY": secret or os.environ.get("ALPACA_SECRET", "")}

    @staticmethod
    def entry_payload(symbol, side, qty, stop):
        """Market entry and its stop as ONE order (separately they trip
        Alpaca's wash-trade guard)."""
        return {"symbol": symbol, "qty": str(qty),
                "side": "buy" if side > 0 else "sell", "type": "market",
                "time_in_force": "day", "order_class": "oto",
                "stop_loss": {"stop_price": f"{stop:.2f}"}}

    def _call(self, method, url, body=None, params=None):
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(5):
            req = urllib.request.Request(url, data=data, method=method,
                                         headers={**self.headers,
                                                  "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(2 ** attempt)
                    continue
                if e.code == 404 and method == "GET":
                    return None
                raise RuntimeError(f"{method} {url}: {e.code} {e.read()[:300]!r}") from e
            except urllib.error.URLError:
                time.sleep(2 ** attempt)
        raise RuntimeError(f"{method} {url}: gave up after retries")

    # trading
    def account(self):
        return self._call("GET", self.base + "/v2/account")

    def market_close(self, day):
        """The day's closing time, "16:00" or "13:00" on a short day; None
        when the market is closed. `day` is YYYY-MM-DD."""
        rows = self._call("GET", self.base + "/v2/calendar",
                          params={"start": day, "end": day}) or []
        return next((r["close"] for r in rows if r.get("date") == day), None)

    def position(self, symbol):
        return self._call("GET", self.base + f"/v2/positions/{symbol}")

    def open_orders(self, symbol):
        """Open orders on a symbol, each with its attached legs (nested)."""
        return self._call("GET", self.base + "/v2/orders",
                          params={"status": "open", "symbols": symbol,
                                  "nested": "true"}) or []

    @staticmethod
    def working(orders):
        """Every still-working order and leg. An OTO's stop leg only shows up
        nested under its (filled) parent, and it holds the shares."""
        done = {"filled", "canceled", "expired", "rejected", "replaced"}
        out = []
        for o in orders or []:
            for x in [o] + list(o.get("legs") or []):
                if x.get("status") not in done:
                    out.append(x)
        return out

    def closed_orders(self, symbol, limit=10):
        return self._call("GET", self.base + "/v2/orders",
                          params={"status": "closed", "symbols": symbol,
                                  "limit": limit, "nested": "true"}) or []

    def order(self, order_id):
        return self._call("GET", self.base + f"/v2/orders/{order_id}",
                          params={"nested": "true"})

    def enter(self, symbol, side, qty, stop):
        return self._call("POST", self.base + "/v2/orders",
                          self.entry_payload(symbol, side, qty, stop))

    def cancel_all(self, symbol, settle=10.0):
        for o in self.working(self.open_orders(symbol)):
            try:
                self._call("DELETE", self.base + f"/v2/orders/{o['id']}")
            except RuntimeError:
                pass   # already filled or cancelled
        end = time.time() + settle
        while settle and self.working(self.open_orders(symbol)) and time.time() < end:
            time.sleep(0.5)

    def close(self, symbol):
        return self._call("DELETE", self.base + f"/v2/positions/{symbol}")

    # market data
    def bars(self, symbol, start, end, feed):
        out, token = [], None
        while True:
            q = {"timeframe": "5Min", "start": start, "end": end, "feed": feed,
                 "adjustment": "raw", "limit": 10000, "sort": "asc"}
            if token:
                q["page_token"] = token
            page = self._call("GET", DATA + f"/v2/stocks/{symbol}/bars", params=q) or {}
            out += page.get("bars") or []
            token = page.get("next_page_token")
            if not token:
                return out
