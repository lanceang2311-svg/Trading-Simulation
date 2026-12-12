"""
Cross-exchange arbitrage detector. Owner: Lance.

Idea in one line: buy where the coin is cheapest, sell where it is dearest, but only
if it is still profitable AFTER taker fees and after walking down each order book.

For every pair of exchanges (A = where we buy, B = where we sell):
1. Start at A's best ask and B's best bid.
2. Profit per coin at this level = bid_B * (1 - fee_B) - ask_A * (1 + fee_A).
3. If positive, trade as much as both levels allow, then move to the next level
   on whichever side ran out.
4. Stop when the next coin would lose money, or at max_quantity.

    python -m strategy.arbitrage      # worked example on sample books
"""

from __future__ import annotations

from decimal import Decimal
from itertools import permutations
from typing import Dict, Iterable, List, Optional

from core import config
from core.models import ZERO, ArbOpportunity, OrderBook, now_ms


def evaluate_pair(buy_book: OrderBook, sell_book: OrderBook, buy_fee: Decimal, sell_fee: Decimal,
                  max_quantity: Optional[Decimal] = None) -> Optional[ArbOpportunity]:
    """Buy on buy_book's exchange, sell on sell_book's. None if nothing is profitable."""
    if buy_book.trading_pair != sell_book.trading_pair:
        raise ValueError("both books must be for the same trading pair")

    asks = [[p, q] for p, q in buy_book.asks]
    bids = [[p, q] for p, q in sell_book.bids]
    i = j = 0
    qty = cost = proceeds = ZERO

    while i < len(asks) and j < len(bids):
        ask_px, ask_qty = asks[i]
        bid_px, bid_qty = bids[j]
        if bid_px * (1 - sell_fee) - ask_px * (1 + buy_fee) <= 0:
            break
        step = min(ask_qty, bid_qty)
        if max_quantity is not None:
            step = min(step, max_quantity - qty)
        if step <= 0:
            break
        qty += step
        cost += step * ask_px
        proceeds += step * bid_px
        asks[i][1] -= step
        bids[j][1] -= step
        if asks[i][1] <= 0:
            i += 1
        if bids[j][1] <= 0:
            j += 1

    if qty <= 0:
        return None
    fees = cost * buy_fee + proceeds * sell_fee
    gross = proceeds - cost
    net = gross - fees
    return ArbOpportunity(
        trading_pair=buy_book.trading_pair, buy_exchange=buy_book.exchange, sell_exchange=sell_book.exchange,
        quantity=qty, avg_buy_price=cost / qty, avg_sell_price=proceeds / qty, gross_profit=gross,
        fees=fees, net_profit=net, net_bps=net / (cost * (1 + buy_fee)) * 10_000,
        time_ms=max(buy_book.receive_ms, sell_book.receive_ms),
    )


def find_opportunities(books: Iterable[OrderBook], fees: Optional[Dict[str, Decimal]] = None,
                       max_quantity: Optional[Decimal] = None, min_bps: Decimal = config.MIN_ARB_BPS,
                       at_ms: Optional[int] = None) -> List[ArbOpportunity]:
    """Check every exchange pair for every trading pair. Best first.

    Skips books that are invalid, crossed, or older than the venue's max_book_age_ms.
    Opportunities can share liquidity: act on the best, then re-check fresh books.
    """
    fees = fees if fees is not None else config.taker_fees()
    books = list(books)
    if at_ms is None:
        at_ms = max((b.receive_ms for b in books), default=now_ms())

    def usable(b: OrderBook) -> bool:
        max_age = config.VENUES[b.exchange].max_book_age_ms if b.exchange in config.VENUES else 5_000
        return b.valid and not b.is_crossed() and b.age_ms(at_ms) <= max_age and b.bids and b.asks

    by_pair: Dict[str, List[OrderBook]] = {}
    for b in books:
        if usable(b):
            by_pair.setdefault(b.trading_pair, []).append(b)

    found = []
    for pair_books in by_pair.values():
        for buy_book, sell_book in permutations(pair_books, 2):
            opp = evaluate_pair(buy_book, sell_book, fees[buy_book.exchange], fees[sell_book.exchange], max_quantity)
            if opp is not None and opp.net_bps >= min_bps:
                found.append(opp)
    return sorted(found, key=lambda o: o.net_profit, reverse=True)


def describe(opp: ArbOpportunity) -> str:
    return (f"{opp.trading_pair}: buy {opp.quantity:.5f} on {opp.buy_exchange} @ {opp.avg_buy_price:,.2f}, "
            f"sell on {opp.sell_exchange} @ {opp.avg_sell_price:,.2f} | gross {opp.gross_profit:,.2f}, "
            f"fees {opp.fees:,.2f}, net {opp.net_profit:,.2f} USDT ({opp.net_bps:.1f} bps)")


def sample_books() -> List[OrderBook]:
    """Illustrative BTC/USDT books (made-up numbers, not live quotes)."""
    t = now_ms()
    return [
        OrderBook("binance", "BTC/USDT", bids=[(90150, 1.2), (90140, 2.0)], asks=[(90160, 0.9), (90170, 2.5)], receive_ms=t),
        OrderBook("coinbase", "BTC/USDT", bids=[(90180, 0.4), (90170, 1.0)], asks=[(90190, 0.8), (90200, 1.5)], receive_ms=t),
        OrderBook("kraken", "BTC/USDT", bids=[(90140, 0.7), (90130, 1.1)], asks=[(90155, 0.3), (90165, 0.6)], receive_ms=t),
    ]


if __name__ == "__main__":
    books = sample_books()
    for b in books:
        print(f"{b.exchange:9s} bid {b.best_bid:,.0f}  ask {b.best_ask:,.0f}")
    print("\nWith zero fees (what a naive screen would show):")
    for opp in find_opportunities(books, fees={v: ZERO for v in config.VENUES}, min_bps=ZERO):
        print("  " + describe(opp))
    print(f"\nWith taker fees from core/config.py {config.taker_fees()}:")
    real = find_opportunities(books, min_bps=ZERO)
    for opp in real:
        print("  " + describe(opp))
    if not real:
        print("  No profitable opportunity: the spread is smaller than the fees.")
