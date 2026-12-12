"""
Project-wide settings. Change values here, never hard-code them elsewhere.
"""

VENUES = ["binance", "coinbase", "kraken"]
SYMBOLS = ["BTC/USDT", "ETH/USDT"]

# Taker fee per venue, as a fraction (0.001 = 0.1%).
# PLACEHOLDERS: Kirsten + Matthew confirm current public taker fees in week 1
# (docs/exchange_notes.md) and update these numbers.
TAKER_FEES = {
    "binance": 0.001,
    "coinbase": 0.001,
    "kraken": 0.001,
}

# Ignore order books older than this when looking for arbitrage.
MAX_BOOK_AGE_MS = 5_000

# Simulated starting capital per user, in USDT, split across venues.
STARTING_CAPITAL_USDT = 100_000

# Minimum net profit (basis points of money spent) worth acting on.
MIN_ARB_BPS = 1.0

# How often the live runner polls the exchanges, in seconds.
# Kraken's public API stays within limits at about 1 call per second.
POLL_SECONDS = 5

# Where the live runner logs opportunities.
OPPORTUNITIES_CSV = "data/recorded/opportunities.csv"
