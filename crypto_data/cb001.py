"""CB001 Donchian channel breakout signals and historical simulation."""
from math import isfinite
from statistics import mean, stdev

import pandas as pd

from .sma001 import statistics


def indicators(frame, entry_period=20, exit_period=10):
    """Channels exclude the current candle by shifting prior rolling extrema."""
    frame = frame.copy()
    frame["entry_upper"] = frame.high.shift(1).rolling(entry_period).max()
    frame["entry_lower"] = frame.low.shift(1).rolling(entry_period).min()
    frame["exit_upper"] = frame.high.shift(1).rolling(exit_period).max()
    frame["exit_lower"] = frame.low.shift(1).rolling(exit_period).min()
    return frame


def simulate(frame, funding, market, cfg, entry_period=20, exit_period=10,
             evaluation_start=None, prepared=False, signal_rule=None, bar_seconds=300):
    """Signals are evaluated at close and filled at the following candle open."""
    if not prepared:
        frame = indicators(frame, entry_period, exit_period)
    cash, position, pending = cfg.initial, None, None
    trades, markers, curve, candles, channels = [], [], [], [], []
    fees_total = slippage_total = funding_total = 0.0
    events = iter(funding)
    event = next(events, None)

    def equity(price):
        return cash + position["side"] * position["quantity"] * (price-position["entry_price"]) if position else cash

    def settle_funding(boundary, inclusive=False):
        nonlocal cash, funding_total, event
        while event and (event[0] < boundary or (inclusive and event[0] == boundary)):
            stamp, rate, mark = event
            if position:
                amount = -position["side"] * position["quantity"] * mark * rate
                cash += amount
                position["funding"] += amount
                funding_total += amount
            event = next(events, None)

    for row in frame.itertuples(index=False):
        t = int(row.time.timestamp())
        if evaluation_start is not None and row.time < evaluation_start:
            continue
        settle_funding(t, inclusive=True)
        if pending is not None:
            target = pending
            if target < 0 and market == "spot":
                target = 0
            current = position["side"] if position else 0
            if target != current:
                if position:
                    fill = row.open * (1-current*cfg.slippage)
                    fee = position["quantity"] * fill * cfg.fee
                    gross = current*position["quantity"]*(row.open-position["entry_reference"])
                    cash += current*position["quantity"]*(fill-position["entry_price"])-fee
                    fees_total += fee
                    slip = position["quantity"] * abs(fill-row.open)
                    slippage_total += slip
                    trades.append(dict(position, exit_time=t, exit_price=fill,
                                       exit_fee=fee, exit_slippage=slip, gross_pnl=gross,
                                       pnl=gross-position["entry_fee"]-fee-position["entry_slippage"]-slip+position["funding"],
                                       holding_minutes=(t-position["entry_time"])/60))
                    markers.append({"time":t,"position":"aboveBar" if current>0 else "belowBar","action":"exit","side":current})
                    position = None
                if target and cash > 0:
                    fill = row.open * (1+target*cfg.slippage)
                    notional = min(cfg.initial*cfg.allocation, cash/(1+cfg.fee))
                    fee = notional*cfg.fee
                    quantity = notional/fill
                    cash -= fee
                    slip = quantity*abs(fill-row.open)
                    fees_total += fee
                    slippage_total += slip
                    position = dict(side=target,signal_time=t,entry_time=t,entry_price=fill,
                                    entry_reference=row.open,
                                    quantity=quantity,entry_fee=fee,entry_slippage=slip,funding=0.)
                    markers.append({"time":t,"position":"belowBar" if target>0 else "aboveBar","action":"entry","side":target})
            pending = None

        settle_funding(t+bar_seconds)
        if signal_rule is not None:
            pending = signal_rule(row, position)
        else:
            valid = all(isfinite(v) for v in (row.entry_upper,row.entry_lower,row.exit_upper,row.exit_lower))
            signal = 0
            if valid and position:
                if position["side"] > 0 and row.close < row.exit_lower:
                    signal = 0
                elif position["side"] < 0 and row.close > row.exit_upper:
                    signal = 0
                else:
                    signal = position["side"]
                if signal == 0 and ((position["side"] > 0 and row.close < row.exit_lower) or
                                    (position["side"] < 0 and row.close > row.exit_upper)):
                    pending = 0
            elif valid:
                if row.close >= row.entry_upper*1.001:
                    pending = 1
                elif row.close <= row.entry_lower*.999 and market == "perp":
                    pending = -1

        curve.append({"time":t,"value":equity(row.close)})
        candles.append(dict(time=t,open=row.open,high=row.high,low=row.low,close=row.close))
        channels.append({"time":t, "entry_upper":row.entry_upper if isfinite(row.entry_upper) else None,
                         "entry_lower":row.entry_lower if isfinite(row.entry_lower) else None,
                         "exit_upper":row.exit_upper if isfinite(row.exit_upper) else None,
                         "exit_lower":row.exit_lower if isfinite(row.exit_lower) else None})

    bars_per_day = 86400 // bar_seconds
    sessions = len(curve)/bars_per_day
    # The shared metric helper samples each 1,440 observations; CB001 bars are
    # configurable, so sample one equity value per UTC day.
    stats = statistics(curve,trades,cfg.initial,sessions)
    values=[cfg.initial,*(point["value"] for point in curve)]
    daily=[values[i]/values[i-bars_per_day]-1 for i in range(bars_per_day,len(values),bars_per_day) if values[i-bars_per_day]>0]
    volatility=stdev(daily) if len(daily)>=2 else 0
    stats["sharpe"]=mean(daily)/volatility*365**.5 if volatility else None
    realized_gross = sum(t["gross_pnl"] for t in trades)
    unrealized = (position["side"]*position["quantity"]*(frame.close.iloc[-1]-position["entry_reference"]) if position else 0.)
    gross_pct = 100*(realized_gross+unrealized)/cfg.initial
    stats.update(gross_return_pct=gross_pct, net_return_pct=stats["return_pct"],
                 total_fees=fees_total, slippage_cost=slippage_total,
                 average_holding_minutes=(sum(t["holding_minutes"] for t in trades)/len(trades) if trades else None))
    open_position = None
    if position:
        open_position = dict(position,mark=frame.close.iloc[-1],
                             pnl=equity(frame.close.iloc[-1])-cash-position["entry_fee"]+position["funding"])
    return dict(stats=stats,trades=trades,markers=markers,equity=curve,kline=candles,
                channels=channels,open_position=open_position,funding_paid_net=funding_total)
