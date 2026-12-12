"""
Data-quality report for a recording made by data/recorder.py.

    python -m data.quality                       # default: data/recorded/market.db
    python -m data.quality --db other.db

Run it before trusting any backtest on recorded data. It flags missing exchanges,
long gaps, bad (crossed or invalid) books, trades without an aggressor side, and
recording errors, and shows how far apart the exchanges' prices usually are.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from decimal import Decimal
from typing import Dict, List

from data.recorder import DEFAULT_DB

MAX_GAP_S = 60          # a longer silence on one exchange is flagged
MAX_BAD_SHARE = 0.01    # more than 1% bad books is flagged


def _mid_spread(bids: str, asks: str):
    b, a = json.loads(bids), json.loads(asks)
    if not b or not a:
        return None, None
    bb, ba = Decimal(b[0][0]), Decimal(a[0][0])
    mid = (bb + ba) / 2
    return mid, float((ba - bb) / mid * 10_000)


def report(db_path: str, trading_pair: str = "BTC/USDT", bucket_s: int = 5) -> Dict:
    conn = sqlite3.connect(db_path)
    out: Dict = {"trading_pair": trading_pair, "exchanges": {}, "warnings": []}
    rows = conn.execute("SELECT exchange, receive_ms, valid, bids, asks FROM books WHERE trading_pair=? "
                        "ORDER BY exchange, receive_ms", (trading_pair,)).fetchall()
    if not rows:
        out["warnings"].append(f"No {trading_pair} order books recorded.")
        return out

    by_ex: Dict[str, list] = {}
    for ex, t, valid, bids, asks in rows:
        by_ex.setdefault(ex, []).append((t, valid, bids, asks))

    buckets: Dict[int, Dict[str, Decimal]] = {}
    for ex, recs in by_ex.items():
        times = [r[0] for r in recs]
        gaps = [(b - a) / 1000 for a, b in zip(times, times[1:])]
        bad = sum(1 for r in recs if not r[1])
        spreads = []
        for t, valid, bids, asks in recs:
            if not valid:
                continue
            mid, spread = _mid_spread(bids, asks)
            if mid is None:
                continue
            spreads.append(spread)
            buckets.setdefault(t // (bucket_s * 1000), {})[ex] = mid
        n_tr, n_aggr = conn.execute("SELECT COUNT(*), COUNT(aggressor) FROM trades WHERE exchange=? AND trading_pair=?",
                                    (ex, trading_pair)).fetchone()
        n_err = conn.execute("SELECT COUNT(*) FROM errors WHERE exchange=? AND trading_pair=?",
                             (ex, trading_pair)).fetchone()[0]
        stats = {
            "books": len(recs),
            "hours": round((times[-1] - times[0]) / 3_600_000, 2),
            "median_interval_s": round(statistics.median(gaps), 1) if gaps else None,
            "longest_gap_s": round(max(gaps), 1) if gaps else None,
            "bad_books": bad,
            "median_spread_bps": round(statistics.median(spreads), 2) if spreads else None,
            "trades": n_tr,
            "trades_with_aggressor": n_aggr,
            "errors": n_err,
        }
        out["exchanges"][ex] = stats
        if gaps and max(gaps) > MAX_GAP_S:
            out["warnings"].append(f"{ex}: longest gap {max(gaps):.0f}s (laptop asleep or connection lost?).")
        if bad / len(recs) > MAX_BAD_SHARE:
            out["warnings"].append(f"{ex}: {bad} of {len(recs)} books crossed or invalid.")
        if n_tr and n_aggr < n_tr:
            out["warnings"].append(f"{ex}: {n_tr - n_aggr} trades have no aggressor side (passive fills ignore them).")
        if n_tr == 0:
            out["warnings"].append(f"{ex}: no trades recorded, so resting limit orders can never fill there.")
        if n_err:
            out["warnings"].append(f"{ex}: {n_err} recording errors (see the 'errors' table).")

    for ex in ("binance", "coinbase", "kraken"):
        if ex not in by_ex:
            out["warnings"].append(f"{ex}: no data at all. Arbitrage needs at least two exchanges.")

    gaps_bps = []
    for mids in buckets.values():
        if len(mids) >= 2:
            lo, hi = min(mids.values()), max(mids.values())
            gaps_bps.append(float((hi - lo) / lo * 10_000))
    if gaps_bps:
        gaps_bps.sort()
        out["cross_exchange_gap_bps"] = {
            "moments_compared": len(gaps_bps),
            "median": round(statistics.median(gaps_bps), 2),
            "p95": round(gaps_bps[int(0.95 * (len(gaps_bps) - 1))], 2),
            "max": round(gaps_bps[-1], 2),
        }
    conn.close()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Check a market-data recording before using it.")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--pair", default="BTC/USDT")
    args = ap.parse_args()
    r = report(args.db, args.pair)
    print(f"Data quality: {args.db} ({r['trading_pair']})\n")
    cols = [("books", "books"), ("hours", "hours"), ("median_interval_s", "every(s)"), ("longest_gap_s", "max gap(s)"),
            ("bad_books", "bad"), ("median_spread_bps", "spread bps"), ("trades", "trades"),
            ("trades_with_aggressor", "w/ side"), ("errors", "errors")]
    print(f"  {'exchange':10}" + "".join(f"{label:>11}" for _, label in cols))
    for ex, st in r["exchanges"].items():
        print(f"  {ex:10}" + "".join(f"{str(st[c]):>11}" for c, _ in cols))
    if "cross_exchange_gap_bps" in r:
        g = r["cross_exchange_gap_bps"]
        print(f"\n  Largest gap between exchanges' mid-prices: median {g['median']} bps, "
              f"95th percentile {g['p95']} bps, max {g['max']} bps ({g['moments_compared']} moments)")
        print("  (Arbitrage needs the gap to beat fees on both legs: 20 bps at 0.1% taker fees.)")
    print("\nWarnings:" if r["warnings"] else "\nNo warnings.")
    for w in r["warnings"]:
        print(f"  - {w}")


if __name__ == "__main__":
    main()
