"""
Simulated execution engine. Owner: Will. Contract: docs/execution_interface.md.

Implements Will's 6 December contract:
  submit_order, cancel_order, get_order, events_after, get_portfolio, on_market_event

Key behaviours
--------------
- MARKET orders walk the book (asks low->high for a buy, bids high->low for a sell).
  If the book runs out, fills are kept and the rest is cancelled (INSUFFICIENT_LIQUIDITY).
- LIMIT orders take eligible liquidity on arrival; any remainder rests.
- Resting LIMIT orders fill only from public trades (conservative trade-driven model).
  Book touches alone never fill. Queue position is an estimate.
- Simulated orders share a book version's depth: two orders can't both take the same
  liquidity from one snapshot.
- Separate available/reserved balances per portfolio, exchange and asset. LIMIT buys
  reserve notional plus a fee allowance; LIMIT sells reserve base quantity.
- Exact Decimal arithmetic throughout.
- Every step appends ExecutionEvents with an increasing sequence number.

- Latency: send_order() holds an order "in flight" for the venue's latency_ms, then
  processes it against the book as it stands when the order ARRIVES, not when it was
  sent. submit_order() processes immediately (no latency).

Simulation time is the receive time of the latest market event, unless a clock function
is supplied (the live runner uses wall-clock time).
"""

from __future__ import annotations

import copy
import heapq
import itertools
import uuid
from collections import defaultdict
from decimal import Decimal
from typing import Callable, Dict, List, Optional, Tuple

from core import config
from core.models import (
    ZERO, Balance, BalanceDelta, CancelOutcome, CancelResult, EventType, ExecutionEvent, Fill,
    IdConflictError, Order, OrderBook, OrderRequest, OrderStatus, OrderType, PortfolioSnapshot,
    PortfolioUpdate, Reason, Side, Trade, now_ms, split_pair,
)

BookKey = Tuple[str, str]  # (exchange, trading_pair)


