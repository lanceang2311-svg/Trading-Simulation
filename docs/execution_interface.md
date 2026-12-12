# Simulated execution engine — interface contract

**Author:** Will Yu · **Milestone:** 6 December 2026 · **Status:** adopted 12 Dec 2026 (Lance); implemented in `execution/engine.py`
(see [`interface_review.md`](interface_review.md) for review notes and open decisions)

The engine accepts simulated spot orders for one exchange and trading pair at a time.
Strategies use the same interface for arbitrage legs, market-making quotes and smart
order routing. Each leg has its own outcome and uses the simulated funds held at its venue.

## 1. Order and execution interfaces

| Interface | Contract |
| --- | --- |
| `submit_order(request) -> Order` | Returns the order ID and current status after processing the request. A validly formed request that fails a business rule returns `REJECTED` with a reason. Malformed input returns a validation error. |
| `cancel_order(portfolio_id, order_id, cancel_request_id) -> CancelResult` | Cancels the remaining quantity of an open order. Returns `CANCELLED`, `ALREADY_TERMINAL` or `ORDER_NOT_FOUND` and the current order if visible to the caller. |
| `get_order(portfolio_id, order_id) -> Order` | Reads the latest order state. Unknown orders return `ORDER_NOT_FOUND`. |
| `events_after(sequence) -> ExecutionEvent[]` | Returns ordered events after the supplied cursor. Consumers resume from their last applied sequence and apply each event once. |
| `get_portfolio(portfolio_id) -> PortfolioSnapshot` | Returns balances and open orders as of a reported event sequence, so a consumer can read the snapshot and resume from that point. |
| `on_market_event(event)` | Accepts normalized book snapshots and, when available, trades. A snapshot includes exchange, pair, bids and asks as price/quantity levels, source timestamp if available, simulation receive time, feed validity and a version. A trade includes exchange, pair, trade ID, price, quantity, receive time and aggressor side if known. |

Orders, cancels and market events use one processing sequence per simulation run.
Simulation time is UTC and recorded on every event. Use recorded receive order for replay,
including a stable tie-break for equal timestamps. Scope event reads to the caller's
authorized portfolio where applicable and retain the run sequence as the cursor.

## 2. Order structure

| Field | Meaning and validation |
| --- | --- |
| `exchange` | Normalized venue ID such as `kraken`. The exchange and pair must be enabled together. |
| `trading_pair` | Canonical `BASE/QUOTE` string such as `BTC/USDT`. Supported pairs come from the market-data team. |
| `side` | `BUY` acquires base currency. `SELL` spends base currency. |
| `quantity` | Positive base-asset amount subject to the venue's quantity step and minimum size. |
| `order_type` | `MARKET` or `LIMIT`. Markets use available depth immediately. Limits can remain open until filled or cancelled. |
| `price` | Quote currency per unit of base. Required and positive for `LIMIT`, with valid tick precision. Omit or use null for `MARKET`. |
| `portfolio_id` | Owner of the order and venue balances. |
| `client_order_id` | Caller-generated request ID, unique per portfolio within a run. Repeating the same request returns the existing order. Reusing the ID with changed fields returns an ID conflict. |

Use exact decimal arithmetic and serialize prices, quantities, fees and balances as decimal
strings. Venue configuration supplies tick size, quantity step, minimum order size, fee rates
and rounding rules. The engine assigns an `order_id` and records submission and update times,
status, filled quantity, remaining quantity and volume-weighted average fill price. The average
is null until the first fill. Terminal orders have zero open quantity, even when requested
quantity minus filled quantity is positive.

## 3. Orders, fills, cancellations and portfolio updates

