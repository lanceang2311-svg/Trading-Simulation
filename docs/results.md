# First results: simulated cross-exchange arbitrage

**Date:** 12 December 2026 · **Data:** simulated market (`data/simulated.py`), not live exchanges
**Reproduce:** `python -m analytics.backtest --sensitivity` (fees) and
`python -m analytics.backtest --latency --competition 0.99` (delays); seed 42, 1 simulated hour

These are first results from the full pipeline: simulated exchanges → arbitrage trader →
execution engine (Will's contract) → analytics. The market parameters are illustrative, so
treat the numbers as a test of the system and a preview of the research questions, not as
findings about real markets. Live data replaces the simulator once the feeds work.

## Headline

With 0.1% taker fees on each exchange, **every profitable trade came in the few seconds after
a sudden price shock**, while slower exchanges were still catching up. In calm conditions no
opportunity survived fees: across three one-hour runs with no shocks, the strategy made zero
trades.

**Order delays matter.** Once the simulator includes competing arbitrage firms, profit falls
as our orders take longer to arrive, and **turns into a loss at a one-second delay**. Without
competitors, the simulator wrongly makes small delays look profitable (explained below).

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

## Latency sensitivity (seed 42, one simulated hour, market updates every 100 ms)

"Expected" is the profit the detector saw on the order books when it decided to trade.
"Realised" is what the trade made when the orders actually arrived. "Lost to delay" is the
difference. At 0 ms they match exactly in every run, which checks the measurement itself.

**Moderate competitors** (other firms close 99% of cross-exchange gaps per second), 10 bps fees:

| Order delay | Trades | Expected (USDT) | Realised (USDT) | Lost to delay (USDT) |
| --- | --- | --- | --- | --- |
| 0 ms | 8 | 109.15 | 109.15 | 0.00 |
| 100 ms | 6 | 76.81 | 105.82 | -29.02 |
| 250 ms | 5 | 93.31 | 114.47 | -21.16 |
| 500 ms | 3 | 64.31 | 49.42 | 14.89 |
| 1,000 ms | 3 | 29.79 | -42.49 | 72.28 |
| 2,000 ms | 2 | 24.97 | -66.24 | 91.21 |

**Strong competitors** (99.99% of gaps closed per second). Gaps never exceed about 12 bps, so at
10 bps fees nothing trades; this run uses 2 bps fees, closer to a high-volume fee tier:

| Order delay | Trades | Expected (USDT) | Realised (USDT) | Lost to delay (USDT) |
| --- | --- | --- | --- | --- |
| 0 ms | 15 | 173.55 | 173.55 | 0.00 |
| 100 ms | 12 | 124.42 | 131.90 | -7.48 |
| 250 ms | 10 | 107.46 | 99.62 | 7.84 |
| 500 ms | 6 | 79.17 | 41.24 | 37.93 |
| 1,000 ms | 4 | 54.81 | -1.52 | 56.33 |
| 2,000 ms | 4 | 53.22 | -35.46 | 88.68 |

What this shows:

- **Profit falls with delay and turns negative at about one second** in both competitive
  settings: by the time orders arrive, competitors have closed most of the gap and we pay the
  fees anyway.
- **Fewer trades at longer delays**, because the trader waits for each trade's orders to
  arrive before starting another, so it misses the rest of each window.
- **Small delays (100 ms) sometimes beat expectations.** Even with competitors, the simulated
  gap can keep widening for a few hundred milliseconds after a shock, so an order that
  arrives a little later finds a bigger gap.

**Without competitors the result is misleading.** At 10 bps fees and no competitors,
realised profit was 411.56 USDT at 0 ms but 752.05 USDT at 250 ms. The cause: after a shock,
nothing closes the gap except each exchange's own slow catch-up, so the gap keeps widening
for about 0.8 seconds. A trader with no delay jumps in at the first small gap and uses up its
money; a delayed trader happens to arrive when the gap is bigger. Real markets don't behave
like this, so latency results should always be run with competitors switched on.

## Checks passed

- **Accounting reconciles.** In every run, P&L measured from trades equals the change in total
  portfolio value (excluding price moves on the coins held at the start) to within 0.000001 USDT.
- **Expected equals realised at zero delay**, to the cent, in every setting tested.
- **No leg risk occurred at zero delay**, because orders fill against the book they saw. With
  delays of a second or more and no competitors, one trade in an hour had a leg fail and was
  unwound.
- **Slippage averaged 0.01 bps**, because trade sizes (at most 0.25 BTC) were small relative to
  simulated depth.

## Why these profits are too good (limitations)

The max drawdown of 0 and the very high Sharpe ratio are signs of what the simulator leaves
out, not evidence of a great strategy:

1. **No latency in the headline numbers.** The fee results assume orders arrive instantly.
   The latency study above shows delays of a second or more turn profits into losses.
2. **Simple competition model.** Competitors are a single "gap-closing" force, not separate
   traders; our own orders never move later prices.
3. **Predictable lag.** Simulated exchanges catch up at fixed speeds, which makes the gaps easy
   to trade. Real price discovery is noisier.
4. **No rebalancing.** Coins are never moved between exchanges, so inventory drifts and some
   later opportunities are skipped for lack of coins on the selling exchange.

## Next research steps

- Run the same analysis on recorded live order books (needs the data feed, playbook step 2.4).
- Check the competition settings against real data: how fast do real gaps close after a move?
- Measure how much inventory drift limits trading, and test a rebalancing rule.
