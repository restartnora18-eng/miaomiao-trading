"""Isolated SMA001 parameter search; never writes production strategy defaults."""
import os
import pandas as pd
from pandas import DataFrame
from freqtrade.strategy import IStrategy, IntParameter, DecimalParameter


def bounds(name, fallback):
    return tuple(int(x) for x in os.environ.get(name, fallback).split(":"))


FAST = bounds("MIAOMIAO_OPT_FAST", "3:8")
SLOW = bounds("MIAOMIAO_OPT_SLOW", "30:70")
CONFIRM = bounds("MIAOMIAO_OPT_CONFIRM", "2:5")
THRESHOLD = bounds("MIAOMIAO_OPT_THRESHOLD_BPS", "5:20")


class MiaomiaoSMA001Hyperopt(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = "1m"
    can_short = False
    startup_candle_count = SLOW[1]
    minimal_roi = {"0": 100.0}
    stoploss = -0.99
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = True
    order_types = {"entry": "market", "exit": "market", "stoploss": "market", "stoploss_on_exchange": False}

    fast = IntParameter(FAST[0], FAST[1], default=min(max(5, FAST[0]), FAST[1]), space="buy", optimize=True, load=False)
    slow = IntParameter(SLOW[0], SLOW[1], default=min(max(50, SLOW[0]), SLOW[1]), space="buy", optimize=True, load=False)
    confirmation = IntParameter(CONFIRM[0], CONFIRM[1], default=min(max(3, CONFIRM[0]), CONFIRM[1]), space="buy", optimize=True, load=False)
    threshold_bps = DecimalParameter(THRESHOLD[0], THRESHOLD[1], decimals=0,
                                     default=min(max(10, THRESHOLD[0]), THRESHOLD[1]), space="buy", optimize=True, load=False)

    def bot_start(self, **kwargs):
        self.evaluation_start = pd.Timestamp(os.environ["MIAOMIAO_OPT_START"], tz="UTC")

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        for n in range(FAST[0], FAST[1] + 1):
            dataframe[f"fast_{n}"] = dataframe.close.rolling(n).mean()
        for n in range(SLOW[0], SLOW[1] + 1):
            dataframe[f"slow_{n}"] = dataframe.close.rolling(n).mean()
        return dataframe

    def _signals(self, dataframe):
        fast, slow = int(self.fast.value), int(self.slow.value)
        if fast >= slow:
            return pd.Series(False, index=dataframe.index), pd.Series(False, index=dataframe.index)
        deviation = (dataframe[f"fast_{fast}"] - dataframe[f"slow_{slow}"]) / dataframe[f"slow_{slow}"]
        threshold = float(self.threshold_bps.value) / 10000
        eligible = dataframe.date.ge(self.evaluation_start)
        count = int(self.confirmation.value)
        long = (deviation.ge(threshold) & eligible).rolling(count).sum().eq(count)
        short = (deviation.le(-threshold) & eligible).rolling(count).sum().eq(count)
        return long, short

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[self._signals(dataframe)[0], "enter_long"] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[self._signals(dataframe)[1], "exit_long"] = 1
        return dataframe
