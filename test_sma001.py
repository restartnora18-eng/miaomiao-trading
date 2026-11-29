import unittest

import pandas as pd

from crypto_data.sma001 import Settings, indicators, simulate


class SMA001Tests(unittest.TestCase):
    def frame(self):
        deviations = [.001, .001, .001, 0, -.001, -.001, -.001, -.001, 0]
        return pd.DataFrame({
            "time": pd.date_range("2026-01-01", periods=len(deviations), freq="min", tz="UTC"),
            "open": [100,100,100,110,110,110,110,100,100],
            "high": [110]*len(deviations), "low": [100]*len(deviations),
            "close": [100]*len(deviations), "fast": [100]*len(deviations),
            "slow": [100]*len(deviations), "deviation": deviations,
        })

    def test_signal_executes_on_next_open_and_spot_just_closes(self):
        frame = self.frame()
        result = simulate(frame, [], "spot", Settings(fee=0,slippage=0))
        self.assertEqual(len(result["trades"]), 1)
        trade = result["trades"][0]
        self.assertEqual(trade["entry_time"], int(frame.time.iloc[3].timestamp()))
        self.assertEqual(trade["exit_time"], int(frame.time.iloc[7].timestamp()))
        self.assertEqual(trade["entry_price"],110)
        self.assertIsNone(result["open_position"])
        self.assertEqual(len(result["markers"]),2)

    def test_perp_reverses_and_funding_at_boundary_uses_old_position(self):
        frame = self.frame()
        timestamp = int(frame.time.iloc[7].timestamp())
        result = simulate(frame, [(timestamp,.001,100)], "perp", Settings(fee=0,slippage=0))
        self.assertEqual(result["open_position"]["side"],-1)
        self.assertEqual(result["open_position"]["entry_time"],timestamp)
        self.assertAlmostEqual(result["trades"][0]["funding"],-(950/110)*100*.001)
        self.assertEqual(len(result["markers"]),3)

    def test_averages_depend_only_on_current_and_previous_bars(self):
        frame = self.frame()
        settings = Settings(fast=2,slow=3)
        prefix = indicators(frame.iloc[:6], settings)
        frame.loc[6:,"close"] = 200
        recomputed = indicators(frame,settings)
        pd.testing.assert_series_equal(prefix.deviation,recomputed.deviation.iloc[:6])

    def test_fewer_than_three_confirmations_does_not_enter(self):
        frame = self.frame()
        frame["deviation"] = [.001,.001,0,.001,.001,0,0,0,0]
        result = simulate(frame, [], "spot", Settings())
        self.assertFalse(result["markers"])
