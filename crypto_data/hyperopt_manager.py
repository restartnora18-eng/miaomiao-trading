"""Isolated, cancellable SMA001 Hyperopt with independent holdout backtest."""
from datetime import date, datetime, timezone
from math import isfinite
from pathlib import Path
from statistics import mean
import json
import os
import signal
import subprocess
import threading
import time
import uuid

from .freqtrade_adapter import settings
from .freqtrade_download import external_download_running
from .strategy_manager import BacktestManager, ROOT, self_result

OBJECTIVES = {"sharpe": "SharpeHyperOptLossDaily", "drawdown": "ProfitDrawDownHyperOptLoss",
              "profit": "OnlyProfitHyperOptLoss"}
DEFAULT_SPACE = {"fast": [3, 8], "slow": [30, 70], "confirmation": [2, 5], "threshold_bps": [5, 20]}
LIMITS = {"fast": (1, 50, 20), "slow": (10, 200, 80), "confirmation": (1, 12, 12), "threshold_bps": (1, 100, 50)}


def validate(value):
    if not isinstance(value, dict) or value.get("strategy") != "SMA001":
        raise ValueError("目前仅支持 SMA001 参数优化")
    if value.get("pair") not in ("BTC/USDT", "ETH/USDT", "XRP/USDT", "LTC/USDT"):
        raise ValueError("无效交易对")
    try:
        start, split, end = (date.fromisoformat(value[k]) for k in ("start", "split", "end"))
        epochs = int(value.get("epochs", 20))
        workers = int(value.get("workers", 2))
    except (KeyError, TypeError, ValueError):
        raise ValueError("日期或迭代次数无效") from None
    if not start < split < end <= datetime.now(timezone.utc).date() or (split-start).days > 90 or (end-split).days > 90:
        raise ValueError("样本内与样本外必须严格分离，各最多 90 天")
    if not 5 <= epochs <= 100 or workers not in (1, 2):
        raise ValueError("迭代次数限 5–100，并行 worker 限 1–2")
    objective = value.get("objective", "sharpe")
    if objective not in OBJECTIVES:
        raise ValueError("无效优化目标")
    space = value.get("space", DEFAULT_SPACE)
    if not isinstance(space, dict) or set(space) != set(DEFAULT_SPACE):
        raise ValueError("搜索空间必须包含四个 SMA 参数")
    cleaned = {}
    for name, bounds in space.items():
        try:
            low, high = (int(x) for x in bounds)
        except (TypeError, ValueError):
            raise ValueError(f"{name} 搜索边界无效") from None
        minimum, maximum, width = LIMITS[name]
        if not minimum <= low < high <= maximum or high-low > width:
            raise ValueError(f"{name} 搜索边界超出安全范围")
        cleaned[name] = [low, high]
    if cleaned["fast"][1] >= cleaned["slow"][0]:
        raise ValueError("搜索空间须保证短均线始终小于长均线")
    return {"strategy": "SMA001", "pair": value["pair"], "start": start.isoformat(),
            "split": split.isoformat(), "end": end.isoformat(), "epochs": epochs,
            "workers": workers, "objective": objective, "space": cleaned}


def summarize_epochs(path):
    records = []
    with path.open() as f:
        for line in f:
            try:
                row = json.loads(line)
                loss = float(row["loss"])
                if not isfinite(loss):
                    continue
                params = row.get("params_dict", {})
                metric = row.get("results_metrics", {})
                records.append({"loss": loss, "params": params,
                                "return_pct": 100*metric.get("profit_total", 0),
                                "max_drawdown_pct": 100*metric.get("max_drawdown_account", 0),
                                "sharpe": metric.get("sharpe"), "trades": metric.get("total_trades", 0)})
            except (ValueError, KeyError, TypeError):
                continue
    records.sort(key=lambda row: row["loss"])
    sensitivity = {}
    for name in DEFAULT_SPACE:
        groups = {}
        for row in records:
            value = row["params"].get(name)
            if value is not None:
                groups.setdefault(str(value), []).append(row["return_pct"])
        sensitivity[name] = [{"value": k, "mean_return_pct": mean(v), "epochs": len(v)}
                             for k,v in sorted(groups.items(), key=lambda item: float(item[0]))]
    return records, sensitivity


