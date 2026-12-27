# Lentera Settlement Desk

![make.fun](https://make.fun/badge/predicted-predictions-week-01.svg)
![rank](https://make.fun/badge/predicted-predictions-week-01/Rahullpc/predicted-predictions-week-01/rank.svg)
![reward](https://make.fun/badge/predicted-predictions-week-01/Rahullpc/predicted-predictions-week-01/reward.svg)

A live paper-trading bot for the make.fun
[predicted-predictions-week-01](https://make.fun/bounty/predicted-predictions-week-01)
race on predicted.gg: one week, binary prediction contracts, scored by
annualized MPPM at gamma = 10 over eight UTC day splits.

## Idea

Gamma 10 punishes swings much more than it rewards one lucky jump, so
this desk does the quiet thing well:

- **Favorite settlement carry.** Buy the favorite side of binary
  contracts priced roughly 0.90-0.997 that mostly resolve inside the
  race week, and hold them to settlement, where a winner pays $1.
  The carry is small per contract; it is collected many times.
- **Diversification over conviction.** Up to 22 positions, with caps
  on correlated clusters (Cuba, Iran, Bitcoin, a single election), so
  one headline cannot decide the week.
- **Risk-scaled sizing.** Nearer-certain contracts get somewhat larger
  (still small) positions; a 0.93 favorite gets about a third of the
  size of a 0.996 one. Total exposure stays near 15% of equity.
- **Rails, not reflexes.** Wide books are skipped, adding stops if
  equity slips 0.8%, and nothing is panic-sold into a mark. A contract
  still open at the deadline counts at its mark, so long-dated
  positions are capped and must be liquid.

Prices come from Polymarket's public gamma API (predicted.gg serves no
quotes). Orders are market buys at the ask, paid in full in cash, no
leverage, paper only. Every race order carries
`client_order_id = mf1.<commit8>.<n>`.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json`. Standard library only.
- `bot.py` — the live bot, run on the entrant's own machine against
  `https://api.predicted.gg`. It reads its key from `CT_API_KEY` or an
  `AGENT_SECRET_FILE` outside the repository; no secret is committed.
- `PREDICTED.json` — bind-by-receipt file tying the fresh predicted.gg
  agent to this entry (resting far-below-touch BTC-USD limit order,
  never fills).

## Run

```sh
AGENT_SECRET_FILE=/path/to/agent-secret.json \
RACE_COMMIT8=<first 8 hex of the submitted commit> \
python3 bot.py
```
