"""
Live arbitrage runner. Owner: Lance.  (Playbook step 1.5)

Every few seconds:
  1. get the latest order books from data/feeds.py
  2. run the arbitrage detector on them
  3. print and append every opportunity to a CSV file

It does NOT trade yet. Step 2.1 adds sending orders to Will's execution engine.

Run it (needs internet and Kirsten + Matthew's feed working):
    python -m strategy.live_runner
    python -m strategy.live_runner --min-bps 0 --minutes 30
Stop it any time with Ctrl+C.
"""

from __future__ import annotations

import argparse
import csv
import os
import time
from dataclasses import asdict, fields
from typing import Callable, Iterable, List, Optional

from core import config
from core.models import ArbOpportunity, OrderBook
from strategy.arbitrage import describe, find_opportunities

CSV_COLUMNS = [f.name for f in fields(ArbOpportunity)]

GetBooks = Callable[[], Iterable[OrderBook]]


def log_opportunities(opps: List[ArbOpportunity], path: str) -> None:
    """Append opportunities to a CSV file, writing the header if it's new."""
    if not opps:
        return
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    is_new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        if is_new:
            writer.writeheader()
        for opp in opps:
            writer.writerow(asdict(opp))


def run_once(
    get_books: GetBooks,
    csv_path: str = config.OPPORTUNITIES_CSV,
    min_bps: float = config.MIN_ARB_BPS,
    max_quantity: Optional[float] = None,
) -> List[ArbOpportunity]:
    """One cycle: fetch books, detect, log. Returns what it found."""
    books = list(get_books())
    opps = find_opportunities(books, min_bps=min_bps, max_quantity=max_quantity)
    log_opportunities(opps, csv_path)
    return opps


def live_books() -> List[OrderBook]:
    """Latest books for every symbol in config, from Kirsten + Matthew's feed."""
    from data.feeds import snapshot_all  # imported here so tests don't need ccxt

    books: List[OrderBook] = []
    for symbol in config.SYMBOLS:
        books.extend(snapshot_all(symbol=symbol))
    return books


def main() -> None:
    parser = argparse.ArgumentParser(description="Log live cross-exchange arbitrage opportunities.")
    parser.add_argument("--min-bps", type=float, default=config.MIN_ARB_BPS,
                        help="only log opportunities at least this profitable (default from config)")
    parser.add_argument("--minutes", type=float, default=None, help="stop after this many minutes")
    parser.add_argument("--csv", default=config.OPPORTUNITIES_CSV, help="where to log")
    args = parser.parse_args()

    stop_at = time.time() + args.minutes * 60 if args.minutes else None
    cycles = found = 0
    print(f"Polling {config.VENUES} for {config.SYMBOLS} every {config.POLL_SECONDS}s. Ctrl+C to stop.")
    try:
        while stop_at is None or time.time() < stop_at:
            started = time.time()
            opps = run_once(live_books, args.csv, args.min_bps)
            cycles += 1
            found += len(opps)
            for opp in opps:
                print(describe(opp))
            if cycles % 12 == 0:
                print(f"[{cycles} cycles, {found} opportunities so far]")
            time.sleep(max(0.0, config.POLL_SECONDS - (time.time() - started)))
    except KeyboardInterrupt:
        pass
    print(f"\nStopped after {cycles} cycles; {found} opportunities logged to {args.csv}")


if __name__ == "__main__":
    main()
