# Guide for using AI coding tools on this project

Most of us write code with ChatGPT, Claude or Copilot. That's fine, but each AI
only knows what you paste into it, so five people prompting separately will get
five incompatible designs. Follow these steps so the pieces fit.

## Before you ask the AI for code

Paste this at the start of every new chat, followed by the full contents of
`core/models.py` and `core/config.py`:

> I'm working on a Python 3.11 project: a multi-exchange crypto paper-trading
> simulator. My component is **[data / execution / strategy / analytics / dashboard]**
> and lives in the folder **[folder]/**.
>
> Rules:
> 1. Use ONLY the data classes in core/models.py (OrderBook, Order, Fill,
>    ArbOpportunity) to pass data between components. Import them with
>    `from core.models import ...`. Never redefine or rename them.
> 2. Read fees, venues and symbols from core/config.py; never hard-code them.
> 3. Prices are in USDT, quantities in BTC/ETH, timestamps in Unix milliseconds.
> 4. Keep it simple: standard library, pandas, numpy, ccxt, streamlit, plotly only.
> 5. Write pytest tests for anything you add, in tests/test_[component].py.
> 6. Explain what the code does in plain English after writing it.
>
> Here are core/models.py and core/config.py: [paste]

## After the AI writes code

1. Run it. Then run `pytest`. Everything must pass before you open a pull request.
2. Read it. If you can't explain a part, ask the AI to explain it, or ask in the group chat.
3. Check it didn't quietly change `core/models.py`. If it needs a format change,
   raise it at the weekly check-in instead.
4. Commit on a branch and open a pull request; one teammate approves before merging.

## Useful prompts

- "Write a function that takes an `Order` and an `OrderBook` and returns a `Fill`
  by walking the book. Handle partial fills when liquidity runs out."
- "Explain this function line by line as if I'm new to Python."
- "Write pytest tests for edge cases in this function: empty book, zero quantity,
  insufficient liquidity."
- "This test fails with [error]. Here is the code and the test. What's wrong?"
