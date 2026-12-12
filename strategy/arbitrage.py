"""
Cross-exchange arbitrage detector. Owner: Lance.

Idea in one line: buy on the venue where the coin is cheapest, sell on the
venue where it is dearest, but only if it is still profitable AFTER fees and
after walking down each order book (big orders get worse prices).

How the detector works
----------------------
For every pair of venues (A = where we buy, B = where we sell):

1. Start at A's best ask (cheapest seller) and B's best bid (highest buyer).
2. Profit per coin at this level = bid_B * (1 - fee_B) - ask_A * (1 + fee_A).
3. If that is positive, trade as much as both levels allow, then move to the
   next level on whichever side ran out.
4. Stop as soon as the next coin would lose money, or we hit max_quantity.

The result is the largest size that is still profitable, with VWAP prices,
fees and net profit. Run this file to see a worked example:

    python -m strategy.arbitrage
"""

from __future__ import annotations

from itertools import permutations
from typing import Dict, Iterable, List, Optional

from core import config
from core.models import ArbOpportunity, OrderBook, now_ms


def evaluate_pair(
    buy_book: OrderBook,
    sell_book: OrderBook,
    buy_fee: float,
    sell_fee: float,
    max_quantity: Optional[float] = None,
) -> Optional[ArbOpportunity]:
    """Check one direction: buy on buy_book's venue, sell on sell_book's venue.

    Returns an ArbOpportunity if any size is profitable after fees, else None.
    max_quantity caps the size (e.g. limited by our balances).
    """
    if buy_book.symbol != sell_book.symbol:
        raise ValueError("both books must be for the same symbol")

    asks = [list(lvl) for lvl in buy_book.asks]   # we BUY from sellers
    bids = [list(lvl) for lvl in sell_book.bids]  # we SELL to buyers
    i = j = 0
    qty = cost = proceeds = 0.0  # cost and proceeds are before fees

    while i < len(asks) and j < len(bids):
        ask_px, ask_qty = asks[i]
        bid_px, bid_qty = bids[j]

        profit_per_coin = bid_px * (1 - sell_fee) - ask_px * (1 + buy_fee)
        if profit_per_coin <= 0:
            break  # the next coin would lose money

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
        if asks[i][1] <= 1e-12:
            i += 1
        if bids[j][1] <= 1e-12:
            j += 1

    if qty <= 0:
        return None

    fees = cost * buy_fee + proceeds * sell_fee
    gross = proceeds - cost
    net = gross - fees
    money_spent = cost * (1 + buy_fee)
    return ArbOpportunity(
        symbol=buy_book.symbol,
        buy_venue=buy_book.venue,
        sell_venue=sell_book.venue,
        quantity=qty,
        avg_buy_price=cost / qty,
        avg_sell_price=proceeds / qty,
        gross_profit=gross,
        fees=fees,
        net_profit=net,
        net_bps=net / money_spent * 10_000,
    )


def find_opportunities(
    books: Iterable[OrderBook],
    fees: Optional[Dict[str, float]] = None,
    max_quantity: Optional[float] = None,
    max_age_ms: int = config.MAX_BOOK_AGE_MS,
    min_bps: float = config.MIN_ARB_BPS,
    at_ms: Optional[int] = None,
) -> List[ArbOpportunity]:
    """Check every venue pair for every symbol. Best opportunities first.

    Skips books that are stale (older than max_age_ms) or crossed (bad data).

    Careful: opportunities can share the same liquidity (two of them may both
    plan to sell into Coinbase's best bid). Act on the best one, then re-run on
    fresh books rather than executing the whole list.
    """
    fees = fees if fees is not None else config.TAKER_FEES
    at_ms = at_ms if at_ms is not None else now_ms()

    usable = [b for b in books if b.age_ms(at_ms) <= max_age_ms and not b.is_crossed()]
    by_symbol: Dict[str, List[OrderBook]] = {}
    for book in usable:
        by_symbol.setdefault(book.symbol, []).append(book)

    found: List[ArbOpportunity] = []
    for symbol_books in by_symbol.values():
        for buy_book, sell_book in permutations(symbol_books, 2):
            opp = evaluate_pair(
                buy_book,
                sell_book,
                buy_fee=fees[buy_book.venue],
                sell_fee=fees[sell_book.venue],
                max_quantity=max_quantity,
            )
            if opp is not None and opp.net_bps >= min_bps:
                found.append(opp)

    return sorted(found, key=lambda o: o.net_profit, reverse=True)


def describe(opp: ArbOpportunity) -> str:
    """One readable line for logs and the dashboard."""
    return (
        f"{opp.symbol}: buy {opp.quantity:.4f} on {opp.buy_venue} @ {opp.avg_buy_price:,.2f}, "
        f"sell on {opp.sell_venue} @ {opp.avg_sell_price:,.2f} | "
        f"gross {opp.gross_profit:,.2f}, fees {opp.fees:,.2f}, "
        f"net {opp.net_profit:,.2f} USDT ({opp.net_bps:.1f} bps)"
    )


def sample_books() -> List[OrderBook]:
    """Illustrative BTC/USDT books (made-up numbers, not live quotes)."""
    t = now_ms()
    return [
        OrderBook("binance", "BTC/USDT", t, bids=[(90150, 1.2), (90140, 2.0)], asks=[(90160, 0.9), (90170, 2.5)]),
        OrderBook("coinbase", "BTC/USDT", t, bids=[(90180, 0.4), (90170, 1.0)], asks=[(90190, 0.8), (90200, 1.5)]),
        OrderBook("kraken", "BTC/USDT", t, bids=[(90140, 0.7), (90130, 1.1)], asks=[(90155, 0.3), (90165, 0.6)]),
    ]


if __name__ == "__main__":
    books = sample_books()
    for b in books:
        print(f"{b.venue:9s} bid {b.best_bid:,.0f}  ask {b.best_ask:,.0f}")

    print("\nWith zero fees (what a naive screen would show):")
    for opp in find_opportunities(books, fees={v: 0.0 for v in config.VENUES}, min_bps=0):
        print("  " + describe(opp))

    print(f"\nWith taker fees from core/config.py {config.TAKER_FEES}:")
    real = find_opportunities(books, min_bps=0)
    if real:
        for opp in real:
            print("  " + describe(opp))
    else:
        print("  No profitable opportunity: the spread is smaller than the fees.")
