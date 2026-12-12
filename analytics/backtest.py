"""
End-to-end backtest. Owner: Aarth.

Runs the WHOLE pipeline on the simulated market:

    simulated exchanges -> execution engine <- arbitrage trader
                                 |
                          fills, balances -> metrics

and answers the project's research question: does cross-exchange arbitrage
survive fees? Uses exactly the same engine and strategy code as live trading.

    python -m analytics.backtest                  # 1 simulated hour
    python -m analytics.backtest --seconds 7200 --seed 7
    python -m analytics.backtest --sensitivity    # rerun at several fee levels

Results are written to data/recorded/.
"""

from __future__ import annotations

import argparse
import csv
import os
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from typing import Dict, List, Optional

from core import config
from core.models import ZERO, OrderBook, split_pair
from data.simulated import SimulatedMarket
from execution.engine import ExecutionEngine
from analytics.metrics import fill_summary, max_drawdown, portfolio_value, sharpe_ratio, slippage_bps
from strategy.arb_trader import ArbTrader
from strategy.arbitrage import find_opportunities

OUT_DIR = "data/recorded"


@dataclass
class BacktestResult:
    seconds: int
    seed: int
    taker_fee: Optional[Decimal]
    times: List[int] = field(default_factory=list)
    mids: Dict[str, List[float]] = field(default_factory=dict)
    equity: List[float] = field(default_factory=list)
    strategy_pnl: List[float] = field(default_factory=list)   # equity P&L minus buy-and-hold coin moves
    opportunities_seen: int = 0
    seconds_with_opportunity: int = 0
    trades: list = field(default_factory=list)
    jumps: list = field(default_factory=list)
    summary: Dict[str, float] = field(default_factory=dict)


def _venues_with_fee(taker_fee: Optional[Decimal]) -> dict:
    if taker_fee is None:
        return dict(config.VENUES)
    return {k: replace(v, taker_fee=taker_fee, maker_fee=min(v.maker_fee, taker_fee)) for k, v in config.VENUES.items()}


def run_backtest(seconds: int = 3600, seed: int = 42, taker_fee: Optional[Decimal] = None,
                 jump_prob_per_sec: float = 1 / 900, record_every: int = 5) -> BacktestResult:
    venues = _venues_with_fee(taker_fee)
    market = SimulatedMarket(seed=seed, jump_prob_per_sec=jump_prob_per_sec)
    pair = market.trading_pair
    base, quote = split_pair(pair)
    engine = ExecutionEngine(venues=venues, run_id=f"bt{seed}")
    pid = "arb"
    for v in venues:
        engine.deposit(pid, v, quote, config.STARTING_QUOTE_PER_VENUE)
        engine.deposit(pid, v, base, config.STARTING_BASE_PER_VENUE[base])
    fees = {k: v.taker_fee for k, v in venues.items()}
    trader = ArbTrader(engine, portfolio_id=pid, fees=fees)

    res = BacktestResult(seconds, seed, taker_fee, mids={v: [] for v in venues})
    books: Dict[str, OrderBook] = {}
    start_base = config.STARTING_BASE_PER_VENUE[base] * len(venues)
    ref0 = None
    equity0 = None

    for i, events in enumerate(market.run(seconds), start=1):
        for ev in events:
            engine.on_market_event(ev)
            if isinstance(ev, OrderBook):
                books[ev.exchange] = ev
        seen = find_opportunities(books.values(), fees=fees, min_bps=ZERO)
        res.opportunities_seen += len(seen)
        res.seconds_with_opportunity += bool(seen)
        trader.on_books(list(books.values()))

        if i % record_every == 0 or i == seconds:
            ref = sum(b.mid for b in books.values()) / len(books)
            eq = portfolio_value(engine.get_portfolio(pid), {base: ref}, quote)
            if ref0 is None:
                ref0, equity0 = ref, eq
            res.times.append(engine.now)
            for v, b in books.items():
                res.mids[v].append(float(b.mid))
            res.equity.append(float(eq))
            res.strategy_pnl.append(float(eq - equity0 - start_base * (ref - ref0)))

    res.trades = trader.records
    res.jumps = market.jumps
    fs = fill_summary([f for f in engine.fills if f.portfolio_id == pid])
    pnl = res.strategy_pnl
    res.summary = {
        "simulated_seconds": seconds,
        "taker_fee_bps": float((taker_fee if taker_fee is not None else config.VENUES["binance"].taker_fee) * 10_000),
        "seconds_with_opportunity": res.seconds_with_opportunity,
        "opportunities_seen": res.opportunities_seen,
        "arb_trades": len(trader.records),
        "trades_with_leg_risk": sum(1 for r in trader.records if r.unwind_qty > 0),
        "expected_net_usdt": float(sum((r.expected_net for r in trader.records), ZERO)),
        "realised_pnl_usdt": float(trader.realised_pnl()),
        "strategy_pnl_usdt": pnl[-1] if pnl else 0.0,
        "fees_paid_usdt": float(fs["fees_paid"]),
        "notional_traded_usdt": float(fs["notional_traded"]),
        "avg_slippage_bps": float(slippage_bps([f for f in engine.fills if f.portfolio_id == pid])),
        "max_drawdown_usdt": max_drawdown(pnl),
        "sharpe_annualised": sharpe_ratio([equity0_f + p for p, equity0_f in zip(pnl, [float(equity0)] * len(pnl))],
                                          periods_per_year=365 * 24 * 3600 / record_every) if pnl else 0.0,
        "price_shocks": len(market.jumps),
        "halted_by_loss_stop": trader.halted,
    }
    return res


