"""Focused checks for SMA001 optimization input and result parsing."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from crypto_data.hyperopt_manager import summarize_epochs, validate


class HyperoptManagerTests(unittest.TestCase):
    def setUp(self):
        self.request = {"strategy": "SMA001", "pair": "BTC/USDT", "start": "2026-11-25",
                        "split": "2026-11-28", "end": "2026-11-29", "epochs": 5,
                        "workers": 1, "objective": "sharpe",
                        "space": {"fast": [3, 6], "slow": [20, 30],
                                  "confirmation": [2, 4], "threshold_bps": [5, 15]}}

    def test_holdout_and_small_search_are_accepted(self):
        self.assertEqual(validate(self.request)["split"], "2026-11-28")

    def test_overlapping_or_large_search_is_rejected(self):
        for field, value in (("split", "2026-11-25"), ("epochs", 101),
                             ("workers", 3), ("strategy", "unknown")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate({**self.request, field: value})

    def test_breakout_spaces_and_limits(self):
        for strategy, keys in [("CB001", {"entry_period", "exit_period"}),
                               ("SR001", {"lookback", "buffer_bps"})]:
            request = dict(self.request, strategy=strategy)
            request.pop("space")
            self.assertEqual(set(validate(request)["space"]), keys)
            with self.assertRaises(ValueError):
                validate(dict(request, space={"unexpected": [1, 2]}))
        with self.assertRaises(ValueError):
            validate(dict(self.request, strategy="CB001",
                          space={"entry_period": [8, 12], "exit_period": [6, 9]}))

    def test_epoch_ranking_and_sensitivity(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "result.fthypt"
            rows = [{"loss": loss, "params_dict": {"fast": fast, "slow": 20,
                     "confirmation": 2, "threshold_bps": 10},
                     "results_metrics": {"profit_total": profit, "total_trades": 2}}
                    for loss, fast, profit in ((2, 3, .01), (1, 4, .02))]
            path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
            ranking, sensitivity = summarize_epochs(path)
            self.assertEqual(ranking[0]["params"]["fast"], 4)
            self.assertEqual(sensitivity["fast"][1]["mean_return_pct"], 2)


if __name__ == "__main__":
    unittest.main()
