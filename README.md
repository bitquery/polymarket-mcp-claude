# Ask Claude about any Polymarket market, and check the answer

Connect Claude (or Cursor, ChatGPT, Codex) to the [Bitquery MCP server](https://bitquery.io/products/bitquery-mcp-server),
ask six questions about Polymarket in plain English, and check every answer against
Polymarket's own data with `verify.py`.

Walkthrough: [Polymarket MCP: we asked Claude six questions, all six answers matched Polymarket, and five looked wrong first](https://bitquery.io/blog/polymarket-mcp-claude)

The MCP server reads data only. Nothing here places orders or holds keys.

## 1. Connect the MCP server

The server lives at `https://mcp.bitquery.io` and signs you in with your Bitquery account
over OAuth: no key to paste. Every 7-day trial includes 100 free MCP credits.

| Client | How |
|---|---|
| Claude Code | `claude mcp add --transport http bitquery https://mcp.bitquery.io`, then sign in when it asks |
| Claude.ai or Claude Desktop | Settings → Connectors → Add custom connector → `https://mcp.bitquery.io` |
| ChatGPT | Settings → Connectors → Custom connector → `https://mcp.bitquery.io` |
| Cursor, VS Code | the one-click buttons on the [MCP server page](https://bitquery.io/products/bitquery-mcp-server) |
| OpenAI Codex | `codex mcp add bitquery --url https://mcp.bitquery.io` |

Ask "which Polymarket tools do you have?" to confirm. On 16 December 2026 the server
listed 16, all starting with `polymarket_`.

## 2. Ask the six questions

They are in [PROMPTS.md](PROMPTS.md), with the tools Claude called for each and what to
check. Each answer took one to three tool calls.

## 3. Check the answers

`verify.py` fetches the same figure from Polymarket's public Data API v2, the one its own
site reads. Python 3.9 or newer, standard library only, no key, no Bitquery token.

```bash
git clone https://github.com/bitquery/polymarket-mcp-claude && cd polymarket-mcp-claude
python verify.py scorecard          # our run of 16 Dec 2026, offline, under a second
python verify.py holders --condition 0xce610556ec78cfd7894f4169d91fe70e31c2fb49f927fffd7fe7d06530f88d56
```

| Command | Checks | Time |
|---|---|---|
| `python verify.py volume --condition 0x…` | a market's volume over a window, each fill once on its taker side | about 10 s per 5,000 fills |
| `python verify.py odds --token … --days 14` | one outcome's daily price points | about 1 s |
| `python verify.py holders --condition 0x…` | largest holders, as Polymarket shows them (netted) and gross | about 1 s |
| `python verify.py trader --wallet 0x… [--condition 0x…]` | a wallet's markets, volume, profit, and one position | about 1 s |
| `python verify.py resolution --question 0x… [0x…]` | resolution and dispute state | under 1 s per market |
| `python verify.py settlement --condition 0x…` | outcome, payout vector, winning shares not yet redeemed | about 2 s |
| `python verify.py scorecard` | recomputes our run from `results/` | under 1 s |

Each command prints its stages as it goes, then the result as JSON.

## Our run, 16 December 2026

| Prompt | Figures checked | Matched Polymarket | Matched before we lined up the comparison |
|---|---|---|---|
| 1. Five most traded markets, 24 hours | 5 | 5 | 0 |
| 2. Odds history, 14 days | 14 | 14 | 5 |
| 3. Largest holders | 10 | 10 | 9 |
| 4. A trader's record | 5 | 5 | 5 |
| 5. Disputes, 7 days | 24 | 24 | 8 |
| 6. A settlement check | 3 | 3 | 2 |

Every saved answer and every Polymarket response is in `results/`, and `scorecard.json`
holds each comparison.

## Why five answers looked wrong first

1. **Volume has two sides.** Polymarket's trade feed counts each fill once, on the side
   that took liquidity. The MCP's market ranking counts resting orders by default. Ask
   for taker volume (`order_side` "taker") to compare.
2. **A daily point is a moment.** Polymarket's daily price is the price at the start of
   the day. A candle's Close is the end. Compare a day's point with that day's Open.
3. **Holders are netted on Polymarket.** Its holder list subtracts each wallet's No from
   its Yes. The MCP reports what each wallet holds of the outcome you asked about.
4. **"Was disputed" is not the dispute count.** Polymarket's `was_disputed` flag was set
   on 8 of the 24 challenged markets. All 24 carry a re-proposed answer, and the MCP's
   transaction hash matched Polymarket's record for every one.
5. **Payouts are recorded twice.** A negative-risk redemption shows once for the holder
   in pUSD and once for the adapter in wrapped collateral (WCOL). Count it once.

And one for anyone writing their own checker: Polymarket's `/v2/trades` cursor drops the
market filter unless you send the market again with it, and the API answers 403 to
Python's default User-Agent. `verify.py` handles both.

## Cost

MCP plans are separate from API plans: Trading MCP is $19/mo ($13 billed yearly) with 25k
credits, and AI Investigation MCP is $149/mo ($100 billed yearly) with 200k credits and
all tools. Prices from [bitquery.io/pricing](https://bitquery.io/pricing) on 16 December 2026.
`verify.py` calls only Polymarket's free API.

MIT licence.
