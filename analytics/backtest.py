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
    python -m analytics.backtest --latency        # rerun at several order delays
    python -m analytics.backtest --compare        # market making vs arbitrage, maker-fee study
    python -m analytics.backtest --replay data/recorded/market.db   # run on RECORDED data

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
from data.replay import RecordedMarket
from data.simulated import SimulatedMarket
from execution.engine import ExecutionEngine
from analytics.metrics import fill_summary, max_drawdown, portfolio_value, sharpe_ratio, slippage_bps
from strategy.arb_trader import ArbTrader
from strategy.market_maker import MarketMaker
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
    mm_pnl: List[float] = field(default_factory=list)          # market maker P&L, same basis
    mm_inventory: List[float] = field(default_factory=list)
    summary: Dict[str, float] = field(default_factory=dict)


def _venues(taker_fee: Optional[Decimal], latency_ms: int, maker_fee: Optional[Decimal] = None) -> dict:
    out = {}
    for k, v in config.VENUES.items():
        if taker_fee is not None:
            v = replace(v, taker_fee=taker_fee, maker_fee=min(v.maker_fee, taker_fee))
        if maker_fee is not None:
            v = replace(v, maker_fee=maker_fee)
        out[k] = replace(v, latency_ms=latency_ms)
    return out


def run_backtest(seconds: int = 3600, seed: int = 42, taker_fee: Optional[Decimal] = None,
                 jump_prob_per_sec: float = 1 / 900, record_every: int = 5,
                 latency_ms: int = 0, step_ms: int = 1000, competition: float = 0.0,
                 arbitrage: bool = True, market_making: bool = False, maker_fee: Optional[Decimal] = None,
                 informed_flow: float = 0.0, mm_params: Optional[dict] = None,
                 replay: Optional[str] = None, trading_pair: str = "BTC/USDT") -> BacktestResult:
    """record_every is in simulated seconds. latency_ms delays every order on every
    exchange; use step_ms=100 (or less) so delays under a second can matter.
    arbitrage / market_making switch each strategy on (separate portfolios).
    replay: path to a database from data/recorder.py; runs on that instead of the simulator
    (seconds, seed and the simulator settings are then ignored)."""
    venues = _venues(taker_fee, latency_ms, maker_fee)
    if replay:
        market = RecordedMarket(replay, trading_pair)
        venues = {k: v for k, v in venues.items() if k in market.exchanges}
        event_groups = market.groups()
        total_steps = market.n_groups
        t0 = None
    else:
        market = SimulatedMarket(seed=seed, jump_prob_per_sec=jump_prob_per_sec, step_ms=step_ms,
                                 competition=competition, informed_flow=informed_flow)
        event_groups = market.run(seconds)
        total_steps = int(round(seconds * 1000 / step_ms))
        t0 = market.start_ms
    pair = market.trading_pair
    base, quote = split_pair(pair)
    engine = ExecutionEngine(venues=venues, run_id=f"bt{seed}")
    pid = "arb"
    for v in venues:
        engine.deposit(pid, v, quote, config.STARTING_QUOTE_PER_VENUE)
        engine.deposit(pid, v, base, config.STARTING_BASE_PER_VENUE[base])
    fees = {k: v.taker_fee for k, v in venues.items()}
    trader = ArbTrader(engine, portfolio_id=pid, fees=fees)
    mm = None
    if market_making and replay and "kraken" not in venues:
        raise ValueError("market making runs on kraken, which is not in this recording")
    if market_making:
        mm = MarketMaker(engine, trading_pair=pair, **(mm_params or {}))
        engine.deposit(mm.portfolio_id, mm.exchange, quote, config.STARTING_QUOTE_PER_VENUE)
        engine.deposit(mm.portfolio_id, mm.exchange, base, config.STARTING_BASE_PER_VENUE[base])
        mm_base0 = config.STARTING_BASE_PER_VENUE[base]
        mm_eq0 = None

    res = BacktestResult(seconds, seed, taker_fee, mids={v: [] for v in venues})
    books: Dict[str, OrderBook] = {}
    start_base = config.STARTING_BASE_PER_VENUE[base] * len(venues)
    ref0 = None
    equity0 = None

    record_ms = record_every * 1000
    next_record = None
    steps_with_opp = 0
    for i, events in enumerate(event_groups, start=1):
        if t0 is None:
            t0 = events[0].receive_ms
        if next_record is None:
            next_record = t0 + record_ms
        for ev in events:
            engine.on_market_event(ev)
            if isinstance(ev, OrderBook):
                books[ev.exchange] = ev
        if ref0 is None and len(books) == len(venues):   # baseline before any strategy acts
            ref0 = sum(b.mid for b in books.values()) / len(books)
            equity0 = portfolio_value(engine.get_portfolio(pid), {base: ref0}, quote)
            if mm is not None:
                mm_eq0 = portfolio_value(engine.get_portfolio(mm.portfolio_id), {base: ref0}, quote)
        if arbitrage:
            seen = find_opportunities(books.values(), fees=fees, min_bps=ZERO)
            res.opportunities_seen += len(seen)
            steps_with_opp += bool(seen)
            trader.on_books(list(books.values()))
        if mm is not None:
            mm.on_books(list(books.values()))
        if i == total_steps:   # let the last in-flight orders arrive
            engine.advance_to(engine.now + latency_ms + 1)
            trader.poll()

        if ref0 is not None and (engine.now >= next_record or i == total_steps):
            while next_record <= engine.now:
                next_record += record_ms
            ref = sum(b.mid for b in books.values()) / len(books)
            eq = portfolio_value(engine.get_portfolio(pid), {base: ref}, quote)
            res.times.append(engine.now)
            for v, b in books.items():
                res.mids[v].append(float(b.mid))
            res.equity.append(float(eq))
            res.strategy_pnl.append(float(eq - equity0 - start_base * (ref - ref0)))
            if mm is not None:
                mm_eq = portfolio_value(engine.get_portfolio(mm.portfolio_id), {base: ref}, quote)
                res.mm_pnl.append(float(mm_eq - mm_eq0 - mm_base0 * (ref - ref0)))
                res.mm_inventory.append(float(mm.inventory()))

    step_s = step_ms / 1000 if not replay else ((engine.now - t0) / 1000 / max(total_steps, 1) if t0 else 0)
    res.seconds_with_opportunity = round(steps_with_opp * step_s)
    if replay:
        res.seconds = round((engine.now - t0) / 1000) if t0 else 0
    res.trades = trader.records
    res.jumps = market.jumps
    fs = fill_summary([f for f in engine.fills if f.portfolio_id == pid])
    pnl = res.strategy_pnl
    res.summary = {
        "data": f"recorded: {replay}" if replay else "simulated",
        "simulated_seconds": res.seconds,
        "taker_fee_bps": float((taker_fee if taker_fee is not None else config.VENUES["binance"].taker_fee) * 10_000),
        "latency_ms": latency_ms,
        "market_step_ms": step_ms,
        "competition": competition,
        "seconds_with_opportunity": res.seconds_with_opportunity,
        "opportunities_seen": res.opportunities_seen,
        "arb_trades": len(trader.records),
        "trades_with_leg_risk": sum(1 for r in trader.records if r.unwind_qty > 0),
        "expected_net_usdt": float(sum((r.expected_net for r in trader.records), ZERO)),
        "realised_pnl_usdt": float(trader.realised_pnl()),
        "latency_cost_usdt": float(sum((r.latency_cost for r in trader.records), ZERO)),
        "strategy_pnl_usdt": pnl[-1] if pnl else 0.0,
        "fees_paid_usdt": float(fs["fees_paid"]),
        "notional_traded_usdt": float(fs["notional_traded"]),
        "avg_slippage_bps": float(slippage_bps([f for f in engine.fills if f.portfolio_id == pid])),
        "max_drawdown_usdt": max_drawdown(pnl),
        "sharpe_annualised": sharpe_ratio([equity0_f + p for p, equity0_f in zip(pnl, [float(equity0)] * len(pnl))],
                                          periods_per_year=365 * 24 * 3600 / record_every) if pnl else 0.0,
        "orders_still_in_flight": engine.in_flight(),
        "price_shocks": len(market.jumps),
        "halted_by_loss_stop": trader.halted,
    }
    if mm is not None:
        mm_fills = [f for f in engine.fills if f.portfolio_id == mm.portfolio_id]
        mfs = fill_summary(mm_fills)
        res.summary.update({
            "maker_fee_bps": float(venues[mm.exchange].maker_fee * 10_000),
            "informed_flow": informed_flow,
            "mm_pnl_usdt": res.mm_pnl[-1] if res.mm_pnl else 0.0,
            "mm_fills": len(mm_fills),
            "mm_maker_fills": sum(1 for f in mm_fills if f.is_maker),
            "mm_volume_usdt": float(mfs["notional_traded"]),
            "mm_fees_usdt": float(mfs["fees_paid"]),
            "mm_pnl_before_fees_usdt": (res.mm_pnl[-1] if res.mm_pnl else 0.0) + float(mfs["fees_paid"]),
            "mm_final_inventory_btc": float(mm.inventory()),
            "mm_max_abs_inventory_btc": float(mm.max_abs_inventory),
            "mm_max_drawdown_usdt": max_drawdown(res.mm_pnl),
            "mm_quotes_sent": mm.quotes_sent,
        })
    return res


