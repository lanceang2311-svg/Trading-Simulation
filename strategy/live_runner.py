"""
Live arbitrage runner. Owner: Lance.  (Playbook steps 1.5 and 2.1)

Every few seconds:
  1. get the latest order books (live exchanges, or the simulated market)
  2. run the arbitrage detector and log every opportunity to a CSV file
  3. with --trade: paper-trade the best one on the simulated execution engine

    python -m strategy.live_runner                       # log live opportunities
    python -m strategy.live_runner --trade --minutes 30  # paper-trade on live prices
    python -m strategy.live_runner --source sim --trade  # same, on the simulated market

Stop any time with Ctrl+C. Real exchanges need internet access from your laptop.
"""

from __future__ import annotations

import argparse
import csv
import os
import time
from dataclasses import asdict, fields
from decimal import Decimal
from typing import Callable, Iterable, List

from core import config
from core.models import ArbOpportunity, OrderBook, now_ms, split_pair
from strategy.arbitrage import describe, find_opportunities

CSV_COLUMNS = [f.name for f in fields(ArbOpportunity)]
GetBooks = Callable[[], Iterable[OrderBook]]


def log_opportunities(opps: List[ArbOpportunity], path: str) -> None:
    if not opps:
        return
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    is_new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        if is_new:
            w.writeheader()
        for opp in opps:
            w.writerow({k: str(v) for k, v in asdict(opp).items()})


def run_once(get_books: GetBooks, csv_path: str = config.OPPORTUNITIES_CSV,
             min_bps: Decimal = config.MIN_ARB_BPS) -> List[ArbOpportunity]:
    """One cycle: fetch books, detect, log. Returns what it found."""
    opps = find_opportunities(list(get_books()), min_bps=min_bps)
    log_opportunities(opps, csv_path)
    return opps


def live_books() -> List[OrderBook]:
    from data.feeds import snapshot_all
    books: List[OrderBook] = []
    for pair in config.SYMBOLS:
        books.extend(snapshot_all(trading_pair=pair))
    return books


def main() -> None:
    ap = argparse.ArgumentParser(description="Log (and optionally paper-trade) cross-exchange arbitrage.")
    ap.add_argument("--source", choices=["live", "sim"], default="live")
    ap.add_argument("--trade", action="store_true", help="paper-trade opportunities on the simulated engine")
    ap.add_argument("--min-bps", type=Decimal, default=config.MIN_ARB_BPS)
    ap.add_argument("--minutes", type=float, default=None)
    ap.add_argument("--csv", default=config.OPPORTUNITIES_CSV)
    args = ap.parse_args()

    if args.source == "sim":
        from data.simulated import SimulatedMarket
        market = SimulatedMarket(seed=int(time.time()))
        latest = {}

        def get_books():
            for ev in market.step():
                if isinstance(ev, OrderBook):
                    latest[ev.exchange] = ev
                if engine is not None:
                    engine.on_market_event(ev)
            return list(latest.values())
        poll = 0.2
    else:
        get_books, poll = live_books, config.POLL_SECONDS

    engine = trader = None
    if args.trade:
        from execution.engine import ExecutionEngine
        from strategy.arb_trader import ArbTrader
        engine = ExecutionEngine(clock=now_ms if args.source == "live" else None)
        for v in config.VENUES:
            for pair in config.SYMBOLS:
                base, quote = split_pair(pair)
                engine.deposit("arb", v, base, config.STARTING_BASE_PER_VENUE[base])
            engine.deposit("arb", v, "USDT", config.STARTING_QUOTE_PER_VENUE)
        trader = ArbTrader(engine)

    stop_at = time.time() + args.minutes * 60 if args.minutes else None
    cycles = found = 0
    print(f"Source: {args.source}. Polling every {poll}s. Trading: {args.trade}. Ctrl+C to stop.")
    try:
        while stop_at is None or time.time() < stop_at:
            started = time.time()
            books = list(get_books())
            if args.source == "live" and engine is not None:
                for b in books:
                    engine.on_market_event(b)
            opps = run_once(lambda: books, args.csv, args.min_bps)
            cycles += 1
            found += len(opps)
            for opp in opps:
                print(describe(opp))
            if trader is not None:
                rec = trader.on_books(books)
                if rec:
                    print(f"  TRADED {rec.planned_qty} {rec.trading_pair}: realised {rec.realised:,.2f} USDT ({rec.note})")
            if cycles % 50 == 0:
                extra = f", realised P&L {trader.realised_pnl():,.2f}" if trader else ""
                print(f"[{cycles} cycles, {found} opportunities{extra}]")
            time.sleep(max(0.0, poll - (time.time() - started)))
    except KeyboardInterrupt:
        pass
    extra = f"; {len(trader.records)} trades, realised P&L {trader.realised_pnl():,.2f} USDT" if trader else ""
    print(f"\nStopped after {cycles} cycles; {found} opportunities logged to {args.csv}{extra}")


if __name__ == "__main__":
    main()
