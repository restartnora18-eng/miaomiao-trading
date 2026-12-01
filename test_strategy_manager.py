import unittest
import threading
from unittest.mock import patch

from crypto_data.strategy_manager import BacktestManager, validate, self_result
from crypto_data.freqtrade_adapter import settings


class StrategyManagerTests(unittest.TestCase):
    def test_registry_request_preserves_sma_defaults(self):
        request = validate({"strategy": "SMA001", "engine": "compare", "pair": "BTC/USDT",
                            "start": "2026-11-28", "end": "2026-11-29"})
        self.assertEqual((request["parameters"]["fast"], request["parameters"]["slow"]), (5, 50))
        self.assertEqual(request["parameters"]["slippage"], .0002)

    def test_rejects_unadapted_strategy(self):
        with self.assertRaises(ValueError):
            validate({"strategy": "SR001", "engine": "freqtrade", "pair": "BTC/USDT",
                      "start": "2026-11-28", "end": "2026-11-29"})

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
        outcome = self_result(request, settings()["data_dir"])
        self.assertEqual(len(outcome["equity"]), 1440)
        self.assertEqual(outcome["stats"]["trades"], len(outcome["trades"]))


if __name__ == "__main__":
    unittest.main()
