"""Market data adapter for the SMA001 backtest; historical storage is read-only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from math import isfinite

import pandas as pd

from .layer import DataStore, FIELDS, SYMBOLS, millis
from .sma001 import Settings, indicators, simulate


def number(value, label, lo, hi, include_lo=False):
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label}必须为数字") from None
    if not isfinite(value) or value > hi or value < lo or (value == lo and not include_lo):
        raise ValueError(f"{label}超出允许范围")
    return value


def settings_from(args):
    def integer(key, default, lo, hi):
        try:
            v = int(args.get(key,default))
        except (ValueError,TypeError):
            raise ValueError(f"{key} 必须为整数") from None
        if not lo <= v <= hi:
            raise ValueError(f"{key} 必须在 {lo} 至 {hi} 之间")
        return v

    fast, slow = integer("fast",5,1,1439), integer("slow",50,2,1440)
    if fast >= slow:
        raise ValueError("短均线周期必须小于长均线")
    return Settings(fast=fast,slow=slow, confirmation=integer("confirmation",3,1,1440),
                    threshold=number(args.get("threshold",.001),"偏离率",0,1),
                    allocation=number(args.get("allocation",.95),"仓位比例",0,1),
                    initial=number(args.get("initial",1000),"初始资金",0,1e10),
                    fee=number(args.get("fee_rate",.0005),"手续费",0,.05,True),
                    slippage=number(args.get("slippage",.0002),"滑点",0,.05,True))


def funding_events(store, symbol, start, stop, source):
    lo, hi = millis(start), millis(stop)
    events = {}
    if source == "public":
        cursor = lo
        while cursor < hi:
            rows = store.request("perp","fundingRate", dict(symbol=symbol,startTime=cursor,endTime=hi-1,limit=500))
            if not isinstance(rows,list):
                raise ValueError(f"{symbol} 资金费率响应无效")
            for row in rows:
                t = int(row["fundingTime"])
                if row["symbol"] != symbol or not cursor <= t < hi:
                    raise ValueError(f"{symbol} 资金费率返回了意外的标的或时间")
                event = (number(row["fundingRate"],"历史资金费率",-1,1,True),
                         number(row.get("markPrice"),"资金结算标记价",0,1e12))
                if t in events and events[t] != event:
                    raise ValueError(f"{symbol} 资金结算事件冲突")
                events[t] = event
            if len(rows) < 500:
                break
            cursor = max(events)+1
    else:
        # Reuse retained original responses. Normalized legacy rows omit markPrice.
        import json
        for path in (store.raw/"perp"/symbol/"fundingRate").glob("*.json"):
            doc=json.loads(path.read_bytes())
            for row in doc["payload"]:
                t=int(row["fundingTime"])
                if not lo <= t < hi or row["symbol"] != symbol:
                    continue
                event = (number(row["fundingRate"],"历史资金费率",-1,1,True),
                         number(row.get("markPrice"),"资金结算标记价",0,1e12))
                if t in events and events[t] != event:
                    raise ValueError(f"{symbol} 缓存资金结算事件冲突")
                events[t]=event
    # Coarse completeness guard for the default Binance 8h interval and faster schedules.
    stamps = sorted(events)
    edges = [lo,*stamps,hi]
    if not stamps or any(b-a > 8*3600000+60000 for a,b in zip(edges,edges[1:])):
        raise ValueError(f"{symbol} 资金费率或结算标记价覆盖不足，无法生成合约回测")
    return [(t/1000,*events[t]) for t in stamps]


def run(store, args):
    cfg = settings_from(args)
    market, source = args.get("market","spot"), args.get("source","cache")
    if market not in ("spot","perp") or source not in ("cache","public"):
        raise ValueError("无效市场或数据来源")
    dates = []
    for name in ("start","split","end"):
        value = args.get(name)
        if not value:
            raise ValueError("请填写 UTC 起始日、样本分界日与截止日")
        timestamp = pd.to_datetime(value,utc=True)
        if pd.isna(timestamp) or timestamp != timestamp.normalize():
            raise ValueError("日期必须为 UTC 零点")
        dates.append(timestamp)
    start, split, end = dates
    if not start < split < end <= pd.Timestamp.now(tz="UTC").normalize() or (end-start).days > 30:
        raise ValueError("三日期必须递增，最多 30 天，截止日不能晚于今日 UTC 零点")
    warm = start - pd.Timedelta(minutes=cfg.slow-1)
    sma_root = store.root/"sma001"
    cache = DataStore(sma_root) if source == "public" or (sma_root/"processed"/"market.sqlite3").is_file() else store

    def one(symbol):
        if source == "public":
            cache.sync(symbol,market,warm,end,"1m")
        frame = cache.read(symbol,market,"bars","1m",warm,end)[FIELDS]
        if source == "cache" and cache is not store:
            retained = store.read(symbol,market,"bars","1m",warm,end)[FIELDS]
            if not retained.empty:
                frame = pd.concat([frame,retained]).drop_duplicates("time").sort_values("time")
        expected = pd.date_range(warm,end,freq="min",inclusive="left")
        missing = expected.difference(frame.time)
        if len(missing):
            raise ValueError(f"{symbol} 缺少 {len(missing)} 根 1 分钟 K 线，首个缺口 {missing[0].isoformat()}")
        frame = indicators(frame,cfg)
        funding = []
        if market == "perp":
            try:
                funding = funding_events(cache,symbol,start,end,source)
            except ValueError:
                if source != "cache" or cache is store:
                    raise
                funding = funding_events(store,symbol,start,end,source)
        segments = []
        for label, lo, hi in (("样本内",start,split),("样本外",split,end)):
            data = frame[(frame.time>=lo)&(frame.time<hi)]
            rates = [event for event in funding if lo.timestamp() <= event[0] < hi.timestamp()]
            outcome = simulate(data,rates,market,cfg)
            segments.append(dict(outcome,label=label,start=lo.isoformat(),end=hi.isoformat()))
        return dict(symbol=symbol,segments=segments)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(one,SYMBOLS))
    return dict(strategy="SMA001",market=market,parameters=asdict(cfg),results=results)
