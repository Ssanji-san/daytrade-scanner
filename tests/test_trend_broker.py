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


def test_cancel_all_also_cancels_the_attached_stop_leg():
    """An OTO's stop leg is not a top-level open order: missing it left the
    shares held and the 15:55 close refused (2026-12-17)."""
    b = Broker("k", "s")
    deleted, listing = [], [[{"id": "parent", "status": "filled",
                              "legs": [{"id": "leg", "status": "new"}]}], []]

    def call(method, url, body=None, params=None):
        if method == "GET":
            assert params.get("nested") == "true"
            return listing.pop(0) if listing else []
        deleted.append(url.rsplit("/", 1)[-1])
    b._call = call
    b.cancel_all("QQQ", settle=0)
    assert "leg" in deleted


def calendar(answer):
    b = Broker("k", "s")
    b._call = lambda method, url, body=None, params=None: answer
    return b


def test_a_short_day_reports_its_early_close():
    b = calendar([{"date": "2027-11-26", "open": "09:30", "close": "13:00"}])
    assert b.market_close("2027-11-26") == "13:00"


@pytest.mark.parametrize("answer", [[], None, [{"date": "2026-12-28", "close": "16:00"}]])
def test_a_holiday_has_no_close(answer):
    assert calendar(answer).market_close("2026-12-25") is None
