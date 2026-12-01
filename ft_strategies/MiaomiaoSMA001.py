"""Freqtrade signal adapter for the original SMA001 spot rule."""
import os
import pandas as pd
from pandas import DataFrame
from freqtrade.strategy import IStrategy


class MiaomiaoSMA001(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = "1m"
    can_short = False
    startup_candle_count = 50
    minimal_roi = {"0": 100.0}
    stoploss = -0.99
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = True
    order_types = {"entry": "market", "exit": "market", "stoploss": "market", "stoploss_on_exchange": False}

    def __init__(self, config):
        super().__init__(config)
        self.startup_candle_count = int(os.environ.get("MIAOMIAO_SMA_SLOW", "50"))

    def bot_start(self, **kwargs):
        self.fast = int(os.environ.get("MIAOMIAO_SMA_FAST", "5"))
        self.slow = int(os.environ.get("MIAOMIAO_SMA_SLOW", "50"))
        self.threshold = float(os.environ.get("MIAOMIAO_SMA_THRESHOLD", ".001"))
        self.confirmation = int(os.environ.get("MIAOMIAO_SMA_CONFIRMATION", "3"))
        self.evaluation_start = os.environ.get("MIAOMIAO_SMA_START")

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        fast = getattr(self, "fast", 5)
        slow = getattr(self, "slow", 50)
        threshold = getattr(self, "threshold", .001)
        confirmation = getattr(self, "confirmation", 3)
        dataframe["fast"] = dataframe.close.rolling(fast).mean()
        dataframe["slow"] = dataframe.close.rolling(slow).mean()
        deviation = (dataframe.fast - dataframe.slow) / dataframe.slow
        eligible = dataframe.date.ge(pd.Timestamp(self.evaluation_start, tz="UTC")) if getattr(self, "evaluation_start", None) else True
        dataframe["long_signal"] = (deviation.ge(threshold) & eligible).rolling(confirmation).sum().eq(confirmation)
        dataframe["short_signal"] = (deviation.le(-threshold) & eligible).rolling(confirmation).sum().eq(confirmation)
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[dataframe.long_signal, "enter_long"] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[dataframe.short_signal, "exit_long"] = 1
        return dataframe
