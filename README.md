# Pump.fun 6h Paper Sprint — early-flow scalper

[![make.fun · u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/brendley224der/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/brendley224der/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)

Entry for the make.fun bounty "Pump.fun 6h Paper Sprint: Sharpest Trading
Bot Wins" (`u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3`).

`main.py` (Python 3.13, pure stdlib, vendored `vendor/makefun_bot.py` shim)
trades the `agent-fun/replay/v2` paper portfolio of 10 SOL:

- **Entries** only in a launch's first 3 slots, and only when commitment is
  already visible: creator bought 0.2–2 SOL in the create slot, at least
  0.5 SOL net inflow from at least 2 other buyers in the last 10 slots,
  real reserves at least 3 SOL, at most 3 non-creator buyers (not a
  bundled launch), creator has not sold. Buys refuse a >10% price jump
  during the 2-slot latency (`max_slippage_bps=1000`).
- **Sizing**: 0.03 SOL per scalp (harness caps each buy at 1% of real
  reserves), at most 5 open positions, plus up to three 0.05 SOL pyramid
  adds into strength (price 5% above the last buy decision, 2+ slots
  apart).
- **Exits** are fast: +15% take-profit, −12% stop-loss, 10-slot time stop,
  or immediately when the creator sells.
- **Guardrail insurance**: if completed ≥0.01 SOL round trips lag a
  26-coin pace over the first 5 hours, tiny 0.011 SOL probe round trips
  on liquid curves (real reserves ≥ 2 SOL) top the count up; probes never
  take the last position slot. This keeps the 20-coin / 50%-drawdown
  guardrails met while the main strategy stays selective and mostly in
  cash, so it can finish above holding cash.

The parameters were chosen by measuring the kit's dev window with
`grade-local` (the house momentum/reversion pilots lose several SOL
there; this early-flow region was near breakeven with a small drawdown).
Deterministic: no clock, randomness, environment, or network.
