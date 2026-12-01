import unittest
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import pandas as pd

from crypto_data.strategy_manager import BacktestManager, chart_points, validate, self_result
from crypto_data.cb001 import indicators as cb_indicators
from crypto_data.sr001 import Settings as SRSettings, levels as sr_levels
from crypto_data.backtest_compare import shared_metrics


class StrategyManagerTests(unittest.TestCase):
    def test_registry_request_preserves_sma_defaults(self):
        request = validate({"strategy": "SMA001", "engine": "compare", "pair": "BTC/USDT",
                            "start": "2026-11-28", "end": "2026-11-29"})
        self.assertEqual((request["parameters"]["fast"], request["parameters"]["slow"]), (5, 50))
        self.assertEqual(request["parameters"]["slippage"], .0002)

    def test_sr_strategy_defaults(self):
        request = validate({"strategy": "SR001", "engine": "freqtrade", "pair": "BTC/USDT",
                            "start": "2026-11-28", "end": "2026-11-29"})
        self.assertEqual((request["timeframe"], request["sr_parameters"]["lookback"]), ("5m", 60))

    def test_shared_lock_blocks_concurrent_backtest(self):
        lock = threading.Lock()
        lock.acquire()
        manager = BacktestManager(execution_lock=lock)
        try:
            with patch("crypto_data.strategy_manager.external_download_running", return_value=False):
                with self.assertRaises(RuntimeError):
                    manager.start({"strategy": "SMA001", "engine": "compare", "pair": "BTC/USDT",
                                   "start": "2026-11-28", "end": "2026-11-29"})
        finally:
            lock.release()

    def test_okx_self_engine_reads_same_feather(self):
        request = validate({"strategy": "SMA001", "engine": "self", "pair": "BTC/USDT",
                            "start": "2026-11-28", "end": "2026-11-29"})
        with TemporaryDirectory() as directory:
            dates = pd.date_range("2026-11-27 23:11", "2026-11-29", freq="1min",
                                  tz="UTC", inclusive="left")
            frame = pd.DataFrame({"date": dates, "open": 100.0, "high": 101.0,
                                  "low": 99.0, "close": 100.0, "volume": 1.0})
            frame.to_feather(Path(directory) / "BTC_USDT-1m.feather")
            outcome = self_result(request, directory)
        self.assertEqual(len(outcome["equity"]), 1440)
        self.assertEqual(outcome["stats"]["trades"], len(outcome["trades"]))

    def test_cb_sr_indicators_are_causal(self):
        frame = pd.DataFrame({"time": pd.date_range("2026-01-01", periods=100, freq="5min", tz="UTC"),
                              "open": [100+i%7 for i in range(100)],
                              "high": [101+i%7 for i in range(100)],
                              "low": [99+i%7 for i in range(100)],
                              "close": [100+i%7 for i in range(100)]})
        cb_before = cb_indicators(frame)
        sr_before = sr_levels(frame, SRSettings("5m", 60, 3, 3, .001))
        frame.loc[80:, ["high", "low", "close"]] = 10000
        cb_after = cb_indicators(frame)
        sr_after = sr_levels(frame, SRSettings("5m", 60, 3, 3, .001))
        pd.testing.assert_series_equal(cb_before.entry_upper.iloc[:80], cb_after.entry_upper.iloc[:80])
        pd.testing.assert_series_equal(sr_before.entry_upper.iloc[:80], sr_after.entry_upper.iloc[:80])

    def test_shared_metrics_keeps_original_curve(self):
        curve = [{"time": 1767225600, "value": 100}, {"time": 1767312000, "value": 110}]
        original = list(curve)
        value = shared_metrics(curve, [], 100, "self")
        self.assertAlmostEqual(value["return_pct"], 10)
        self.assertEqual(curve, original)

    def test_chart_reduction_keeps_last_point(self):
        points = list(range(10000))
        reduced = chart_points(points)
        self.assertLessEqual(len(reduced), 2001)
        self.assertEqual((reduced[0], reduced[-1]), (0, 9999))

    def test_history_id_rejects_path(self):
        with self.assertRaises(ValueError):
            BacktestManager().history_result("../config.json")


if __name__ == "__main__":
    unittest.main()
