# Guide for using AI coding tools on this project

Most of us write code with ChatGPT, Claude or Copilot. That's fine, but each AI
only knows what you paste into it, so five people prompting separately will get
five incompatible designs. Follow these steps so the pieces fit.

## Before you ask the AI for code

Paste this at the start of every new chat, followed by the full contents of
`core/models.py` and `core/config.py` (and `docs/execution_interface.md` if you touch orders):

> I'm working on a Python 3.11 project: a multi-exchange crypto paper-trading
> simulator. My component is **[data / execution / strategy / analytics / dashboard]**
> and lives in the folder **[folder]/**.
>
> Rules:
> 1. Use ONLY the data classes in core/models.py (OrderBook, Trade, OrderRequest,
>    Order, Fill, CancelResult, ExecutionEvent, ArbOpportunity) to pass data between
>    components. Import them with `from core.models import ...`. Never redefine them.
>    Field names: `exchange`, `trading_pair`; sides `Side.BUY`/`Side.SELL`.
> 2. All prices, quantities, fees and balances are decimal.Decimal, never float.
> 3. Read venue rules (fees, tick size, quantity step) from core/config.py VENUES.
> 4. Send orders only through execution/engine.py ExecutionEngine.submit_order.
> 5. Prices are in USDT, quantities in BTC/ETH, timestamps in Unix milliseconds.
> 6. Keep it simple: standard library, pandas, numpy, ccxt, streamlit, plotly only.
> 7. Write pytest tests for anything you add, in tests/test_[component].py.
> 8. Explain what the code does in plain English after writing it.
>
> Here are core/models.py and core/config.py: [paste]

## After the AI writes code

1. Run it. Then run `pytest`. Everything must pass before you open a pull request.
2. Read it. If you can't explain a part, ask the AI to explain it, or ask in the group chat.
3. Check it didn't quietly change `core/models.py`. If it needs a format change,
   raise it at the weekly check-in instead.
4. Commit on a branch and open a pull request; one teammate approves before merging.

## Useful prompts

- "Using ExecutionEngine, write a function that places a LIMIT buy, waits for
  trades, and cancels it after 30 seconds if unfilled."
- "Explain this function line by line as if I'm new to Python."
- "Write pytest tests for edge cases in this function: empty book, zero quantity,
  insufficient liquidity."
- "This test fails with [error]. Here is the code and the test. What's wrong?"
