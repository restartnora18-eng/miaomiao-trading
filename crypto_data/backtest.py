"""Run the chanGy RSI14 historical simulator against local market candles."""
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from .chan_rsi import STRATEGY_ID, number, simulate

WEEK = pd.Timedelta(days=7)

def run(store, symbol, market, source, end, fee_rate, slippage):
    symbols = ("BTCUSDT", "ETHUSDT") if symbol == "ALL" else (symbol,)
    if any(sym not in ("BTCUSDT", "ETHUSDT") for sym in symbols):
        raise ValueError("请选择 BTC、ETH 或双标的")
    if market not in ("spot", "perp") or source not in ("cache", "public"):
        raise ValueError("无效的市场或数据来源")
    fee_rate = number(fee_rate, "单边手续费", 0, .05, True)
    slippage = number(slippage, "单边滑点", 0, .05, True)
    closed_edge = pd.Timestamp.now(tz="UTC").floor("5min")
    try:
        stop = pd.Timestamp(end, tz=None) if end else closed_edge
        stop = stop.tz_localize("UTC") if stop.tzinfo is None else stop.tz_convert("UTC")
    except (TypeError, ValueError, AttributeError):
        raise ValueError("请输入有效的 UTC 截止时间") from None
    if pd.isna(stop) or stop > closed_edge or stop != stop.floor("5min"):
        raise ValueError("截止时间必须是已经过去的 UTC 五分钟边界")
    start = stop - WEEK

    def one(sym):
        if source == "public":
            store.sync(sym, market, start, stop, "5m")
        frame = store.read(sym, market, "bars", "5m", start, stop)
        expected = pd.date_range(start=start, end=stop, freq="5min", inclusive="left")
        missing = expected.difference(frame.time)
        if len(missing):
            raise ValueError(f"{sym} 所选 7 天缺少 {len(missing)} 根 5 分钟 K 线，"
                             f"首个缺口为 {missing[0].isoformat()}。可使用补取行情或调整截止时间。")
        candles = [
            dict(time=int(row.time.timestamp()), open=row.open, high=row.high, low=row.low, close=row.close)
            for row in frame.itertuples(index=False)
        ]
        result = simulate(candles, fee_rate=fee_rate, slippage=slippage)
        venue = "Binance 现货" if market == "spot" else "Binance USDⓈ-M 永续"
        result["limitations"][0] = f"历史模拟使用{venue}公开价格，按无杠杆等额买币模型计算，未计资金费率。"
        result.update(symbol=sym, market=market, venue=venue, data_mode=source,
                      start_utc=start.isoformat(), end_utc=stop.isoformat())
        return result

    with ThreadPoolExecutor(max_workers=len(symbols)) as pool:
        results = list(pool.map(one, symbols))
    return {"strategy": STRATEGY_ID, "results": results}
