"""
Market-data recorder. Saves order books and public trades to a SQLite file so the
backtest, both strategies and the dashboard can replay real market conditions.

    python -m data.recorder --minutes 120            # record live data (run on your laptop)
    python -m data.recorder --simulated --minutes 60 # record the simulated market (for testing)

Leave it running as long as you can: hours of real data make the research credible.
Stop with Ctrl+C at any time; everything recorded so far is kept. Re-running appends
to the same file. Check what you recorded with:  python -m data.quality

Notes
- Binance blocks many cloud servers, so run this from your own laptop.
- Kraken's public API is safe at about one request per second; the default poll
  (5 seconds, 4 requests per exchange per cycle) stays well inside that.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from typing import Iterable, List, Optional

from core import config
from core.models import OrderBook, Trade

DEFAULT_DB = "data/recorded/market.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange TEXT NOT NULL, trading_pair TEXT NOT NULL,
    receive_ms INTEGER NOT NULL, source_ms INTEGER, version INTEGER,
    valid INTEGER NOT NULL, bids TEXT NOT NULL, asks TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trades (
    seq INTEGER NOT NULL,
    exchange TEXT NOT NULL, trading_pair TEXT NOT NULL, trade_id TEXT NOT NULL,
    price TEXT NOT NULL, quantity TEXT NOT NULL, receive_ms INTEGER NOT NULL, aggressor TEXT,
    PRIMARY KEY (exchange, trading_pair, trade_id)
);
CREATE INDEX IF NOT EXISTS books_time ON books (trading_pair, receive_ms, seq);
CREATE INDEX IF NOT EXISTS trades_time ON trades (trading_pair, receive_ms, seq);
CREATE TABLE IF NOT EXISTS errors (receive_ms INTEGER, exchange TEXT, trading_pair TEXT, message TEXT);
"""


class Recorder:
    """Writes OrderBooks and Trades to SQLite. Prices and sizes are stored as exact strings.
    Duplicate trade IDs are ignored, so overlapping trade fetches are safe."""

    def __init__(self, db_path: str = DEFAULT_DB) -> None:
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.executescript(SCHEMA)
        self.books_written = self.trades_written = 0

    def _next_seq(self) -> int:
        row = self.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM (SELECT seq FROM books UNION ALL SELECT seq FROM trades)").fetchone()
        return row[0] + 1

    def store(self, events: Iterable) -> None:
        """Store books and trades in the order given (replay keeps this order)."""
        seq = self._next_seq()
        for ev in events:
            if isinstance(ev, OrderBook):
                self.conn.execute(
                    "INSERT INTO books (seq, exchange, trading_pair, receive_ms, source_ms, version, valid, bids, asks) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (seq, ev.exchange, ev.trading_pair, ev.receive_ms, ev.source_ms, ev.version,
                     int(ev.valid and not ev.is_crossed()),
                     json.dumps([[str(p), str(q)] for p, q in ev.bids]),
                     json.dumps([[str(p), str(q)] for p, q in ev.asks])))
                self.books_written += 1
            elif isinstance(ev, Trade):
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO trades (seq, exchange, trading_pair, trade_id, price, quantity, receive_ms, aggressor) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (seq, ev.exchange, ev.trading_pair, ev.trade_id, str(ev.price), str(ev.quantity), ev.receive_ms,
                     ev.aggressor.value if ev.aggressor else None))
                self.trades_written += cur.rowcount
            seq += 1
        self.conn.commit()

    def log_error(self, t: int, exchange: str, pair: str, message: str) -> None:
        self.conn.execute("INSERT INTO errors VALUES (?,?,?,?)", (t, exchange, pair, message[:500]))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


def record_simulated(db_path: str, seconds: float, **market_kwargs) -> Recorder:
    """Record the simulated market into a database (used to test replay end to end)."""
    from data.simulated import SimulatedMarket
    rec = Recorder(db_path)
    for events in SimulatedMarket(**market_kwargs).run(seconds):
        rec.store(events)
    return rec


def record_live(db_path: str, minutes: Optional[float], exchanges: List[str], pairs: List[str],
                poll_seconds: float = config.POLL_SECONDS) -> Recorder:
    from data.feeds import fetch_order_book, fetch_trades
    rec = Recorder(db_path)
    last_trade_ms = {}
    stop_at = time.time() + minutes * 60 if minutes else None
    cycles = 0
    print(f"Recording {exchanges} x {pairs} every {poll_seconds}s into {db_path}. Ctrl+C to stop.")
    try:
        while stop_at is None or time.time() < stop_at:
            started = time.time()
            for ex in exchanges:
                for pair in pairs:
                    events: list = []
                    try:
                        events.append(fetch_order_book(ex, pair))
                        trades = fetch_trades(ex, pair, since_ms=last_trade_ms.get((ex, pair)))
                        if trades:
                            last_trade_ms[(ex, pair)] = int(time.time() * 1000) - poll_seconds * 2000
                        events.extend(trades)
                    except Exception as exc:  # keep recording the other exchanges
                        rec.log_error(int(time.time() * 1000), ex, pair, f"{type(exc).__name__}: {exc}")
                        print(f"[recorder] {ex} {pair} failed: {type(exc).__name__}: {str(exc)[:120]}")
                    rec.store(events)
            cycles += 1
            if cycles % 12 == 0:
                print(f"[{cycles} cycles] {rec.books_written} books, {rec.trades_written} trades saved")
            time.sleep(max(0.0, poll_seconds - (time.time() - started)))
    except KeyboardInterrupt:
        pass
    print(f"Stopped. {rec.books_written} books and {rec.trades_written} trades saved to {db_path}")
    return rec


def main() -> None:
    ap = argparse.ArgumentParser(description="Record order books and trades to SQLite.")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--minutes", type=float, default=None, help="stop after this long (default: until Ctrl+C)")
    ap.add_argument("--exchanges", nargs="+", default=list(config.VENUES))
    ap.add_argument("--pairs", nargs="+", default=["BTC/USDT"])
    ap.add_argument("--poll", type=float, default=config.POLL_SECONDS)
    ap.add_argument("--simulated", action="store_true", help="record the simulated market instead (testing)")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    if args.simulated:
        rec = record_simulated(args.db, (args.minutes or 60) * 60, seed=args.seed)
        print(f"Recorded {rec.books_written} simulated books and {rec.trades_written} trades to {args.db}")
    else:
        record_live(args.db, args.minutes, args.exchanges, args.pairs, args.poll)


if __name__ == "__main__":
    main()
