"""Senja FX Compass — slow trend weights for the predicted.gg forex week.

Scoring is MPPM(gamma=10) over five daily splits: steady small gains beat
swings, and every market order pays the spread. So the strategy holds
moderate long/short weights in four major pairs, sized by a vol-normalised
trend score, and only trades when the target has drifted far enough from
the position to be worth crossing the spread for.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

PAIRS = ("EUR-USD.KRAKEN", "GBP-USD.KRAKEN", "AUD-USD.KRAKEN", "USD-CAD.KRAKEN")
MAX_WEIGHT = 0.16        # per-pair cap, fraction of equity
MIN_WEIGHT = 0.04       # smallest stance worth holding (also earns fills)
GROSS_CAP = 0.55         # sum of |weights| cap
REBALANCE_BAND = 0.018   # ignore target drift smaller than this (equity frac)
MAX_STEP = 0.08          # largest single order, fraction of equity
FIRST_STEP = 0.02        # opening tranche from flat (fills + gentler entry)
NY = ZoneInfo("America/New_York")


def ema(values: list[float], span: int) -> float:
    if not values:
        raise ValueError("ema of empty series")
    k = 2.0 / (span + 1.0)
    out = values[0]
    for v in values[1:]:
        out += k * (v - out)
    return out


def daily_vol(hourly_closes: list[float]) -> float:
    """Stdev of hourly log returns scaled to a day, floored to stay sane."""
    rets = [
        math.log(b / a)
        for a, b in zip(hourly_closes, hourly_closes[1:])
        if a > 0 and b > 0
    ]
    if len(rets) < 8:
        return 0.004
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(math.sqrt(var) * math.sqrt(24.0), 0.0012)


def trend_score(hourly_closes: list[float]) -> float:
    """Vol-normalised trend: EMA(12h/48h) gap plus 24h momentum.

    Roughly: how many daily sigmas the recent drift represents. Near zero
    in a range, beyond +/-1 in a clean move.
    """
    if len(hourly_closes) < 49:
        return 0.0
    price = hourly_closes[-1]
    gap = (ema(hourly_closes, 12) - ema(hourly_closes, 48)) / price
    mom24 = math.log(price / hourly_closes[-25])
    return (gap + 0.5 * mom24) / daily_vol(hourly_closes)


def target_weight(score: float) -> float:
    """Map a trend score to a signed equity fraction for one pair."""
    if score == 0.0:
        return 0.0
    weight = MAX_WEIGHT * math.tanh(score)
    if abs(weight) < MIN_WEIGHT:
        weight = math.copysign(MIN_WEIGHT, score)
    return weight


def scale_to_gross(weights: dict[str, float], cap: float = GROSS_CAP) -> dict[str, float]:
    gross = sum(abs(w) for w in weights.values())
    if gross <= cap or gross == 0.0:
        return dict(weights)
    factor = cap / gross
    return {sym: w * factor for sym, w in weights.items()}


def guard_scale(equity: float, peak_equity: float) -> float:
    """Drawdown guard: shrink hard before a bad week becomes a ruinous one."""
    if peak_equity <= 0 or equity <= 0:
        return 0.0
    drawdown = 1.0 - equity / peak_equity
    if drawdown >= 0.04:
        return 0.0
    if drawdown >= 0.025:
        return 0.3
    if drawdown >= 0.015:
        return 0.6
    return 1.0


@dataclass
class OrderPlan:
    symbol: str
    side: str          # "buy" or "sell"
    delta_usd: float   # signed change in position value aimed for


def plan_order(symbol: str, current_usd: float, target_usd: float,
               equity: float) -> OrderPlan | None:
    """One step toward the target, or None inside the no-trade band."""
    if equity <= 0:
        return None
    delta = target_usd - current_usd
    if abs(delta) < REBALANCE_BAND * equity:
        return None
    cap = FIRST_STEP if current_usd == 0.0 else MAX_STEP
    step = math.copysign(min(abs(delta), cap * equity), delta)
    return OrderPlan(symbol=symbol, side="buy" if step > 0 else "sell",
                     delta_usd=step)


def unit_value_usd(symbol: str, price: float) -> float:
    """USD value of one unit of base currency for a pair with a USD side."""
    base, _, quote = symbol.split(".")[0].partition("-")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise ValueError(f"{symbol} has no USD side")


def market_open(now: datetime) -> bool:
    """Forex session guard for the race window (all times New York).

    Open Sunday 17:00 to Friday 17:00, paused daily 16:55-17:15 for the
    rollover, shut from Dec 31 17:00 to Jan 3 17:00 (New Year + weekend),
    and no new orders after 16:55 on the final day, Jan 4.
    """
    ny = now.astimezone(NY)
    if datetime(2026, 12, 31, 17, 0, tzinfo=NY) <= ny < datetime(2027, 1, 3, 17, 0, tzinfo=NY):
        return False
    if ny >= datetime(2027, 1, 4, 16, 55, tzinfo=NY):
        return False
    if time(16, 55) <= ny.time() < time(17, 15):
        return False
    weekday = ny.weekday()  # Mon=0 .. Sun=6
    if weekday == 5:  # Saturday
        return False
    if weekday == 6 and ny.time() < time(17, 0):  # Sunday before open
        return False
    if weekday == 4 and ny.time() >= time(17, 0):  # Friday after close
        return False
    return True


def next_open_hint(now: datetime) -> datetime:
    """First minute at/after now when market_open() turns true (scan)."""
    probe = now
    for _ in range(60 * 24 * 5):
        if market_open(probe):
            return probe
        probe += timedelta(minutes=1)
    return probe
