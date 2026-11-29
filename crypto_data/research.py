"""Public market research feeds and a UTC event store."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import json
import hashlib
import tempfile
import math
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd
from .layer import ASSETS, DataStore, millis

SOURCES = {
    "Binance": "https://data-api.binance.vision/api/v3/",
    "Binance Futures": "https://fapi.binance.com/",
    "OKX": "https://www.okx.com/api/v5/",
    "Bybit": "https://api.bybit.com/v5/",
    "Deribit": "https://www.deribit.com/api/v2/public/",
    "Gate": "https://api.gateio.ws/api/v4/futures/usdt/",
    "Alternative.me": "https://api.alternative.me/",
}
# Category, display name, source, primary unit, source window, acquisition cadence.
FEEDS = {
    "ticker": ("行情", "现货 24 小时行情", "Binance", "USDT", "采集日起", "按需 / 60 秒"),
    "trades": ("行情", "现货逐笔成交", "Binance", "USDT", "每次最近 500 笔", "按需 / 60 秒"),
    "deribit_oi": ("持仓", "永续未平仓名义金额", "Deribit", "USD", "采集日起", "按需 / 60 秒"),
    "binance_oi": ("持仓", "永续未平仓名义金额", "Binance Futures", "USDT", "最近 288 个五分钟观测（源最多近 30 天）", "5 分钟 / 按需"),
    "okx_oi": ("持仓", "永续未平仓名义金额", "OKX", "USD", "采集日起", "按需 / 60 秒"),
    "bybit_oi": ("持仓", "永续未平仓名义金额", "Bybit", "USDT", "采集日起", "按需 / 60 秒"),
    "gate_oi": ("持仓", "永续未平仓名义金额（历史）", "Gate", "USDT", "最近 168 根小时统计", "1 小时 / 按需"),
    "gate_oi_live": ("持仓", "永续未平仓名义金额（分钟）", "Gate", "USDT", "最近 60 根分钟统计", "1 分钟 / 按需"),
    "oi_change": ("持仓", "未平仓小时变化率", "Gate / 本地计算", "%", "最近 168 根小时统计", "1 小时 / 按需"),
    "oi_share": ("持仓", "跨所持仓分布", "本地计算", "%", "当前可比签名样本", "按需 / 60 秒"),
    "deribit_funding": ("资金费率", "永续 8 小时资金费率", "Deribit", "%", "最近 7 日小时数据", "1 小时 / 按需"),
    "funding_live": ("资金费率", "永续当前资金费率", "Deribit", "%", "采集日起", "按需 / 60 秒"),
    "binance_funding": ("资金费率", "永续当前费率", "Binance Futures", "%", "采集日起", "按需 / 60 秒"),
    "okx_funding": ("资金费率", "永续资金费率（历史）", "OKX", "%", "每次最近 100 次结算", "按结算 / 按需"),
    "okx_funding_live": ("资金费率", "永续当前费率", "OKX", "%", "采集日起", "按需 / 60 秒"),
    "bybit_funding": ("资金费率", "永续当前费率", "Bybit", "%", "采集日起", "按需 / 60 秒"),
    "gate_funding": ("资金费率", "永续历史结算费率", "Gate", "%", "最近 100 次结算", "按结算 / 按需"),
    "gate_funding_live": ("资金费率", "永续当前费率", "Gate", "%", "采集日起", "按需 / 60 秒"),
    "weighted_funding": ("资金费率", "持仓加权费率（每小时）", "本地计算", "%", "同次采样的可比费率", "按需 / 60 秒"),
    "account_ratio": ("多空", "账户多空比", "Binance Futures", "比值", "每次最近 168 小时", "1 小时 / 按需"),
    "top_ratio": ("多空", "大户账户多空比", "Binance Futures", "比值", "每次最近 168 小时", "1 小时 / 按需"),
    "gate_ratio": ("多空", "账户多空比", "Gate", "比值", "最近 168 根小时统计", "1 小时 / 按需"),
    "gate_top": ("多空", "大户账户及仓位多空比", "Gate", "比值", "最近 168 根小时统计", "1 小时 / 按需"),
    "taker": ("多空", "主动买卖量", "Binance", "USDT", "最近 5 日小时 K 线", "1 小时 / 按需"),
    "gate_liq": ("强平", "多空强平金额（小时）", "Gate", "USDT", "最近 168 根小时统计", "1 小时 / 按需"),
    "gate_liq_orders": ("强平", "公开强平订单记录", "Gate", "USDT", "每次最近 100 条", "按需 / 60 秒"),
    "liquidations": ("强平", "可见强平成交与多空金额", "Deribit", "USD", "公开逐笔接口最近 1,000 笔内", "按需 / 60 秒"),
    "liquidation_history": ("强平", "跨所完整历史强平", "CoinGlass", "USD", "需要有历史覆盖的数据源", "待接入"),
    "depth": ("订单簿", "买卖挂单与价差", "Binance", "USDT", "采集日起", "按需 / 60 秒"),
    "cvd": ("资金流向", "主动买卖净额与窗口 CVD", "Binance", "USDT", "最近 5 日小时 K 线", "1 小时 / 按需"),
    "gate_basis": ("合约基差", "永续与现货指数基差（历史）", "Gate", "%", "最近 168 小时标记价与指数价交集", "1 小时 / 按需"),
    "basis": ("合约基差", "永续标记价相对现货指数", "Deribit", "%", "采集日起", "按需 / 60 秒"),
    "options": ("期权", "期权持仓与 24h 成交量", "Deribit", "标的币", "采集日起", "按需 / 60 秒"),
    "iv": ("期权", "DVOL 隐含波动率指数", "Deribit", "%", "最近 7 日小时数据", "1 小时 / 按需"),
    "sentiment": ("市场情绪", "恐惧与贪婪指数", "Alternative.me", "0–100", "所有公开日频记录", "每日 / 按需"),
}

class ResearchStore(DataStore):
    def __init__(self, base_dir="data", public_transport=None):
        super().__init__(base_dir)
        self.public_transport = public_transport or public_get
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS research (
                    asset TEXT, feed TEXT, time INTEGER, event TEXT, payload TEXT NOT NULL,
                    PRIMARY KEY(asset,feed,time,event));
                CREATE TABLE IF NOT EXISTS research_status(
                    asset TEXT, feed TEXT, checked INTEGER, status TEXT, detail TEXT,
                    PRIMARY KEY(asset,feed));
            """)

    def request_public(self, asset, source, path, **params):
        response = self.public_transport(SOURCES[source] + path, params)
        # Retain the original JSON, including upstream business errors.
        folder = self.raw / "research" / asset / source.replace(" ", "_")
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False, mode="w") as f:
            json.dump({"source":source,"path":path,"params":params,"received_at":utc(now()),"payload":response}, f)
        os.replace(f.name, f.name.removesuffix(".tmp") + ".json")
        if source in ("Bybit","OKX"):
            code = response.get("retCode", response.get("code"))
            if str(code) != "0":
                raise ValueError(str(response.get("retMsg",response.get("msg",code)))[:200])
            return response.get("result", response.get("data"))
        if source == "Deribit":
            if "error" in response:
                raise ValueError(str(response["error"])[:200])
            return response["result"]
        return response

    def write(self, asset, feed, rows, checked):
        accepted = {}
        invalid = duplicates = 0
        for time, event, payload in rows:
            try:
                time = int(time)
                if not 0 < time <= checked + 300_000:
                    raise ValueError()
                encoded = json.dumps(payload, allow_nan=False)
            except (ValueError, TypeError, OverflowError):
                invalid += 1
                continue
            if (time, str(event)) in accepted:
                duplicates += 1
            accepted[time,str(event)] = encoded
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            inserted = 0
            for (time,event), value in accepted.items():
                cursor = db.execute("INSERT OR IGNORE INTO research VALUES(?,?,?,?,?)",
                                    (asset,feed,time,event,value))
                inserted += cursor.rowcount
            duplicates += len(accepted)-inserted
            if feed == "liquidations" and not accepted:
                status = "empty"
                detail = "最近逐笔样本内未发现有标记的强平成交，不能推断市场强平为零"
            else:
                status = "available" if accepted else "empty"
                detail = f"有效 {len(accepted)} · 新增 {inserted} · 重复 {duplicates} · 无效 {invalid}"
            self.set_status(db, asset,feed,checked,status,detail)
        return accepted

    @staticmethod
    def set_status(db, asset, feed, checked, status, detail):
        db.execute("""INSERT INTO research_status VALUES(?,?,?,?,?)
            ON CONFLICT(asset,feed) DO UPDATE SET checked=excluded.checked,
            status=excluded.status,detail=excluded.detail
            WHERE excluded.checked >= research_status.checked""", (asset,feed,checked,status,detail))

    def report(self, asset, feed, status, detail, checked):
        with closing(self.connect()) as db, db:
            self.set_status(db, asset,feed,checked,status,detail)

    def read_series(self, asset, feed, start=None, end=None, limit=240):
        check(asset)
        if feed not in FEEDS:
            raise ValueError("未知数据类别")
        if not isinstance(limit,int) or not 1 <= limit <= 10000:
            raise ValueError("limit 必须在 1–10000")
        start = millis(start) if start is not None else 0
        end = millis(end) if end is not None else 2**63-1
        with closing(self.connect()) as db:
            rows = db.execute("""SELECT time,event,payload FROM research WHERE asset=? AND feed=?
                AND time>=? AND time<? ORDER BY time DESC,event DESC LIMIT ?""",
                (asset,feed,start,end,limit)).fetchall()
        return [dict(json.loads(value),time=utc(time),event=event) for time,event,value in reversed(rows)]

    def catalog(self, asset):
        check(asset)
        with closing(self.connect()) as db:
            statuses = {r[0]:r[1:] for r in db.execute(
                "SELECT feed,checked,status,detail FROM research_status WHERE asset=?", (asset,))}
            ranges = {r[0]:r[1:] for r in db.execute(
                "SELECT feed,min(time),max(time),count(*) FROM research WHERE asset=? GROUP BY feed",(asset,))}
        out = []
        for feed,(category,label,source,unit,history,frequency) in FEEDS.items():
            checked,status,detail = statuses.get(feed, (None,"pending","尚未采集"))
            if feed == "liquidation_history":
                status,detail = "reserved","CoinGlass API 需要获授权的 Key；尚无完整免费历史源"
            first,last,count = ranges.get(feed,(None,None,0))
            out.append(dict(feed=feed,category=category,label=label,source=source,unit=unit,
                            history=history,frequency=frequency,status=status,detail=detail,
                            checked_at=utc(checked),first=utc(first),last=utc(last),count=count))
        return out

