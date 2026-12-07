"""The Algovibes Nasdaq trend rules, checked on hand-built bars."""
import pytest

from trend import signals as s


def flat(price, n):
    return [(price, price, price, price)] * n


def test_sma_is_the_plain_mean_of_the_last_n_closes():
    closes = [1, 2, 3, 4, 5]
    assert s.sma(closes, 3, end=4) == pytest.approx(4.0)
    assert s.sma(closes, 3, end=3) == pytest.approx(3.0)


def test_efficiency_ratio_is_net_move_over_path():
    straight = [1, 2, 3, 4, 5]
    assert s.efficiency_ratio(straight, 4, end=4) == pytest.approx(1.0)
    choppy = [1, 2, 1, 2, 1]
    assert s.efficiency_ratio(choppy, 4, end=4) == pytest.approx(0.0)
    assert s.efficiency_ratio([1, 1, 1, 1, 1], 4, end=4) == 0.0


def test_atr_uses_the_true_range_with_the_previous_close():
    bars = [(10, 10, 10, 10), (12, 12, 11, 11.5), (11, 11.6, 11.0, 11.2)]
    # true ranges: max(12-11, |12-10|, |11-10|) = 2 ; max(0.6, 0.1, 0.5) = 0.6
    assert s.atr(bars, 2, end=2) == pytest.approx(1.3)


def test_noise_sigma_averages_the_move_from_the_open_at_that_time():
    def day(open_, close_at_1000):
        return {"09:30": (open_, open_, open_, open_),
                "10:00": (0, 0, 0, close_at_1000)}
    days = [day(100, 101), day(100, 98), day(100, 100)]
    assert s.noise_sigma(days, "10:00", lookback=3) == pytest.approx(0.01)


def test_noise_sigma_needs_the_full_lookback():
    days = [{"09:30": (1, 1, 1, 1), "10:00": (1, 1, 1, 1)}] * 13
    assert s.noise_sigma(days, "10:00", lookback=14) is None


def test_bands_use_the_wider_of_open_and_previous_close():
    upper, lower = s.bands(today_open=100, prev_close=102, sigma=0.01)
    assert upper == pytest.approx(103.02)
    assert lower == pytest.approx(99.0)


def rising_bars():
    """Steady climb: rising SMA, clean breakout, ER of 1."""
    return [(p, p + 0.5, p - 0.5, p) for p in range(100, 125)]


def test_a_clean_up_trend_above_the_band_is_a_long():
    bars = rising_bars()
    assert s.signal(bars, len(bars) - 1, upper=110, lower=90) == 1


def test_inside_the_noise_band_is_no_trade():
    bars = rising_bars()
    assert s.signal(bars, len(bars) - 1, upper=200, lower=90) == 0


def test_a_close_that_does_not_clear_the_last_8_highs_is_no_trade():
    bars = rising_bars()
    o, h, l, c = bars[-1]
    bars[-1] = (o, h, l, bars[-2][2] + 0.6)   # below the prior bar's high
    assert s.signal(bars, len(bars) - 1, upper=0, lower=-1) == 0


def test_a_choppy_climb_fails_the_efficiency_filter():
    bars = []
    p = 100.0
    for i in range(31):          # ends on an up bar that breaks out
        p += 3 if i % 2 == 0 else -2.8
        bars.append((p, p + 0.1, p - 0.1, p))
    assert s.signal(bars, len(bars) - 1, upper=0, lower=-1) == 0


def test_a_down_trend_below_the_band_is_a_short():
    bars = [(p, p + 0.5, p - 0.5, p) for p in range(150, 125, -1)]
    assert s.signal(bars, len(bars) - 1, upper=200, lower=140) == -1


def test_too_little_history_is_no_trade():
    bars = rising_bars()[:15]
    assert s.signal(bars, len(bars) - 1, upper=0, lower=-1) == 0


@pytest.mark.parametrize("key,ok", [("09:30", False), ("09:35", True),
                                    ("14:55", True), ("15:00", False)])
def test_signal_bars_close_between_0940_and_1500(key, ok):
    assert s.in_entry_window(key) is ok
