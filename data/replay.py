"""
Replay recorded market data (from data/recorder.py) in the exact order it was saved.

Gives the same kind of event stream as the simulated market, so the backtest, both
strategies and the dashboard run unchanged on real recorded conditions:

    python -m analytics.backtest --replay data/recorded/market.db
"""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from itertools import groupby
from typing import Iterator, List, Optional

from core.models import OrderBook, Side, Trade


class RecordedMarket:
    def __init__(self, db_path: str, trading_pair: str = "BTC/USDT",
                 start_ms: Optional[int] = None, end_ms: Optional[int] = None) -> None:
        self.db_path = db_path
        self.trading_pair = trading_pair
        self.start_ms = start_ms
        self.end_ms = end_ms
        self.jumps: list = []          # no known shock times in real data
        conn = sqlite3.connect(db_path)
        where, args = self._where()
        self.exchanges = [r[0] for r in conn.execute(
            f"SELECT DISTINCT exchange FROM books WHERE {where} ORDER BY exchange", args)]
        self.n_groups = conn.execute(
            f"SELECT COUNT(DISTINCT receive_ms) FROM (SELECT receive_ms FROM books WHERE {where} "
            f"UNION ALL SELECT receive_ms FROM trades WHERE {where})", args + args).fetchone()[0]
        conn.close()
        if not self.exchanges:
            raise ValueError(f"no {trading_pair} order books in {db_path} for that time range")

    def _where(self):
        clauses, args = ["trading_pair = ?"], [self.trading_pair]
        if self.start_ms is not None:
            clauses.append("receive_ms >= ?")
            args.append(self.start_ms)
        if self.end_ms is not None:
            clauses.append("receive_ms <= ?")
            args.append(self.end_ms)
        return " AND ".join(clauses), args

    def events(self) -> Iterator:
        conn = sqlite3.connect(self.db_path)
        where, args = self._where()
        rows = conn.execute(
            f"SELECT receive_ms, seq, 'B', exchange, source_ms, version, valid, bids, asks, NULL "
            f"FROM books WHERE {where} UNION ALL "
            f"SELECT receive_ms, seq, 'T', exchange, trade_id, price, quantity, aggressor, NULL, NULL "
            f"FROM trades WHERE {where} ORDER BY 1, 2", args + args)
        for r in rows:
            if r[2] == "B":
                yield OrderBook(r[3], self.trading_pair,
                                [(Decimal(p), Decimal(q)) for p, q in json.loads(r[7])],
                                [(Decimal(p), Decimal(q)) for p, q in json.loads(r[8])],
                                receive_ms=r[0], source_ms=r[4], valid=bool(r[6]), version=r[5])
            else:
                yield Trade(r[3], self.trading_pair, r[4], Decimal(r[5]), Decimal(r[6]), r[0],
                            Side(r[7]) if r[7] else None)
        conn.close()

    def groups(self) -> Iterator[List]:
        """Events grouped by receive time: one group per recorded moment."""
        for _, grp in groupby(self.events(), key=lambda e: e.receive_ms):
            yield list(grp)
