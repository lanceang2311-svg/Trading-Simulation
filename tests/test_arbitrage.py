import pytest

from core.models import Order, OrderBook
from strategy.arbitrage import evaluate_pair, find_opportunities

T = 1_000_000  # fixed timestamp so tests don't depend on the clock


def book(venue, bids, asks, received=T):
    return OrderBook(venue, "BTC/USDT", T, bids=bids, asks=asks, received_ms=received)


def test_simple_arb_no_fees():
    buy = book("kraken", bids=[(99, 1)], asks=[(100, 1)])
    sell = book("coinbase", bids=[(101, 1)], asks=[(102, 1)])
    opp = evaluate_pair(buy, sell, 0.0, 0.0)
    assert opp.quantity == pytest.approx(1)
    assert opp.net_profit == pytest.approx(1)


def test_fees_can_kill_the_arb():
    buy = book("kraken", bids=[(99, 1)], asks=[(100, 1)])
    sell = book("coinbase", bids=[(100.1, 1)], asks=[(102, 1)])
    # 0.1% fee each side costs ~0.2 per coin, more than the 0.1 spread
    assert evaluate_pair(buy, sell, 0.001, 0.001) is None


def test_walks_the_book_and_stops_when_unprofitable():
    buy = book("kraken", bids=[(90, 1)], asks=[(100, 1), (101, 1), (103, 5)])
    sell = book("coinbase", bids=[(102, 1.5), (101.5, 5)], asks=[(110, 1)])
    opp = evaluate_pair(buy, sell, 0.0, 0.0)
    # 1 @100 vs 102, 0.5 @101 vs 102, 0.5 @101 vs 101.5; then 103 > 101.5 so stop
    assert opp.quantity == pytest.approx(2.0)
    assert opp.avg_buy_price == pytest.approx(100.5)
    assert opp.net_profit == pytest.approx(2 + 0.5 + 0.25)


def test_max_quantity_caps_size():
    buy = book("kraken", bids=[(99, 1)], asks=[(100, 10)])
    sell = book("coinbase", bids=[(101, 10)], asks=[(102, 1)])
    opp = evaluate_pair(buy, sell, 0.0, 0.0, max_quantity=3)
    assert opp.quantity == pytest.approx(3)


def test_find_skips_stale_and_crossed_books():
    fresh = book("kraken", bids=[(99, 1)], asks=[(100, 1)], received=T)
    stale = book("coinbase", bids=[(105, 1)], asks=[(106, 1)], received=T - 60_000)
    crossed = book("binance", bids=[(107, 1)], asks=[(104, 1)], received=T)
    fees = {"kraken": 0.0, "coinbase": 0.0, "binance": 0.0}
    assert find_opportunities([fresh, stale, crossed], fees=fees, at_ms=T, min_bps=0) == []


def test_find_checks_both_directions_and_sorts():
    a = book("kraken", bids=[(99, 1)], asks=[(100, 1)])
    b = book("coinbase", bids=[(103, 1)], asks=[(104, 1)])
    c = book("binance", bids=[(101, 1)], asks=[(102, 1)])
    fees = {"kraken": 0.0, "coinbase": 0.0, "binance": 0.0}
    opps = find_opportunities([a, b, c], fees=fees, at_ms=T, min_bps=0)
    assert (opps[0].buy_venue, opps[0].sell_venue) == ("kraken", "coinbase")
    assert all(o.net_profit > 0 for o in opps)


def test_opportunity_turns_into_two_market_orders():
    buy = book("kraken", bids=[(99, 1)], asks=[(100, 1)])
    sell = book("coinbase", bids=[(101, 1)], asks=[(102, 1)])
    b, s = evaluate_pair(buy, sell, 0.0, 0.0).to_orders()
    assert (b.venue, b.side, s.venue, s.side) == ("kraken", "buy", "coinbase", "sell")


def test_order_validation():
    with pytest.raises(ValueError):
        Order("kraken", "BTC/USDT", "buy", "limit", 1.0)  # no limit price
    with pytest.raises(ValueError):
        Order("kraken", "BTC/USDT", "hold", "market", 1.0)


def test_orderbook_sorts_levels():
    b = book("kraken", bids=[(98, 1), (99, 1)], asks=[(101, 1), (100, 1)])
    assert b.best_bid == 99 and b.best_ask == 100 and b.mid == 99.5
