# First results: simulated cross-exchange arbitrage

**Date:** 12 December 2026 · **Data:** simulated market (`data/simulated.py`), not live exchanges
**Reproduce:** `python -m analytics.backtest --sensitivity` (seed 42, 1 simulated hour)

These are first results from the full pipeline: simulated exchanges → arbitrage trader →
execution engine (Will's contract) → analytics. The market parameters are illustrative, so
treat the numbers as a test of the system and a preview of the research questions, not as
findings about real markets. Live data replaces the simulator once the feeds work.

## Headline

With 0.1% taker fees on each exchange, **every profitable trade came in the few seconds after
a sudden price shock**, while slower exchanges were still catching up. In calm conditions no
opportunity survived fees: across three one-hour runs with no shocks, the strategy made zero
trades.

## Fee sensitivity (seed 42, one simulated hour, four price shocks)

| Taker fee per leg | Seconds with an opportunity | Trades | Realised P&L (USDT) | Fees paid (USDT) |
| --- | --- | --- | --- | --- |
| 0 bps | 1,901 | 366 | 2,546.28 | 0.00 |
| 2 bps | 63 | 22 | 1,459.33 | 144.78 |
| 5 bps | 24 | 14 | 1,123.39 | 235.17 |
| 10 bps | 17 | 12 | 890.38 | 447.48 |
| 20 bps | 10 | 7 | 473.93 | 547.49 |

Opportunities collapse as fees rise: from more than half the hour at 0 bps to 17 seconds at
10 bps. At 20 bps, fees paid exceed the profit kept.

## Across different simulated markets (10 bps fees, one hour each)

| Seed | Price shocks | Trades | Realised P&L (USDT) |
| --- | --- | --- | --- |
| 1 | 3 | 3 | 169.58 |
| 2 | 2 | 3 | 177.55 |
| 3 | 0 | 0 | 0.00 |
| 4 | 4 | 8 | 616.46 |
| 5 | 2 | 4 | 197.45 |
| 42 | 4 | 12 | 890.38 |

## Checks passed

- **Accounting reconciles.** In every run, P&L measured from trades equals the change in total
  portfolio value (excluding price moves on the coins held at the start) to within 0.000001 USDT.
- **No leg risk occurred**, because simulated orders fill instantly against the book they saw.
- **Slippage averaged 0.01 bps**, because trade sizes (at most 0.25 BTC) were small relative to
  simulated depth.

## Why these profits are too good (limitations)

The max drawdown of 0 and the very high Sharpe ratio are signs of what the simulator leaves
out, not evidence of a great strategy:

1. **No latency.** Our orders arrive instantly. Real arbitrage after a shock is a race against
   faster firms; Phase 3 adds configurable latency to measure how much profit survives a delay.
2. **No competitors.** Nobody else trades the same gap, and our orders never move later prices.
3. **Predictable lag.** Simulated exchanges catch up at fixed speeds, which makes the gaps easy
   to trade. Real price discovery is noisier.
4. **No rebalancing.** Coins are never moved between exchanges, so inventory drifts and some
   later opportunities are skipped for lack of coins on the selling exchange.

## Next research steps

- Run the same analysis on recorded live order books (needs the data feed, playbook step 2.4).
- Add latency and plot P&L against delay (playbook step 3.2).
- Measure how much inventory drift limits trading, and test a rebalancing rule.
