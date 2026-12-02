import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from crypto_data.dry_run_manager import DryRunManager, safe_config, validate


class DryRunTests(unittest.TestCase):
    def test_rejects_live_mode_and_account_credentials(self):
        base = {"dry_run": True, "trading_mode": "spot", "exchange": {"name": "okx", "key": "", "secret": ""},
                "api_server": {"listen_ip_address": "127.0.0.1"}}
        safe_config(base)
        for changed in ({"dry_run": False}, {"exchange": {"name": "okx", "key": "sample-only"}},
                        {"api_server": {"listen_ip_address": "0.0.0.0"}}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                safe_config({**base, **changed})
        with self.assertRaises(ValueError):
            validate({"strategy": "SMA001", "pair": "BTC/USDT", "wallet": 1000,
                      "allocation": .95, "stoploss": .1, "secret": "sample"})

    def test_start_creates_isolated_dry_config_without_keys(self):
        class FakeProcess:
            pid = 12345
            def poll(self): return 1
        with TemporaryDirectory() as directory:
            binary = Path(directory) / "freqtrade"
            binary.touch()
            manager = DryRunManager(root=Path(directory) / "jobs", executable=binary)
            request = {"strategy": "CB001", "pair": "BTC/USDT", "wallet": 1000,
                       "allocation": .5, "stoploss": .1}
            with patch("crypto_data.dry_run_manager.subprocess.Popen", return_value=FakeProcess()) as launch, \
                    patch("crypto_data.dry_run_manager.socket.socket") as fake_socket:
                fake_socket.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 12000)
                manager.start(request)
            config = json.loads(next((Path(directory) / "jobs").glob("*/config.json")).read_text())
            self.assertTrue(config["dry_run"])
            self.assertEqual(config["exchange"]["key"], "")
            self.assertEqual(config["exchange"]["secret"], "")
            self.assertIn("sqlite", config["db_url"])
            self.assertEqual(launch.call_args.args[0][1], "trade")
            self.assertEqual(DryRunManager(root=manager.root, executable=binary).job["state"], "exited")


if __name__ == "__main__": unittest.main()