def now():
    return int(datetime.now(timezone.utc).timestamp()*1000)

def utc(value):
    return datetime.fromtimestamp(value/1000,timezone.utc).isoformat() if value is not None else None

def check(asset):
    if asset not in ASSETS:
        raise ValueError("仅支持 BTC、ETH、XRP 和 LTC")

def public_get(url, params, headers=None):
    request = Request(url+"?"+urlencode(params), headers=headers or {})
    with urlopen(request,timeout=10) as response:
        return json.load(response)

def coinglass_get(endpoint, params):
    """Opt-in server-side adapter. Official endpoints require a licensed API key."""
    key = os.environ.get("COINGLASS_API_KEY")
    if not key:
        raise RuntimeError("缺少 COINGLASS_API_KEY")
    if not endpoint.startswith("api/") or any(part in endpoint for part in ("?","#","..","\\",":")):
        raise ValueError("Invalid CoinGlass endpoint")
    response = public_get("https://open-api-v4.coinglass.com/"+endpoint, params,
                          {"CG-API-KEY":key,"accept":"application/json"})
    if str(response.get("code")) != "0":
        raise ValueError(str(response.get("msg", "CoinGlass request failed")))
    return response["data"]

def num(value, minimum=None, maximum=None):
    value = float(value)
    if not math.isfinite(value) or (minimum is not None and value < minimum) or (
        maximum is not None and value > maximum
    ):
        raise ValueError("上游数值超出有效范围")
    return value

