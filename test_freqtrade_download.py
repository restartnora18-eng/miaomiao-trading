import tempfile
import threading
import time
import unittest
from pathlib import Path

from crypto_data.freqtrade_download import DownloadManager, validate_request


class DownloadTests(unittest.TestCase):
    def test_request_validation(self):
        value = {"pair": "BTC/USDT", "timeframe": "5m", "start": "2026-11-01", "end": "2026-11-02", "mode": "prepend"}
        self.assertEqual(validate_request(value)["mode"], "prepend")
        with self.assertRaises(ValueError):
            validate_request({**value, "pair": "BTC/../../USDT"})
        with self.assertRaises(ValueError):
            validate_request({**value, "end": "2026-10-01"})

    def test_external_task_blocks_start(self):
        manager = DownloadManager(config={"data_dir": "/tmp", "exchange": "okx", "market": "spot"}, busy=lambda: True)
        with self.assertRaises(RuntimeError):
            manager.start({"pair": "BTC/USDT", "timeframe": "5m", "start": "2026-11-01", "end": "2026-11-02"})

    def test_single_flight_and_completion(self):
        gate = threading.Event()
        class Process:
            pid = 123
            def wait(self):
                gate.wait(2)
                return 1
        with tempfile.TemporaryDirectory() as directory:
            manager = DownloadManager(config={"data_dir": directory, "exchange": "okx", "market": "spot"}, runner=lambda *a, **k: Process(), busy=lambda: False)
            manager._command = lambda request: (["fake"], Path(directory))
            manager.log_dir = Path(directory)
            value = {"pair": "BTC/USDT", "timeframe": "5m", "start": "2026-11-01", "end": "2026-11-02"}
            self.assertIn(manager.start(value)["job"]["state"], ("starting", "running"))
            with self.assertRaises(RuntimeError):
                manager.start(value)
            gate.set()
            for _ in range(50):
                if manager.snapshot()["job"]["state"] == "failed": break
                time.sleep(.01)
            self.assertEqual(manager.snapshot()["job"]["exit_code"], 1)


if __name__ == "__main__":
    unittest.main()
