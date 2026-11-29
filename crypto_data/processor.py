"""Adapted from FinRL-Trading src/data/data_processor.py (Apache-2.0).
Modified for contiguous UTC bars, one instrument/market per call.
"""
import pandas as pd


def features(bars, step):
    """Never roll across a missing candle. Input timestamps are UTC milliseconds."""
    frames = []
    bars = bars.sort_values("time").drop_duplicates("time")
    for _, frame in bars.groupby(bars.time.diff().ne(step).cumsum()):
        frame = frame.copy()
        # Crypto has no corporate-action adjustment: upstream ajexdi = 1.
        close = frame["close"]
        frame["bar_return"] = close.pct_change(fill_method=None)
        for period in [5, 10, 20, 50, 200]:
            frame[f"sma_{period}"] = close.rolling(period).mean()
        delta = close.diff()
        gain = delta.where(delta > 0, 0).rolling(14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
        frame["rsi_14"] = 100 - 100 / (1 + gain / loss)
        frame["macd"] = close.ewm(span=12).mean() - close.ewm(span=26).mean()
        frame["macd_signal"] = frame.macd.ewm(span=9).mean()
        for period in [20, 60]:
            frame[f"volatility_{period}"] = frame.bar_return.rolling(period).std()
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)
