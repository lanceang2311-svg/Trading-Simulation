"""
Starter market-data feed. Owners: Kirsten + Matthew.

This is a minimal starting point to build on: it fetches one order-book
snapshot per exchange through CCXT's public REST API (no API keys needed)
and converts it into the shared core.models.OrderBook format.

Week 1 goal: make this reliable for at least two exchanges.
Later: WebSockets, reconnection, staleness handling, storing data to SQLite.

Note: some exchanges list BTC/USD rather than BTC/USDT (e.g. Coinbase).
Record each exchange's symbol names in docs/exchange_notes.md and map them
here so the rest of the system always sees the symbols in core/config.py.

Try it:   python -m data.feeds
"""

from __future__ import annotations

from typing import Dict, List, Optional

from core import config
from core.models import OrderBook, now_ms

# Map our symbol -> the exchange's own symbol, where they differ.
# Fill this in from docs/exchange_notes.md.
SYMBOL_MAP: Dict[str, Dict[str, str]] = {
    # "coinbase": {"BTC/USDT": "BTC/USD"},
}


def make_exchange(venue: str):
    import ccxt  # imported here so the rest of the repo works without it

    return getattr(ccxt, venue)({"enableRateLimit": True})


def fetch_order_book(exchange, venue: str, symbol: str, depth: int = 20) -> OrderBook:
    """Fetch one snapshot and convert it to the shared OrderBook format."""
    exchange_symbol = SYMBOL_MAP.get(venue, {}).get(symbol, symbol)
    raw = exchange.fetch_order_book(exchange_symbol, limit=depth)
    received = now_ms()
    return OrderBook(
        venue=venue,
        symbol=symbol,
        timestamp_ms=raw.get("timestamp") or received,  # some exchanges omit it
        bids=[(float(p), float(q)) for p, q, *_ in raw["bids"]],
        asks=[(float(p), float(q)) for p, q, *_ in raw["asks"]],
        received_ms=received,
    )


def snapshot_all(venues: Optional[List[str]] = None, symbol: str = "BTC/USDT") -> List[OrderBook]:
    """One snapshot from each venue. Venues that fail are skipped and reported."""
    books = []
    for venue in venues or config.VENUES:
        try:
            books.append(fetch_order_book(make_exchange(venue), venue, symbol))
        except Exception as exc:  # keep going if one exchange is down
            print(f"[data] {venue} failed: {exc}")
    return books


if __name__ == "__main__":
    for book in snapshot_all():
        print(f"{book.venue:9s} {book.symbol}  bid {book.best_bid}  ask {book.best_ask}")