class ExecutionEngine:
    def __init__(self, venues: Optional[dict] = None, run_id: Optional[str] = None,
                 clock: Optional[Callable[[], int]] = None) -> None:
        self.venues = venues if venues is not None else config.VENUES
        self.run_id = run_id or uuid.uuid4().hex[:8]
        self._clock = clock
        self._sim_time: Optional[int] = None
        self._seq = 0

        self.events: List[ExecutionEvent] = []
        self.fills: List[Fill] = []
        self.books: Dict[BookKey, OrderBook] = {}
        self.orders: Dict[str, Order] = {}

        self._by_client: Dict[Tuple[str, str], str] = {}
        self._cancels: Dict[Tuple[str, str], CancelResult] = {}
        self._balances: Dict[Tuple[str, str, str], Balance] = defaultdict(Balance)
        self._reserve: Dict[str, Decimal] = {}        # order_id -> amount currently reserved
        self._queue_ahead: Dict[str, Decimal] = {}    # order_id -> estimated displayed qty ahead
        self._consumed: Dict[tuple, Decimal] = defaultdict(lambda: ZERO)  # (ex, pair, version, side, price)
        self._seen_trades: set = set()
        self._n_fills = 0
        self._inflight: list = []                     # heap of (arrival_ms, tiebreak, OrderRequest)
        self._tiebreak = itertools.count()

    # ------------------------------------------------------------------ time and events

    @property
    def now(self) -> int:
        if self._clock is not None:
            return self._clock()
        return self._sim_time if self._sim_time is not None else now_ms()

    def _emit(self, type_: EventType, portfolio_id: str, payload) -> int:
        self._seq += 1
        if isinstance(payload, Order):
            payload.sequence = self._seq
            payload = copy.copy(payload)   # the event keeps the state at this moment
        self.events.append(ExecutionEvent(self.run_id, self._seq, self.now, type_, portfolio_id, payload))
        return self._seq

    def events_after(self, sequence: int, portfolio_id: Optional[str] = None) -> List[ExecutionEvent]:
        """Events with sequence > the cursor, in order. Optionally scoped to one portfolio."""
        return [e for e in self.events
                if e.sequence > sequence and (portfolio_id is None or e.portfolio_id == portfolio_id)]

    # ------------------------------------------------------------------ balances

    def deposit(self, portfolio_id: str, exchange: str, asset: str, amount) -> None:
        """Give a portfolio simulated funds on one exchange."""
        amount = Decimal(str(amount))
        self._balances[(portfolio_id, exchange, asset)].available += amount
        self._emit(EventType.PORTFOLIO_UPDATED, portfolio_id, PortfolioUpdate(
            portfolio_id, exchange, "deposit", (BalanceDelta(asset, amount, ZERO),), self.now))

    def _bal(self, pid: str, ex: str, asset: str) -> Balance:
        return self._balances[(pid, ex, asset)]

    def get_portfolio(self, portfolio_id: str) -> PortfolioSnapshot:
        balances = {(ex, asset): Balance(b.available, b.reserved)
                    for (pid, ex, asset), b in self._balances.items() if pid == portfolio_id}
        open_orders = [copy.copy(o) for o in self.orders.values()
                       if o.request.portfolio_id == portfolio_id and o.is_open]
        return PortfolioSnapshot(portfolio_id, self._seq, balances, open_orders)

    # ------------------------------------------------------------------ market data

    def on_market_event(self, event) -> None:
        """Accept a normalized OrderBook snapshot or a public Trade.

        Orders still in flight that arrive BEFORE this event are processed first, against
        the market as it stood at their arrival time."""
        self._process_due(event.receive_ms, inclusive=False)
        if isinstance(event, OrderBook):
            self.books[(event.exchange, event.trading_pair)] = event
            self._advance(event.receive_ms)
        elif isinstance(event, Trade):
            self._advance(event.receive_ms)
            self._passive_fills(event)
        else:
            raise TypeError(f"unknown market event {type(event).__name__}")

    # ------------------------------------------------------------------ latency

    def send_order(self, req: OrderRequest) -> None:
        """Send an order with the venue's simulated latency.

        With zero latency it is processed at once. Otherwise it is processed when simulation
        time passes its arrival time; look it up afterwards with find_order()."""
        venue = self.venues.get(req.exchange)
        latency = venue.latency_ms if venue is not None else 0
        if latency <= 0:
            self.submit_order(req)
        else:
            heapq.heappush(self._inflight, (self.now + latency, next(self._tiebreak), req))

    def in_flight(self) -> int:
        return len(self._inflight)

    def advance_to(self, t: int) -> None:
        """Move simulation time forward to t, processing every order that arrives by then."""
        self._process_due(t, inclusive=True)
        self._advance(t)

    def _process_due(self, until_ms: int, inclusive: bool) -> None:
        while self._inflight and (self._inflight[0][0] < until_ms or (inclusive and self._inflight[0][0] <= until_ms)):
            arrival, _, req = heapq.heappop(self._inflight)
            self._advance(arrival)
            self.submit_order(req)

    def find_order(self, portfolio_id: str, client_order_id: str) -> Optional[Order]:
        """Look up an order by the caller's client_order_id. None while still in flight."""
        oid = self._by_client.get((portfolio_id, client_order_id))
        return copy.copy(self.orders[oid]) if oid else None

    def _advance(self, t: int) -> None:
        if self._sim_time is None or t > self._sim_time:
            self._sim_time = t

    def _usable_book(self, ex: str, pair: str) -> Optional[OrderBook]:
        book = self.books.get((ex, pair))
        if book is None or not book.valid or book.is_crossed():
            return None
        if book.age_ms(self.now) > self.venues[ex].max_book_age_ms:
            return None
        return book

    # ------------------------------------------------------------------ orders

    def get_order(self, portfolio_id: str, order_id: str) -> Optional[Order]:
        o = self.orders.get(order_id)
        if o is None or o.request.portfolio_id != portfolio_id:
            return None   # ORDER_NOT_FOUND
        return copy.copy(o)

    def submit_order(self, req: OrderRequest) -> Order:
        """Process one order request and return its state afterwards."""
        key = (req.portfolio_id, req.client_order_id)
        if key in self._by_client:
            existing = self.orders[self._by_client[key]]
            if not existing.request.same_fields(req):
                raise IdConflictError(f"client_order_id {req.client_order_id} reused with different fields")
            return copy.copy(existing)

        order = Order(order_id=uuid.uuid4().hex[:12], request=req, status=OrderStatus.OPEN,
                      submitted_ms=self.now, updated_ms=self.now)
        self.orders[order.order_id] = order
        self._by_client[key] = order.order_id

        venue = self.venues.get(req.exchange)
        if venue is None:
            return self._reject(order, Reason.VENUE_NOT_ENABLED)
        if req.quantity % venue.qty_step != 0 or (req.price is not None and req.price % venue.tick_size != 0):
            return self._reject(order, Reason.INVALID_PRECISION)
        if req.quantity < venue.min_qty:
            return self._reject(order, Reason.BELOW_MIN_SIZE)

        book = self._usable_book(req.exchange, req.trading_pair)
        if book is None:
            return self._reject(order, Reason.MARKET_DATA_UNAVAILABLE)

        base, quote = split_pair(req.trading_pair)
        plan = self._plan(book, req)
        pid, ex = req.portfolio_id, req.exchange

        # Funds check before committing anything
        if req.order_type is OrderType.MARKET:
            if req.side is Side.BUY:
                need = sum(p * q for p, q in plan) * (1 + venue.taker_fee)
                ok = self._bal(pid, ex, quote).available >= need
            else:
                ok = self._bal(pid, ex, base).available >= sum(q for _, q in plan)
        else:
            reserve = self._limit_reserve(req, req.quantity)
            asset = quote if req.side is Side.BUY else base
            ok = self._bal(pid, ex, asset).available >= reserve
        if not ok:
            return self._reject(order, Reason.INSUFFICIENT_BALANCE)

        self._emit(EventType.ORDER_ACCEPTED, pid, order)

        if req.order_type is OrderType.LIMIT:
            asset = quote if req.side is Side.BUY else base
            b = self._bal(pid, ex, asset)
            b.available -= reserve
            b.reserved += reserve
            self._reserve[order.order_id] = reserve
            self._emit(EventType.PORTFOLIO_UPDATED, pid, PortfolioUpdate(
                pid, ex, order.order_id, (BalanceDelta(asset, -reserve, reserve),), self.now))

        arrival = book.best_ask if req.side is Side.BUY else book.best_bid
        for price, qty in plan:
            self._apply_fill(order, price, qty, is_maker=False, book_version=book.version, arrival=arrival)

        if order.is_open and order.request.quantity - order.filled_qty > 0:
            if req.order_type is OrderType.MARKET:
                order.status = OrderStatus.CANCELLED
                order.reason = Reason.INSUFFICIENT_LIQUIDITY
                order.updated_ms = self.now
                self._emit(EventType.ORDER_CANCELLED, pid, order)
            else:
                levels = book.bids if req.side is Side.BUY else book.asks
                self._queue_ahead[order.order_id] = next((q for p, q in levels if p == req.price), ZERO)
        return copy.copy(order)

    def cancel_order(self, portfolio_id: str, order_id: str, cancel_request_id: str) -> CancelResult:
        key = (portfolio_id, cancel_request_id)
        if key in self._cancels:
            return self._cancels[key]           # duplicate cancel returns the original result
        order = self.orders.get(order_id)
        if order is None or order.request.portfolio_id != portfolio_id:
            result = CancelResult(cancel_request_id, order_id, CancelOutcome.ORDER_NOT_FOUND, ZERO, self.now)
        elif order.status.is_terminal:
            result = CancelResult(cancel_request_id, order_id, CancelOutcome.ALREADY_TERMINAL, ZERO,
                                  self.now, copy.copy(order))
        else:
            cancelled = order.remaining_qty
            self._release_reserve(order)
            order.status = OrderStatus.CANCELLED
            order.reason = Reason.USER_CANCELLED
            order.updated_ms = self.now
            self._queue_ahead.pop(order_id, None)
            self._emit(EventType.ORDER_CANCELLED, portfolio_id, order)
            result = CancelResult(cancel_request_id, order_id, CancelOutcome.CANCELLED, cancelled,
                                  self.now, copy.copy(order))
        self._cancels[key] = result
        return result

    # ------------------------------------------------------------------ internals

    def _reject(self, order: Order, reason: Reason) -> Order:
        order.status = OrderStatus.REJECTED
        order.reason = reason
        order.updated_ms = self.now
        self._emit(EventType.ORDER_REJECTED, order.request.portfolio_id, order)
        return copy.copy(order)

    def _fee_allowance(self, ex: str) -> Decimal:
        v = self.venues[ex]
        return max(v.taker_fee, v.maker_fee)

    def _limit_reserve(self, req: OrderRequest, qty: Decimal) -> Decimal:
        if req.side is Side.BUY:
            return qty * req.price * (1 + self._fee_allowance(req.exchange))
        return qty

    def _plan(self, book: OrderBook, req: OrderRequest) -> List[Tuple[Decimal, Decimal]]:
        """Which book levels this order would take right now, after other simulated orders."""
        levels = book.asks if req.side is Side.BUY else book.bids
        book_side = "ask" if req.side is Side.BUY else "bid"
        remaining = req.quantity
        plan = []
        for price, qty in levels:
            if remaining <= 0:
                break
            if req.order_type is OrderType.LIMIT:
                if (req.side is Side.BUY and price > req.price) or (req.side is Side.SELL and price < req.price):
                    break
            avail = qty - self._consumed[(book.exchange, book.trading_pair, book.version, book_side, price)]
            take = min(avail, remaining)
            if take > 0:
                plan.append((price, take))
                remaining -= take
        return plan

    def _release_reserve(self, order: Order) -> None:
        r = self._reserve.pop(order.order_id, ZERO)
        if r == 0:
            return
        req = order.request
        base, quote = split_pair(req.trading_pair)
        asset = quote if req.side is Side.BUY else base
        b = self._bal(req.portfolio_id, req.exchange, asset)
        b.reserved -= r
        b.available += r
        self._emit(EventType.PORTFOLIO_UPDATED, req.portfolio_id, PortfolioUpdate(
            req.portfolio_id, req.exchange, order.order_id, (BalanceDelta(asset, r, -r),), self.now))

    def _apply_fill(self, order: Order, price: Decimal, qty: Decimal, is_maker: bool,
                    book_version: Optional[int] = None, trade_id: Optional[str] = None,
                    arrival: Optional[Decimal] = None) -> Fill:
        req = order.request
        pid, ex = req.portfolio_id, req.exchange
        base, quote = split_pair(req.trading_pair)
        venue = self.venues[ex]
        rate = venue.maker_fee if is_maker else venue.taker_fee
        notional = price * qty
        fee = notional * rate
        qb, bb = self._bal(pid, ex, quote), self._bal(pid, ex, base)
        deltas = []

        if req.order_type is OrderType.LIMIT:
            old_r = self._reserve.get(order.order_id, ZERO)
            new_r = self._limit_reserve(req, req.quantity - order.filled_qty - qty)
            if req.side is Side.BUY:
                d_res = new_r - old_r
                d_av = old_r - new_r - (notional + fee)
                qb.reserved += d_res
                qb.available += d_av
                bb.available += qty
                deltas += [BalanceDelta(quote, d_av, d_res), BalanceDelta(base, qty, ZERO)]
            else:
                d_res = new_r - old_r
                d_av = old_r - new_r - qty
                bb.reserved += d_res
                bb.available += d_av
                qb.available += notional - fee
                deltas += [BalanceDelta(base, d_av, d_res), BalanceDelta(quote, notional - fee, ZERO)]
            self._reserve[order.order_id] = new_r
        else:
            if req.side is Side.BUY:
                qb.available -= notional + fee
                bb.available += qty
                deltas += [BalanceDelta(quote, -(notional + fee), ZERO), BalanceDelta(base, qty, ZERO)]
            else:
                bb.available -= qty
                qb.available += notional - fee
                deltas += [BalanceDelta(base, -qty, ZERO), BalanceDelta(quote, notional - fee, ZERO)]

        if book_version is not None:
            side = "ask" if req.side is Side.BUY else "bid"
            self._consumed[(ex, req.trading_pair, book_version, side, price)] += qty

        total = order.filled_qty + qty
        order.avg_price = price if order.avg_price is None else (order.avg_price * order.filled_qty + price * qty) / total
        order.filled_qty = total
        order.status = OrderStatus.FILLED if total == req.quantity else OrderStatus.PARTIALLY_FILLED
        order.updated_ms = self.now
        if order.status is OrderStatus.FILLED:
            self._reserve.pop(order.order_id, None)
            self._queue_ahead.pop(order.order_id, None)

        self._n_fills += 1
        fill = Fill(f"{self.run_id}-f{self._n_fills}", order.order_id, pid, ex, req.trading_pair, req.side,
                    qty, price, notional, fee, quote, is_maker, self.now, book_version, trade_id, arrival)
        self.fills.append(fill)
        self._emit(EventType.FILL, pid, fill)
        self._emit(EventType.PORTFOLIO_UPDATED, pid, PortfolioUpdate(pid, ex, fill.fill_id, tuple(deltas), self.now))
        return fill

    def _passive_fills(self, trade: Trade) -> None:
        """Fill resting LIMIT orders from a public trade (Will's conservative model).

        A SELL-aggressor trade can fill resting BUYs priced at or above the trade price,
        and vice versa. At the same price, the estimated displayed queue ahead of our order
        is consumed first. Trades through our price fill at our limit price. Trades with an
        unknown aggressor, or seen before, are ignored.
        """
        if trade.aggressor is None or trade.trade_id in self._seen_trades:
            return
        self._seen_trades.add(trade.trade_id)
        resting_side = trade.aggressor.opposite
        eligible = [o for o in self.orders.values()
                    if o.is_open and o.request.order_type is OrderType.LIMIT
                    and o.request.exchange == trade.exchange and o.request.trading_pair == trade.trading_pair
                    and o.request.side is resting_side
                    and (o.request.price >= trade.price if resting_side is Side.BUY else o.request.price <= trade.price)]
        # price priority (best limit first), then time priority
        eligible.sort(key=lambda o: (-o.request.price if resting_side is Side.BUY else o.request.price, o.submitted_ms, o.sequence))
        pool = trade.quantity
        for o in eligible:
            if pool <= 0:
                break
            if o.request.price == trade.price:
                ahead = self._queue_ahead.get(o.order_id, ZERO)
                eaten = min(ahead, pool)
                self._queue_ahead[o.order_id] = ahead - eaten
                pool -= eaten
            else:
                self._queue_ahead[o.order_id] = ZERO   # the market traded through our price
            take = min(o.remaining_qty, pool)
            if take > 0:
                self._apply_fill(o, o.request.price, take, is_maker=True, trade_id=trade.trade_id)
                pool -= take
