"""
Arbitrage trader. Owner: Lance.  (Playbook steps 2.1–2.3)

Turns detected opportunities into real simulated trades on the execution engine:

1. Size the trade by what we actually hold: USDT on the buy exchange, coins on the
   sell exchange, and the per-trade risk limit in config.MAX_ARB_QTY.
2. Round the size down to the venue's quantity step.
3. Send both legs as MARKET orders with their own client_order_id.
4. Check both outcomes. If one leg filled more than the other (leg risk), unwind the
   difference on the same exchange so we're not left with an unhedged position.
5. Stop trading if the daily loss stop is hit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import List, Optional

from core import config
from core.models import ZERO, ArbOpportunity, Order, OrderRequest, OrderStatus, OrderType, Side, split_pair
from execution.engine import ExecutionEngine
from strategy.arbitrage import find_opportunities


@dataclass
class ArbTradeRecord:
    time_ms: int
    trading_pair: str
    buy_exchange: str
    sell_exchange: str
    planned_qty: Decimal
    expected_net: Decimal
    buy_filled: Decimal
    sell_filled: Decimal
    buy_cost: Decimal          # quote spent including fees
    sell_proceeds: Decimal     # quote received after fees
    unwind_qty: Decimal = ZERO
    unwind_pnl: Decimal = ZERO
    note: str = ""

    @property
    def realised(self) -> Decimal:
        """Cash P&L of the matched legs plus any unwind."""
        matched = min(self.buy_filled, self.sell_filled)
        if matched == 0:
            return self.unwind_pnl
        buy_px = self.buy_cost / self.buy_filled if self.buy_filled else ZERO
        sell_px = self.sell_proceeds / self.sell_filled if self.sell_filled else ZERO
        return matched * (sell_px - buy_px) + self.unwind_pnl


@dataclass
class ArbTrader:
    engine: ExecutionEngine
    portfolio_id: str = "arb"
    min_bps: Decimal = config.MIN_ARB_BPS
    fees: Optional[dict] = None
    records: List[ArbTradeRecord] = field(default_factory=list)
    halted: bool = False

    def realised_pnl(self) -> Decimal:
        return sum((r.realised for r in self.records), ZERO)

    def safe_quantity(self, opp: ArbOpportunity) -> Decimal:
        """Largest quantity we can afford on both legs, within risk limits, rounded to step."""
        base, quote = split_pair(opp.trading_pair)
        snap = self.engine.get_portfolio(self.portfolio_id)
        fee = config.VENUES[opp.buy_exchange].taker_fee
        cash = snap.available(opp.buy_exchange, quote)
        coins = snap.available(opp.sell_exchange, base)
        limit = config.MAX_ARB_QTY.get(opp.trading_pair, opp.quantity)
        # 0.995 leaves headroom in case the walk ends at a slightly worse price
        q = min(opp.quantity, coins, limit, cash * Decimal("0.995") / (opp.avg_buy_price * (1 + fee)))
        step = max(config.VENUES[opp.buy_exchange].qty_step, config.VENUES[opp.sell_exchange].qty_step)
        q = (q / step).to_integral_value(rounding=ROUND_DOWN) * step
        min_q = max(config.VENUES[opp.buy_exchange].min_qty, config.VENUES[opp.sell_exchange].min_qty)
        return q if q >= min_q else ZERO

    def on_books(self, books) -> Optional[ArbTradeRecord]:
        """Look for the best opportunity in these books and trade it. One trade per call."""
        if self.halted:
            return None
        opps = find_opportunities(books, fees=self.fees, min_bps=self.min_bps)
        for opp in opps:
            q = self.safe_quantity(opp)
            if q > 0:
                return self.execute(opp, q)
        return None

    def execute(self, opp: ArbOpportunity, qty: Decimal) -> ArbTradeRecord:
        buy_req, sell_req = opp.to_orders(qty, self.portfolio_id)
        buy = self.engine.submit_order(buy_req)
        sell = self.engine.submit_order(sell_req)
        rec = ArbTradeRecord(self.engine.now, opp.trading_pair, opp.buy_exchange, opp.sell_exchange, qty,
                             opp.net_profit * qty / opp.quantity, buy.filled_qty, sell.filled_qty,
                             self._cash(buy), self._cash(sell))
        notes = [f"buy {buy.status.value}", f"sell {sell.status.value}"]
        diff = buy.filled_qty - sell.filled_qty
        if diff != 0:
            rec.unwind_qty, rec.unwind_pnl = self._unwind(opp, diff, buy, sell)
            notes.append(f"leg risk: unwound {abs(diff)}")
        rec.note = "; ".join(notes)
        self.records.append(rec)
        if self.realised_pnl() < -config.DAILY_LOSS_STOP:
            self.halted = True
        return rec

    def _cash(self, order: Order) -> Decimal:
        """Quote spent (buy, incl. fees) or received (sell, after fees) for an order."""
        fills = [f for f in self.engine.fills if f.order_id == order.order_id]
        if order.request.side is Side.BUY:
            return sum((f.notional + f.fee for f in fills), ZERO)
        return sum((f.notional - f.fee for f in fills), ZERO)

    def _unwind(self, opp: ArbOpportunity, diff: Decimal, buy: Order, sell: Order):
        """Flatten the unmatched quantity on the exchange where the extra leg filled."""
        if diff > 0:   # bought more than we sold: sell the extra back where we bought it
            req = OrderRequest(opp.buy_exchange, opp.trading_pair, Side.SELL, OrderType.MARKET, diff,
                               portfolio_id=self.portfolio_id, client_order_id=buy.request.client_order_id + "-unwind")
            entry = self._cash(buy) / buy.filled_qty
        else:          # sold more than we bought: buy the shortfall back where we sold
            req = OrderRequest(opp.sell_exchange, opp.trading_pair, Side.BUY, OrderType.MARKET, -diff,
                               portfolio_id=self.portfolio_id, client_order_id=sell.request.client_order_id + "-unwind")
            entry = self._cash(sell) / sell.filled_qty
        o = self.engine.submit_order(req)
        if o.filled_qty == 0:
            return ZERO, ZERO
        exit_px = self._cash(o) / o.filled_qty
        pnl = (exit_px - entry) * o.filled_qty if diff > 0 else (entry - exit_px) * o.filled_qty
        return o.filled_qty, pnl
