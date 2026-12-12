from decimal import Decimal as D

import pytest

from core.models import OrderBook, OrderRequest, OrderType, Side, ValidationError
from strategy.arbitrage import evaluate_pair, find_opportunities

T = 1_000_000
ZERO = D(0)
NOFEES = {"kraken": ZERO, "coinbase": ZERO, "binance": ZERO}


def book(venue, bids, asks, received=T, valid=True):
    return OrderBook(venue, "BTC/USDT", bids=bids, asks=asks, receive_ms=received, valid=valid)


def test_simple_arb_no_fees():
    opp = evaluate_pair(book("kraken", [(99, 1)], [(100, 1)]), book("coinbase", [(101, 1)], [(102, 1)]), ZERO, ZERO)
    assert opp.quantity == 1 and opp.net_profit == 1


def test_fees_can_kill_the_arb():
    buy = book("kraken", [(99, 1)], [(100, 1)])
    sell = book("coinbase", [("100.1", 1)], [(102, 1)])
    assert evaluate_pair(buy, sell, D("0.001"), D("0.001")) is None


def test_walks_the_book_and_stops_when_unprofitable():
    buy = book("kraken", [(90, 1)], [(100, 1), (101, 1), (103, 5)])
    sell = book("coinbase", [(102, "1.5"), ("101.5", 5)], [(110, 1)])
    opp = evaluate_pair(buy, sell, ZERO, ZERO)
    assert opp.quantity == 2
    assert opp.avg_buy_price == D("100.5")
    assert opp.net_profit == D("2.75")      # exact with Decimal


def test_max_quantity_caps_size():
    opp = evaluate_pair(book("kraken", [(99, 1)], [(100, 10)]), book("coinbase", [(101, 10)], [(102, 1)]),
                        ZERO, ZERO, max_quantity=D(3))
    assert opp.quantity == 3


def test_find_skips_stale_crossed_and_invalid_books():
    fresh = book("kraken", [(99, 1)], [(100, 1)])
    stale = book("coinbase", [(105, 1)], [(106, 1)], received=T - 60_000)
    crossed = book("binance", [(107, 1)], [(104, 1)])
    assert find_opportunities([fresh, stale, crossed], fees=NOFEES, at_ms=T, min_bps=ZERO) == []
    invalid = book("coinbase", [(105, 1)], [(106, 1)], valid=False)
    assert find_opportunities([fresh, invalid], fees=NOFEES, at_ms=T, min_bps=ZERO) == []


def test_find_checks_both_directions_and_sorts():
    a = book("kraken", [(99, 1)], [(100, 1)])
    b = book("coinbase", [(103, 1)], [(104, 1)])
    c = book("binance", [(101, 1)], [(102, 1)])
    opps = find_opportunities([a, b, c], fees=NOFEES, at_ms=T, min_bps=ZERO)
    assert (opps[0].buy_exchange, opps[0].sell_exchange) == ("kraken", "coinbase")
    assert all(o.net_profit > 0 for o in opps)


def test_opportunity_turns_into_two_market_orders():
    opp = evaluate_pair(book("kraken", [(99, 1)], [(100, 1)]), book("coinbase", [(101, 1)], [(102, 1)]), ZERO, ZERO)
    b, s = opp.to_orders(D("0.5"), "p1")
    assert (b.exchange, b.side, s.exchange, s.side) == ("kraken", Side.BUY, "coinbase", Side.SELL)
    assert b.order_type is OrderType.MARKET and b.quantity == D("0.5") and b.client_order_id != s.client_order_id


def test_order_request_validation():
    with pytest.raises(ValidationError):
        OrderRequest("kraken", "BTC/USDT", "BUY", "LIMIT", D(1))
    with pytest.raises(ValueError):
        OrderRequest("kraken", "BTC/USDT", "HOLD", "MARKET", D(1))
    with pytest.raises(ValidationError):
        OrderRequest("kraken", "BTC/USDT", "BUY", "MARKET", D(0))


def test_orderbook_sorts_levels_and_uses_decimal():
    b = book("kraken", [(98, 1), (99, 1)], [(101, 1), (100, 1)])
    assert b.best_bid == 99 and b.best_ask == 100 and b.mid == D("99.5")
    assert isinstance(b.best_bid, D)
