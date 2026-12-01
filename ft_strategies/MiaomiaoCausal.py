"""Causal spot signal adapters; source rules remain in crypto_data."""
import os
import pandas as pd
from pandas import DataFrame
from freqtrade.strategy import IStrategy

from crypto_data.sma001 import Settings
from crypto_data.cb001 import indicators as cb_indicators, simulate as cb_simulate
from crypto_data.sr001 import Settings as SRSettings, levels as sr_levels, simulate as sr_simulate


class _CausalStrategy(IStrategy):
    INTERFACE_VERSION = 3
    can_short = False
    minimal_roi = {"0": 100.0}
    stoploss = -0.99
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = True
    order_types = {"entry": "market", "exit": "market", "stoploss": "market", "stoploss_on_exchange": False}

    def bot_start(self, **kwargs):
        self.evaluation_start = pd.Timestamp(os.environ["MIAOMIAO_EVALUATION_START"], tz="UTC")
        self.cfg = Settings(initial=float(os.environ.get("MIAOMIAO_INITIAL", "1000")),
                            allocation=float(os.environ.get("MIAOMIAO_ALLOCATION", ".95")),
                            fee=float(os.environ.get("MIAOMIAO_FEE", ".0005")),
                            slippage=float(os.environ.get("MIAOMIAO_SLIPPAGE", ".0002")))

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        frame = dataframe.rename(columns={"date": "time"}).copy()
        if self.kind == "CB001":
            prepared = cb_indicators(frame)
            outcome = cb_simulate(prepared, [], "spot", self.cfg,
                                  evaluation_start=self.evaluation_start, prepared=True)
        else:
            sr = SRSettings(interval=self.timeframe,
                            lookback=int(os.environ.get("MIAOMIAO_SR_LOOKBACK", "60")),
                            left=int(os.environ.get("MIAOMIAO_SR_LEFT", "3")),
                            right=int(os.environ.get("MIAOMIAO_SR_RIGHT", "3")),
                            buffer=float(os.environ.get("MIAOMIAO_SR_BUFFER", ".001")))
            prepared = sr_levels(frame, sr)
            outcome = sr_simulate(prepared, [], "spot", self.cfg, sr, self.evaluation_start)
        dataframe["mm_enter"] = 0
        dataframe["mm_exit"] = 0
        # Original markers are fills at the next open. Move each marker back
        # exactly one candle to produce a Freqtrade close signal.
        index_by_time = {int(t.timestamp()): i for i, t in enumerate(dataframe.date)}
        for marker in outcome["markers"]:
            fill = index_by_time.get(marker["time"])
            if fill is not None and fill > 0:
                dataframe.iloc[fill - 1, dataframe.columns.get_loc("mm_enter" if marker["action"] == "entry" else "mm_exit")] = 1
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[dataframe.mm_enter.eq(1), "enter_long"] = 1
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[dataframe.mm_exit.eq(1), "exit_long"] = 1
        return dataframe


class MiaomiaoCB001(_CausalStrategy):
    kind = "CB001"
    timeframe = "5m"
    startup_candle_count = 20


class MiaomiaoSR001(_CausalStrategy):
    kind = "SR001"
    timeframe = "5m"
    startup_candle_count = 62

    def __init__(self, config):
        super().__init__(config)
        self.startup_candle_count = int(os.environ.get("MIAOMIAO_SR_LOOKBACK", "60")) + int(os.environ.get("MIAOMIAO_SR_LEFT", "3")) - 1
