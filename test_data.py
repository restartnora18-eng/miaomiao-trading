import tempfile
import unittest
from pathlib import Path

import pandas as pd

from crypto_data import DataStore
from crypto_data.layer import millis

HOUR = 3600000
START = millis("2024-01-06")  # Saturday


def bar(i):
    t = START+i*HOUR
    return [t, str(100+i), str(102+i), str(99+i), str(101+i), "2", t+HOUR-1]


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rows = [bar(i) for i in range(502)]
        self.calls = []
        self.store = DataStore(self.tmp.name,self.transport)

    def transport(self, market, endpoint, params):
        self.calls.append((market,endpoint,params))
        if endpoint == "klines":
            return [r for r in self.rows if params["startTime"] <= r[0] <= params["endTime"]]
        if endpoint == "fundingRate":
            return [dict(symbol=params["symbol"],fundingTime=START,fundingRate="-0.0001")]
        return dict(symbol=params["symbol"],time=START,closeTime=START,lastPrice="101",
                    indexPrice="100",markPrice="99.9",lastFundingRate="0",openInterest="123.4")

    def sync(self, count, **kw):
        return self.store.sync("BTCUSDT","spot",pd.Timestamp(START,unit="ms",tz="UTC"),
                               pd.Timestamp(START+count*HOUR,unit="ms",tz="UTC"),**kw)

    def test_pages_and_idempotent_features(self):
        self.assertEqual(self.sync(502)["inserted"],502)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.sync(502)["duplicates"],502)
        f=self.store.get_price_data(["BTCUSDT"],"2024-01-06","2024-01-07",interval="1h")
        self.assertEqual(len(f),24)
        self.assertEqual(f.sma_5.iloc[4],103)
        self.assertAlmostEqual(f.macd.iloc[-1],(f.close.ewm(span=12).mean()-f.close.ewm(span=26).mean()).iloc[-1])
        self.assertEqual(str(f.time.dt.tz),"UTC")
        self.assertTrue((f.available_at-f.time==pd.Timedelta(hours=1)).all())

    def test_quality_and_late_backfill(self):
        self.rows=[bar(0),bar(0),bar(2),bar(3)]
        self.rows[-1][2]="nan"
        r=self.sync(4)
        self.assertEqual((r["invalid"],r["duplicates"],r["missing"]),(1,1,2))
        self.assertTrue(pd.isna(self.store.read("BTCUSDT","spot").bar_return.iloc[-1]))
        self.rows=[bar(1)]
        self.sync(3)
        self.assertAlmostEqual(self.store.read("BTCUSDT","spot").bar_return.iloc[-1],103/102-1)
        self.assertTrue(list((Path(self.tmp.name)/"raw").rglob("*.json")))

    def test_derivatives_and_scope(self):
        self.store.sync("ETHUSDT","perp","2024-01-06","2024-01-07",kind="funding")
        self.assertEqual(self.store.read("ETHUSDT","perp","funding").funding_rate.iloc[0],-.0001)
        self.assertEqual(self.store.snapshot("ETHUSDT","perp","mark")["mark_price"],99.9)
        with self.assertRaises(ValueError):
            self.store.snapshot("BNBUSDT","spot")
        with self.assertRaises(ValueError):
            self.store.sync("ETHUSDT","spot","2024-01-06","2024-01-07",kind="funding")


    def test_revisions_keep_first_valid_candle_and_raw_payload(self):
        self.rows = [bar(0)]
        self.sync(1)
        self.rows[0][4] = "100"
        result = self.sync(1)
        self.assertEqual((result["conflicts"], result["inserted"]), (1, 0))
        self.assertEqual(self.store.read("BTCUSDT", "spot").close.iloc[0], 101)
        self.assertEqual(len(list((Path(self.tmp.name) / "raw").rglob("*.json"))), 2)

    def test_perpetual_candles_and_latest_snapshots(self):
        result = self.store.sync("ETHUSDT", "perp", "2024-01-06", "2024-01-07")
        self.assertEqual((result["inserted"], result["missing"]), (24, 0))
        self.assertTrue(self.store.read("ETHUSDT", "spot").empty)
        self.assertEqual(self.store.snapshot("ETHUSDT", "perp")["price"], 101)
        self.assertEqual(self.store.snapshot("ETHUSDT", "perp", "open_interest")["open_interest"], 123.4)
        self.assertEqual(len(self.store.read("ETHUSDT", "perp", "quote")), 1)
