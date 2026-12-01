"""Shared reporting definitions; never mutates either engine's raw results."""
from datetime import datetime, timezone
from math import sqrt
from statistics import mean, stdev


def utc(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return str(value).replace(" ", "T")


def shared_metrics(equity, trades, initial, engine):
    points = [(utc(p["time"]), float(p["value"])) for p in equity]
    values = [initial, *(v for _, v in points)]
    peak, drawdown = initial, 0.0
    for value in values:
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    daily = {}
    for stamp, value in points:
        daily[stamp[:10]] = value
    balances = [initial, *daily.values()]
    returns = [b/a-1 for a,b in zip(balances, balances[1:]) if a > 0]
    volatility = stdev(returns) if len(returns) >= 2 else 0
    wins = sum((t.get("pnl") if engine == "self" else t.get("profit_abs") or 0) > 0 for t in trades)
    return {"return_pct": (values[-1]/initial-1)*100, "max_drawdown_pct": drawdown*100,
            "sharpe_daily": mean(returns)/volatility*sqrt(365) if volatility else None,
            "win_rate_pct": 100*wins/len(trades) if trades else None, "closed_trades": len(trades),
            "equity_rule": "按每根 K 线末估值；Sharpe 以 UTC 日末收益、365 天年化、零无风险利率计算"}


def trade_differences(self_result, ft_result, timeframe, slippage):
    own = [*self_result["trades"]]
    if self_result.get("open_position"):
        own.append({**self_result["open_position"], "exit_time": None, "exit_price": None, "exit_fee": None})
    ft = {utc(t["open_date"]): t for t in ft_result["trades"]}
    rows = []
    for trade in own:
        stamp = utc(trade["entry_time"])
        other = ft.pop(stamp, None)
        rows.append({"entry_utc": stamp, "signal_utc": utc(trade["entry_time"] - timeframe),
                     "matched": other is not None, "self_entry_price": trade["entry_price"],
                     "freqtrade_entry_price": other.get("open_rate") if other else None,
                     "entry_price_delta": other["open_rate"]-trade["entry_price"] if other else None,
                     "self_exit_utc": utc(trade["exit_time"]) if trade.get("exit_time") else None,
                     "freqtrade_exit_utc": utc(other["close_date"]) if other and other.get("close_date") else None,
                     "self_exit_price": trade.get("exit_price"),
                     "freqtrade_exit_price": other.get("close_rate") if other else None,
                     "self_entry_fee": trade.get("entry_fee"),
                     "freqtrade_entry_fee": (other["amount"]*other["open_rate"]*other["fee_open"] if other and other.get("amount") is not None else None),
                     "self_exit_fee": trade.get("exit_fee"),
                     "freqtrade_exit_fee": (other["amount"]*other["close_rate"]*other["fee_close"] if other and other.get("amount") is not None and other.get("close_rate") is not None else None),
                     "self_stake": trade["quantity"]*trade["entry_price"],
                     "freqtrade_stake": other.get("stake_amount") if other else None,
                     "self_slippage_rate": slippage, "self_entry_slippage_cost": trade.get("entry_slippage"),
                     "self_exit_slippage_cost": trade.get("exit_slippage"), "freqtrade_fixed_slippage_rate": None,
                     "freqtrade_exit_reason": other.get("exit_reason") if other else None})
    for stamp, trade in ft.items():
        rows.append({"entry_utc": stamp, "matched": False, "freqtrade_entry_price": trade.get("open_rate"),
                     "freqtrade_exit_reason": trade.get("exit_reason")})
    return rows
