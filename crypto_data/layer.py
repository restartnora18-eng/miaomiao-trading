"""Binance public market data, UTC 24/7. No credentials or trading endpoints."""
import hashlib
import json
import math
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

import pandas as pd

from .processor import features

ASSETS = ("BTC", "ETH", "XRP", "LTC")
SYMBOLS = tuple(f"{asset}USDT" for asset in ASSETS)
BASE = {"spot": "https://data-api.binance.vision/api/v3",
        "perp": "https://fapi.binance.com/fapi/v1"}
STEPS = {"1m": 60000, "5m": 300000, "15m": 900000, "1h": 3600000,
         "4h": 14400000, "1d": 86400000}
FIELDS = ["time", "open", "high", "low", "close", "volume"]
KINDS = ("bars", "funding", "quote", "mark", "open_interest")


def millis(value):
    """ISO 8601; naive dates and times are interpreted as UTC."""
    timestamp = pd.to_datetime(value, utc=True)
    if timestamp is None or pd.isna(timestamp):
        raise ValueError("Expected a valid UTC timestamp")
    return timestamp.value // 1_000_000


def validate(symbol, market):
    if symbol not in SYMBOLS or market not in BASE:
        raise ValueError(f"支持的交易对为 {', '.join(SYMBOLS)}，市场为 spot 或 perp")


def fetch(market, endpoint, params):
    url = BASE[market] + "/" + endpoint + "?" + urlencode(params)
    for attempt in range(3):
        try:
            with urlopen(url, timeout=15) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            delay = max(1, int(exc.headers.get("Retry-After", 2 ** attempt)))
            if delay > 60:
                raise
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
            delay = 2 ** attempt
        time.sleep(delay)


