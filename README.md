# Multi-Venue Crypto Trading Simulator

Warwick FinTech Society. A paper-trading platform that simulates trading across
Binance, Coinbase and Kraken at once, with realistic order-book fills, and tests whether
cross-exchange arbitrage is still profitable after fees and slippage.

**Target:** working MVP demo on 20 January 2027. First results: [`docs/results.md`](docs/results.md).
**Collecting real data:** follow [`docs/RUNBOOK.md`](docs/RUNBOOK.md) on your laptop.

## Quick start

```bash
git clone https://github.com/lanceang2311-svg/Trading-Simulation.git
cd Trading-Simulation
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

pytest                                         # all tests should pass
streamlit run dashboard/app.py                 # the dashboard (opens in your browser)
python -m analytics.backtest --sensitivity     # 1 simulated hour + fee sensitivity
python -m analytics.backtest --latency --competition 0.99   # profit vs order delay
python -m analytics.backtest --compare         # market making vs arbitrage, maker fees
python -m strategy.arbitrage                   # worked arbitrage example
python -m strategy.live_runner --source sim --trade    # live loop on the simulated market
python -m strategy.live_runner --trade         # paper-trade on LIVE prices (needs internet)
python -m data.feeds                           # check the live exchange connections
python -m data.recorder --minutes 120          # record real books and trades (laptop only)
python -m data.quality                         # check the recording
python -m analytics.backtest --replay data/recorded/market.db   # strategies on real data
```

## How it fits together

```
 live exchanges (data/feeds.py)  ─┐
                                  ├─ OrderBook, Trade ─► execution engine ◄─ OrderRequest ─ arbitrage trader
 simulated market (data/simulated.py) ┘                  (execution/engine.py)              (strategy/)
                                                              │
                                                    Fill, balances, events
                                                              ▼
                                             analytics (metrics, backtest) ─► dashboard
```

## Structure

| Folder | What it does | Owner |
| --- | --- | --- |
| `core/` | Shared data formats (`models.py`, Will's contract) and settings (`config.py`) | Lance |
| `data/` | Live feed, recorder, replay, quality report, simulated market | Kirsten, Matthew |
| `execution/` | Execution engine: orders, fills, fees, balances, events | Will |
| `strategy/` | Arbitrage detector, arbitrage trader, market maker, live runner | Lance |
| `analytics/` | P&L, drawdown, Sharpe, slippage; end-to-end backtest | Aarth |
| `dashboard/` | Streamlit app | Kirsten, Matthew |
| `tests/` | pytest tests, one file per component | everyone |
| `docs/` | `AI_GUIDE.md`, `execution_interface.md`, `interface_review.md`, `results.md` | everyone |

## Rules

1. Never push to `main`. Branch, open a pull request, get one approval.
2. `pytest` must pass before merging.
3. Use the formats in `core/models.py`; never redefine them. Numbers are `Decimal`, never `float`.
4. Using an AI tool? Read `docs/AI_GUIDE.md` first.

## Limitations

Simulated profits are estimates, not achievable live returns: latency and competing
traders are simple models, our orders don't move the real market, passive fills use an estimated queue
position, and the simulated market's parameters are illustrative. See `docs/results.md`.
