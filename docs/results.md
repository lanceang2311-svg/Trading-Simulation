# First results: simulated cross-exchange arbitrage

**Date:** 12 December 2026 · **Data:** simulated market (`data/simulated.py`), not live exchanges
**Reproduce:** `python -m analytics.backtest --sensitivity` (fees) and
`python -m analytics.backtest --latency --competition 0.99` (delays) and
`python -m analytics.backtest --compare` (market making); seed 42, 1 simulated hour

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

**Market making needs very low fees.** A simple market maker on Kraken earned about
0.013% on everything it traded before fees. A maker fee of just 0.01% (1 bp) wiped that out
once informed traders were present. It made less than arbitrage on the same market even with
zero fees.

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

## Market making vs arbitrage (seed 42, one simulated hour)

The market maker (`strategy/market_maker.py`) keeps a 0.02 BTC buy order just below and a sell
order just above the average price across all three exchanges, on Kraken only. It lowers both
quotes when holding extra coins, and stops buying past 0.3 BTC of extra inventory. Its orders
fill only when simulated public trades reach its price.

"Informed traders" means simulated trades lean towards where the price is heading when Kraken
lags the other exchanges (0 = coin flips, 0.5 = strong lean). That is the main risk real market
makers face: being traded against just before the price moves.

| Informed traders | Maker fee | Fills | P&L before fees (USDT) | Fees (USDT) | P&L (USDT) |
| --- | --- | --- | --- | --- | --- |
| none | 0 bps | 2,531 | 457.59 | 0.00 | 457.59 |
| none | 1 bp | 2,531 | 457.59 | 349.72 | 107.87 |
| none | 2 bps | 2,531 | 457.59 | 699.45 | -241.86 |
| none | 10 bps | 2,531 | 457.59 | 3,497.24 | -3,039.65 |
| some (0.5) | 0 bps | 2,241 | 152.83 | 0.00 | 152.83 |
| some (0.5) | 0.5 bp | 2,241 | 152.83 | 155.73 | -2.90 |
| some (0.5) | 1 bp | 2,241 | 152.83 | 311.45 | -158.62 |
| some (0.5) | 10 bps | 2,241 | 152.83 | 3,114.52 | -2,961.69 |

On the same market, arbitrage made 890.38 USDT at 10 bps taker fees.

What this shows:

- **The edge is tiny.** About 3.5 million USDT of trading earned 457.59 USDT before fees,
  roughly 1.3 bps (0.013%) per dollar traded. Any maker fee above that edge makes the strategy
  lose money, which is why real market makers depend on high-volume fee tiers or rebates.
- **Informed traders cut the edge by two thirds** (457.59 to 152.83 USDT at zero fees), even
  though the market maker already prices off all three exchanges to avoid stale quotes.
- **Inventory stayed small** (at most 0.16 BTC), so the skewing rule kept risk under control.
- **Other markets agree.** With 1 bp maker fees, seeds 1 and 4 lost 97 to 248 USDT, with or
  without informed traders.

## Checks passed

- **Accounting reconciles.** In every run, P&L measured from trades equals the change in total
  portfolio value (excluding price moves on the coins held at the start) to within 0.000001 USDT.
- **Expected equals realised at zero delay**, to the cent, in every setting tested.
- **Market making P&L before fees is identical at every fee level** (same fills), and P&L equals
  P&L before fees minus fees paid, to within 0.000001 USDT.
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
- Tune the market maker (quote width, size, skew) and test it with order delays.
- Measure how much inventory drift limits trading, and test a rebalancing rule.