def positive(value):
    value = num(value, 0)
    if value == 0:
        raise ValueError("价格必须大于零")
    return value

def point(t, value, **extra):
    return int(t), "", {"value":value, **extra}


def collect(store, asset):
    check(asset)
    t = now()
    linear = asset in ("XRP", "LTC")
    symbol, swap = asset+"USDT", asset+"-USDT-SWAP"
    perp = f"{asset}_USDC-PERPETUAL" if linear else f"{asset}-PERPETUAL"
    hour = 3_600_000
    end = t // hour * hour
    params = {"start_timestamp":end-168*hour,"end_timestamp":end-1}
    gate_symbol = asset + "_USDT"
    def request(source, path, **q):
        return store.request_public(asset,source,path,**q)

    def spot_ticker():
        r = request("Binance","ticker/24hr",symbol=symbol)
        return {"ticker":[point(r["closeTime"],num(r["lastPrice"],0),
                                change_pct=num(r["priceChangePercent"]), volume_24h=num(r["quoteVolume"],0))]}

    def spot_trades():
        rows = request("Binance","trades",symbol=symbol,limit=500)
        return {"trades":[(r["time"],r["id"],dict(value=num(r["price"],0), quantity=num(r["qty"],0),
                 side="sell" if r["isBuyerMaker"] else "buy",
                 notional=num(r["quoteQty"],0))) for r in rows]}

    def depth():
        r = request("Binance","depth",symbol=symbol,limit=100)
        bids, asks = ([[num(row[0],0),num(row[1],0)] for row in r[k]] for k in ("bids","asks"))
        bid, ask = bids[0][0],asks[0][0]
        if not 0 < bid < ask:
            raise ValueError("盘口交叉或价格无效")
        mid = (bid+ask)/2
        return {"depth":[point(now(),ask-bid,bid=bid,ask=ask,spread_bps=(ask-bid)/mid*10000,
                                bids=bids,asks=asks)]}

    def flow():
        r = request("Binance","klines",symbol=symbol,interval="1h",startTime=end-120*hour,endTime=end-1,limit=120)
        taker, cvd = [], []
        total, last, anchor = 0, None, None
        valid = {}
        for row in r:
            try:
                ts, closed = int(row[0]),int(row[6])
                volume, buy = num(row[7],0),num(row[10],0)
                if ts % hour or closed != ts+hour-1 or not end-120*hour <= ts < end or buy > volume:
                    continue
                valid.setdefault(ts, (volume, buy))
            except (IndexError,TypeError,ValueError):
                continue
        for ts,(volume,buy) in sorted(valid.items()):
            sell = volume-buy
            if last is None or ts-last != hour:
                total, anchor = 0, ts
            net = buy-sell
            total += net
            # Keep distinct window anchors so overlapping refreshes never mix CVD baselines.
            cvd.append((ts+hour,str(anchor),dict(value=total,net=net,anchor=utc(anchor))))
            taker.append(point(ts+hour,buy,buy=buy,sell=sell))
            last = ts
        return {"taker":taker,"cvd":cvd}

    def deribit_ticker():
        r = request("Deribit","ticker",instrument_name=perp)
        ts = r["timestamp"]
        index = positive(r["index_price"])
        mark = positive(r["mark_price"])
        oi = num(r["open_interest"],0) * mark if linear else num(r["open_interest"],0)
        return {"deribit_oi":[point(ts,oi,exchange="Deribit",currency="USDC" if linear else "USD")],
                "funding_live":[point(ts,num(r["current_funding"])*100, rate_8h_pct=num(r["funding_8h"])*100)],
                "basis":[point(ts,(mark/index-1)*100,mark=mark,index=index)]}

    def deribit_funding():
        r = request("Deribit","get_funding_rate_history",instrument_name=perp,**params)
        return {"deribit_funding":[point(x["timestamp"],num(x["interest_8h"])*100,
                                         rate_1h_pct=num(x["interest_1h"])*100) for x in r]}

    def deribit_options():
        rows = request("Deribit","get_book_summary_by_currency",
                       currency="USDC" if linear else asset,kind="option")
        if linear:
            rows = [row for row in rows if row["instrument_name"].startswith(f"{asset}_USDC-")]
        if not rows:
            return {"options":[]}
        oi = sum(num(r["open_interest"],0) for r in rows)
        vol = sum(num(r.get("volume") or 0,0) for r in rows)
        return {"options":[point(now(),oi,volume_24h=vol,instruments=len(rows))]}

    def deribit_iv():
        r = request("Deribit","get_volatility_index_data",currency=asset,resolution="3600",**params)
        return {"iv":[point(int(x[0])+hour,num(x[4],0)) for x in r["data"]]}

    def liquidations():
        r = request("Deribit","get_last_trades_by_instrument",instrument_name=perp,count=1000,sorting="desc")
        rows = []
        for x in r["trades"]:
            flag = x.get("liquidation")
            if flag not in ("M","T","MT") or x.get("direction") not in ("buy","sell"):
                continue
            usd = num(x["amount"],0) * (num(x["price"],0) if linear else 1)
            taker_is_long = x["direction"] == "sell"
            long = (("T" in flag and taker_is_long) or ("M" in flag and not taker_is_long))
            short = (("T" in flag and not taker_is_long) or ("M" in flag and taker_is_long))
            rows.append((x["timestamp"], x["trade_id"], {"value":usd,"long_usd":usd if long else 0,
                         "short_usd":usd if short else 0, "price":num(x["price"],0), "flag":flag}))
        return {"liquidations": rows}

    def sentiment():
        r = request("Alternative.me","fng/",limit=0)
        if r.get("metadata",{}).get("error"):
            raise ValueError(str(r["metadata"]["error"]))
        return {"sentiment":[point(int(x["timestamp"])*1000,num(x["value"],0,100),
                                   classification=x["value_classification"],scope="BTC 市场指标") for x in r["data"]]}

    def binance_oi():
        r = request("Binance Futures","futures/data/openInterestHist",symbol=symbol,period="5m",limit=288)
        return {"binance_oi":[point(x["timestamp"],num(x["sumOpenInterestValue"],0),currency="USDT") for x in r]}

    def binance_funding():
        r = request("Binance Futures","fapi/v1/premiumIndex",symbol=symbol)
        return {"binance_funding":[point(r["time"],num(r["lastFundingRate"])*100)]}

    def ratios(feed, path):
        r = request("Binance Futures","futures/data/"+path,symbol=symbol,period="1h",limit=168)
        return {feed:[point(x["timestamp"],num(x["longShortRatio"],0),
                            long=num(x["longAccount"],0,1),short=num(x["shortAccount"],0,1)) for x in r]}

    def okx_oi():
        r = request("OKX","public/open-interest",instType="SWAP",instId=swap)
        return {"okx_oi":[point(x["ts"],num(x["oiUsd"],0),currency="USD") for x in r]}

    def okx_funding_live():
        r = request("OKX","public/funding-rate",instId=swap)
        return {"okx_funding_live":[point(x["ts"],num(x["fundingRate"])*100,
                     interval_hours=(int(x["nextFundingTime"])-int(x["fundingTime"]))/hour) for x in r]}

    def okx_funding():
        r = request("OKX","public/funding-rate-history",instId=swap,limit=100)
        return {"okx_funding":[point(x["fundingTime"],num(x.get("realizedRate") or x["fundingRate"])*100) for x in r]}

    def bybit_ticker():
        r = request("Bybit","market/tickers",category="linear",symbol=symbol)["list"]
        ts = now()
        return {"bybit_oi":[point(ts,num(x["openInterestValue"],0),currency="USDT") for x in r],
                "bybit_funding":[point(ts,num(x["fundingRate"])*100,
                                      interval_hours=num(x["fundingIntervalHour"],1))
                                 for x in r if x.get("fundingIntervalHour")]}

    def gate_stats():
        rows = request("Gate","contract_stats",contract=gate_symbol,interval="1h",limit=168)
        result = {key:[] for key in ("gate_oi","gate_ratio","gate_top","gate_liq","oi_change")}
        previous = None
        for row in sorted(rows,key=lambda x:int(x["time"])):
            ts = int(row["time"])*1000
            if ts % hour or ts >= end:
                continue
            ts += hour
            oi = num(row["open_interest_usd"],0)
            notional = lambda key: num(row[key+"_new"] if key+"_new" in row else row[key],0)
            long, short = notional("long_liq_usd"), notional("short_liq_usd")
            result["gate_oi"].append(point(ts,oi,currency="USDT"))
            result["gate_ratio"].append(point(ts,num(row["lsr_account"],0)))
            result["gate_top"].append(point(ts,num(row["top_lsr_account"],0),
                                            position_ratio=num(row["top_lsr_size"],0)))
            result["gate_liq"].append(point(ts,long+short,long_usdt=long,short_usdt=short))
            if previous and previous[1] > 0 and ts-previous[0]==hour:
                result["oi_change"].append(point(ts,(oi/previous[1]-1)*100))
            previous = ts,oi
        return result

    def gate_minute():
        rows = request("Gate","contract_stats",contract=gate_symbol,interval="1m",limit=60)
        edge = now()//60000*60000
        return {"gate_oi_live":[point(int(x["time"])*1000+60000,num(x["open_interest_usd"],0),
                 currency="USDT") for x in rows if int(x["time"])*1000<edge]}

    def gate_contract():
        return request("Gate","contracts/"+gate_symbol)

    def gate_rate():
        spec = gate_contract()
        rows = [point(now(),num(spec["funding_rate"])*100,
                      interval_hours=num(spec["funding_interval"],1)/3600)]
        return {"gate_funding_live":rows}

    def gate_funding():
        rows = request("Gate","funding_rate",contract=gate_symbol,limit=100)
        return {"gate_funding":[point(int(x["t"])*1000,num(x["r"])*100) for x in rows]}

    def gate_liquidations():
        spec = gate_contract()
        multiplier = num(spec["quanto_multiplier"],0)
        rows = request("Gate","liq_orders",contract=gate_symbol,limit=100)
        result = []
        for row in rows:
            if row.get("contract") != gate_symbol:
                continue
            price, size = num(row["fill_price"],0), num(row["size"])
            filled = max(abs(size)-abs(num(row["left"])),0)
            order = num(row["order_size"])
            if not (filled and price and order):
                continue
            mark = hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
            result.append((int(row["time"])*1000,mark,dict(value=filled*multiplier*price,
                          side="long" if order<0 else "short",price=price,quantity=filled)))
        return {"gate_liq_orders":result}

    def gate_basis():
        def closes(kind):
            rows = request("Gate","candlesticks",contract=kind+"_"+gate_symbol,interval="1h",limit=169)
            return {int(x["t"])*1000:positive(x["c"]) for x in rows if int(x["t"])*1000<end}
        mark,index = closes("mark"),closes("index")
        return {"gate_basis":[point(t+hour,(mark[t]/index[t]-1)*100,mark=mark[t],index=index[t])
                              for t in sorted(mark.keys() & index.keys())]}

    jobs = [
        (("ticker",),spot_ticker),(("trades",),spot_trades),(("depth",),depth),(("taker","cvd"),flow),
        (("deribit_oi","funding_live","basis"),deribit_ticker),(("deribit_funding",),deribit_funding),
        (("options",),deribit_options),(("iv",),deribit_iv),(("liquidations",),liquidations),
        (("sentiment",),sentiment),(("binance_oi",),binance_oi),(("binance_funding",),binance_funding),
        (("account_ratio",),lambda: ratios("account_ratio","globalLongShortAccountRatio")),
        (("top_ratio",),lambda: ratios("top_ratio","topLongShortAccountRatio")),
        (("okx_oi",),okx_oi),(("okx_funding",),okx_funding),
        (("okx_funding_live",),okx_funding_live),(("bybit_oi","bybit_funding"),bybit_ticker),
        (("gate_oi","gate_ratio","gate_top","gate_liq","oi_change"),gate_stats),
        (("gate_oi_live",),gate_minute),(("gate_funding_live",),gate_rate),
        (("gate_funding",),gate_funding),(("gate_liq_orders",),gate_liquidations),
        (("gate_basis",),gate_basis),
    ]

    def job(entry):
        names, run = entry
        try:
            results = run()
            return {feed:store.write(asset,feed,results[feed],now()) for feed in names}
        except (HTTPError, URLError, TimeoutError, ValueError, KeyError, TypeError, IndexError) as exc:
            message = f"HTTP {exc.code}" if isinstance(exc,HTTPError) else str(exc)[:200]
            for feed in names:
                store.report(asset,feed,"failed",message,now())
            return {}

    with ThreadPoolExecutor(max_workers=6) as executor:
        merged = {}
        for result in executor.map(job,jobs):
            merged.update(result)
    aggregate(store,asset,merged)
    return store.catalog(asset)


