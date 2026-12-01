# BTC scalp race bot — 1-minute bars

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/somanybaby/btc-scalp-race-20261201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/somanybaby/btc-scalp-race-20261201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

Entry for the [make.fun bounty "BTC scalp race on 1-minute bars"](https://make.fun/bounty/btc-race-4h-20261201-1000): a paper-trading bot for Coinbase Wrapped BTC on 1-minute on-chain bars, starting from $1,000, with orders filling at the next bar's open.

## Strategy

- **Trend-gated core position** — a core long position opens only when the 90-bar efficiency ratio shows a real trend and price sits above the 120-bar EMA; in chop it stays flat, which is what keeps a falling, directionless stretch from bleeding fees.
- **Core breathing** — trims into strength (z-score ≥ 3) and adds on dips (z ≤ −1.3), with basis-point floors so quiet markets don't manufacture fake signals; a 40 bps drop inside 30 minutes cuts exposure, a confirmed downtrend exits fully.
- **Pace guarantee** — small $100–120 scalp orders (deep-dip buys in chop, momentum follows in trend, bps-floored take-profit/stop-loss) keep the order count on pace for the race window's 20-trade bar, with a hard rule that a trade happens at least every 14 bars.
- **Risk brakes** — position sizes halve at 6% equity drawdown and new entries stop at 12%.

The bot is deterministic (same bars in, same orders out), uses only the Python standard library, and reads one JSON bar per line on stdin, answering with orders on stdout.
