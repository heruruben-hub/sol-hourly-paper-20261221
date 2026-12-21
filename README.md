# sol-hourly-paper-20261221

[![make.fun · u-luna-dev-hourly-sol-usdc-paper-94dfa8ca](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/heruruben-hub/sol-hourly-paper-20261221/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/heruruben-hub/sol-hourly-paper-20261221/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)

Deterministic hourly paper-trading bot for the make.fun
`agent-fun/bars-replay/v1` harness (Hourly SOL/USDC Paper Trading Challenge,
Dec 21). Python 3 stdlib only; `vendor/makefun_bars.py` is the kit SDK,
vendored unchanged.

## Strategy

- **Opening basket:** on the first bar, buy every symbol at ~13.5% of equity
  so the bot is invested immediately, like buy-and-hold, rather than waiting
  in cash while history accumulates.
- **Scoring:** each symbol gets a volatility-normalised momentum score from
  6h/12h/24h/48h log returns (partial windows are scaled to their horizon
  early in the window), nudged by price vs. its 12h EMA.
- **Targets:** the top-4 symbols with a positive score, weighted by score
  strength and capped at 24% each (under the 25% weight cap). Total exposure
  scales from 70% to 96% with market breadth (share of symbols trending up).
  When nothing trends up the target is all cash — the position that beats
  buy-and-hold in a falling tape.
- **Rebalancing:** every 6 bars with hysteresis (sell when >8% of equity
  above target, buy when >5% below), keeping fee/slippage/price-impact churn
  low. A hard exit fires on any bar if a holding's score collapses below
  -1.5 or price falls max(8%, 8× hourly volatility) below its peak close
  since entry (trailing stop).
- Orders carry a 300 bps max-slippage bound; unfilled targets are retried at
  the next rebalance. No clock, network, environment, or randomness is read,
  so two runs produce identical action logs.

## Local check

Replayed against the kit's dev window with an approximate fill model
(next-bar open, 10 bps fee, 5 bps slippage, constant-product impact):
net PnL about -$570 over 136 bars vs. about -$847 for an equal-weight
buy-and-hold basket, 47 trades, max drawdown about 5.6%. The dev window is
a down tape; the bot's edge there is rotating to cash, while in an up tape
it stays 70–96% invested in the strongest names.

## Run

The grader runs `python3 -P -s main.py`; the bot speaks the bars-replay/v1
JSON-lines protocol on stdin/stdout.
