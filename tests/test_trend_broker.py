import pytest

from trend.broker import Broker, PaperOnlyError


def test_refuses_anything_but_the_paper_endpoint():
    with pytest.raises(PaperOnlyError):
        Broker("k", "s", base="https://api.alpaca.markets")


def test_long_entry_is_one_oto_order_with_the_stop_below():
    assert Broker.entry_payload("QQQ", 1, 7, 598.456) == {
        "symbol": "QQQ", "qty": "7", "side": "buy", "type": "market",
        "time_in_force": "day", "order_class": "oto",
        "stop_loss": {"stop_price": "598.46"}}


def test_short_entry_sells_with_the_stop_above():
    p = Broker.entry_payload("QQQ", -1, 3, 601.0)
    assert p["side"] == "sell"
    assert p["stop_loss"] == {"stop_price": "601.00"}