class DataStore:
    def __init__(self, base_dir="data", transport=fetch):
        self.root = Path(base_dir)
        self.raw = self.root / "raw"
        self.raw.mkdir(parents=True, exist_ok=True)
        processed = self.root / "processed"
        processed.mkdir(exist_ok=True)
        self.path = processed / "market.sqlite3"
        self.transport = transport
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS records(
                market TEXT, symbol TEXT, kind TEXT, interval TEXT, time INTEGER,
                payload TEXT NOT NULL, PRIMARY KEY(market,symbol,kind,interval,time))""")

    def connect(self):
        return sqlite3.connect(self.path, timeout=60)

    def request(self, market, endpoint, params):
        payload = self.transport(market, endpoint, params)
        envelope = dict(market=market, endpoint=endpoint, params=params, payload=payload,
                        received_at=datetime.now(timezone.utc).isoformat())
        body = json.dumps(envelope, separators=(",", ":")).encode()
        name = hashlib.sha256(body).hexdigest() + ".json"
        folder = self.raw / market / params["symbol"] / endpoint
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
            f.write(body)
        os.replace(f.name, folder/name)
        return payload

    def read(self, symbol, market, kind="bars", interval="1h", start=None, end=None):
        validate(symbol, market)
        if kind not in KINDS or (kind == "bars" and interval not in STEPS):
            raise ValueError("Unknown data kind or interval")
        lo = millis(start) if start is not None else 0
        hi = millis(end) if end is not None else 2**63-1
        key = (market, symbol, kind, interval if kind == "bars" else "", lo, hi)
        with closing(self.connect()) as db:
            rows = db.execute("SELECT time,payload FROM records WHERE market=? AND symbol=? AND kind=? AND interval=? AND time>=? AND time<? ORDER BY time", key)
            frame = pd.DataFrame([dict(json.loads(v), time=t) for t,v in rows])
        if frame.empty:
            frame = pd.DataFrame(columns=FIELDS if kind == "bars" else ["time"])
        frame["time"] = pd.to_datetime(frame.time, unit="ms", utc=True)
        frame["symbol"], frame["market"] = symbol, market
        if kind == "bars":
            frame["available_at"] = frame.time + pd.Timedelta(milliseconds=STEPS[interval])
        return frame

    def get_price_data(self, tickers, start_date, end_date, market="spot", interval="1d"):
        """Upstream-style price query; end_date is exclusive."""
        if isinstance(tickers, str):
            tickers = [tickers]
        return pd.concat([self.read(t, market, "bars", interval, start_date, end_date)
                          for t in tickers], ignore_index=True).sort_values(["time", "symbol"])

    def sync(self, symbol, market, start, end, interval="1h", kind="bars"):
        validate(symbol, market)
        if kind not in ("bars", "funding") or (kind == "funding" and market != "perp"):
            raise ValueError("Funding history requires perp")
        lo, hi = millis(start), millis(end)
        if hi <= lo or hi > time.time_ns() // 1_000_000:
            raise ValueError("Require a nonempty historical [start,end) range")
        if kind == "bars" and interval not in STEPS:
            raise ValueError("Unknown candle interval")
        step = STEPS[interval] if kind == "bars" else 1
        if lo % step or hi % step:
            raise ValueError("Range must align with UTC candle boundaries")
        report = dict(received=0, duplicates=0, invalid=0, conflicts=0)
        by_time = {}
        cursor = lo
        while cursor < hi:
            # Bound both ends: futures and spot can have different page selection rules.
            stop = min(hi, cursor + 500*step) if kind == "bars" else hi
            params = dict(symbol=symbol, startTime=cursor, endTime=stop-1, limit=500)
            if kind == "bars":
                params["interval"] = interval
            rows = self.request(market, "klines" if kind == "bars" else "fundingRate", params)
            if not isinstance(rows, list):
                raise ValueError("Expected list from Binance")
            report["received"] += len(rows)
            last = cursor-1
            for row in rows:
                try:
                    t = int(row[0] if kind == "bars" else row["fundingTime"])
                    if not cursor <= t < stop:
                        raise ValueError()
                    last = max(last, t)
                    if kind == "bars":
                        o,h,l,c,v = map(float,row[1:6])
                        if (t % step or int(row[6]) != t+step-1 or
                            not all(map(math.isfinite,(o,h,l,c,v))) or
                            not 0 < l <= min(o,c) <= max(o,c) <= h or v < 0):
                            raise ValueError()
                        values = dict(zip(FIELDS[1:], (o,h,l,c,v)))
                    else:
                        rate = float(row["fundingRate"])
                        if row["symbol"] != symbol or not math.isfinite(rate):
                            raise ValueError()
                        values = {"funding_rate": rate}
                except (IndexError, KeyError, TypeError, ValueError, OverflowError):
                    report["invalid"] += 1
                    continue
                if t in by_time:
                    report["duplicates"] += 1
                    if by_time[t] != values:
                        report["conflicts"] += 1
                    continue
                by_time[t] = values
            if kind == "bars":
                cursor = stop
            elif len(rows) < 500:
                break
            elif last < cursor:
                raise ValueError("Funding pagination did not advance")
            else:
                cursor = last+1
        key = (market,symbol,kind,interval if kind == "bars" else "")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = {t:json.loads(p) for t,p in db.execute(
                "SELECT time,payload FROM records WHERE market=? AND symbol=? AND kind=? AND interval=?", key)}
            changes = {}
            for t, values in by_time.items():
                if t not in old:
                    changes[t] = values
                elif any(old[t].get(k) != v for k,v in values.items()):
                    report["conflicts"] += 1
                else:
                    report["duplicates"] += 1
            if kind == "bars" and changes:
                combined = {**old, **changes}
                frame = pd.DataFrame([dict(time=t, **{k:v[k] for k in FIELDS[1:]}) for t,v in combined.items()])
                calculated = features(frame,step)
                records = calculated.astype(object).where(calculated.notna(), None).to_dict("records")
                self._save(db,key,((row.pop("time"),row) for row in records))
            else:
                self._save(db,key,changes.items())
            report["inserted"] = len(changes)
            if kind == "bars":
                present = set(old) | set(changes)
                report["missing"] = sum(t not in present for t in range(lo,hi,step))
                report["first_missing_utc"] = next((pd.Timestamp(t,unit="ms",tz="UTC").isoformat()
                    for t in range(lo,hi,step) if t not in present),None)
        return report

    @staticmethod
    def _save(db,key,items):
        db.executemany("INSERT OR REPLACE INTO records VALUES (?,?,?,?,?,?)",
                       ((*key,t,json.dumps(v,allow_nan=False)) for t,v in items))

    def snapshot(self, symbol, market, kind="quote"):
        validate(symbol,market)
        endpoints = {"quote": ("ticker/24hr","closeTime",{"price":"lastPrice"}),
                     "mark": ("premiumIndex","time",{"mark_price":"markPrice","index_price":"indexPrice",
                                                     "last_funding_rate":"lastFundingRate"}),
                     "open_interest": ("openInterest","time",{"open_interest":"openInterest"})}
        if kind not in endpoints or (kind != "quote" and market != "perp"):
            raise ValueError("Unsupported snapshot")
        endpoint, timestamp, fields = endpoints[kind]
        row = self.request(market,endpoint,{"symbol":symbol})
        values = {k:float(row[v]) for k,v in fields.items()}
        t = int(row[timestamp])
        if (row["symbol"] != symbol or t <= 0 or not all(map(math.isfinite,values.values()))
            or any(v <= 0 for k,v in values.items() if k in ("price","mark_price","index_price"))
            or values.get("open_interest",0) < 0):
            raise ValueError("Invalid snapshot (raw response retained)")
        with closing(self.connect()) as db, db:
            self._save(db,(market,symbol,kind,""),[(t,values)])
        return dict(symbol=symbol,market=market,time=pd.Timestamp(t,unit="ms",tz="UTC"),**values)
