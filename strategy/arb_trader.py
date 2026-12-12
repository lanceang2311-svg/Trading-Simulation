"""
Arbitrage trader. Owner: Lance.  (Playbook steps 2.1–2.3, 3.2)

Turns detected opportunities into simulated trades on the execution engine:

1. Size the trade by what we actually hold: USDT on the buy exchange, coins on the
   sell exchange, and the per-trade risk limit in config.MAX_ARB_QTY.
2. Round the size down to the venue's quantity step.
3. Send both legs as MARKET orders, each with its own client_order_id.
4. With latency, the legs are "in flight" and fill against the book as it is when they
   ARRIVE. The trader waits for both outcomes before doing anything else.
5. If one leg filled more than the other (leg risk), unwind the difference on the same
   exchange so we're not left with an unhedged position.
6. Stop trading if the daily loss stop is hit.

Only one trade is in flight at a time, so in-flight orders can't spend the same money twice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import List, Optional

from core import config
from core.models import ZERO, ArbOpportunity, Order, OrderRequest, OrderType, Side, split_pair
from execution.engine import ExecutionEngine
from strategy.arbitrage import evaluate_pair, find_opportunities


@dataclass
class ArbTradeRecord:
    time_ms: int               # when we decided to trade
    trading_pair: str
    buy_exchange: str
    sell_exchange: str
    planned_qty: Decimal
    expected_net: Decimal      # net profit the detector expected, on the books it saw
    buy_filled: Decimal
    sell_filled: Decimal
    buy_cost: Decimal          # quote spent including fees
    sell_proceeds: Decimal     # quote received after fees
    filled_ms: int = 0         # when the last leg was processed
    unwind_qty: Decimal = ZERO
    unwind_pnl: Decimal = ZERO
    note: str = ""

    @property
    def realised(self) -> Decimal:
        """Cash P&L of the matched legs plus any unwind."""
        matched = min(self.buy_filled, self.sell_filled)
        if matched == 0:
            return self.unwind_pnl
        buy_px = self.buy_cost / self.buy_filled
        sell_px = self.sell_proceeds / self.sell_filled
        return matched * (sell_px - buy_px) + self.unwind_pnl

    @property
    def latency_cost(self) -> Decimal:
        """How much less we made than the detector expected (positive = worse)."""
        return self.expected_net - self.realised


@dataclass
class _InFlight:
    opp: ArbOpportunity
    qty: Decimal
    buy_coid: str
    sell_coid: str
    decided_ms: int
    record: Optional[ArbTradeRecord] = None
    unwind_coid: Optional[str] = None
    unwind_entry: Decimal = ZERO
    unwind_long: bool = True   # True = we hold extra coins and sell them back


@dataclass
class ArbTrader:
    engine: ExecutionEngine
    portfolio_id: str = "arb"
    min_bps: Decimal = config.MIN_ARB_BPS
    fees: Optional[dict] = None
    records: List[ArbTradeRecord] = field(default_factory=list)
    halted: bool = False
    _pending: List[_InFlight] = field(default_factory=list)

    def realised_pnl(self) -> Decimal:
        return sum((r.realised for r in self.records), ZERO)

    @property
    def busy(self) -> bool:
        return bool(self._pending)

    def safe_quantity(self, opp: ArbOpportunity) -> Decimal:
        """Largest quantity we can afford on both legs, within risk limits, rounded to step."""
        base, quote = split_pair(opp.trading_pair)
        venues = self.engine.venues
        snap = self.engine.get_portfolio(self.portfolio_id)
        cash = snap.available(opp.buy_exchange, quote)
        coins = snap.available(opp.sell_exchange, base)
        limit = config.MAX_ARB_QTY.get(opp.trading_pair, opp.quantity)
        # 0.995 leaves headroom in case the walk ends at a slightly worse price
        q = min(opp.quantity, coins, limit,
                cash * Decimal("0.995") / (opp.avg_buy_price * (1 + venues[opp.buy_exchange].taker_fee)))
        step = max(venues[opp.buy_exchange].qty_step, venues[opp.sell_exchange].qty_step)
        q = (q / step).to_integral_value(rounding=ROUND_DOWN) * step
        min_q = max(venues[opp.buy_exchange].min_qty, venues[opp.sell_exchange].min_qty)
        return q if q >= min_q else ZERO

    def on_books(self, books) -> Optional[ArbTradeRecord]:
        """Check in-flight trades, then trade the best new opportunity if free.
        Returns the most recently completed trade record, if one completed."""
        done = self.poll()
        if not self.halted and not self.busy:
            books = list(books)
            for opp in find_opportunities(books, fees=self.fees, min_bps=self.min_bps):
                q = self.safe_quantity(opp)
                if q > 0:
                    if q < opp.quantity:   # re-price exactly for the size we can actually trade
                        opp = self._reprice(opp, q, books) or opp
                    rec = self.execute(opp, q)
                    if rec is not None:
                        done.append(rec)
                    break
        return done[-1] if done else None

    def _reprice(self, opp: ArbOpportunity, qty: Decimal, books) -> Optional[ArbOpportunity]:
        by_ex = {b.exchange: b for b in books if b.trading_pair == opp.trading_pair}
        fees = self.fees or {k: v.taker_fee for k, v in self.engine.venues.items()}
        return evaluate_pair(by_ex[opp.buy_exchange], by_ex[opp.sell_exchange],
                             fees[opp.buy_exchange], fees[opp.sell_exchange], max_quantity=qty)

    def execute(self, opp: ArbOpportunity, qty: Decimal) -> Optional[ArbTradeRecord]:
        """Send both legs. With zero latency the trade completes at once and is returned."""
        buy_req, sell_req = opp.to_orders(qty, self.portfolio_id)
        self._pending.append(_InFlight(opp, qty, buy_req.client_order_id, sell_req.client_order_id, self.engine.now))
        self.engine.send_order(buy_req)
        self.engine.send_order(sell_req)
        done = self.poll()
        return done[-1] if done else None

    def poll(self) -> List[ArbTradeRecord]:
        """Advance every in-flight trade whose orders have been processed."""
        finished: List[ArbTradeRecord] = []
        progress = True
        while progress:
            progress = False
            for p in list(self._pending):
                if p.record is None:
                    buy = self.engine.find_order(self.portfolio_id, p.buy_coid)
                    sell = self.engine.find_order(self.portfolio_id, p.sell_coid)
                    if buy is None or sell is None or buy.is_open or sell.is_open:
                        continue
                    p.record = ArbTradeRecord(
                        p.decided_ms, p.opp.trading_pair, p.opp.buy_exchange, p.opp.sell_exchange, p.qty,
                        p.opp.net_profit * p.qty / p.opp.quantity, buy.filled_qty, sell.filled_qty,
                        self._cash(buy), self._cash(sell), max(buy.updated_ms, sell.updated_ms),
                        note=f"buy {buy.status.value}; sell {sell.status.value}")
                    diff = buy.filled_qty - sell.filled_qty
                    if diff != 0:
                        self._send_unwind(p, diff, buy, sell)
                    progress = True
                    if p.unwind_coid is None:
                        finished.append(self._finish(p))
                else:
                    u = self.engine.find_order(self.portfolio_id, p.unwind_coid)
                    if u is None or u.is_open:
                        continue
                    if u.filled_qty > 0:
                        exit_px = self._cash(u) / u.filled_qty
                        p.record.unwind_qty = u.filled_qty
                        p.record.unwind_pnl = ((exit_px - p.unwind_entry) if p.unwind_long
                                               else (p.unwind_entry - exit_px)) * u.filled_qty
                    p.record.note += f"; leg risk: unwound {u.filled_qty}"
                    finished.append(self._finish(p))
                    progress = True
        return finished

    def _finish(self, p: _InFlight) -> ArbTradeRecord:
        self._pending.remove(p)
        self.records.append(p.record)
        if self.realised_pnl() < -config.DAILY_LOSS_STOP:
            self.halted = True
        return p.record

    def _send_unwind(self, p: _InFlight, diff: Decimal, buy: Order, sell: Order) -> None:
        """Flatten the unmatched quantity on the exchange where the extra leg filled."""
        if diff > 0:   # bought more than we sold: sell the extra back where we bought it
            req = OrderRequest(p.opp.buy_exchange, p.opp.trading_pair, Side.SELL, OrderType.MARKET, diff,
                               portfolio_id=self.portfolio_id, client_order_id=p.buy_coid + "-unwind")
            p.unwind_entry, p.unwind_long = self._cash(buy) / buy.filled_qty, True
        else:          # sold more than we bought: buy the shortfall back where we sold
            req = OrderRequest(p.opp.sell_exchange, p.opp.trading_pair, Side.BUY, OrderType.MARKET, -diff,
                               portfolio_id=self.portfolio_id, client_order_id=p.sell_coid + "-unwind")
            p.unwind_entry, p.unwind_long = self._cash(sell) / sell.filled_qty, False
        p.unwind_coid = req.client_order_id
        self.engine.send_order(req)

    def _cash(self, order: Order) -> Decimal:
        """Quote spent (buy, incl. fees) or received (sell, after fees) for an order."""
        fills = [f for f in self.engine.fills if f.order_id == order.order_id]
        if order.request.side is Side.BUY:
            return sum((f.notional + f.fee for f in fills), ZERO)
        return sum((f.notional - f.fee for f in fills), ZERO)
