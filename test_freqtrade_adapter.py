"""Read-only adapter contracts and coverage checks."""
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from crypto_data.freqtrade_adapter import FreqtradeClient, MarketId, coverage


class AdapterTests(unittest.TestCase):
    def test_market_identity(self):
        item = MarketId("okx", "spot", "BTC/USDT", "5m", "okx")
        self.assertEqual(item.pair, "BTC/USDT")
        with self.assertRaises(ValueError):
            MarketId("okx", "spot", "BTC/USDT", "2m", "okx")

    def test_missing_credentials_and_local_url(self):
        c = {"url": "http://127.0.0.1:8088", "username": "", "password": ""}
        client = FreqtradeClient(c)
        self.assertEqual(client.get("/api/v1/show_config", True)["status"], "credentials_missing")
        with self.assertRaises(ValueError):
            FreqtradeClient({"url": "https://example.com"})

    def test_coverage_detects_gap(self):
        with tempfile.TemporaryDirectory() as directory:
            pd.DataFrame({"date": pd.to_datetime(["2026-01-01T00:00:00Z", "2026-01-01T00:10:00Z"])}).to_feather(Path(directory) / "BTC_USDT-5m.feather")
            result = coverage({"data_dir": directory, "exchange": "okx", "market": "spot"})
            self.assertEqual(result["items"][0]["missing_candles"], 1)
            self.assertEqual(result["items"][0]["source"], "okx")


if __name__ == "__main__":
    unittest.main()
