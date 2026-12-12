"""
Shared data formats for the multi-venue trading simulator.

EVERY component imports these. Do not redefine them elsewhere.
To change a format, raise it at the weekly check-in first: a change here
breaks everyone else's code.

Conventions
-----------
- venue:      lowercase exchange name, e.g. "binance", "coinbase", "kraken"
- symbol:     CCXT unified format "BASE/QUOTE", e.g. "BTC/USDT"
- price:      in the QUOTE currency (USDT)
- quantity:   in the BASE currency (BTC, ETH)
- timestamps: Unix milliseconds, UTC
- fees:       a fraction, so 0.001 means 0.1%
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import List, Literal, Optional, Tuple

Side = Literal["buy", "sell"]
OrderType = Literal["market", "limit"]
FillStatus = Literal["filled", "partial", "open", "cancelled", "rejected"]

# One price level in an order book: (price, quantity)
Level = Tuple[float, float]


def now_ms() -> int:
    """Current time as Unix milliseconds (UTC)."""
    return int(time.time() * 1000)


@dataclass
class OrderBook:
    """A snapshot of one exchange's order book for one trading pair.

    Produced by data/, read by everyone.
    bids: best (highest) price first.  asks: best (lowest) price first.
    """

    venue: str
    symbol: str
    timestamp_ms: int
    bids: List[Level]
    asks: List[Level]
    received_ms: int = field(default_factory=now_ms)

    def __post_init__(self) -> None:
        self.bids = sorted(self.bids, key=lambda lvl: lvl[0], reverse=True)
        self.asks = sorted(self.asks, key=lambda lvl: lvl[0])

    @property
    def best_bid(self) -> Optional[float]:
        return self.bids[0][0] if self.bids else None

    @property
    def best_ask(self) -> Optional[float]:
        return self.asks[0][0] if self.asks else None

    @property
    def mid(self) -> Optional[float]:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2

    def is_crossed(self) -> bool:
        """True if best bid >= best ask, which signals bad or out-of-sync data."""
        return (
            self.best_bid is not None
            and self.best_ask is not None
            and self.best_bid >= self.best_ask
        )

    def age_ms(self, at_ms: Optional[int] = None) -> int:
        """How old this snapshot is, based on when we received it."""
        return (at_ms if at_ms is not None else now_ms()) - self.received_ms


@dataclass
class Order:
    """An instruction to trade. Produced by strategy/ or the dashboard,
    consumed by execution/."""

    venue: str
    symbol: str
    side: Side
    order_type: OrderType
    quantity: float
    limit_price: Optional[float] = None
    strategy_id: str = "manual"
    order_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_ms: int = field(default_factory=now_ms)

    def __post_init__(self) -> None:
        if self.side not in ("buy", "sell"):
            raise ValueError(f"side must be 'buy' or 'sell', got {self.side!r}")
        if self.order_type not in ("market", "limit"):
            raise ValueError(f"order_type must be 'market' or 'limit', got {self.order_type!r}")
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.order_type == "limit" and self.limit_price is None:
            raise ValueError("limit orders need a limit_price")


@dataclass
class Fill:
    """The result of trying to execute an Order. Produced by execution/,
    read by analytics/ and the dashboard."""

    order_id: str
    venue: str
    symbol: str
    side: Side
    status: FillStatus
    filled_qty: float
    avg_price: float
    fee: float  # in quote currency
    timestamp_ms: int = field(default_factory=now_ms)
    reason: Optional[str] = None  # e.g. "insufficient_balance"

    @property
    def notional(self) -> float:
        """Value traded in quote currency, before fees."""
        return self.filled_qty * self.avg_price


@dataclass
class ArbOpportunity:
    """A cross-exchange arbitrage that stays profitable after fees.
    Produced by strategy/, read by analytics/ and the dashboard."""

    symbol: str
    buy_venue: str
    sell_venue: str
    quantity: float
    avg_buy_price: float
    avg_sell_price: float
    gross_profit: float
    fees: float
    net_profit: float
    net_bps: float  # net profit as basis points of money spent
    timestamp_ms: int = field(default_factory=now_ms)

    def to_orders(self, strategy_id: str = "arb_v1") -> Tuple[Order, Order]:
        """Turn this opportunity into the two market orders to send to execution/."""
        buy = Order(self.buy_venue, self.symbol, "buy", "market", self.quantity, strategy_id=strategy_id)
        sell = Order(self.sell_venue, self.symbol, "sell", "market", self.quantity, strategy_id=strategy_id)
        return buy, sell
