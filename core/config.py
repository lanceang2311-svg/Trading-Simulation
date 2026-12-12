"""
Project-wide settings. Change values here, never hard-code them elsewhere.
"""

from dataclasses import dataclass
from decimal import Decimal as D


@dataclass(frozen=True)
class VenueConfig:
    """Per-exchange rules the execution engine enforces (Will's contract, section 2)."""

    taker_fee: D
    maker_fee: D
    tick_size: D          # price precision
    qty_step: D           # quantity precision
    min_qty: D            # minimum order size
    max_book_age_ms: int  # books older than this are stale
    latency_ms: int = 0   # simulated delay between sending an order and it reaching the exchange


# PLACEHOLDERS: Kirsten + Matthew confirm current public fees and precision
# for each exchange (docs/exchange_notes.md) and update these numbers.
VENUES = {
    "binance": VenueConfig(D("0.001"), D("0.001"), D("0.01"), D("0.00001"), D("0.00001"), 5_000),
    "coinbase": VenueConfig(D("0.001"), D("0.001"), D("0.01"), D("0.00001"), D("0.00001"), 5_000),
    "kraken": VenueConfig(D("0.001"), D("0.001"), D("0.1"), D("0.00001"), D("0.0001"), 5_000),
}

SYMBOLS = ["BTC/USDT", "ETH/USDT"]


def taker_fees() -> dict:
    return {name: v.taker_fee for name, v in VENUES.items()}


# Simulated starting capital per portfolio, per exchange.
STARTING_QUOTE_PER_VENUE = D("50000")   # USDT on each exchange
STARTING_BASE_PER_VENUE = {"BTC": D("0.5"), "ETH": D("10")}

# Arbitrage settings
MIN_ARB_BPS = D("1")              # minimum net profit, basis points of money spent
MAX_ARB_QTY = {"BTC/USDT": D("0.25"), "ETH/USDT": D("5")}   # risk limit per trade
DAILY_LOSS_STOP = D("1000")       # stop trading if realised loss exceeds this (USDT)

# Live runner
POLL_SECONDS = 5                  # Kraken's public API is safe at about 1 call/second
OPPORTUNITIES_CSV = "data/recorded/opportunities.csv"
