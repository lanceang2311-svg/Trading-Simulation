"""Recorder, replay and data-quality checks."""

from decimal import Decimal as D

import data.feeds as feeds
from analytics.backtest import run_backtest
from core.models import OrderBook, Side, Trade
from data.quality import report
from data.recorder import Recorder, record_live, record_simulated
from data.replay import RecordedMarket


def test_replay_of_simulated_recording_matches_direct_simulation(tmp_path):
    db = str(tmp_path / "sim.db")
    record_simulated(db, 900, seed=42)
    direct = run_backtest(900, 42, taker_fee=D(0), market_making=True, maker_fee=D(0)).summary
    replayed = run_backtest(replay=db, taker_fee=D(0), market_making=True, maker_fee=D(0)).summary
    for k in ("arb_trades", "realised_pnl_usdt", "fees_paid_usdt", "mm_fills", "mm_pnl_usdt"):
        assert direct[k] == replayed[k], k
    assert direct["arb_trades"] > 0 and direct["mm_fills"] > 0


def test_recorder_keeps_exact_decimals_order_and_ignores_duplicate_trades(tmp_path):
    db = str(tmp_path / "r.db")
    rec = Recorder(db)
    book = OrderBook("kraken", "BTC/USDT", [("90000.1", "0.12345678")], [("90000.2", "1")], receive_ms=1000, version=7)
    t = Trade("kraken", "BTC/USDT", "x1", D("90000.1"), D("0.5"), 1000, Side.SELL)
    rec.store([book, t])
    rec.store([Trade("kraken", "BTC/USDT", "x1", D("90000.1"), D("0.5"), 2000, Side.SELL)])   # duplicate id
    assert rec.trades_written == 1
    events = list(RecordedMarket(db).events())
    assert isinstance(events[0], OrderBook) and isinstance(events[1], Trade) and len(events) == 2
    assert events[0].bids[0] == (D("90000.1"), D("0.12345678")) and events[0].version == 7
    assert events[1].aggressor is Side.SELL


def test_quality_report_flags_problems(tmp_path):
    db = str(tmp_path / "q.db")
    rec = Recorder(db)
    for i, t in enumerate([0, 5_000, 10_000, 200_000]):             # a 190-second gap
        rec.store([OrderBook("kraken", "BTC/USDT", [(100, 1)], [(101, 1)], receive_ms=t, version=i),
                   OrderBook("binance", "BTC/USDT", [(100.5, 1)], [(101.5, 1)], receive_ms=t, version=i)])
    rec.store([OrderBook("binance", "BTC/USDT", [(102, 1)], [(101, 1)], receive_ms=205_000, version=9)])  # crossed
    r = report(db)
    w = " ".join(r["warnings"])
    assert "longest gap" in w and "coinbase: no data" in w and "crossed or invalid" in w and "no trades" in w
    assert r["exchanges"]["kraken"]["books"] == 4 and r["cross_exchange_gap_bps"]["median"] > 0


def test_live_recorder_with_fake_exchanges(tmp_path, monkeypatch):
    calls = {"n": 0}

    def fake_book(ex, pair, depth=20):
        calls["n"] += 1
        if ex == "binance":
            raise ConnectionError("451 restricted location")          # like a blocked exchange
        return OrderBook(ex, pair, [(100, 1)], [(101, 1)], version=calls["n"])

    def fake_trades(ex, pair, since_ms=None, limit=200):
        return [Trade(ex, pair, f"{ex}-1", D(100), D("0.1"), 1, Side.BUY)]

    monkeypatch.setattr(feeds, "fetch_order_book", fake_book)
    monkeypatch.setattr(feeds, "fetch_trades", fake_trades)
    db = str(tmp_path / "live.db")
    rec = record_live(db, minutes=0.0005, exchanges=["binance", "kraken", "coinbase"], pairs=["BTC/USDT"], poll_seconds=0)
    assert rec.books_written >= 2 and rec.trades_written == 2       # binance failed, the others kept going
    r = report(db)
    assert set(r["exchanges"]) == {"kraken", "coinbase"} and any("binance" in w for w in r["warnings"])
