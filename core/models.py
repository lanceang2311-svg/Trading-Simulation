"""
Shared data formats for the multi-venue trading simulator.

Adopted from Will's execution contract (docs/execution_interface.md, 6 Dec 2026).
EVERY component imports these. Do not redefine them elsewhere. Changes need
team agreement at the weekly check-in.

Conventions
-----------
- exchange:      lowercase venue ID, e.g. "binance", "coinbase", "kraken"
- trading_pair:  canonical "BASE/QUOTE", e.g. "BTC/USDT"
- numbers:       exact decimal.Decimal for prices, quantities, fees, balances
                 (serialize as strings, never floats)
- price:         quote currency per unit of base
- quantity:      base-asset amount
- time:          simulation time in Unix milliseconds, UTC
- fees:          a fraction, so Decimal("0.001") means 0.1%
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any, List, Optional, Tuple

D = Decimal
ZERO = Decimal("0")

# One price level in an order book: (price, quantity)
Level = Tuple[Decimal, Decimal]


def now_ms() -> int:
    """Current wall-clock time as Unix milliseconds (UTC)."""
    return int(time.time() * 1000)


def to_decimal(x: Any) -> Decimal:
    """Convert int/str/float to Decimal safely (floats go via str to avoid binary noise)."""
    if isinstance(x, Decimal):
        return x
    if isinstance(x, float):
        return Decimal(repr(x))
    return Decimal(x)


def split_pair(trading_pair: str) -> Tuple[str, str]:
    base, quote = trading_pair.split("/")
    return base, quote


class Side(str, Enum):
    BUY = "BUY"    # acquires base currency
    SELL = "SELL"  # spends base currency

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


class OrderStatus(str, Enum):
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"

    @property
    def is_terminal(self) -> bool:
        return self in (OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED)


class Reason(str, Enum):
    MARKET_DATA_UNAVAILABLE = "MARKET_DATA_UNAVAILABLE"
    INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE"
    INSUFFICIENT_LIQUIDITY = "INSUFFICIENT_LIQUIDITY"
    VENUE_NOT_ENABLED = "VENUE_NOT_ENABLED"
    INVALID_PRECISION = "INVALID_PRECISION"
    BELOW_MIN_SIZE = "BELOW_MIN_SIZE"
    USER_CANCELLED = "USER_CANCELLED"


class CancelOutcome(str, Enum):
    CANCELLED = "CANCELLED"
    ALREADY_TERMINAL = "ALREADY_TERMINAL"
    ORDER_NOT_FOUND = "ORDER_NOT_FOUND"


class EventType(str, Enum):
    ORDER_ACCEPTED = "ORDER_ACCEPTED"
    ORDER_REJECTED = "ORDER_REJECTED"
    FILL = "FILL"
    ORDER_CANCELLED = "ORDER_CANCELLED"
    PORTFOLIO_UPDATED = "PORTFOLIO_UPDATED"


class ValidationError(ValueError):
    """Malformed input (missing price on a limit, non-positive quantity...)."""


class IdConflictError(ValueError):
    """client_order_id reused with different fields."""


# --------------------------------------------------------------------------- market data

@dataclass
class OrderBook:
    """Normalized order-book snapshot. Produced by data/, consumed by everyone.
    bids: best (highest) first. asks: best (lowest) first."""

    exchange: str
    trading_pair: str
    bids: List[Level]
    asks: List[Level]
    receive_ms: int = field(default_factory=now_ms)   # simulation receive time
    source_ms: Optional[int] = None                   # exchange timestamp, if given
    valid: bool = True                                # feed validity
    version: int = 0                                  # increases with each snapshot

    def __post_init__(self) -> None:
        self.bids = sorted(((to_decimal(p), to_decimal(q)) for p, q in self.bids), key=lambda l: l[0], reverse=True)
        self.asks = sorted(((to_decimal(p), to_decimal(q)) for p, q in self.asks), key=lambda l: l[0])

    @property
    def best_bid(self) -> Optional[Decimal]:
        return self.bids[0][0] if self.bids else None

    @property
    def best_ask(self) -> Optional[Decimal]:
        return self.asks[0][0] if self.asks else None

    @property
    def mid(self) -> Optional[Decimal]:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2

    def is_crossed(self) -> bool:
        return self.best_bid is not None and self.best_ask is not None and self.best_bid >= self.best_ask

    def age_ms(self, at_ms: int) -> int:
        return at_ms - self.receive_ms


@dataclass(frozen=True)
class Trade:
    """A public trade. Used for passive limit-order fills."""

    exchange: str
    trading_pair: str
    trade_id: str
    price: Decimal
    quantity: Decimal
    receive_ms: int
    aggressor: Optional[Side] = None  # side of the taker, if the exchange reports it


# --------------------------------------------------------------------------- orders

@dataclass(frozen=True)
class OrderRequest:
    """What a strategy (or the dashboard) sends to the engine."""

    exchange: str
    trading_pair: str
    side: Side
    order_type: OrderType
    quantity: Decimal
    price: Optional[Decimal] = None          # required for LIMIT, None for MARKET
    portfolio_id: str = "default"
    client_order_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])

    def __post_init__(self) -> None:
        object.__setattr__(self, "side", Side(self.side))
        object.__setattr__(self, "order_type", OrderType(self.order_type))
        object.__setattr__(self, "quantity", to_decimal(self.quantity))
        if self.price is not None:
            object.__setattr__(self, "price", to_decimal(self.price))
        if self.quantity <= 0:
            raise ValidationError("quantity must be positive")
        if self.order_type is OrderType.LIMIT and (self.price is None or self.price <= 0):
            raise ValidationError("LIMIT orders need a positive price")
        if self.order_type is OrderType.MARKET and self.price is not None:
            raise ValidationError("MARKET orders must not carry a price")
        if "/" not in self.trading_pair:
            raise ValidationError("trading_pair must look like BASE/QUOTE")

    def same_fields(self, other: "OrderRequest") -> bool:
        return (self.exchange, self.trading_pair, self.side, self.order_type, self.quantity, self.price) == (
            other.exchange, other.trading_pair, other.side, other.order_type, other.quantity, other.price)


@dataclass
class Order:
    """The engine's view of an order: the original request plus current state."""

    order_id: str
    request: OrderRequest
    status: OrderStatus
    submitted_ms: int
    updated_ms: int
    filled_qty: Decimal = ZERO
    avg_price: Optional[Decimal] = None   # VWAP of fills; None until the first fill
    reason: Optional[Reason] = None
    sequence: int = 0                     # processing sequence at last update

    @property
    def remaining_qty(self) -> Decimal:
        """Open quantity. Terminal orders always have zero open quantity."""
        if self.status.is_terminal:
            return ZERO
        return self.request.quantity - self.filled_qty

    @property
    def is_open(self) -> bool:
        return not self.status.is_terminal


