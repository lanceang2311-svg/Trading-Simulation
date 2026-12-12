"""
Trading simulator dashboard. Owners: Kirsten + Matthew.

    streamlit run dashboard/app.py

Runs the full simulation (simulated exchanges -> arbitrage trader -> execution
engine -> analytics) with the settings in the sidebar and shows what happened.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analytics.backtest import fee_sensitivity, latency_sensitivity, run_backtest  # noqa: E402

st.set_page_config(page_title="Multi-venue trading simulator", layout="wide")
st.title("Multi-venue crypto trading simulator")
st.caption("Warwick FinTech Society · simulated or recorded market data · paper trading, not live returns")

DEFAULT_DB = "data/recorded/market.db"

with st.sidebar:
    st.header("Market data")
    source = st.radio("Run on", ["Simulated market", "Recorded data"], index=0,
                      help="Record real data with: python -m data.recorder")
    db_path = st.text_input("Recording file", DEFAULT_DB) if source == "Recorded data" else None
    if db_path and not os.path.exists(db_path):
        st.warning("File not found. Record some data first: python -m data.recorder --minutes 60")
    st.header("Simulation settings")
    minutes = st.slider("Simulated minutes", 5, 120, 60, step=5)
    seed = st.number_input("Random seed", value=42, step=1)
    fee_bps = st.select_slider("Taker fee (bps)", options=[0, 1, 2, 5, 10, 15, 20, 30], value=10)
    shocks_per_hour = st.slider("Price shocks per hour", 0, 20, 4)
    latency_ms = st.select_slider("Order delay (ms)", options=[0, 50, 100, 250, 500, 1000, 2000], value=0,
                                  help="Time between sending an order and it reaching the exchange.")
    competition = st.select_slider("Competing arbitrageurs", options=["none", "moderate", "strong"], value="none",
                                   help="Other firms closing cross-exchange gaps. 'none' flatters slow strategies.")
    st.header("Market making")
    mm_on = st.checkbox("Run the market maker too (on Kraken)", value=False)
    maker_bps = st.select_slider("Maker fee (bps)", options=[0, 0.5, 1, 2, 5, 10], value=0)
    informed = st.select_slider("Informed traders", options=["none", "some"], value="some",
                                help="Traders who hit quotes just before the price moves (adverse selection).")
    st.header("Extra studies")
    run_sens = st.checkbox("Also run fee sensitivity", value=False)
    run_lat = st.checkbox("Also run latency sensitivity", value=False)

COMPETITION = {"none": 0.0, "moderate": 0.99, "strong": 0.9999}


@st.cache_data(show_spinner="Running simulation...")
def simulate(minutes: int, seed: int, fee_bps: int, shocks_per_hour: int, latency_ms: int, competition: float,
             mm_on: bool, maker_bps: float, informed: float, db_path, db_mtime):
    jump = shocks_per_hour / 3600 if shocks_per_hour else 0.0
    step = 100 if (latency_ms or competition) else 1000   # finer market clock when delays matter
    return run_backtest(minutes * 60, int(seed), Decimal(fee_bps) / 10_000, jump_prob_per_sec=jump,
                        latency_ms=latency_ms, step_ms=step, competition=competition, market_making=mm_on,
                        maker_fee=Decimal(str(maker_bps)) / 10_000 if mm_on else None, informed_flow=informed,
                        replay=db_path)


use_db = db_path if db_path and os.path.exists(db_path) else None
if source == "Recorded data" and use_db is None:
    st.stop()
res = simulate(minutes, seed, fee_bps, shocks_per_hour, latency_ms, COMPETITION[competition],
               mm_on, maker_bps, 0.5 if informed == "some" else 0.0, use_db,
               os.path.getmtime(use_db) if use_db else None)
if use_db:
    st.info(f"Running on recorded data from {use_db} ({res.seconds / 3600:.1f} hours). "
            "Simulated-market settings (minutes, seed, shocks, competition, informed traders) are ignored.")
s = res.summary
times = [datetime.fromtimestamp(t / 1000, tz=timezone.utc) for t in res.times]

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Arbitrage P&L (USDT)", f"{s['strategy_pnl_usdt']:,.2f}")
c2.metric("Arbitrage trades", s["arb_trades"])
c3.metric("Fees paid (USDT)", f"{s['fees_paid_usdt']:,.2f}")
c4.metric("Seconds with opportunity", f"{s['seconds_with_opportunity']:,}")
c5.metric("Max drawdown (USDT)", f"{s['max_drawdown_usdt']:,.2f}")

st.subheader("Mid-price on each exchange")
fig = go.Figure()
for venue, mids in res.mids.items():
    fig.add_trace(go.Scatter(x=times, y=mids, name=venue, mode="lines"))
for t, move in res.jumps:
    fig.add_vline(x=datetime.fromtimestamp(t / 1000, tz=timezone.utc), line_dash="dot", line_color="grey")
fig.update_layout(height=360, yaxis_title="USDT", margin=dict(t=10, b=10), legend=dict(orientation="h"))
st.plotly_chart(fig, width="stretch")
st.caption("Dotted lines mark simulated price shocks. Slower exchanges lag behind, opening cross-exchange gaps.")

left, right = st.columns(2)
with left:
    st.subheader("Arbitrage P&L over time")
    fig2 = go.Figure(go.Scatter(x=times, y=res.strategy_pnl, mode="lines", name="P&L"))
    fig2.update_layout(height=320, yaxis_title="USDT", margin=dict(t=10, b=10))
    st.plotly_chart(fig2, width="stretch")
    st.caption("Total portfolio value change, excluding price moves on the coins held at the start.")
with right:
    st.subheader("Biggest gap between exchanges")
    venues = list(res.mids)
    gap = [(max(res.mids[v][i] for v in venues) - min(res.mids[v][i] for v in venues)) /
           (sum(res.mids[v][i] for v in venues) / len(venues)) * 10_000 for i in range(len(times))]
    fig3 = go.Figure(go.Scatter(x=times, y=gap, mode="lines", name="gap"))
    fig3.add_hline(y=2 * fee_bps, line_dash="dash", line_color="red",
                   annotation_text="fees on both legs", annotation_position="top left")
    fig3.update_layout(height=320, yaxis_title="basis points", margin=dict(t=10, b=10))
    st.plotly_chart(fig3, width="stretch")
    st.caption("Mid-to-mid gap. A trade only pays when the gap beats fees on both legs plus the bid-ask spread.")

if mm_on:
    st.subheader("Market maker on Kraken")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Market-making P&L (USDT)", f"{s['mm_pnl_usdt']:,.2f}")
    m2.metric("P&L before fees (USDT)", f"{s['mm_pnl_before_fees_usdt']:,.2f}")
    m3.metric("Maker fees (USDT)", f"{s['mm_fees_usdt']:,.2f}")
    m4.metric("Fills", f"{s['mm_fills']:,}")
    m5.metric("Largest inventory (BTC)", f"{s['mm_max_abs_inventory_btc']:.3f}")
    mleft, mright = st.columns(2)
    with mleft:
        fig4 = go.Figure()
        fig4.add_trace(go.Scatter(x=times, y=res.mm_pnl, mode="lines", name="market making"))
        fig4.add_trace(go.Scatter(x=times, y=res.strategy_pnl, mode="lines", name="arbitrage"))
        fig4.update_layout(height=320, yaxis_title="USDT", margin=dict(t=10, b=10), legend=dict(orientation="h"))
        st.plotly_chart(fig4, width="stretch")
        st.caption("Both strategies on the same simulated market, each with its own money.")
    with mright:
        fig5 = go.Figure(go.Scatter(x=times, y=res.mm_inventory, mode="lines", name="inventory"))
        fig5.update_layout(height=320, yaxis_title="BTC", margin=dict(t=10, b=10))
        st.plotly_chart(fig5, width="stretch")
        st.caption("Coins held above or below the starting amount. Skewed quotes pull it back towards zero.")

st.subheader("Arbitrage trades")
if res.trades:
    df = pd.DataFrame([{
        "time (UTC)": datetime.fromtimestamp(r.time_ms / 1000, tz=timezone.utc).strftime("%H:%M:%S"),
        "buy on": r.buy_exchange, "sell on": r.sell_exchange, "qty": float(r.planned_qty),
        "expected net": round(float(r.expected_net), 2), "realised": round(float(r.realised), 2),
        "lost to delay": round(float(r.latency_cost), 2), "note": r.note,
    } for r in res.trades])
    st.dataframe(df, width="stretch", hide_index=True)
else:
    st.info("No trade cleared the fees in this run. Try lower fees or more price shocks.")

if run_sens:
    st.subheader("Fee sensitivity (same simulated market)")
    rows = fee_sensitivity(minutes * 60, int(seed))
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

if run_lat:
    st.subheader("Latency sensitivity (same simulated market, 100 ms updates)")
    rows = latency_sensitivity(minutes * 60, int(seed), taker_fee=Decimal(fee_bps) / 10_000,
                               competition=COMPETITION[competition])
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption("'Lost to delay' = profit expected on the books we saw minus profit realised when orders arrived.")

with st.expander("Assumptions and limitations"):
    st.markdown("""
- The market is **simulated** with illustrative parameters; results are not calibrated to real exchanges.
- Order delay and competing arbitrageurs are simple models. With no competitors, gaps keep widening for about a
  second after a shock, so small delays can look profitable: that is a simulator artifact, not a real effect.
- Our orders don't move prices on later snapshots; passive fills use an estimated queue position.
- The market maker's quotes fill only from simulated public trades; "informed traders" is a simple model of
  adverse selection, not calibrated to real order flow.
- Each exchange holds its own balances and coins are never transferred between exchanges, so inventory
  drifts and limits later trades.
""")
