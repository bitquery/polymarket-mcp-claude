# The six prompts

Asked in Claude with the Bitquery MCP server connected, on 16 December 2026 between
16:15 and 16:30 UTC. The tool calls are the ones Claude made. Swap in any market or
wallet: the shape of each answer stays the same.

## 1. Top markets

> What are the five most traded Polymarket markets in the last 24 hours?

Tools: `polymarket_top_markets` (1 call).

Check: `python verify.py volume --condition <each market's condition id>`. Polymarket's
feed counts each fill on its taker side, so ask the agent for taker volume too ("rank them
by taker volume" or "use order_side taker").

## 2. Odds history

> How have the odds on "Will David Lisnard win the 2027 French presidential election?"
> moved over the last two weeks? Daily open and close for Yes.

Tools: `polymarket_market_info`, then `polymarket_market_price_history` with a 1-day
interval (2 calls).

Check: `python verify.py odds --token <the Yes asset id> --days 14`. Polymarket's daily
point is the price at the start of the day: compare it with that day's Open.

## 3. Largest holders

> Who holds the most Yes shares in that market?

Tools: `polymarket_outcome_holders` (1 call).

Check: `python verify.py holders --condition <condition id>` and read the `gross` list.
Polymarket's site nets each wallet's Yes against its No.

## 4. A trader's record

> What is the track record of 0x5b6331e7ff0831a3fe2ed12004747db1a9c911a4? How long has it
> traded, how much, and is its Lisnard position up or down?

Tools: `polymarket_trader_summary`, then `polymarket_trader_positions` for the one market
(2 calls).

Check: `python verify.py trader --wallet <address> --condition <condition id>`. The MCP's
lifetime card counts volume and markets, not profit: Polymarket's profile adds all-time
profit, which the MCP gives per position.

## 5. Disputes

> Which Polymarket markets were disputed in the last 7 days, and how did they end?

Tools: `polymarket_market_disputes` with a 168-hour window (1 call).

Check: `python verify.py resolution --question <question ids>`. Match the transaction hash
and look for a re-proposed answer; Polymarket's `was_disputed` flag marks only some
challenged markets.

## 6. A settlement check

> Did "Will Gadi Eizenkot be the next Prime Minister of Israel?" settle? To what, when, and
> how many winning shares are still unredeemed?

Tools: `polymarket_market_events`, `polymarket_settlements` and
`polymarket_outcome_holders` (3 calls).

Check: `python verify.py settlement --condition <condition id>`. Open interest on
Polymarket equals the winning shares nobody has redeemed. Each payout appears twice in the
settlement records, once in pUSD and once in WCOL: count it once.
