"""SMA001 signals and independent, chronological historical simulation."""
from dataclasses import dataclass
from math import expm1, isfinite, log
from statistics import mean, stdev

import pandas as pd


@dataclass(frozen=True)
class Settings:
    fast: int = 5
    slow: int = 50
    threshold: float = .001
    confirmation: int = 3
    allocation: float = .95
    initial: float = 1000
    fee: float = .0005
    slippage: float = .0002


def indicators(frame, settings):
    frame = frame.copy()
    frame["fast"] = frame.close.rolling(settings.fast).mean()
    frame["slow"] = frame.close.rolling(settings.slow).mean()
    frame["deviation"] = (frame.fast - frame.slow) / frame.slow
    return frame


def statistics(curve, trades, initial, sessions):
    values = [initial, *(p["value"] for p in curve)]
    end = values[-1]
    days = [initial, *(p["value"] for p in curve[1439::1440])]
    daily = [b/a - 1 for a,b in zip(days,days[1:]) if a > 0]
    volatility = stdev(daily) if len(daily) >= 2 else 0
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [-t["pnl"] for t in trades if t["pnl"] < 0]
    peak, drawdown = initial, 0
    for value in values:
        peak = max(peak,value)
        drawdown = max(drawdown,1-value/peak)
    annual = -1 if end <= 0 else safe_annualized(end/initial,sessions)
    return {"return_pct":100*(end/initial-1), "annual_pct":None if annual is None else annual*100,
            "sharpe":mean(daily)/volatility*365**.5 if volatility else None,
            "drawdown_pct":drawdown*100, "win_rate":100*len(wins)/len(trades) if trades else None,
            "payoff":mean(wins)/mean(losses) if wins and losses else None, "trades":len(trades),
            "final_equity":end}


def safe_annualized(ratio, days):
    scaled = log(ratio)*365/days
    return expm1(scaled) if scaled < 700 else None


def simulate(frame, funding, market, settings):
    """Frame contains only one evaluation segment, with prior-only SMA warm-up."""
    cash = settings.initial
    position = None
    pending = 0
    long_streak = short_streak = 0
    trades, markers, curve, candles, averages = [], [], [], [], []
    funding_total = 0.0
    stream = iter(funding)
    event = next(stream,None)

    def equity(price):
        return cash + position["side"] * position["quantity"] * (price-position["entry_price"]) if position else cash

    def apply_rate():
        nonlocal cash, funding_total, event
        timestamp, rate, mark = event
        if position:
            amount = -position["side"] * position["quantity"] * mark * rate
            cash += amount
            position["funding"] += amount
            funding_total += amount
        event = next(stream,None)

    for row in frame.itertuples(index=False):
        t = int(row.time.timestamp())
        while event and event[0] <= t:
            apply_rate()
        if pending:
            target = pending if pending > 0 or market == "perp" else 0
            current = position["side"] if position else 0
            if target != current:
                if position:
                    fill = row.open * (1-current*settings.slippage)
                    fee = position["quantity"] * fill * settings.fee
                    gross = current*position["quantity"]*(fill-position["entry_price"])
                    cash += gross - fee
                    trades.append(dict(position, exit_time=t, exit_price=fill, exit_fee=fee,
                                       pnl=gross-position["entry_fee"]-fee+position["funding"]))
                    markers.append({"time":t,"position":"aboveBar" if current>0 else "belowBar",
                                    "action":"exit","side":current})
                    position = None
                if target and cash > 0:
                    fill = row.open * (1+target*settings.slippage)
                    # Fixed initial-capital budget, capped at available cash for exposure <= 1x.
                    notional = min(settings.initial*settings.allocation, cash/(1+settings.fee))
                    fee = notional*settings.fee
                    cash -= fee
                    position = dict(side=target, signal_time=t, entry_time=t, entry_price=fill,
                                    quantity=notional/fill, entry_fee=fee, funding=0.)
                    markers.append({"time":t,"position":"belowBar" if target>0 else "aboveBar",
                                    "action":"entry","side":target})
        while event and event[0] < t+60:
            apply_rate()

        d = row.deviation
        long_streak = long_streak+1 if d >= settings.threshold else 0
        short_streak = short_streak+1 if d <= -settings.threshold else 0
        pending = 1 if long_streak >= settings.confirmation else -1 if short_streak >= settings.confirmation else 0
        curve.append({"time":t,"value":equity(row.close)})
        candles.append(dict(time=t,open=row.open,high=row.high,low=row.low,close=row.close))
        averages.append({"time":t,"fast":row.fast if isfinite(row.fast) else None,
                         "slow":row.slow if isfinite(row.slow) else None})
    stats = statistics(curve,trades,settings.initial,len(frame)/1440)
    if position:
        position = dict(position, mark=frame.close.iloc[-1],
                        pnl=curve[-1]["value"]-cash-position["entry_fee"]+position["funding"])
    return dict(stats=stats,trades=trades,markers=markers,equity=curve,kline=candles,
                averages=averages,open_position=position,funding_paid_net=funding_total)
