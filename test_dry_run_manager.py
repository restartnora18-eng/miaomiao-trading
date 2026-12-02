import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from crypto_data.dry_run_manager import DryRunManager, local_proxy_settings, safe_config, validate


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

    def test_proxy_import_ignores_account_fields(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "config.json"
            source.write_text(json.dumps({"exchange": {"key": "sample", "secret": "sample",
                "ccxt_config": {"httpsProxy": "http://127.0.0.1:7890", "timeout": 100}}}))
            result = local_proxy_settings(source)
            self.assertEqual(result, {"ccxt_config": {"httpsProxy": "http://127.0.0.1:7890"}})
            source.write_text(json.dumps({"exchange": {"ccxt_async_config": {"httpsProxy": "http://127.0.0.1:7890"}}}))
            self.assertEqual(local_proxy_settings(source), {"ccxt_async_config": {
                "httpsProxy": "http://127.0.0.1:7890", "wssProxy": "http://127.0.0.1:7890"}})
            source.write_text(json.dumps({"exchange": {"ccxt_config": {"httpsProxy": "http://user:pass@127.0.0.1:7890"}}}))
            with self.assertRaises(ValueError):
                local_proxy_settings(source)

    def test_snapshot_maps_isolated_api_results(self):
        class Process:
            pid = 12345
            def poll(self): return None
        class Response:
            def __init__(self, value): self.value = value
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return json.dumps(self.value).encode()
        with TemporaryDirectory() as directory:
            manager = DryRunManager(root=Path(directory))
            manager.process = Process()
            manager.job = {"state": "running", "id": "sample", "port": 12000,
                           "pid": 12345, "request": {"strategy": "SMA001"}}
            manager._password = "sample"
            payloads = {"show_config": {"dry_run": True}, "status": [{"pair": "BTC/USDT", "enter_tag": "sample"}],
                        "trades": {"trades": [{"pair": "BTC/USDT"}]},
                        "profit": {"profit_closed_coin": 2},
                        "balance": {"currencies": [{"currency": "USDT", "balance": 1002}]}}
            def respond(request, timeout):
                name = request.full_url.split("/api/v1/")[-1].split("?")[0]
                return Response(payloads[name])
            with patch("crypto_data.dry_run_manager.subprocess.run") as process_info, \
                    patch("crypto_data.dry_run_manager.urlopen", side_effect=respond):
                process_info.return_value.returncode = 0
                process_info.return_value.stdout = "102400"
                job = manager.snapshot()["job"]
            self.assertEqual(job["state"], "running")
            self.assertEqual(len(job["positions"]), 1)
            self.assertEqual(len(job["trades"]["trades"]), 1)
            self.assertEqual(job["profit"]["profit_closed_coin"], 2)
            self.assertEqual(job["balance"]["currencies"][0]["balance"], 1002)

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
