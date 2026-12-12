"""
Live market-data feed. Owners: Kirsten + Matthew.

Fetches order-book snapshots through CCXT's public REST API (no API keys) and
converts them into the shared core.models.OrderBook format.

Next steps (playbook): WebSockets, reconnection, staleness handling, public trades
with aggressor side (needed for passive limit fills), storing snapshots to SQLite.

Notes from research (confirm in docs/exchange_notes.md):
- Binance: public data also available at https://data-api.binance.vision; Binance
  blocks many cloud/datacenter IPs, so run from a laptop.
- Coinbase: deepest books are BTC/USD rather than BTC/USDT. If mapped, remember USDT
  is not exactly $1.
- Kraken: stay around 1 public request per second.

Try it:   python -m data.feeds
"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional

from core import config
from core.models import OrderBook, Side, Trade, now_ms, to_decimal

# Map our trading_pair -> the exchange's own symbol, where they differ.
SYMBOL_MAP: Dict[str, Dict[str, str]] = {
    # "coinbase": {"BTC/USDT": "BTC/USD"},
}

_versions: Dict[tuple, int] = defaultdict(int)
_exchanges: Dict[str, object] = {}


def make_exchange(exchange: str):
    if exchange not in _exchanges:
        import ccxt  # imported here so the rest of the repo works without it
        _exchanges[exchange] = getattr(ccxt, exchange)({"enableRateLimit": True})
    return _exchanges[exchange]


def fetch_order_book(exchange: str, trading_pair: str, depth: int = 20) -> OrderBook:
    """Fetch one snapshot and convert it to the shared OrderBook format."""
    raw = make_exchange(exchange).fetch_order_book(SYMBOL_MAP.get(exchange, {}).get(trading_pair, trading_pair), limit=depth)
    received = now_ms()
    _versions[(exchange, trading_pair)] += 1
    return OrderBook(
        exchange=exchange,
        trading_pair=trading_pair,
        bids=[(to_decimal(str(p)), to_decimal(str(q))) for p, q, *_ in raw["bids"]],
        asks=[(to_decimal(str(p)), to_decimal(str(q))) for p, q, *_ in raw["asks"]],
        receive_ms=received,
        source_ms=raw.get("timestamp"),
        version=_versions[(exchange, trading_pair)],
    )


def fetch_trades(exchange: str, trading_pair: str, since_ms: Optional[int] = None, limit: int = 200) -> List[Trade]:
    """Recent public trades. CCXT's 'side' is the taker (aggressor) side on Binance,
    Coinbase and Kraken, which the engine's passive-fill model needs."""
    raw = make_exchange(exchange).fetch_trades(SYMBOL_MAP.get(exchange, {}).get(trading_pair, trading_pair),
                                               since=since_ms, limit=limit)
    received = now_ms()
    out = []
    for t in raw:
        side = {"buy": Side.BUY, "sell": Side.SELL}.get(t.get("side"))
        trade_id = t.get("id") or f"{t.get('timestamp')}-{t.get('price')}-{t.get('amount')}"
        out.append(Trade(exchange, trading_pair, str(trade_id), to_decimal(str(t["price"])),
                         to_decimal(str(t["amount"])), received, side))
    return out


def snapshot_all(exchanges: Optional[List[str]] = None, trading_pair: str = "BTC/USDT") -> List[OrderBook]:
    """One snapshot from each exchange. Exchanges that fail are skipped and reported."""
    books = []
    for ex in exchanges or list(config.VENUES):
        try:
            books.append(fetch_order_book(ex, trading_pair))
        except Exception as exc:  # keep going if one exchange is down
            print(f"[data] {ex} failed: {type(exc).__name__}: {exc}")
    return books


if __name__ == "__main__":
    for book in snapshot_all():
        print(f"{book.exchange:9s} {book.trading_pair}  bid {book.best_bid}  ask {book.best_ask}")
