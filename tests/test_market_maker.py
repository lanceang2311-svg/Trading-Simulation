from decimal import Decimal as D

from analytics.backtest import run_backtest
from core.models import OrderBook, OrderStatus, Side, Trade
from execution.engine import ExecutionEngine
from strategy.market_maker import MarketMaker

T = 1_000_000


def setup(inv_btc="1", bid=99990, ask=100010):
    e = ExecutionEngine()
    e.deposit("mm", "kraken", "USDT", "100000")
    e.deposit("mm", "kraken", "BTC", inv_btc)
    book = OrderBook("kraken", "BTC/USDT", [(bid, 1)], [(ask, 1)], receive_ms=T, version=1)
    e.on_market_event(book)
    return e, [book]


def open_quotes(e):
    return {o.request.side: o for o in e.get_portfolio("mm").open_orders}


def test_quotes_both_sides_around_fair_without_crossing():
    e, books = setup()
    mm = MarketMaker(e, half_spread_bps=D("1"))
    mm.on_books(books)
    q = open_quotes(e)
    assert q[Side.BUY].request.price == D("99990") and q[Side.SELL].request.price == D("100010")
    assert all(o.status is OrderStatus.OPEN for o in q.values())
    assert all(f.is_maker for f in e.fills)           # nothing taken from the book


def test_post_only_clamp_keeps_quotes_inside_book():
    e, books = setup(bid=99999, ask=100000.1)
    MarketMaker(e, half_spread_bps=D("0")).on_books(books)
    q = open_quotes(e)
    assert q[Side.BUY].request.price < D("100000.1") and q[Side.SELL].request.price > D("99999")
    assert e.fills == []


def test_inventory_skews_quotes_down_and_limits_buying():
    e, books = setup()
    mm = MarketMaker(e, half_spread_bps=D("1"), skew_bps_per_unit=D("20"), max_inventory=D("0.3"))
    mm.start_base = D("0.5")                           # pretend we're 0.5 BTC long
    mm.on_books(books)
    q = open_quotes(e)
    assert Side.BUY not in q                           # past max inventory: stop bidding
    assert q[Side.SELL].request.price < D("100010")    # skewed down to sell more readily


def test_requotes_only_when_price_changes_and_fills_from_trades():
    e, books = setup()
    mm = MarketMaker(e, half_spread_bps=D("1"))
    mm.on_books(books)
    mm.on_books(books)
    assert mm.quotes_sent == 2 and mm.cancels_sent == 0
    e.on_market_event(Trade("kraken", "BTC/USDT", "t1", D("99980"), D("0.5"), T + 1, Side.SELL))
    assert mm.inventory() == D("0.02")                 # our 0.02 bid filled as a maker
    assert e.fills[-1].is_maker and e.fills[-1].price == D("99990")
    moved = [OrderBook("kraken", "BTC/USDT", [(100090, 1)], [(100110, 1)], receive_ms=T + 2, version=2)]
    e.on_market_event(moved[0])
    mm.on_books(moved)
    assert mm.cancels_sent >= 1                        # old quotes replaced at new prices
    assert open_quotes(e)[Side.SELL].request.price > D("100010")


def test_market_making_backtest_pnl_before_fees_does_not_depend_on_fee():
    a = run_backtest(600, 42, arbitrage=False, market_making=True, maker_fee=D("0")).summary
    b = run_backtest(600, 42, arbitrage=False, market_making=True, maker_fee=D("0.0005")).summary
    assert a["mm_fills"] == b["mm_fills"] > 0
    assert abs(a["mm_pnl_before_fees_usdt"] - b["mm_pnl_before_fees_usdt"]) < 1e-6
    assert abs(b["mm_pnl_usdt"] - (b["mm_pnl_before_fees_usdt"] - b["mm_fees_usdt"])) < 1e-6
