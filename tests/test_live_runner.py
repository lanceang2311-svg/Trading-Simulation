import csv

from core.models import OrderBook, now_ms
from strategy.live_runner import CSV_COLUMNS, run_once


def fake_books():
    t = now_ms()
    return [
        OrderBook("kraken", "BTC/USDT", bids=[(99, 1)], asks=[(100, 1)], receive_ms=t),
        OrderBook("coinbase", "BTC/USDT", bids=[(110, 1)], asks=[(111, 1)], receive_ms=t),
    ]


def test_run_once_logs_to_csv(tmp_path):
    path = tmp_path / "opps.csv"
    opps = run_once(fake_books, csv_path=str(path), min_bps=0)
    assert len(opps) == 1 and opps[0].buy_exchange == "kraken"
    run_once(fake_books, csv_path=str(path), min_bps=0)
    rows = list(csv.DictReader(open(path)))
    assert len(rows) == 2 and list(rows[0].keys()) == CSV_COLUMNS


def test_nothing_logged_when_no_opportunity(tmp_path):
    path = tmp_path / "opps.csv"
    assert run_once(lambda: [fake_books()[0]], csv_path=str(path), min_bps=0) == []
    assert not path.exists()