@dataclass(frozen=True)
class Fill:
    """Immutable record of one execution (one book level, or one passive match)."""

    fill_id: str
    order_id: str
    portfolio_id: str
    exchange: str
    trading_pair: str
    side: Side
    quantity: Decimal
    price: Decimal
    notional: Decimal          # price * quantity, quote currency
    fee: Decimal
    fee_currency: str
    is_maker: bool
    time_ms: int
    book_version: Optional[int] = None
    trade_id: Optional[str] = None
    arrival_best_price: Optional[Decimal] = None   # best opposite price at arrival, for slippage


@dataclass(frozen=True)
class CancelResult:
    cancel_request_id: str
    order_id: str
    result: CancelOutcome
    cancelled_qty: Decimal
    time_ms: int
    order: Optional[Order] = None
    reason: Optional[str] = None


@dataclass(frozen=True)
class BalanceDelta:
    asset: str
    available: Decimal
    reserved: Decimal


@dataclass(frozen=True)
class PortfolioUpdate:
    portfolio_id: str
    exchange: str
    trigger_id: str            # order_id or fill_id
    deltas: Tuple[BalanceDelta, ...]
    time_ms: int


@dataclass(frozen=True)
class ExecutionEvent:
    run_id: str
    sequence: int
    time_ms: int
    type: EventType
    portfolio_id: str
    payload: Any               # Order, Fill or PortfolioUpdate


@dataclass
class Balance:
    available: Decimal = ZERO
    reserved: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.available + self.reserved


@dataclass
class PortfolioSnapshot:
    portfolio_id: str
    sequence: int
    balances: dict             # {(exchange, asset): Balance}
    open_orders: List[Order]

    def available(self, exchange: str, asset: str) -> Decimal:
        b = self.balances.get((exchange, asset))
        return b.available if b else ZERO

    def total(self, exchange: str, asset: str) -> Decimal:
        b = self.balances.get((exchange, asset))
        return b.total if b else ZERO


# --------------------------------------------------------------------------- strategy

@dataclass
class ArbOpportunity:
    """A cross-exchange arbitrage that stays profitable after taker fees."""

    trading_pair: str
    buy_exchange: str
    sell_exchange: str
    quantity: Decimal
    avg_buy_price: Decimal
    avg_sell_price: Decimal
    gross_profit: Decimal
    fees: Decimal
    net_profit: Decimal
    net_bps: Decimal
    time_ms: int = field(default_factory=now_ms)

    def to_orders(self, quantity: Optional[Decimal] = None, portfolio_id: str = "default",
                  tag: str = "arb") -> Tuple[OrderRequest, OrderRequest]:
        """The two MARKET legs to send to the engine, each with its own client_order_id."""
        q = quantity if quantity is not None else self.quantity
        uid = uuid.uuid4().hex[:10]
        buy = OrderRequest(self.buy_exchange, self.trading_pair, Side.BUY, OrderType.MARKET, q,
                           portfolio_id=portfolio_id, client_order_id=f"{tag}-{uid}-buy")
        sell = OrderRequest(self.sell_exchange, self.trading_pair, Side.SELL, OrderType.MARKET, q,
                            portfolio_id=portfolio_id, client_order_id=f"{tag}-{uid}-sell")
        return buy, sell
