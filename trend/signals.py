"""The strategy's rules as pure functions over 5-minute bars.

A bar is (open, high, low, close). Indicator functions take the index of the
bar being judged (`end`) and only look backwards from it.
"""
import statistics as st

SMA_N = 16          # trend average
BREAK_N = 8         # close must clear the highs of the previous 8 candles
ER_N = 20           # efficiency-ratio window
ER_MIN = 0.40
ATR_N = 14
NOISE_DAYS = 14     # sessions in the noise-band average
STOP_ATR = 2.0
TRAIL_ATR = 3.5
FIRST_SIGNAL = "09:35"   # the bar that closes at 09:40
LAST_SIGNAL = "14:55"    # the bar that closes at 15:00
FLAT_AT = "15:55"        # positions close at this bar's open


def sma(closes, n, end):
    return st.fmean(closes[end - n + 1:end + 1])


def efficiency_ratio(closes, n, end):
    path = sum(abs(closes[i] - closes[i - 1]) for i in range(end - n + 1, end + 1))
    return abs(closes[end] - closes[end - n]) / path if path else 0.0


def atr(bars, n, end):
    trs = []
    for i in range(end - n + 1, end + 1):
        _, h, l, _ = bars[i]
        pc = bars[i - 1][3]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return st.fmean(trs)


def noise_sigma(prior_sessions, key, lookback=NOISE_DAYS):
    """Mean |close at `key` / session open - 1| over the last `lookback` sessions."""
    moves = [abs(d[key][3] / d["09:30"][0] - 1)
             for d in prior_sessions[-lookback:] if key in d and "09:30" in d]
    return st.fmean(moves) if len(moves) >= lookback else None


def bands(today_open, prev_close, sigma):
    return (max(today_open, prev_close) * (1 + sigma),
            min(today_open, prev_close) * (1 - sigma))


def warmup():
    return max(ER_N, SMA_N, BREAK_N, ATR_N)


def signal(bars, end, upper, lower):
    """+1 long, -1 short, 0 nothing, judged at the close of bars[end]."""
    if end < warmup():
        return 0
    closes = [b[3] for b in bars[end - warmup():end + 1]]
    j = len(closes) - 1
    c = closes[j]
    now, before = sma(closes, SMA_N, j), sma(closes, SMA_N, j - 1)
    prior = bars[end - BREAK_N:end]
    if efficiency_ratio(closes, ER_N, j) <= ER_MIN:
        return 0
    if c > now > before and c > max(b[1] for b in prior) and c > upper:
        return 1
    if c < now < before and c < min(b[2] for b in prior) and c < lower:
        return -1
    return 0


def in_entry_window(key):
    return FIRST_SIGNAL <= key <= LAST_SIGNAL
