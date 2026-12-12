"""Tests for the arbitrage trader, simulated market, metrics and full backtest."""

from decimal import Decimal as D

from analytics.backtest import run_backtest
from analytics.metrics import max_drawdown, sharpe_ratio, slippage_bps
from core.models import OrderBook, OrderStatus
from data.simulated import SimulatedMarket
from execution.engine import ExecutionEngine
from strategy.arb_trader import ArbTrader

T = 1_000_000


def setup(kraken_asks, coinbase_bids, usdt="100000", btc="1"):
    e = ExecutionEngine()
    for v in ("kraken", "coinbase"):
        e.deposit("arb", v, "USDT", usdt)
        e.deposit("arb", v, "BTC", btc)
    books = [OrderBook("kraken", "BTC/USDT", [(99000, 1)], kraken_asks, receive_ms=T, version=1),
             OrderBook("coinbase", "BTC/USDT", coinbase_bids, [(103000, 1)], receive_ms=T, version=1)]
    for b in books:
        e.on_market_event(b)
    return e, books


def test_trader_executes_both_legs_and_pnl_matches_balances():
    e, books = setup([(100000, "0.1")], [(101000, "0.1")])
    rec = ArbTrader(e, fees={"kraken": D(0), "coinbase": D(0), "binance": D(0)}).on_books(books)
    assert rec.buy_filled == rec.sell_filled == D("0.1")
    snap = e.get_portfolio("arb")
    usdt_change = snap.total("kraken", "USDT") + snap.total("coinbase", "USDT") - D(200000)
    assert usdt_change == rec.realised                      # cash P&L reconciles to the cent
    assert snap.total("kraken", "BTC") + snap.total("coinbase", "BTC") == 2   # no net coin exposure


def test_trader_respects_coin_balance_on_sell_venue():
    e, books = setup([(100000, 5)], [(102000, 5)], btc="0.3")
    rec = ArbTrader(e).on_books(books)
    assert rec.planned_qty == D("0.25")      # capped by MAX_ARB_QTY (0.25), below 0.3 coins held


def test_trader_unwinds_leg_risk():
    e, books = setup([(100000, 1)], [(102000, 1)])
    # make the sell venue's book stale so the sell leg is rejected
    e.on_market_event(OrderBook("kraken", "BTC/USDT", [(99000, 1)], [(100000, 1)], receive_ms=T + 10_000, version=2))
    trader = ArbTrader(e)
    opp_books = [OrderBook("kraken", "BTC/USDT", [(99000, 1)], [(100000, 1)], receive_ms=T + 10_000, version=2),
                 OrderBook("coinbase", "BTC/USDT", [(102000, 1)], [(102500, 1)], receive_ms=T + 10_000, version=1)]
    rec = trader.execute(__import__("strategy.arbitrage", fromlist=["evaluate_pair"]).evaluate_pair(
        opp_books[0], opp_books[1], D("0.001"), D("0.001")), D("0.1"))
    assert rec.buy_filled == D("0.1") and rec.sell_filled == 0
    assert rec.unwind_qty == D("0.1") and "leg risk" in rec.note
    snap = e.get_portfolio("arb")
    assert snap.total("kraken", "BTC") == 1     # position flattened back


def test_simulated_market_is_reproducible_and_valid():
    a = [e for step in SimulatedMarket(seed=3).run(20) for e in step]
    b = [e for step in SimulatedMarket(seed=3).run(20) for e in step]
    assert [getattr(x, "best_bid", None) for x in a] == [getattr(x, "best_bid", None) for x in b]
    for e in a:
        if isinstance(e, OrderBook):
            assert not e.is_crossed() and len(e.bids) == 10


def test_metrics():
    assert max_drawdown([100, 120, 90, 130, 125]) == 30
    assert sharpe_ratio([100, 100, 100], 1) == 0.0
    assert sharpe_ratio([100, 101, 103, 104], 1) > 0
    assert slippage_bps([]) == 0


def test_backtest_runs_end_to_end_and_reconciles():
    r = run_backtest(seconds=900, seed=42, taker_fee=D(0))
    s = r.summary
    assert s["arb_trades"] > 0
    # strategy P&L (from balances) equals realised P&L (from trades) when no inventory is left over
    assert abs(s["strategy_pnl_usdt"] - s["realised_pnl_usdt"]) < 1e-6
    assert len(r.equity) == 900 // 5
