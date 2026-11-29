import argparse
import json
import time

import pandas as pd

from .layer import DataStore, STEPS, SYMBOLS

parser = argparse.ArgumentParser(description="Binance public BTC/ETH market data")
parser.add_argument("command", choices=["history","funding","live"])
parser.add_argument("symbol", choices=SYMBOLS)
parser.add_argument("--market", choices=["spot","perp"], default="spot")
parser.add_argument("--interval", choices=STEPS, default="1h")
parser.add_argument("--start")
parser.add_argument("--end")
parser.add_argument("--dir", default="data")
parser.add_argument("--poll", type=float, default=0, help="live polling seconds; zero for one observation")
a = parser.parse_args()
store = DataStore(a.dir)
if a.command == "live":
    if a.poll < 0:
        parser.error("--poll must be nonnegative")
    while True:
        for kind in (["quote"] if a.market == "spot" else ["quote","mark","open_interest"]):
            print(json.dumps(store.snapshot(a.symbol,a.market,kind),default=str),flush=True)
        # Use the same history path and features for the latest closed candle.
        edge = pd.Timestamp.now(tz="UTC").floor(pd.Timedelta(milliseconds=STEPS[a.interval]))
        print(store.sync(a.symbol,a.market,edge-pd.Timedelta(milliseconds=STEPS[a.interval]),edge,a.interval),flush=True)
        if not a.poll:
            break
        time.sleep(a.poll)
else:
    if not a.start or not a.end:
        parser.error("historical queries require --start and --end")
    print(json.dumps(store.sync(a.symbol,a.market,a.start,a.end,a.interval,
                                "bars" if a.command=="history" else "funding"),indent=2))
