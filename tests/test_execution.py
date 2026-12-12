from decimal import Decimal as D

import pytest

from core.config import VenueConfig
from core.models import (
    CancelOutcome, EventType, IdConflictError, OrderBook, OrderRequest, OrderStatus, Reason, Side, Trade,
    ValidationError,
)
from execution.engine import ExecutionEngine

T = 1_000_000
VENUES = {"kraken": VenueConfig(D("0.001"), D("0.0005"), D("0.01"), D("0.001"), D("0.001"), 5_000)}
PAIR = "BTC/USDT"


def engine_with(asks=((99, 1), (101, 5)), bids=((98, 2), (97, 5)), usdt="300", btc="0", version=1):
    e = ExecutionEngine(venues=VENUES)
    e.on_market_event(OrderBook("kraken", PAIR, bids=list(bids), asks=list(asks), receive_ms=T, version=version))
    if D(usdt):
        e.deposit("p1", "kraken", "USDT", usdt)
    if D(btc):
        e.deposit("p1", "kraken", "BTC", btc)
    return e


def req(side, otype, qty, price=None, coid=None, pid="p1"):
    kw = {"client_order_id": coid} if coid else {}
    return OrderRequest("kraken", PAIR, side, otype, D(str(qty)), D(str(price)) if price else None, pid, **kw)


def bal(e, asset):
    b = e.get_portfolio("p1").balances[("kraken", asset)]
    return b.available, b.reserved


def test_wills_worked_example():
    """Will's contract, section 3: 300 USDT, 0.1% fee, limit buy 2 @ 100, 1 fills at 99, cancel rest."""
    e = engine_with()
    o = e.submit_order(req("BUY", "LIMIT", 2, 100))
    assert o.status is OrderStatus.PARTIALLY_FILLED and o.filled_qty == 1 and o.avg_price == 99
    assert bal(e, "USDT") == (D("100.801"), D("100.100"))
    assert bal(e, "BTC") == (D("1"), D("0"))
    c = e.cancel_order("p1", o.order_id, "c1")
    assert c.result is CancelOutcome.CANCELLED and c.cancelled_qty == 1
    assert bal(e, "USDT") == (D("200.901"), D("0"))
    final = e.get_order("p1", o.order_id)
    assert final.status is OrderStatus.CANCELLED and final.filled_qty == 1 and final.remaining_qty == 0


def test_market_buy_walks_the_book_with_vwap_and_fees():
    e = engine_with(asks=((100, 0.5), (101, 1)), usdt="1000")
    o = e.submit_order(req("BUY", "MARKET", 1))
    assert o.status is OrderStatus.FILLED
    assert o.avg_price == D("100.5")                      # (0.5*100 + 0.5*101) / 1
    fills = [f for f in e.fills if f.order_id == o.order_id]
    assert [f.price for f in fills] == [100, 101]
    assert all(f.arrival_best_price == 100 and not f.is_maker for f in fills)
    assert bal(e, "USDT")[0] == D("1000") - D("100.5") * D("1.001")


def test_market_order_out_of_liquidity_keeps_fills_and_cancels_rest():
    e = engine_with(asks=((100, 0.5),), usdt="1000")
    o = e.submit_order(req("BUY", "MARKET", 2))
    assert o.status is OrderStatus.CANCELLED and o.reason is Reason.INSUFFICIENT_LIQUIDITY
    assert o.filled_qty == D("0.5") and o.remaining_qty == 0


def test_rejects_stale_invalid_or_missing_books():
    e = engine_with(usdt="1000")
    e.on_market_event(Trade("kraken", PAIR, "t0", D("99"), D("0.1"), T + 10_000))  # time moves on 10s
    o = e.submit_order(req("BUY", "MARKET", 0.1))
    assert o.status is OrderStatus.REJECTED and o.reason is Reason.MARKET_DATA_UNAVAILABLE

    e2 = ExecutionEngine(venues=VENUES)
    e2.on_market_event(OrderBook("kraken", PAIR, [(98, 1)], [(99, 1)], receive_ms=T, valid=False))
    assert e2.submit_order(req("BUY", "MARKET", 0.1)).reason is Reason.MARKET_DATA_UNAVAILABLE
    assert ExecutionEngine(venues=VENUES).submit_order(req("BUY", "MARKET", 0.1)).reason is Reason.MARKET_DATA_UNAVAILABLE


def test_insufficient_balance_rejected_before_anything_changes():
    e = engine_with(usdt="50")
    o = e.submit_order(req("BUY", "MARKET", 1))
    assert o.status is OrderStatus.REJECTED and o.reason is Reason.INSUFFICIENT_BALANCE
    assert bal(e, "USDT") == (D("50"), D("0"))
    assert e.fills == []


