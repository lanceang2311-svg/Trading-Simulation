"""
Inventory-aware market maker. Owner: Lance.  (Playbook step 3.3)

Idea in one line: keep a buy order just below the price and a sell order just above it
on one exchange, and earn the gap when other traders hit both sides.

How it quotes, every update:
1. Fair value: the average mid-price across ALL exchanges (or just this exchange's mid).
   Using the other exchanges helps avoid being "picked off" when this exchange lags.
2. Bid = fair - half_spread - skew, ask = fair + half_spread - skew, where
   skew = fair * skew_bps_per_unit * inventory / 10,000. Holding extra coins lowers both
   quotes, so we sell more readily and buy less readily, pulling inventory back to zero.
3. Never cross the book (post-only): the bid stays below the best ask, the ask above the
   best bid, so we provide liquidity rather than take it.
4. Stop bidding past +max_inventory and stop offering past -max_inventory.
5. Requote (cancel and replace) only when a target price changes.

Our resting orders fill only when public trades reach our price (Will's conservative
passive-fill model), and pay the venue's maker fee.

Risks this does NOT remove: adverse selection (informed traders hit us just before the
price moves against us) and inventory risk (holding coins while the price moves).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Dict, List, Optional

from core.models import ZERO, OrderBook, OrderRequest, OrderType, Side, split_pair
from execution.engine import ExecutionEngine


@dataclass
class MarketMaker:
    engine: ExecutionEngine
    exchange: str = "kraken"
    trading_pair: str = "BTC/USDT"
    portfolio_id: str = "mm"
    half_spread_bps: Decimal = Decimal("1")
    quote_qty: Decimal = Decimal("0.02")
    skew_bps_per_unit: Decimal = Decimal("20")     # bps of skew per 1 BTC of inventory
    max_inventory: Decimal = Decimal("0.3")
    use_cross_venue_fair: bool = True
    start_base: Optional[Decimal] = None
    quotes_sent: int = 0
    cancels_sent: int = 0
    max_abs_inventory: Decimal = ZERO
    _coid: Dict[Side, Optional[str]] = field(default_factory=lambda: {Side.BUY: None, Side.SELL: None})
    _price: Dict[Side, Optional[Decimal]] = field(default_factory=lambda: {Side.BUY: None, Side.SELL: None})

    def inventory(self) -> Decimal:
        base, _ = split_pair(self.trading_pair)
        held = self.engine.get_portfolio(self.portfolio_id).total(self.exchange, base)
        if self.start_base is None:
            self.start_base = held
        return held - self.start_base

    def targets(self, books: List[OrderBook]) -> Optional[Dict[Side, Optional[Decimal]]]:
        """The bid and ask we want right now (None on a side = don't quote it)."""
        by_ex = {b.exchange: b for b in books if b.trading_pair == self.trading_pair and b.valid and not b.is_crossed()}
        book = by_ex.get(self.exchange)
        if book is None or book.mid is None:
            return None
        mids = [b.mid for b in by_ex.values() if b.mid is not None]
        fair = sum(mids) / len(mids) if self.use_cross_venue_fair else book.mid
        inv = self.inventory()
        self.max_abs_inventory = max(self.max_abs_inventory, abs(inv))
        tick = self.engine.venues[self.exchange].tick_size
        half = fair * self.half_spread_bps / 10_000
        skew = fair * self.skew_bps_per_unit * inv / 10_000
        bid = ((fair - half - skew) / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
        ask = ((fair + half - skew) / tick).to_integral_value(rounding=ROUND_CEILING) * tick
        bid = min(bid, book.best_ask - tick)      # post-only: never cross the book
        ask = max(ask, book.best_bid + tick)
        return {
            Side.BUY: bid if inv < self.max_inventory and bid > 0 else None,
            Side.SELL: ask if inv > -self.max_inventory else None,
        }

    def on_books(self, books: List[OrderBook]) -> None:
        want = self.targets(books)
        if want is None:
            return
        for side in (Side.BUY, Side.SELL):
            current = self.engine.find_order(self.portfolio_id, self._coid[side]) if self._coid[side] else None
            live = current is not None and current.is_open
            in_flight = self._coid[side] is not None and current is None
            if in_flight:
                continue                           # wait for the last quote to arrive
            if live and self._price[side] == want[side]:
                continue                           # quote already where we want it
            if live:
                self.engine.cancel_order(self.portfolio_id, current.order_id, uuid.uuid4().hex[:12])
                self.cancels_sent += 1
            self._coid[side] = None
            if want[side] is not None:
                coid = f"mm-{side.value.lower()}-{uuid.uuid4().hex[:10]}"
                self.engine.send_order(OrderRequest(self.exchange, self.trading_pair, side, OrderType.LIMIT,
                                                    self.quote_qty, want[side], self.portfolio_id, coid))
                self._coid[side], self._price[side] = coid, want[side]
                self.quotes_sent += 1

    def cancel_all(self) -> None:
        for side in (Side.BUY, Side.SELL):
            if self._coid[side]:
                o = self.engine.find_order(self.portfolio_id, self._coid[side])
                if o is not None and o.is_open:
                    self.engine.cancel_order(self.portfolio_id, o.order_id, uuid.uuid4().hex[:12])
            self._coid[side] = None
