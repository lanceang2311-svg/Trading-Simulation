"""
Simulated multi-exchange market. Owners: Kirsten + Matthew.

A stand-in for live exchange data, so the whole system can run offline and
reproducibly (same seed -> same market). Produces the same OrderBook and Trade
objects as data/feeds.py, so nothing downstream can tell the difference.

How it works (all parameters are illustrative, NOT calibrated to real markets):
- One hidden "fair" BTC price follows a random walk.
- Each exchange's mid-price chases the fair price at its own speed (some venues
  react faster than others) plus a little noise. Gaps between venues are what
  arbitrage feeds on.
- Rare jumps ("black-swan" shocks) move the fair price a few percent at once;
  slower venues lag behind, which opens bigger cross-exchange spreads.
- Optional competing arbitrageurs (competition > 0) pull the exchanges' prices towards
  each other every second, as real arbitrage firms do. Without them, gaps after a shock
  keep widening until the slow exchanges catch up, which flatters slow strategies.
- Optional informed order flow (informed_flow > 0): when an exchange's price lags the fair
  price, more trades hit it in the direction the price is about to move. This is the
  adverse selection market makers face. It changes only which side trades print on.
- Each venue shows 10 price levels a side and prints a few random public trades
  per second at its best bid/ask, with a known aggressor side.

    python -m data.simulated       # print a few seconds of simulated books
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, Iterator, List, Tuple, Union

from core import config
from core.models import OrderBook, Side, Trade

MarketEvent = Union[OrderBook, Trade]


@dataclass
class VenueProfile:
    speed: float          # fraction of the gap to fair value closed each second (1 = instant)
    half_spread_bps: float
    depth_btc: float      # average quantity at each level
    noise_bps: float      # random wobble of this venue's mid each second
    trades_per_sec: float


DEFAULT_PROFILES = {
    "binance": VenueProfile(speed=0.9, half_spread_bps=0.5, depth_btc=0.40, noise_bps=0.5, trades_per_sec=3.0),
    "coinbase": VenueProfile(speed=0.6, half_spread_bps=1.0, depth_btc=0.25, noise_bps=1.0, trades_per_sec=2.0),
    "kraken": VenueProfile(speed=0.35, half_spread_bps=1.5, depth_btc=0.20, noise_bps=1.5, trades_per_sec=1.5),
}


@dataclass
class SimulatedMarket:
    seed: int = 42
    trading_pair: str = "BTC/USDT"
    start_price: float = 90_000.0
    annual_vol: float = 0.60
    jump_prob_per_sec: float = 1 / 900      # about four shocks an hour
    jump_size: float = 0.015                # typical shock: 1.5% of price
    levels: int = 10
    step_ms: int = 1000                     # time between book updates; use 100 to study latency
    competition: float = 0.0                # share of cross-exchange gaps other arbitrageurs close per second
    informed_flow: float = 0.0              # 0 = trade sides are coin flips; 1 = strongly lean towards fair value
    start_ms: int = 1_767_225_600_000       # 2026-01-01 00:00 UTC
    profiles: Dict[str, VenueProfile] = field(default_factory=lambda: dict(DEFAULT_PROFILES))

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.fair = self.start_price
        self.mids = {v: self.start_price for v in self.profiles}
        self.version = {v: 0 for v in self.profiles}
        self.t = 0
        self._trade_n = 0
        self.jumps: List[Tuple[int, float]] = []   # (time_ms, % move) for the dashboard
        self.dt = self.step_ms / 1000                # step length in seconds
        self.sigma = self.annual_vol / math.sqrt(365 * 24 * 3600) * math.sqrt(self.dt)

    def _tick(self, venue: str) -> Decimal:
        return config.VENUES[venue].tick_size if venue in config.VENUES else Decimal("0.01")

    def _price(self, x: float, venue: str) -> Decimal:
        tick = self._tick(venue)
        return (Decimal(repr(x)) / tick).to_integral_value() * tick

    def _qty(self, x: float) -> Decimal:
        return Decimal(repr(round(max(x, 0.0001), 4)))

    def step(self) -> List[MarketEvent]:
        """Advance one step (step_ms); return the new books and trades.
        Speeds, noise, shock odds and trade rates are scaled so the market behaves the
        same per second whatever the step length."""
        self.t += 1
        now = self.start_ms + self.t * self.step_ms
        self.fair *= math.exp(self.rng.gauss(0, self.sigma))
        if self.rng.random() < self.jump_prob_per_sec * self.dt:
            move = self.rng.gauss(0, self.jump_size)
            self.fair *= 1 + move
            self.jumps.append((now, move * 100))

        events: List[MarketEvent] = []
        if self.competition > 0:
            for v, prof in self.profiles.items():
                self._move_mid(v, prof)
            pull = 1 - (1 - self.competition) ** self.dt
            avg = sum(self.mids.values()) / len(self.mids)
            for v in self.mids:
                self.mids[v] += pull * (avg - self.mids[v])
        for v, prof in self.profiles.items():
            if self.competition <= 0:
                self._move_mid(v, prof)   # same random-number order as before, so old seeds reproduce
            m = self.mids[v]
            half = m * prof.half_spread_bps / 10_000
            tick = float(self._tick(v))
            bid0 = self._price(m - max(half, tick), v)
            ask0 = self._price(m + max(half, tick), v)
            if ask0 <= bid0:
                ask0 = bid0 + self._tick(v)
            bids, asks = [], []
            for k in range(self.levels):
                step = self._tick(v) * Decimal(1 + k * 2)
                size = self.rng.expovariate(1 / (prof.depth_btc * (1 + 0.5 * k)))
                bids.append((bid0 - step * k, self._qty(size)))
                size = self.rng.expovariate(1 / (prof.depth_btc * (1 + 0.5 * k)))
                asks.append((ask0 + step * k, self._qty(size)))
            self.version[v] += 1
            book = OrderBook(v, self.trading_pair, bids, asks, receive_ms=now, source_ms=now, version=self.version[v])
            events.append(book)
            n = self._poisson(prof.trades_per_sec * self.dt)
            for _ in range(n):
                self._trade_n += 1
                p_buy = 0.5
                if self.informed_flow > 0:
                    lag_bps = (self.fair - m) / m * 10_000          # positive: this venue is too cheap
                    p_buy = 0.5 + 0.5 * self.informed_flow * math.tanh(lag_bps / 2)
                aggressor = Side.BUY if self.rng.random() < p_buy else Side.SELL
                px = book.best_ask if aggressor is Side.BUY else book.best_bid
                events.append(Trade(v, self.trading_pair, f"{v}-{self._trade_n}", px,
                                    self._qty(self.rng.expovariate(1 / 0.05)), now, aggressor))
        return events

    def _move_mid(self, v: str, prof: VenueProfile) -> None:
        m = self.mids[v]
        speed = prof.speed if self.dt == 1 else 1 - (1 - prof.speed) ** self.dt
        m += speed * (self.fair - m)
        m *= 1 + self.rng.gauss(0, prof.noise_bps / 10_000 * math.sqrt(self.dt))
        self.mids[v] = m

    def _poisson(self, lam: float) -> int:
        l, k, p = math.exp(-lam), 0, 1.0
        while True:
            p *= self.rng.random()
            if p <= l:
                return k
            k += 1

    def run(self, seconds: float) -> Iterator[List[MarketEvent]]:
        for _ in range(int(round(seconds * 1000 / self.step_ms))):
            yield self.step()


if __name__ == "__main__":
    m = SimulatedMarket()
    for events in m.run(3):
        for e in events:
            if isinstance(e, OrderBook):
                print(f"{e.exchange:9s} v{e.version}  bid {e.best_bid}  ask {e.best_ask}")
        print()