def test_precision_and_min_size_rules():
    e = engine_with(usdt="1000")
    assert e.submit_order(req("BUY", "LIMIT", 1, "100.001")).reason is Reason.INVALID_PRECISION
    assert e.submit_order(req("BUY", "MARKET", "0.0001")).reason is Reason.INVALID_PRECISION
    with pytest.raises(ValidationError):
        req("BUY", "LIMIT", 1)  # limit with no price


def test_client_order_id_is_idempotent_and_conflicts_detected():
    e = engine_with(usdt="1000")
    a = e.submit_order(req("BUY", "MARKET", 0.5, coid="x1"))
    b = e.submit_order(req("BUY", "MARKET", 0.5, coid="x1"))
    assert a.order_id == b.order_id and len(e.fills) == 1
    with pytest.raises(IdConflictError):
        e.submit_order(req("BUY", "MARKET", 0.7, coid="x1"))


def test_simulated_orders_share_book_depth():
    e = engine_with(asks=((100, 1), (105, 5)), usdt="10000")
    e.submit_order(req("BUY", "MARKET", 1))
    o2 = e.submit_order(req("BUY", "MARKET", 1))
    assert o2.avg_price == 105          # the 100 level was already used by the first order


def test_cancel_outcomes():
    e = engine_with(usdt="1000")
    o = e.submit_order(req("BUY", "MARKET", 0.5))
    assert e.cancel_order("p1", o.order_id, "c1").result is CancelOutcome.ALREADY_TERMINAL
    assert e.cancel_order("p1", "nope", "c2").result is CancelOutcome.ORDER_NOT_FOUND
    assert e.cancel_order("p2", o.order_id, "c3").result is CancelOutcome.ORDER_NOT_FOUND  # other portfolio
    first = e.cancel_order("p1", "nope", "c2")
    assert first is e.cancel_order("p1", "nope", "c2")   # duplicate returns original


def test_resting_limit_fills_only_from_trades_after_queue_ahead():
    e = engine_with(asks=((101, 1),), bids=((99, 2),), usdt="1000")
    o = e.submit_order(req("BUY", "LIMIT", 1, 99))       # rests behind 2 displayed at 99
    assert o.status is OrderStatus.OPEN and bal(e, "USDT")[1] == D("99") * D("1.001")
    e.on_market_event(OrderBook("kraken", PAIR, [(99, 2)], [(99.5, 1)], receive_ms=T + 1, version=2))
    assert e.get_order("p1", o.order_id).filled_qty == 0      # a book touch alone never fills
    e.on_market_event(Trade("kraken", PAIR, "t1", D("99"), D("1.5"), T + 2, Side.SELL))
    assert e.get_order("p1", o.order_id).filled_qty == 0      # still 0.5 ahead of us
    e.on_market_event(Trade("kraken", PAIR, "t1", D("99"), D("5"), T + 3, Side.SELL))
    assert e.get_order("p1", o.order_id).filled_qty == 0      # duplicate trade id ignored
    e.on_market_event(Trade("kraken", PAIR, "t2", D("99"), D("1"), T + 4, Side.SELL))
    got = e.get_order("p1", o.order_id)
    assert got.filled_qty == D("0.5") and got.status is OrderStatus.PARTIALLY_FILLED
    e.on_market_event(Trade("kraken", PAIR, "t3", D("98"), D("3"), T + 5, Side.SELL))  # trades through
    got = e.get_order("p1", o.order_id)
    assert got.status is OrderStatus.FILLED and got.avg_price == 99
    maker = [f for f in e.fills if f.order_id == o.order_id]
    assert all(f.is_maker and f.price == 99 for f in maker)
    # maker fee 0.05% < allowance 0.1%: excess fee allowance released, nothing left reserved
    assert bal(e, "USDT") == (D("1000") - D("99") * D("1.0005"), D("0"))
    assert bal(e, "BTC") == (D("1"), D("0"))


def test_unknown_aggressor_trades_do_not_fill():
    e = engine_with(asks=((101, 1),), bids=((99, 0),), usdt="1000")
    o = e.submit_order(req("BUY", "LIMIT", 1, 99))
    e.on_market_event(Trade("kraken", PAIR, "t1", D("98"), D("5"), T + 1, None))
    assert e.get_order("p1", o.order_id).filled_qty == 0


def test_limit_sell_reserves_base_and_events_are_ordered():
    e = engine_with(bids=((100, 1),), asks=((102, 1),), usdt="0", btc="2")
    o = e.submit_order(req("SELL", "LIMIT", 1.5, 100))
    assert o.filled_qty == 1 and o.status is OrderStatus.PARTIALLY_FILLED
    assert bal(e, "BTC") == (D("0.5"), D("0.5"))
    assert bal(e, "USDT")[0] == D("100") * D("0.999")
    seqs = [ev.sequence for ev in e.events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    types = [ev.type for ev in e.events_after(0, "p1")]
    assert EventType.ORDER_ACCEPTED in types and EventType.FILL in types
    assert e.events_after(seqs[-1]) == []
