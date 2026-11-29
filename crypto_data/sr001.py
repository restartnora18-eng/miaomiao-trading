"""Confirmed swing levels and breakout signals for SR001."""
from dataclasses import dataclass
from math import isfinite

import pandas as pd

from .cb001 import simulate as simulate_breakout
from .layer import STEPS
from .sma_backtest import number

INTERVALS = ("1m", "5m", "15m", "1h")


@dataclass(frozen=True)
class Settings:
    interval: str
    lookback: int
    left: int
    right: int
    buffer: float

    @property
    def step(self):
        return STEPS[self.interval] // 1000


def settings_from(args):
    def integer(key, default, low, high):
        value = args.get(key, default)
        if not str(value).isdigit():
            raise ValueError(f"{key} 必须为整数")
        return int(number(value, key, low, high, True))

    interval = args.get("sr_interval", "5m")
    if interval not in INTERVALS:
        raise ValueError("无效的 SR001 K 线周期")
    lookback = integer("sr_lookback", 60, 3, 1440)
    left = integer("sr_left", 3, 1, 120)
    right = integer("sr_right", 3, 1, 120)
    if lookback < left + right + 1:
        raise ValueError("SR001 回看根数至少为左侧根数 + 右侧根数 + 1")
    buffer = number(args.get("sr_buffer", .001), "SR001 突破幅度", 0, .99, True)
    return Settings(interval, lookback, left, right, buffer)


def levels(frame, settings):
    data = frame.copy()
    data["previous_close"] = data.close.shift(1)
    indices = pd.Series(range(len(data)), index=data.index)
    left, right = settings.left, settings.right
    for prices, name, compare, aggregate in (
        (data.high, "entry_upper", "gt", "max"),
        (data.low, "entry_lower", "lt", "min"),
    ):
        # At close t, only the candidate at t-right has just become confirmable.
        center = prices.shift(right)
        before = getattr(prices.shift(right + 1).rolling(left), aggregate)()
        after = getattr(prices.rolling(right), aggregate)()
        compare_with = getattr(center, compare)
        confirmed = compare_with(before) & compare_with(after)
        pivot = indices.shift(right).where(confirmed).ffill()
        recent = indices - pivot < settings.lookback
        data[name] = center.where(confirmed).ffill().where(recent)
        data[name + "_id"] = pivot.where(recent)
    data["exit_upper"] = data["exit_lower"] = float("nan")
    return data


def simulate(frame, funding, market, cfg, settings, evaluation_start):
    used = {}
    locked = None

    def signal(row, position):
        nonlocal locked
        if position:
            side = position["side"]
            return 0 if side * (row.close - locked) < 0 else None

        directions = [(1, row.entry_upper, row.entry_upper_id)]
        if market == "perp":
            directions.append((-1, row.entry_lower, row.entry_lower_id))
        for side, level, pivot in directions:
            if not isfinite(level) or used.get(side) == pivot:
                continue
            trigger = level * (1 + side * settings.buffer)
            if side * (row.previous_close - trigger) <= 0 < side * (row.close - trigger):
                used[side] = pivot
                locked = level
                return side
        return None

    return simulate_breakout(
        frame, funding, market, cfg, evaluation_start=evaluation_start,
        prepared=True, signal_rule=signal, bar_seconds=settings.step,
    )
