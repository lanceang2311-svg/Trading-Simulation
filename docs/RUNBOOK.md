# Runbook: collecting real data and running the project on it

Everything up to now ran on a simulated market. These steps collect REAL order books and
trades from Binance, Coinbase and Kraken on your laptop, then run the same strategies and
dashboard on them. Only your laptop can do the recording: exchanges block cloud servers.

## 1. One-time setup (about 10 minutes)

1. Install Python 3.11 or newer from python.org (Windows: tick "Add Python to PATH").
2. Install Git from git-scm.com, or use GitHub Desktop.
3. Open a terminal (Mac: Terminal; Windows: PowerShell) and run:

```bash
git clone https://github.com/lanceang2311-svg/Trading-Simulation.git
cd Trading-Simulation
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest                             # every test should pass
```

Each time you open a new terminal later: `cd Trading-Simulation` then activate `.venv` again.

## 2. Check the exchanges answer (1 minute)

```bash
python -m data.feeds
```

You should see a bid and ask for each exchange. If one fails:

- **Binance "451" or "restricted location"**: Binance doesn't serve your network. Carry on
  with the other two; arbitrage needs any two exchanges.
- **Coinbase "symbol not found"** for BTC/USDT: open `data/feeds.py` and set
  `SYMBOL_MAP = {"coinbase": {"BTC/USDT": "BTC/USD"}}`. Note in your write-up that USDT is
  not exactly $1, so a small part of any Coinbase gap is the USD/USDT difference.

## 3. Record (leave it running: hours are better than minutes)

```bash
python -m data.recorder --minutes 120
```

- Mac: stop the laptop sleeping with `caffeinate -i python -m data.recorder --minutes 120`.
- Windows: set Power & sleep to "Never" while recording, and keep the lid open.
- Stop early with Ctrl+C; everything saved so far is kept. Run it again later to add more
  to the same file (`data/recorded/market.db`). Several sessions at different times of day,
  including busy US market hours, give the most useful data.

## 4. Check the recording before trusting it

```bash
python -m data.quality
```

Look at the warnings and the "largest gap between exchanges" line. With 0.1% fees, an
arbitrage needs a gap above about 20 bps; if the 95th percentile is far below that, expect
few or no trades. That is itself a finding.

## 5. Run the strategies on the real data

```bash
python -m analytics.backtest --replay data/recorded/market.db
python -m analytics.backtest --replay data/recorded/market.db --market-making --maker-fee-bps 0
python -m analytics.backtest --replay data/recorded/market.db --fee-bps 2     # a high-volume fee tier
```

Then the dashboard: `streamlit run dashboard/app.py`, choose **Recorded data** in the sidebar.

## 6. Bring the results back here

Paste the output of `python -m data.quality` and the backtest into the chat, or attach
`data/recorded/market.db` itself (it is not uploaded to GitHub: recordings are excluded by
`.gitignore`). From that, the next steps are comparing real against simulated results,
tuning the market maker, and building the final results and presentation.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `command not found: python` | Try `python3` instead, everywhere |
| `No module named ...` | Activate `.venv`, then `pip install -r requirements.txt` |
| Kraken "rate limit" errors | Record with `--poll 10` |
| Quality report shows long gaps | The laptop slept or lost wifi; see step 3 |
| Backtest says kraken not in recording | Market making needs Kraken data; run without `--market-making` |
