import pytest

from app.compute import sale_value_cents, trade_cost
from app.markets import TradeError, sell_shares


def test_sale_value_matches_reverse_purchase():
    assert sale_value_cents(30, 10, "yes", 10) == int(trade_cost(20, 10, "yes", 10) * 100)
    assert sale_value_cents(30, 10, "no", 5) == int(trade_cost(30, 5, "no", 5) * 100)


@pytest.mark.parametrize("side, shares", [("yes", 0), ("no", -1), ("other", 1), ("yes", True)])
def test_sale_rejects_invalid_input(side, shares):
    with pytest.raises(ValueError):
        sale_value_cents(10, 10, side, shares)


def test_sale_rejects_more_than_market_quantity():
    with pytest.raises(ValueError):
        sale_value_cents(2, 10, "yes", 3)


def test_sell_rejects_invalid_input_before_transaction():
    with pytest.raises(TradeError):
        sell_shares(None, 1, 1, "yes", 0, 0)
