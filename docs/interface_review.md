# Review: Will's execution contract vs `core/models.py`

**Reviewer:** Lance · **Reviewing:** [`execution_interface.md`](execution_interface.md) (Will, 6 Dec 2026)

> **Outcome (12 Dec 2026): adopted.** Lance approved Will's contract as the shared format, using Will's field names (`exchange`, `trading_pair`). `core/models.py`, the execution engine, the arbitrage strategy and all tests now follow it. Kirsten, Matthew and Aarth still need to confirm their sections.

Will's contract is more complete than the formats in `core/models.py`, and it is the better
design. The two disagree in several places, so one has to change before anyone builds against
either. Recommendation: **adopt Will's contract as the shared format for orders, fills and
balances**, keep the repo's naming conventions, and phase in the heavier parts.

## Where the two disagree

| Topic | `core/models.py` now | Will's contract | Recommended |
| --- | --- | --- | --- |
| Venue / pair field names | `venue`, `symbol` | `exchange`, `trading_pair` | Pick one name and use it everywhere; suggest Will's names |
| Side and type values | `buy`/`sell`, `market`/`limit` | `BUY`/`SELL`, `MARKET`/`LIMIT` | Will's (uppercase enums) |
| Limit price field | `limit_price` | `price` | Will's |
| Numbers | Python `float` | Exact `Decimal`, serialized as strings | Will's; floats will misreport fees and balances |
| Order statuses | `filled`, `partial`, `open`, `cancelled`, `rejected` on the Fill | `OPEN`, `PARTIALLY_FILLED`, `FILLED`, `CANCELLED`, `REJECTED` on the Order | Will's: status belongs to the Order, not the Fill |
| What a Fill is | One summary per order with average price | One immutable record per execution level; the Order holds filled qty, remaining qty and VWAP | Will's: needed for slippage and P&L analysis |
| Market order runs out of depth | Status `partial` | Keep fills, cancel remainder with `INSUFFICIENT_LIQUIDITY` | Will's |
| Stale or bad books | Detector skips them | Engine rejects with `MARKET_DATA_UNAVAILABLE` | Both: keep the detector check and add the engine check |
| Request identity | `order_id` generated on creation | Engine assigns `order_id`; caller supplies `client_order_id`; duplicates return the same order | Will's: protects against double-submitting an arbitrage leg |
| Ownership | None | `portfolio_id` on every order | Will's: needed for the student competition later |
| Fee detail | `fee` only | Fee amount and currency, maker/taker flag | Will's |
| Slippage | Not captured | Best opposite price at arrival stored on the Fill | Will's |
| Balances | Not modelled | Available and reserved per portfolio, exchange and asset | Will's |
| Market data | `OrderBook` only | Book snapshot also needs feed validity and a version; a separate Trade record (trade ID, aggressor side) for passive fills | Add `valid` and `version` to `OrderBook`; add a `Trade` model |
| Event log | None | `ExecutionEvent` with run sequence cursor, `events_after()` | Will's, but can come in Phase 2 (see below) |

## Suggested phasing (to protect the 22 Dec milestone)

**Build by 22 Dec:** order fields and validation, the five statuses, per-level Fills,
`Decimal` arithmetic, `client_order_id` deduplication, market orders, limit orders that take
liquidity at arrival, per-venue available and reserved balances, the three rejection reasons.

**Build by 3 Jan:** resting limit orders with trade-driven passive fills (needs Kirsten and
Matthew to confirm trade IDs and aggressor side are available), latency.

**Build by 10 Jan, or later if behind:** the `ExecutionEvent` log with `events_after()`
cursors, atomic commits, duplicate-cancel handling. Until then Aarth can read Fills and
portfolio snapshots directly.

## Lance's sign-off items

- **Submission and tracking of arbitrage legs:** approved. Two independent market orders with
  separate `client_order_id`s work for the arbitrage strategy.
- **Leg risk (strategy change, not an engine change):** one leg can fill while the other is
  cancelled for `INSUFFICIENT_LIQUIDITY` or rejected. The strategy will check both outcomes
  and unwind or log any unhedged position. This needs no change to Will's contract.
- **Cancellation and request IDs:** approved as written.

## Decisions (status)

1. ~~Adopt Will's contract as the shared format?~~ **Adopted 12 Dec.**
2. ~~Field names?~~ **`exchange` / `trading_pair` (Will's).**
3. Phasing: the whole contract, including the event log, is now implemented in a first version; Will owns refining it.
4. Kirsten and Matthew: can each exchange give trade IDs and aggressor side? If not, passive
   limit fills need a different approximation.

Once agreed, `core/models.py`, the arbitrage detector and its tests are updated in one pull
request so nobody builds against the old formats.