def aggregate(store, asset, fresh):
    stamp = now()
    oi = {}
    for feed in ("deribit_oi","okx_oi","binance_oi","bybit_oi","gate_oi_live"):
        new = fresh.get(feed)
        if new:
            latest = max(new)
            if stamp-latest[0] <= 15*60*1000:
                oi[feed] = json.loads(new[latest])["value"]
    denominator = sum(oi.values())
    if len(oi)>=2 and denominator>0:
        shares = {FEEDS[k][2]:v/denominator*100 for k,v in oi.items()}
        store.write(asset,"oi_share",[point(stamp,max(shares.values()),shares=shares,
                    method="样本永续名义持仓，USD/USDT/USDC 按近似等值，非全市场")],stamp)
    else:
        store.report(asset,"oi_share","empty","至少需要两个交易所的当期名义持仓",stamp)
    rates = {}
    for oi_feed, rate_feed in (("deribit_oi","funding_live"),("okx_oi","okx_funding_live"),("bybit_oi","bybit_funding"),("gate_oi_live","gate_funding_live")):
        events = fresh.get(rate_feed)
        if oi_feed not in oi or not events:
            continue
        latest = max(events)
        if stamp-latest[0]>15*60*1000:
            continue
        payload = json.loads(events[latest])
        rate = (payload["rate_8h_pct"]/8 if oi_feed=="deribit_oi" else
                payload["value"]/payload["interval_hours"] if payload["interval_hours"]>0 else None)
        if rate is not None:
            rates[oi_feed]=rate
    total = sum(oi[feed] for feed in rates)
    if len(rates)>=2 and total>0:
        store.write(asset,"weighted_funding",[point(stamp,sum(oi[k]*v for k,v in rates.items())/total,
                    exchanges=[FEEDS[k][2] for k in rates], method="按结算期间线性折算为每小时，USD/USDT/USDC 近似等值")],stamp)
    else:
        store.report(asset,"weighted_funding","empty","至少需要两个同时具备费率周期和名义持仓的交易所",stamp)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="同步 BTC、ETH、XRP、LTC 的公开研究数据")
    parser.add_argument("asset", choices=ASSETS)
    parser.add_argument("--dir", default="data")
    args = parser.parse_args()
    for item in collect(ResearchStore(args.dir),args.asset):
        print(item["feed"],item["status"],item["count"],item["detail"])
