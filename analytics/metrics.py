"""
Portfolio and performance metrics. Owner: Aarth.

Values a portfolio held across several exchanges, and turns an equity curve into
the standard strategy statistics.

Valuation uses ONE reference price per asset (the average mid across exchanges),
so moving coins between exchanges never creates fake profit.
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Dict, List, Sequence

from core.models import ZERO, Fill, PortfolioSnapshot, Side


def portfolio_value(snapshot: PortfolioSnapshot, prices: Dict[str, Decimal], quote: str = "USDT") -> Decimal:
    """Total value in quote currency. prices maps base asset -> reference price."""
    total = ZERO
    for (_, asset), bal in snapshot.balances.items():
        if asset == quote:
            total += bal.total
        elif asset in prices:
            total += bal.total * prices[asset]
    return total


def max_drawdown(equity: Sequence[float]) -> float:
    """Largest peak-to-trough fall, in the same units as equity (e.g. USDT)."""
    peak, worst = -math.inf, 0.0
    for x in equity:
        peak = max(peak, x)
        worst = max(worst, peak - x)
    return worst


def sharpe_ratio(equity: Sequence[float], periods_per_year: float) -> float:
    """Annualised Sharpe ratio of per-period P&L changes, scaled by starting equity.
    Risk-free rate taken as zero over these short horizons."""
    if len(equity) < 3 or equity[0] == 0:
        return 0.0
    rets = [(b - a) / equity[0] for a, b in zip(equity, equity[1:])]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    if var == 0:
        return 0.0
    return mean / math.sqrt(var) * math.sqrt(periods_per_year)


def fill_summary(fills: List[Fill]) -> Dict[str, Decimal]:
    bought = sum((f.quantity for f in fills if f.side is Side.BUY), ZERO)
    sold = sum((f.quantity for f in fills if f.side is Side.SELL), ZERO)
    return {
        "fills": Decimal(len(fills)),
        "notional_traded": sum((f.notional for f in fills), ZERO),
        "fees_paid": sum((f.fee for f in fills), ZERO),
        "base_bought": bought,
        "base_sold": sold,
        "net_base_change": bought - sold,
    }


def slippage_bps(fills: List[Fill]) -> Decimal:
    """Average cost versus the best price on arrival, in basis points (positive = worse)."""
    num = den = ZERO
    for f in fills:
        if f.arrival_best_price is None or f.is_maker:
            continue
        diff = (f.price - f.arrival_best_price) if f.side is Side.BUY else (f.arrival_best_price - f.price)
        num += diff * f.quantity
        den += f.arrival_best_price * f.quantity
    return num / den * 10_000 if den else ZERO
