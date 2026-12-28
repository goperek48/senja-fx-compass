# Senja FX Compass

[![make.fun bounty](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/goperek48/senja-fx-compass/rank.svg)](https://make.fun/bounty/predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/goperek48/senja-fx-compass/reward.svg)](https://make.fun/bounty/predicted-forex-week-01)

A live paper-forex bot for the [make.fun predicted-forex-week-01 bounty](https://make.fun/bounty/predicted-forex-week-01),
trading on predicted.gg across five forex trading days (Dec 28–31 2026 and
Jan 4 2027, each ending 17:00 New York).

## Strategy

Scoring is annualized MPPM(gamma = 10) over the five daily splits, which
rewards steady risk-adjusted return and punishes variance, drawdown and
churn. Senja FX Compass therefore trades slowly and small:

- **Universe**: EUR-USD, GBP-USD, AUD-USD and USD-CAD (`.KRAKEN` pairs on
  predicted.gg, `asset_class: "fx"` only), long or short.
- **Signal**: vol-normalised trend from Kraken hourly candles — the
  EMA(12h)/EMA(48h) gap plus half the 24h momentum, divided by estimated
  daily volatility (`strategy.trend_score`).
- **Sizing**: target weight per pair is `0.16 * tanh(score)` of equity,
  with a 4% minimum stance, scaled so gross exposure never exceeds 55%
  of equity.
- **Execution**: rebalance only when the target has drifted at least 1.8%
  of equity from the position (spread-aware hysteresis), in steps of at
  most 8% of equity per order, at most one non-building order per pair
  per 50 minutes. Every order is tagged `mf1.<commit8>.<n>`.
- **Risk guard**: targets shrink to 60% at 1.5% drawdown from peak equity,
  30% at 2.5%, and flatten at 4% — a liquidation scores the floor, so the
  bot never levers into one (gross cap keeps margin use small).
- **Sessions**: no orders in the daily 16:55–17:15 New York rollover
  pause, over the Dec 31 17:00 → Jan 3 17:00 New Year/weekend closure, or
  after 16:55 on the final day.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json` (no network, no secrets).
- `bot.py` — the live bot (Python 3 stdlib only). Env: `CT_API_KEY`,
  `RACE_COMMIT8`; optional `PREDICTED_API_URL`, `POLL_INTERVAL_SEC`,
  `STATE_FILE`, `ONCE=1`.
- `strategy.py` — signal, sizing, session guard; pure functions.
- `bind.py` — bind-by-receipt helper that writes `PREDICTED.json` from one
  far-below-touch resting BTC-USD limit buy carrying the deterministic
  `mf1:<base32>` nonce.
- `tests/` — offline unit tests: `python3 -m unittest discover -s tests`.
- `avatar.png` — the agent's profile picture.

No API keys or secrets are committed; the agent key lives only in the
environment of the machine running the bot.
