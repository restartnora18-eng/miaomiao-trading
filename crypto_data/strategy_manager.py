"""Single-task strategy registry and side-by-side backtest orchestration."""
from dataclasses import asdict
from datetime import date, datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import threading
import uuid
import zipfile

import pandas as pd

from .freqtrade_adapter import settings
from .freqtrade_download import external_download_running
from .sma001 import Settings, indicators, simulate

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = {
    "SMA001": {"self": True, "freqtrade": True, "timeframe": "1m", "defaults": asdict(Settings()),
               "limits": "Freqtrade 撮合、滑点、资金曲线和未平仓估值与自研模拟器不能完全一致。"},
    "CB001": {"self": True, "freqtrade": False, "timeframe": "5m", "limits": "通道与平仓后重新入场规则待适配。"},
    "SR001": {"self": True, "freqtrade": False, "timeframe": "5m", "limits": "极值确认、价位一次使用及锁定退出价位待适配。"},
}


def validate(value):
    if value.get("strategy") != "SMA001" or value.get("engine") not in ("self", "freqtrade", "compare"):
        raise ValueError("当前仅支持 SMA001 的独立回测")
    pair = value.get("pair")
    if pair not in ("BTC/USDT", "ETH/USDT", "XRP/USDT", "LTC/USDT"):
        raise ValueError("无效交易对")
    try:
        start, end = date.fromisoformat(value["start"]), date.fromisoformat(value["end"])
    except (KeyError, ValueError, TypeError):
        raise ValueError("日期必须为 YYYY-MM-DD") from None
    if not start < end <= datetime.now(timezone.utc).date() or (end-start).days > 7:
        raise ValueError("回测区间须为过去七天内的完整 UTC 日期")
    from .sma_backtest import settings_from
    raw = {k: value[k] for k in ("fast","slow","threshold","confirmation","allocation","initial","fee_rate","slippage") if k in value}
    cfg = settings_from(raw)
    return {"strategy": "SMA001", "engine": value["engine"], "pair": pair,
            "start": start.isoformat(), "end": end.isoformat(), "parameters": asdict(cfg)}


def self_result(request, data_dir):
    p = Path(data_dir) / (request["pair"].replace("/", "_") + "-1m.feather")
    frame = pd.read_feather(p)
    frame["time"] = pd.to_datetime(frame["date"], utc=True)
    start = pd.Timestamp(request["start"], tz="UTC")
    end = pd.Timestamp(request["end"], tz="UTC")
    cfg = Settings(**request["parameters"])
    warm = start - pd.Timedelta(minutes=cfg.slow-1)
    frame = frame[(frame.time >= warm) & (frame.time < end)].sort_values("time")
    expected = pd.date_range(warm, end, freq="min", inclusive="left")
    if len(frame) != len(expected) or not (frame.time.reset_index(drop=True) == pd.Series(expected)).all():
        raise ValueError("OKX 1m 数据覆盖不连续，无法对照")
    prepared = indicators(frame, cfg)
    outcome = simulate(prepared[prepared.time >= start], [], "spot", cfg)
    return {key: outcome[key] for key in ("stats", "trades", "equity", "open_position")}


