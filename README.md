# Multi-Venue Crypto Trading Simulator

Warwick FinTech Society. A paper-trading platform that pulls live BTC and ETH
order books from Binance, Coinbase and Kraken, simulates realistic fills, and
tests whether cross-exchange arbitrage is still profitable after fees and slippage.

**Target:** working MVP demo on 20 January 2027.

## Quick start

```bash
git clone https://github.com/lanceang2311-svg/Trading-Simulation.git
cd Trading-Simulation
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

pytest                           # all tests should pass
python -m strategy.arbitrage     # worked arbitrage example on sample data
python -m data.feeds             # live order books (needs internet)
```

## Structure

| Folder | What it does | Owner |
| --- | --- | --- |
| `core/` | Shared data formats (`models.py`) and settings (`config.py`) | Lance |
| `data/` | Exchange connections, order-book normalisation, storage | Kirsten, Matthew |
| `execution/` | Order management and fill simulation | Will |
| `strategy/` | Arbitrage detector and strategies | Lance |
| `analytics/` | P&L, risk metrics, backtesting | Aarth |
| `dashboard/` | Streamlit app | Kirsten, Matthew |
| `tests/` | pytest tests, one file per component | everyone |
| `docs/` | `AI_GUIDE.md`, `execution_interface.md` (Will's engine contract), `interface_review.md`, exchange notes | everyone |

## How data flows

```
exchanges --OrderBook--> strategy --Order--> execution --Fill--> analytics
                                                                  |
                         dashboard <------ everything ------------+
```

## Rules

1. Never push to `main`. Branch, open a pull request, get one approval.
2. `pytest` must pass before merging.
3. Use the formats in `core/models.py`; never redefine them.
4. Using an AI tool? Read `docs/AI_GUIDE.md` first.

## Limitations

Simulated profits are estimates, not achievable live returns: we can't see our
queue position, our orders don't move the real market, and fees are taker rates
from `core/config.py`.