def compare_strategies(seconds: int = 3600, seed: int = 42, maker_fees_bps=(0, 0.5, 1, 2, 5, 10),
                       informed_flow: float = 0.5, step_ms: int = 1000) -> List[Dict[str, float]]:
    """Market making at several maker fees, on the same market, with and without informed flow."""
    rows = []
    for informed in (0.0, informed_flow):
        for bps in maker_fees_bps:
            s = run_backtest(seconds, seed, arbitrage=False, market_making=True, step_ms=step_ms,
                             maker_fee=Decimal(str(bps)) / 10_000, informed_flow=informed).summary
            rows.append({"informed_flow": informed, "maker_fee_bps": bps, "mm_fills": s["mm_fills"],
                         "mm_volume_usdt": round(s["mm_volume_usdt"], 2),
                         "mm_pnl_before_fees_usdt": round(s["mm_pnl_before_fees_usdt"], 2),
                         "mm_fees_usdt": round(s["mm_fees_usdt"], 2), "mm_pnl_usdt": round(s["mm_pnl_usdt"], 2),
                         "mm_max_abs_inventory_btc": s["mm_max_abs_inventory_btc"],
                         "mm_max_drawdown_usdt": round(s["mm_max_drawdown_usdt"], 2)})
    return rows


def fee_sensitivity(seconds: int = 3600, seed: int = 42, fees_bps=(0, 2, 5, 10, 20)) -> List[Dict[str, float]]:
    rows = []
    for bps in fees_bps:
        r = run_backtest(seconds, seed, Decimal(bps) / 10_000)
        s = r.summary
        rows.append({k: s[k] for k in ("taker_fee_bps", "seconds_with_opportunity", "arb_trades",
                                       "realised_pnl_usdt", "fees_paid_usdt", "strategy_pnl_usdt",
                                       "max_drawdown_usdt")})
    return rows