class BacktestManager:
    def __init__(self, config=None, execution_lock=None):
        self.config = config or settings()
        self.lock = threading.Lock()
        self.execution_lock = execution_lock or threading.Lock()
        self.job = None
        self.root = ROOT / ".freqtrade_backtests"

    def start(self, value):
        request = validate(value)
        if self.config["exchange"] != "okx" or self.config["market"] != "spot":
            raise ValueError("对照回测仅允许 OKX 现货数据")
        with self.lock:
            if self.job and self.job["state"] in ("pending", "running"):
                raise RuntimeError("已有回测任务运行；本机限制为单任务")
            if external_download_running():
                raise RuntimeError("Freqtrade 正在下载，暂缓回测以保护内存")
            if not self.execution_lock.acquire(blocking=False):
                raise RuntimeError("已有自研或 Freqtrade 回测运行；本机限制为单任务")
            self.root.mkdir(mode=0o700, exist_ok=True)
            job_id = uuid.uuid4().hex
            self.job = {"id": job_id, "state": "pending", "progress": 0, "request": request,
                        "error": None, "result": None, "logs": []}
            try:
                threading.Thread(target=self._run, args=(job_id, request), daemon=True).start()
            except Exception:
                self.execution_lock.release()
                raise
        return self.snapshot()

    def _run(self, job_id, request):
        try:
            with self.lock: self.job["state"] = "running"
            result = {}
            if request["engine"] in ("freqtrade", "compare"):
                result["freqtrade"] = self._freqtrade(job_id, request)
            with self.lock: self.job["progress"] = .8
            if request["engine"] in ("self", "compare"):
                result["self"] = self_result(request, self.config["data_dir"])
            if request["engine"] == "compare":
                result["comparison"] = {
                    "shared": "OKX 现货 1m、同一 UTC 区间、SMA 参数、初始资金、95% 名义仓位和单边手续费；信号在收盘确认，下一根开盘成交。",
                    "differences": "自研引擎按设定滑点调整成交价、区间末保留未平仓并逐分钟估值；Freqtrade 市价回测无等价固定滑点参数，区间末强制平仓，仓位受可用余额和交易所精度约束。夏普率计算口径亦不同。",
                }
            with self.lock:
                self.job.update(state="completed", progress=1, result=result)
        except Exception as exc:
            with self.lock: self.job.update(state="failed", error=f"{type(exc).__name__}: {str(exc)[:200]}")
        finally:
            self.execution_lock.release()

    def _freqtrade(self, job_id, request):
        data_dir = Path(self.config["data_dir"]).resolve()
        ftroot = data_dir.parents[2]
        params = request["parameters"]
        override = self.root / f"{job_id}.config.json"
        override.write_text(json.dumps({"entry_pricing": {"price_side": "other"},
                                        "exit_pricing": {"price_side": "other"},
                                        "pairlists": [{"method": "StaticPairList"}],
                                        "exchange": {"pair_whitelist": [request["pair"]]},
                                        "dry_run": True}))
        command = [str(ftroot/".venv/bin/freqtrade"), "backtesting", "--config", str(ftroot/"config.json"),
                   "--config", str(override),
                   "--datadir", str(data_dir), "--strategy-path", str(ROOT/"ft_strategies"),
                   "--strategy", "MiaomiaoSMA001", "--pairs", request["pair"], "--timeframe", "1m",
                   "--timerange", request["start"].replace("-", "")+"-"+request["end"].replace("-", ""),
                   "--stake-amount", str(params["initial"]*params["allocation"]),
                   "--dry-run-wallet", str(params["initial"]), "--fee", str(params["fee"]),
                   "--max-open-trades", "1", "--data-format-ohlcv", "feather", "--cache", "none",
                   "--export", "trades", "--backtest-directory", str(self.root)]
        env = os.environ.copy()
        env.update(MIAOMIAO_SMA_FAST=str(params["fast"]), MIAOMIAO_SMA_SLOW=str(params["slow"]),
                   MIAOMIAO_SMA_THRESHOLD=str(params["threshold"]), MIAOMIAO_SMA_CONFIRMATION=str(params["confirmation"]),
                   MIAOMIAO_SMA_START=request["start"])
        log_path = self.root / f"{job_id}.log"
        with os.fdopen(os.open(log_path, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600), "w") as log:
            process = subprocess.Popen(command, cwd=ftroot, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT)
            code = process.wait()
        if code:
            raise RuntimeError("Freqtrade 回测失败，请查看脱敏日志")
        outputs = list(self.root.glob("backtest-result-*.zip"))
        if not outputs: raise ValueError("Freqtrade 未生成回测压缩包")
        with zipfile.ZipFile(max(outputs, key=lambda p: p.stat().st_mtime)) as archive:
            names = [n for n in archive.namelist() if n.endswith(".json") and not n.endswith(".meta.json")]
            if not names: raise ValueError("Freqtrade 未生成回测结果")
            data = json.loads(archive.read(names[0]))
            wallets = [n for n in archive.namelist() if n.endswith("_wallet.feather")]
            wallet = pd.read_feather(io.BytesIO(archive.read(wallets[0]))) if wallets else None
        strategy = data["strategy"]["MiaomiaoSMA001"]
        trades = [{k: t.get(k) for k in ("open_date", "close_date", "profit_abs", "open_rate", "close_rate", "exit_reason")}
                  for t in strategy.get("trades", [])]
        equity = ([{"time": t.isoformat(), "value": float(v)} for t,v in
                   wallet.groupby("date")["total_quote"].sum().items()] if wallet is not None else [])
        stats = {k: strategy.get(k) for k in ("profit_total", "max_drawdown_account", "sharpe", "winrate", "total_trades")}
        stats["profit_total_pct"] = 100 * stats["profit_total"] if stats["profit_total"] is not None else None
        return {"stats": stats, "trades": trades, "equity": equity}

    def snapshot(self):
        with self.lock: job = dict(self.job) if self.job else None
        if not job: return {"job": None, "strategies": REGISTRY}
        path = self.root / f"{job['id']}.log"
        if path.is_file():
            import re
            lines = path.read_text(errors="replace").splitlines()[-40:]
            job["logs"] = [re.sub(r"https?://\S+", "[url]", re.sub(r"(?i)(key|secret|password|token)(\s*[=:]\s*)\S+", r"\1\2[redacted]", line)) for line in lines]
        return {"job": job, "strategies": REGISTRY}
