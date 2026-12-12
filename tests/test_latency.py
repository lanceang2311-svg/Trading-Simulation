"""Latency: orders reach the exchange later and fill against the book as it is then."""

from dataclasses import replace
from decimal import Decimal as D

from core import config
from core.models import OrderBook, OrderRequest, OrderStatus, Reason
from data.simulated import SimulatedMarket
from execution.engine import ExecutionEngine
from strategy.arb_trader import ArbTrader

T = 1_000_000


def venues(latency):
    return {k: replace(v, latency_ms=latency) for k, v in config.VENUES.items()}


def kraken_book(ask, t, version):
    return OrderBook("kraken", "BTC/USDT", [(ask - 10, 5)], [(ask, 5)], receive_ms=t, version=version)


def test_delayed_order_fills_against_book_at_arrival():
    e = ExecutionEngine(venues=venues(500))
    e.deposit("p", "kraken", "USDT", "10000")
    e.on_market_event(kraken_book(100, T, 1))
    req = OrderRequest("kraken", "BTC/USDT", "BUY", "MARKET", D("1"), portfolio_id="p", client_order_id="o1")
    e.send_order(req)
    assert e.find_order("p", "o1") is None and e.in_flight() == 1     # still travelling
    e.on_market_event(kraken_book(105, T + 300, 2))                    # market moves before arrival
    assert e.find_order("p", "o1") is None
    e.on_market_event(kraken_book(110, T + 700, 3))                    # arrives at T+500, before this update
    o = e.find_order("p", "o1")
    assert o.status is OrderStatus.FILLED and o.avg_price == 105      # the book at arrival, not at sending
    assert e.fills[-1].arrival_best_price == 105


def test_delayed_order_rejected_if_book_stale_on_arrival():
    e = ExecutionEngine(venues=venues(6_000))
    e.deposit("p", "kraken", "USDT", "10000")
    e.on_market_event(kraken_book(100, T, 1))
    e.send_order(OrderRequest("kraken", "BTC/USDT", "BUY", "MARKET", D("1"), portfolio_id="p", client_order_id="o1"))
    e.advance_to(T + 6_000)
    o = e.find_order("p", "o1")
    assert o.status is OrderStatus.REJECTED and o.reason is Reason.MARKET_DATA_UNAVAILABLE


def test_trader_waits_for_delayed_legs_and_measures_cost_of_delay():
    e = ExecutionEngine(venues=venues(500))
    for v in ("kraken", "coinbase"):
        e.deposit("arb", v, "USDT", "100000")
        e.deposit("arb", v, "BTC", "1")
    books = [OrderBook("kraken", "BTC/USDT", [(99000, 1)], [(100000, 1)], receive_ms=T, version=1),
             OrderBook("coinbase", "BTC/USDT", [(101000, 1)], [(101500, 1)], receive_ms=T, version=1)]
    for b in books:
        e.on_market_event(b)
    trader = ArbTrader(e)
    assert trader.on_books(books) is None and trader.busy             # legs in flight
    # the gap narrows before our orders arrive
    moved = [OrderBook("kraken", "BTC/USDT", [(99500, 1)], [(100400, 1)], receive_ms=T + 200, version=2),
             OrderBook("coinbase", "BTC/USDT", [(100700, 1)], [(101200, 1)], receive_ms=T + 200, version=2)]
    for b in moved:
        e.on_market_event(b)
    assert trader.on_books(moved) is None                              # still waiting; no second trade
    e.advance_to(T + 600)
    done = trader.poll()
    assert len(done) == 1 and not trader.busy
    rec = done[0]
    assert rec.buy_filled == rec.sell_filled == D("0.25")
    assert rec.latency_cost > 0 and rec.realised < rec.expected_net    # the delay cost money


def test_zero_latency_expected_equals_realised():
    e = ExecutionEngine()
    for v in ("kraken", "coinbase"):
        e.deposit("arb", v, "USDT", "100000")
        e.deposit("arb", v, "BTC", "1")
    books = [OrderBook("kraken", "BTC/USDT", [(99000, 1)], [(100000, 0.1), (100050, 2)], receive_ms=T, version=1),
             OrderBook("coinbase", "BTC/USDT", [(101000, 2)], [(101500, 1)], receive_ms=T, version=1)]
    for b in books:
        e.on_market_event(b)
    rec = ArbTrader(e).on_books(books)
    assert rec.expected_net == rec.realised and rec.latency_cost == 0


def test_market_step_length_and_competition():
    m = SimulatedMarket(seed=1, step_ms=100)
    assert len(list(m.run(1))) == 10                                   # 1 second of 100 ms steps

    def peak_gap(competition):
        m = SimulatedMarket(seed=1, step_ms=100, jump_prob_per_sec=0, competition=competition)
        for _ in range(20):
            m.step()
        m.fair *= 0.985
        gaps = []
        for _ in range(30):
            mids = [float(e.mid) for e in m.step() if isinstance(e, OrderBook)]
            gaps.append((max(mids) - min(mids)) / min(mids))
        return max(gaps)

    assert peak_gap(0.9999) < peak_gap(0.0) / 3                       # competitors close gaps