| Record | Fields and behaviour |
| --- | --- |
| `Order` | Stores the original request and current state. Statuses are `OPEN`, `PARTIALLY_FILLED`, `FILLED`, `CANCELLED` and `REJECTED`. `OPEN` and `PARTIALLY_FILLED` can receive fills or be cancelled. `FILLED`, `CANCELLED` and `REJECTED` are terminal. |
| `Fill` | Immutable record per execution level or passive match. Carries `fill_id`, `order_id`, exchange, pair, side, base quantity, execution price, quote notional, fee amount and currency, maker/taker flag, simulation time and source book version or trade ID. Capture the best opposite price at arrival for immediately executable orders so analytics can measure slippage. |
| `CancelResult` | Carries `cancel_request_id`, `order_id`, result, cancelled quantity, reason and time. A successful cancellation releases the remaining reservation and leaves previous fills in the record. Duplicate cancel requests return the original result. Fill/cancel races resolve by processing sequence. |
| `PortfolioUpdate` | Carries the triggering order or fill ID, portfolio ID, exchange, time and the available and reserved balance deltas by asset. The snapshot reports available and reserved amounts by portfolio, exchange and asset. Base-asset holdings equal available plus reserved. |
| `ExecutionEvent` | Envelope with run ID, increasing sequence, simulation time and type. Types are `ORDER_ACCEPTED`, `ORDER_REJECTED`, `FILL`, `ORDER_CANCELLED` and `PORTFOLIO_UPDATED`. Order events and fills include the resulting order state. Commit each processing step's order changes, fills, balance changes and events atomically. |

### Execution

A market buy walks asks from lowest to highest price. A market sell walks bids from highest
to lowest. Simulated orders share the remaining depth of a book version. A limit order takes
eligible liquidity at arrival, at or below its limit for a buy or at or above it for a sell.
Any limit remainder rests. For a market order that runs out of liquidity, preserve any fills
and cancel the remainder with `INSUFFICIENT_LIQUIDITY`. Reject submissions against missing,
invalid or stale books with `MARKET_DATA_UNAVAILABLE`. Configure book freshness by venue and
suspend matching on invalid data. With simulated latency enabled later, evaluate the book at
engine arrival time.

### Passive limit fills

Start with a conservative trade-driven approximation. Use observed trades with a known
compatible aggressor side and a price at or through the resting limit. At the same price,
first consume estimated displayed quantity ahead of the simulated order, then allocate
remaining trade size to simulated orders in queue order. For trades through the limit, use
the resting limit as the simulated execution price. Share each trade's quantity across
eligible orders and deduplicate trade IDs. Book touches alone do not generate fills. Public
data cannot establish exact queue position, so record this as an estimate.

### Balances and fees

The first version assumes spot balances, quote-currency fees and separate simulated funds at
each exchange. For limits, reserve base quantity for a sell or limit notional plus a fee
allowance for a buy. For markets, preview fills from the eligible depth and verify funds for
the planned fills including fees before committing. Reject unaffordable orders with
`INSUFFICIENT_BALANCE`. On a fill, debit base and credit net quote for a sell, or debit quote
including fees and credit base for a buy. Recalculate the reserve for any open remainder and
release price improvement, excess fee allowance and cancelled reserves back to available
funds. Aarth can calculate cost basis and P&L from fills, fees and valuation prices.

### Worked example

With 300 USDT on one simulated venue and a 0.1% quote fee, place a limit buy for 2 units at
100 USDT.

| Step | Available USDT | Reserved USDT | Base held |
| --- | --- | --- | --- |
| Start | 300.000 | 0 | 0 |
| Place limit buy 2 @ 100 (reserve 200 + 0.20 fee) | 99.800 | 200.200 | 0 |
| 1 unit fills at 99 (debit 99.099; reserve for remainder now 100.10) | 100.801 | 100.100 | 1 |
| Cancel remainder (release 100.10) | 200.901 | 0 | 1 |

The order ends `CANCELLED` with 1 unit filled. The example assumes fees can be represented to
three decimal places.

## Sign-off

| Reviewer | Confirms for integration | Status |
| --- | --- | --- |
| Lance | Submission and cancellation calls, request IDs, independent execution outcomes for arbitrage legs and routed orders | Approved 12 Dec 2026 |
| Kirsten and Matthew | Canonical venue/pair IDs, available pairs and depth, feed timestamps and validity, whether trade IDs and aggressor side are available | Pending |
| Aarth | Fill and fee fields, portfolio snapshot and balance deltas, event cursor for analytics and replay | Pending |