def fee_sensitivity(seconds: int = 3600, seed: int = 42, fees_bps=(0, 2, 5, 10, 20)) -> List[Dict[str, float]]:
    rows = []
    for bps in fees_bps:
        r = run_backtest(seconds, seed, Decimal(bps) / 10_000)
        s = r.summary
        rows.append({k: s[k] for k in ("taker_fee_bps", "seconds_with_opportunity", "arb_trades",
                                       "realised_pnl_usdt", "fees_paid_usdt", "strategy_pnl_usdt",
                                       "max_drawdown_usdt")})
    return rows


def save(res: BacktestResult, out_dir: str = OUT_DIR) -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "backtest_trades.csv"), "w", newline="") as f:
        cols = ["time_ms", "trading_pair", "buy_exchange", "sell_exchange", "planned_qty", "expected_net",
                "buy_filled", "sell_filled", "buy_cost", "sell_proceeds", "unwind_qty", "unwind_pnl", "note"]
        w = csv.DictWriter(f, fieldnames=cols + ["realised"])
        w.writeheader()
        for t in res.trades:
            row = {k: v for k, v in asdict(t).items() if k in cols}
            row["realised"] = t.realised
            w.writerow(row)
    with open(os.path.join(out_dir, "backtest_equity.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_ms", "equity_usdt", "strategy_pnl_usdt"] + [f"mid_{v}" for v in res.mids])
        for i, t in enumerate(res.times):
            w.writerow([t, res.equity[i], res.strategy_pnl[i]] + [res.mids[v][i] for v in res.mids])


def main() -> None:
    ap = argparse.ArgumentParser(description="Backtest the arbitrage strategy on the simulated market.")
    ap.add_argument("--seconds", type=int, default=3600)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--fee-bps", type=float, default=None, help="override every venue's taker fee")
    ap.add_argument("--sensitivity", action="store_true", help="rerun at 0, 2, 5, 10, 20 bps fees")
    args = ap.parse_args()

    fee = Decimal(str(args.fee_bps)) / 10_000 if args.fee_bps is not None else None
    res = run_backtest(args.seconds, args.seed, fee)
    save(res)
    print(f"Backtest: {args.seconds}s simulated, seed {args.seed}")
    for k, v in res.summary.items():
        print(f"  {k:28s} {v:,.4f}" if isinstance(v, float) else f"  {k:28s} {v}")
    print(f"Saved trades and equity curve to {OUT_DIR}/")

    if args.sensitivity:
        rows = fee_sensitivity(args.seconds, args.seed)
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(os.path.join(OUT_DIR, "fee_sensitivity.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print("\nFee sensitivity (same simulated market each time):")
        print(f"  {'fee bps':>8} {'sec w/ opp':>10} {'trades':>7} {'realised':>11} {'fees paid':>10} {'strategy P&L':>13}")
        for r in rows:
            print(f"  {r['taker_fee_bps']:>8.0f} {r['seconds_with_opportunity']:>10} {r['arb_trades']:>7} "
                  f"{r['realised_pnl_usdt']:>11,.2f} {r['fees_paid_usdt']:>10,.2f} {r['strategy_pnl_usdt']:>13,.2f}")


if __name__ == "__main__":
    main()
