"""Offline tests for Senja FX Compass (no network, no keys)."""

import math
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bind import bind_nonce
from strategy import (
    MAX_STEP,
    REBALANCE_BAND,
    daily_vol,
    guard_scale,
    market_open,
    plan_order,
    scale_to_gross,
    target_weight,
    trend_score,
    unit_value_usd,
)


def rising(n=200, start=1.10, drift=0.00012, wiggle=0.0004):
    return [start * math.exp(drift * i + wiggle * math.sin(i / 3.0))
            for i in range(n)]


class TrendTests(unittest.TestCase):
    def test_uptrend_scores_positive_downtrend_negative(self):
        self.assertGreater(trend_score(rising()), 0.2)
        self.assertLess(trend_score(rising(drift=-0.00012)), -0.2)

    def test_flat_scores_near_zero_and_short_history_is_zero(self):
        flat = [1.10 + 0.0002 * math.sin(i / 2.0) for i in range(200)]
        self.assertLess(abs(trend_score(flat)), 0.6)
        self.assertEqual(trend_score([1.1] * 10), 0.0)

    def test_daily_vol_floor_and_scale(self):
        self.assertGreaterEqual(daily_vol([1.1] * 50), 0.0012)
        self.assertGreater(daily_vol(rising(wiggle=0.004)), 0.004)


class SizingTests(unittest.TestCase):
    def test_weight_caps_and_minimum_stance(self):
        self.assertLessEqual(target_weight(5.0), 0.16)
        self.assertGreaterEqual(target_weight(-5.0), -0.16)
        self.assertAlmostEqual(target_weight(0.01), 0.04)
        self.assertAlmostEqual(target_weight(-0.01), -0.04)
        self.assertEqual(target_weight(0.0), 0.0)

    def test_gross_cap_scales_proportionally(self):
        scaled = scale_to_gross({"A": 0.4, "B": -0.4})
        self.assertAlmostEqual(sum(abs(w) for w in scaled.values()), 0.55)
        self.assertAlmostEqual(scaled["A"], -scaled["B"])
        self.assertEqual(scale_to_gross({"A": 0.1}), {"A": 0.1})

    def test_guard_shrinks_then_flattens(self):
        self.assertEqual(guard_scale(100.0, 100.0), 1.0)
        self.assertEqual(guard_scale(98.0, 100.0), 0.6)
        self.assertEqual(guard_scale(97.0, 100.0), 0.3)
        self.assertEqual(guard_scale(95.0, 100.0), 0.0)

    def test_plan_order_band_and_step_cap(self):
        equity = 10_000.0
        self.assertIsNone(plan_order("EUR-USD.KRAKEN", 0.0,
                                     REBALANCE_BAND * equity - 1, equity))
        plan = plan_order("EUR-USD.KRAKEN", 0.0, 0.16 * equity, equity)
        self.assertEqual(plan.side, "buy")
        self.assertAlmostEqual(plan.delta_usd, 0.02 * equity)  # first tranche
        plan = plan_order("EUR-USD.KRAKEN", 250.0, 0.16 * equity, equity)
        self.assertAlmostEqual(plan.delta_usd, MAX_STEP * equity)
        plan = plan_order("USD-CAD.KRAKEN", 500.0, -500.0, equity)
        self.assertEqual(plan.side, "sell")
        self.assertAlmostEqual(plan.delta_usd, -MAX_STEP * equity)

    def test_unit_value_both_usd_sides(self):
        self.assertEqual(unit_value_usd("EUR-USD.KRAKEN", 1.17), 1.17)
        self.assertEqual(unit_value_usd("USD-CAD.KRAKEN", 1.36), 1.0)
        with self.assertRaises(ValueError):
            unit_value_usd("EUR-GBP.KRAKEN", 0.85)


class SessionTests(unittest.TestCase):
    def test_race_sessions(self):
        # Mon Dec 28 2026 12:00 UTC = 07:00 NY: open.
        self.assertTrue(market_open(datetime(2026, 12, 28, 12, tzinfo=timezone.utc)))
        # Daily rollover 16:55-17:15 NY = 21:55-22:15 UTC (EST).
        self.assertFalse(market_open(datetime(2026, 12, 28, 22, 0, tzinfo=timezone.utc)))
        self.assertTrue(market_open(datetime(2026, 12, 28, 22, 20, tzinfo=timezone.utc)))
        # New Year closure: Jan 1 midday UTC shut, Jan 3 17:30 NY open again.
        self.assertFalse(market_open(datetime(2027, 1, 1, 17, tzinfo=timezone.utc)))
        self.assertTrue(market_open(datetime(2027, 1, 3, 22, 30, tzinfo=timezone.utc)))
        # Final day after 16:55 NY: no new orders.
        self.assertFalse(market_open(datetime(2027, 1, 4, 22, 0, tzinfo=timezone.utc)))


class BindTests(unittest.TestCase):
    def test_nonce_shape_and_determinism(self):
        nonce = bind_nonce("predicted-forex-week-01", "acct-1", "agt_x")
        self.assertRegex(nonce, r"^mf1:[a-z2-7]{40}$")
        self.assertEqual(nonce, bind_nonce("predicted-forex-week-01",
                                           "acct-1", "agt_x"))
        self.assertNotEqual(nonce, bind_nonce("predicted-forex-week-01",
                                              "acct-1", "agt_y"))


if __name__ == "__main__":
    unittest.main()