class HyperoptManager:
    def __init__(self, config=None, execution_lock=None):
        self.config = config or settings()
        self.execution_lock = execution_lock or threading.Lock()
        self.lock = threading.Lock()
        self.root = ROOT / ".hyperopt_jobs"
        self.job = None
        self.process = None
        self.cancel_requested = False

    def start(self, value):
        request = validate(value)
        if self.config["exchange"] != "okx" or self.config["market"] != "spot":
            raise ValueError("优化仅允许独立的 OKX 现货数据")
        with self.lock:
            if self.job and self.job["state"] in ("pending", "optimizing", "validating", "cancelling"):
                raise RuntimeError("已有参数优化任务")
            if external_download_running() or not self.execution_lock.acquire(blocking=False):
                raise RuntimeError("下载或回测任务正在运行；暂缓参数优化")
            self.root.mkdir(mode=0o700, exist_ok=True)
            job_id = uuid.uuid4().hex
            self.job = {"id": job_id, "state": "pending", "request": request, "progress": 0,
                        "peak_rss_mb": 0, "error": None, "ranking": [], "sensitivity": {},
                        "holdout": None, "logs": []}
            self.cancel_requested = False
            try:
                threading.Thread(target=self._run, args=(job_id, request), daemon=True).start()
            except Exception:
                self.execution_lock.release()
                raise
        return self.snapshot()

    def cancel(self):
        with self.lock:
            if not self.job or self.job["state"] not in ("pending", "optimizing", "validating"):
                raise ValueError("没有可取消的优化任务")
            self.cancel_requested = True
            self.job["state"] = "cancelling"
            process = self.process
        if process and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
        return self.snapshot()

    def _set_process(self, process):
        with self.lock:
            self.process = process
            if self.cancel_requested and process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)

    def _watch(self, process, epochs_dir=None, epochs=0):
        self._set_process(process)
        while process.poll() is None:
            time.sleep(.5)
            scan = subprocess.run(["ps", "-axo", "pgid=,rss="], capture_output=True, text=True)
            rss = 0
            if scan.returncode == 0:
                for line in scan.stdout.splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[0] == str(process.pid):
                        rss += int(parts[1]) / 1024
            with self.lock:
                self.job["peak_rss_mb"] = max(self.job["peak_rss_mb"], round(rss, 1))
                if epochs_dir:
                    files = list(epochs_dir.glob("*.fthypt"))
                    if files:
                        with files[0].open() as f:
                            completed = sum(1 for _ in f)
                        self.job["progress"] = min(.85, .85*completed/epochs)
            if rss > 4096 and process.poll() is None:
                with self.lock:
                    self.cancel_requested = True
                    self.job["state"] = "cancelling"
                os.killpg(process.pid, signal.SIGTERM)
        with self.lock:
            self.process = None
        return process.wait()

    def _run(self, job_id, request):
        jobdir = self.root / job_id
        try:
            jobdir.mkdir(mode=0o700)
            with self.lock: self.job["state"] = "optimizing"
            data_dir = Path(self.config["data_dir"]).resolve()
            ftroot = data_dir.parents[2]
            userdir = jobdir / "user_data"
            userdir.mkdir()
            override = jobdir / "override.json"
            override.write_text(json.dumps({"entry_pricing": {"price_side": "other"},
                                            "exit_pricing": {"price_side": "other"},
                                            "pairlists": [{"method": "StaticPairList"}],
                                            "exchange": {"pair_whitelist": [request["pair"]]}, "dry_run": True}))
            from .sma001 import Settings
            defaults = Settings()
            command = [str(ftroot/".venv/bin/freqtrade"), "hyperopt", "--config", str(ftroot/"config.json"),
                       "--config", str(override), "--userdir", str(userdir), "--datadir", str(data_dir),
                       "--strategy-path", str(ROOT/"ft_strategies"), "--strategy", "MiaomiaoSMA001Hyperopt",
                       "--pairs", request["pair"], "--timeframe", "1m", "--timerange",
                       request["start"].replace("-", "")+"-"+request["split"].replace("-", ""),
                       "--stake-amount", str(defaults.initial*defaults.allocation), "--dry-run-wallet", str(defaults.initial),
                       "--fee", str(defaults.fee), "--max-open-trades", "1", "--data-format-ohlcv", "feather",
                       "--spaces", "buy", "--epochs", str(request["epochs"]), "--job-workers", str(request["workers"]),
                       "--hyperopt-loss", OBJECTIVES[request["objective"]], "--min-trades", "1", "--disable-param-export"]
            env = os.environ.copy()
            for name, bounds in request["space"].items():
                key = {"fast": "FAST", "slow": "SLOW", "confirmation": "CONFIRM", "threshold_bps": "THRESHOLD_BPS"}[name]
                env["MIAOMIAO_OPT_"+key] = f"{bounds[0]}:{bounds[1]}"
            env["MIAOMIAO_OPT_START"] = request["start"]
            env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
            log_path = jobdir / "hyperopt.log"
            with os.fdopen(os.open(log_path, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600), "w") as log:
                process = subprocess.Popen(command, cwd=ftroot, env=env, stdin=subprocess.DEVNULL,
                                           stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                code = self._watch(process, epochs_dir=userdir/"hyperopt_results", epochs=request["epochs"])
            if self.cancel_requested:
                with self.lock: self.job["state"] = "cancelled"
                return
            if code:
                raise RuntimeError("Freqtrade Hyperopt 失败，请查看脱敏日志")
            files = list((userdir / "hyperopt_results").glob("*.fthypt"))
            if not files: raise ValueError("Freqtrade 未生成优化结果")
            records, sensitivity = summarize_epochs(max(files, key=lambda p: p.stat().st_mtime))
            if not records: raise ValueError("优化没有有效轮次")
            with self.lock:
                self.job.update(state="validating", progress=.9, ranking=records[:10], sensitivity=sensitivity)
            best = records[0]["params"]
            validation_request = {"strategy": "SMA001", "pair": request["pair"], "start": request["split"],
                                  "end": request["end"], "timeframe": "1m", "sr_parameters": None,
                                  "parameters": {"fast": int(best["fast"]), "slow": int(best["slow"]),
                                                 "confirmation": int(best["confirmation"]),
                                                 "threshold": float(best["threshold_bps"])/10000,
                                                 "initial": defaults.initial, "allocation": defaults.allocation,
                                                 "fee": defaults.fee, "slippage": defaults.slippage}}
            runner = BacktestManager(config=self.config)
            runner.root = jobdir / "backtests"
            runner.root.mkdir(mode=0o700)
            ft_result = runner._freqtrade(job_id, validation_request, process_hook=self._set_process)
            if self.cancel_requested:
                with self.lock: self.job["state"] = "cancelled"
                return
            own_result = self_result(validation_request, self.config["data_dir"], jobdir/"holdout-self.json")
            holdout = {"parameters": validation_request["parameters"],
                       "freqtrade": ft_result["stats"], "self": own_result["stats"],
                       "period": [request["split"], request["end"]]}
            (jobdir/"summary.json").write_text(json.dumps({"request": request, "ranking": records,
                                                             "sensitivity": sensitivity, "holdout": holdout}, default=str))
            with self.lock: self.job.update(state="completed", progress=1, holdout=holdout)
        except Exception as exc:
            with self.lock:
                self.job.update(state="cancelled" if self.cancel_requested else "failed",
                                error=None if self.cancel_requested else f"{type(exc).__name__}: {str(exc)[:160]}")
        finally:
            with self.lock: self.process = None
            self.execution_lock.release()

    def snapshot(self):
        with self.lock: job = dict(self.job) if self.job else None
        if not job: return {"job": None, "objectives": list(OBJECTIVES)}
        log = self.root / job["id"] / "hyperopt.log"
        if log.is_file():
            import re
            lines = log.read_text(errors="replace").splitlines()[-35:]
            job["logs"] = [re.sub(r"https?://\S+", "[url]", re.sub(r"(?i)(key|secret|password|token)(\s*[=:]\s*)\S+", r"\1\2[redacted]", line)) for line in lines]
        return {"job": job, "objectives": list(OBJECTIVES)}