def latency_sensitivity(seconds: int = 3600, seed: int = 42, latencies_ms=(0, 100, 250, 500, 1000, 2000),
                        taker_fee: Optional[Decimal] = None, step_ms: int = 100,
                        competition: float = 0.0) -> List[Dict[str, float]]:
    """Same simulated market, same strategy, different order delays."""
    rows = []
    for lat in latencies_ms:
        s = run_backtest(seconds, seed, taker_fee, latency_ms=lat, step_ms=step_ms, competition=competition).summary
        rows.append({k: s[k] for k in ("latency_ms", "arb_trades", "expected_net_usdt", "realised_pnl_usdt",
                                       "latency_cost_usdt", "trades_with_leg_risk", "fees_paid_usdt")})
    return rows


def save(res: BacktestResult, out_dir: str = OUT_DIR) -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "backtest_trades.csv"), "w", newline="") as f:
        cols = ["time_ms", "filled_ms", "trading_pair", "buy_exchange", "sell_exchange", "planned_qty", "expected_net",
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
    ap.add_argument("--latency-ms", type=int, default=0, help="delay every order by this many milliseconds")
    ap.add_argument("--step-ms", type=int, default=None, help="market update interval (default 1000, or 100 with latency)")
    ap.add_argument("--sensitivity", action="store_true", help="rerun at 0, 2, 5, 10, 20 bps fees")
    ap.add_argument("--latency", action="store_true", help="rerun at 0, 100, 250, 500, 1000, 2000 ms delays")
    ap.add_argument("--compare", action="store_true", help="market making vs arbitrage, at several maker fees")
    ap.add_argument("--replay", default=None, help="run on a database recorded by data/recorder.py")
    ap.add_argument("--market-making", action="store_true", help="also run the market maker")
    ap.add_argument("--maker-fee-bps", type=float, default=None)
    ap.add_argument("--competition", type=float, default=0.0,
                    help="share of cross-exchange gaps other arbitrageurs close per second (0 to 1)")
    args = ap.parse_args()

    fee = Decimal(str(args.fee_bps)) / 10_000 if args.fee_bps is not None else None
    step = args.step_ms or (100 if args.latency_ms else 1000)
    maker = Decimal(str(args.maker_fee_bps)) / 10_000 if args.maker_fee_bps is not None else None
    res = run_backtest(args.seconds, args.seed, fee, latency_ms=args.latency_ms, step_ms=step,
                       competition=args.competition, replay=args.replay, market_making=args.market_making,
                       maker_fee=maker)
    save(res)
    print(f"Backtest on {'recorded data ' + args.replay if args.replay else f'{args.seconds}s simulated, seed {args.seed}'}")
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


    if args.latency:
        rows = latency_sensitivity(args.seconds, args.seed, taker_fee=fee, competition=args.competition)
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(os.path.join(OUT_DIR, "latency_sensitivity.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"\nLatency sensitivity (same simulated market, 100 ms updates, competition {args.competition}):")
        print(f"  {'delay ms':>8} {'trades':>7} {'expected':>10} {'realised':>10} {'lost to delay':>14} {'leg risk':>9}")
        for r in rows:
            print(f"  {r['latency_ms']:>8} {r['arb_trades']:>7} {r['expected_net_usdt']:>10,.2f} "
                  f"{r['realised_pnl_usdt']:>10,.2f} {r['latency_cost_usdt']:>14,.2f} {r['trades_with_leg_risk']:>9}")


    if args.compare:
        rows = compare_strategies(args.seconds, args.seed)
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(os.path.join(OUT_DIR, "market_making.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"\nMarket making on kraken (arbitrage on the same market made {res.summary['realised_pnl_usdt']:,.2f} USDT):")
        print(f"  {'informed':>8} {'maker bps':>9} {'fills':>6} {'before fees':>12} {'fees':>9} {'P&L':>9} {'max |inv|':>9}")
        for r in rows:
            print(f"  {r['informed_flow']:>8} {r['maker_fee_bps']:>9} {r['mm_fills']:>6} {r['mm_pnl_before_fees_usdt']:>12,.2f} "
                  f"{r['mm_fees_usdt']:>9,.2f} {r['mm_pnl_usdt']:>9,.2f} {r['mm_max_abs_inventory_btc']:>9.3f}")


if __name__ == "__main__":
    main()
