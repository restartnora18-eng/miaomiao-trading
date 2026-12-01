"""Single-flight Freqtrade history downloads; no trading commands."""
from datetime import date, datetime, timezone
from pathlib import Path
import os
import re
import subprocess
import threading
import uuid

from .freqtrade_adapter import TIMEFRAMES, coverage, settings

PAIRS = {"BTC/USDT", "ETH/USDT", "XRP/USDT", "LTC/USDT"}


def external_download_running():
    try:
        result = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True, timeout=3, check=True)
        return any("freqtrade" in line and "download-data" in line and "ps -axo" not in line
                   for line in result.stdout.splitlines())
    except (OSError, subprocess.SubprocessError):
        # Unknown state must never start a competing download.
        return True


def validate_request(value):
    pair = value.get("pair")
    timeframe = value.get("timeframe")
    if pair not in PAIRS or timeframe not in TIMEFRAMES:
        raise ValueError("仅支持当前 OKX 现货交易对和周期")
    try:
        start, end = date.fromisoformat(value["start"]), date.fromisoformat(value["end"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("日期必须为 YYYY-MM-DD") from None
    if not start < end <= datetime.now(timezone.utc).date():
        raise ValueError("UTC 起止日期无效；截止日为不含当日")
    if (end - start).days > 366:
        raise ValueError("单次最多下载 366 天")
    mode = value.get("mode", "append")
    if mode not in ("append", "prepend"):
        raise ValueError("无效的补充模式")
    return {"pair": pair, "timeframe": timeframe, "start": start.isoformat(), "end": end.isoformat(), "mode": mode}


class DownloadManager:
    def __init__(self, config=None, runner=subprocess.Popen, busy=external_download_running):
        self.config = config or settings()
        self.runner = runner
        self.busy = busy
        self.lock = threading.Lock()
        self.job = None
        self.log_dir = Path(__file__).resolve().parents[1] / ".freqtrade_jobs"

    def _command(self, request):
        data_dir = Path(self.config["data_dir"]).resolve()
        root = data_dir.parents[2]
        executable = root / ".venv/bin/freqtrade"
        config = root / "config.json"
        if self.config["exchange"] != "okx" or self.config["market"] != "spot" or not executable.is_file() or not config.is_file() or not data_dir.is_dir():
            raise ValueError("Freqtrade 本地 OKX 现货配置或目录不可用")
        command = [str(executable), "download-data", "--config", str(config), "--datadir", str(data_dir),
                "--pairs", request["pair"], "--timeframes", request["timeframe"],
                "--timerange", request["start"].replace("-", "") + "-" + request["end"].replace("-", ""),
                "--data-format-ohlcv", "feather"]
        if request["mode"] == "prepend":
            command.append("--prepend")
        return command, root

    def start(self, value):
        request = validate_request(value)
        with self.lock:
            if self.job and self.job["state"] in ("starting", "running"):
                raise RuntimeError("已有喵喵下载任务正在运行")
            if self.busy():
                raise RuntimeError("检测到 Freqtrade 外部下载任务，暂不启动")
            command, root = self._command(request)
            self.log_dir.mkdir(mode=0o700, exist_ok=True)
            job_id = uuid.uuid4().hex
            log_path = self.log_dir / (job_id + ".log")
            self.job = {"id": job_id, "state": "starting", "request": request,
                        "started_utc": datetime.now(timezone.utc).isoformat(), "exit_code": None,
                        "progress": "等待下载进程输出", "error": None, "log_path": str(log_path)}
            thread = threading.Thread(target=self._run, args=(command, root, log_path), daemon=True)
            thread.start()
        return self.snapshot()

    def _run(self, command, root, log_path):
        try:
            with os.fdopen(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as log:
                process = self.runner(command, cwd=root, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
                with self.lock:
                    self.job["state"] = "running"
                    self.job["pid"] = process.pid
                code = process.wait()
            with self.lock:
                self.job["exit_code"] = code
                self.job["state"] = "completed" if code == 0 else "failed"
                self.job["error"] = None if code == 0 else "下载命令失败，请查看脱敏日志"
                self.job["finished_utc"] = datetime.now(timezone.utc).isoformat()
        except (OSError, subprocess.SubprocessError):
            with self.lock:
                self.job["state"] = "failed"
                self.job["error"] = "无法启动或等待下载进程"

    def snapshot(self):
        with self.lock:
            job = dict(self.job) if self.job else None
        if not job:
            return {"job": None, "external_busy": self.busy()}
        path = Path(job.pop("log_path"))
        lines = path.read_text(errors="replace").splitlines()[-60:] if path.is_file() else []
        # Never expose credentials or potentially sensitive URLs in subprocess logs.
        lines = [re.sub(r"(?i)(key|secret|password|token)(\s*[=:]\s*)\S+", r"\1\2[redacted]", line) for line in lines]
        lines = [re.sub(r"https?://\S+", "[url]", line) for line in lines]
        job["logs"] = lines
        job["progress"] = next((line[-200:] for line in reversed(lines) if "%" in line or "download" in line.lower()), job["progress"])
        if job["state"] == "completed":
            item = next((x for x in coverage(self.config)["items"] if x["pair"] == job["request"]["pair"] and x["timeframe"] == job["request"]["timeframe"]), None)
            job["coverage"] = item
        return {"job": job, "external_busy": self.busy() if job["state"] not in ("starting", "running") else False}
