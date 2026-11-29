"""CB001 data adapter and side-by-side SMA001 comparison runner."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

import pandas as pd

from . import sr001
from .cb001 import indicators, simulate
from .layer import DataStore, FIELDS, SYMBOLS
from .sma_backtest import funding_events, run as run_sma001, settings_from


def run(store, args):
    cfg = settings_from(args)
    sr = sr001.settings_from(args) if args.get("include_sr") == "1" else None
    market, source = args.get("market", "spot"), args.get("source", "cache")
    if market not in ("spot", "perp") or source not in ("cache", "public"):
        raise ValueError("无效市场或数据来源")
    dates=[]
    for name in ("start", "split", "end"):
        value=args.get(name)
        if not value:
            raise ValueError("请填写 UTC 起始日、样本分界日与截止日")
        timestamp=pd.to_datetime(value,utc=True)
        if pd.isna(timestamp) or timestamp != timestamp.normalize():
            raise ValueError("日期必须为 UTC 零点")
        dates.append(timestamp)
    start,split,end=dates
    if not start < split < end <= pd.Timestamp.now(tz="UTC").normalize() or (end-start).days > 30:
        raise ValueError("三日期必须递增，最多 30 天，截止日不能晚于今日 UTC 零点")

    # SMA001 remains the reference strategy with its existing 1-minute engine.
    sma = run_sma001(store,args)
    cb_warm = start - pd.Timedelta(minutes=100)
    sr_warm = start - pd.Timedelta(seconds=(sr.lookback + sr.left - 1) * sr.step) if sr else None
    cb_root = store.root / "cb001"
    cache = DataStore(cb_root) if source == "public" or (cb_root/"processed"/"market.sqlite3").is_file() else store

    def load(symbol, interval, warm, step):
        if source == "public":
            cache.sync(symbol, market, warm, end, interval)
        frame = cache.read(symbol, market, "bars", interval, warm, end)[FIELDS]
        if source == "cache" and cache is not store:
            original = store.read(symbol, market, "bars", interval, warm, end)[FIELDS]
            frame = pd.concat([frame, original]).drop_duplicates("time").sort_values("time")
        expected = pd.date_range(warm, end, freq=pd.Timedelta(seconds=step), inclusive="left")
        missing = expected.difference(frame.time)
        if len(missing):
            raise ValueError(f"{symbol} 缺少 {len(missing)} 根 {interval} K 线，首个缺口 {missing[0].isoformat()}")
        return frame

    def one(symbol):
        shared = sr is not None and sr.interval == "5m"
        bars = load(symbol, "5m", min(cb_warm, sr_warm) if shared else cb_warm, 300)
        cb_frame = indicators(bars[bars.time >= cb_warm])
        if sr:
            sr_bars = bars if shared else load(symbol, sr.interval, sr_warm, sr.step)
            sr_frame = sr001.levels(sr_bars, sr)
        funding=[]
        if market=="perp":
            try:
                funding=funding_events(cache,symbol,start,end,source)
            except ValueError:
                if source!="cache" or cache is store:
                    raise
                funding=funding_events(store,symbol,start,end,source)
        segments = []
        sr_segments = []
        for label,lo,hi in (("样本内",start,split),("样本外",split,end)):
            data=cb_frame[cb_frame.time<hi]
            rates=[e for e in funding if lo.timestamp()<=e[0]<hi.timestamp()]
            result=simulate(data,rates,market,cfg,evaluation_start=lo,prepared=True)
            segments.append(dict(result,label=label,start=lo.isoformat(),end=hi.isoformat()))
            if sr:
                outcome = sr001.simulate(sr_frame[sr_frame.time < hi], rates, market, cfg, sr, lo)
                sr_segments.append(dict(outcome, label=label, start=lo.isoformat(), end=hi.isoformat()))
        return {"symbol": symbol, "segments": segments}, {"symbol": symbol, "segments": sr_segments}

    with ThreadPoolExecutor(max_workers=4) as pool:
        cb_results, sr_results = zip(*pool.map(one, SYMBOLS))
    response = {"strategy": "CB001", "market": market, "parameters": asdict(cfg),
                "results": list(cb_results), "comparison": {"strategy": "SMA001", "results": sma["results"]}}
    if sr:
        response["sr001"] = {"strategy": "SR001", "parameters": asdict(sr), "results": list(sr_results)}
    return response
