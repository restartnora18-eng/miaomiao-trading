"""Single isolated Freqtrade dry-run process. Never loads account credentials."""
import base64
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import threading
import time
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

from .strategy_manager import ROOT
import shutil

PAIRS = {"BTC/USDT", "ETH/USDT", "XRP/USDT", "LTC/USDT"}
STRATEGIES = {"SMA001": "MiaomiaoSMA001", "CB001": "MiaomiaoCB001", "SR001": "MiaomiaoSR001"}
FORBIDDEN = {"key", "secret", "password", "token", "api_key", "api_secret"}


def validate(value):
    if not isinstance(value, dict) or set(value) != {"strategy", "pair", "wallet", "allocation", "stoploss"}:
        raise ValueError("模拟交易参数不完整")
    if value["strategy"] not in STRATEGIES or value["pair"] not in PAIRS:
        raise ValueError("策略或交易对无效")
    try:
        wallet, allocation, stoploss = (float(value[k]) for k in ("wallet", "allocation", "stoploss"))
    except (ValueError, TypeError):
        raise ValueError("资金或风险参数无效") from None
    if not 100 <= wallet <= 100000 or not .01 <= allocation <= .95 or not .01 <= stoploss <= .5:
        raise ValueError("资金、仓位或止损超出安全范围")
    return {"strategy": value["strategy"], "pair": value["pair"], "wallet": wallet,
            "allocation": allocation, "stoploss": stoploss}


def local_proxy_settings(config_path):
    """Import only unauthenticated local proxy URLs from the Freqtrade config."""
    try:
        exchange = json.loads(Path(config_path).read_text()).get("exchange", {})
    except (OSError, ValueError):
        return {}
    result = {}
    for section in ("ccxt_config", "ccxt_async_config"):
        source = exchange.get(section, {})
        if not isinstance(source, dict):
            continue
        selected = {}
        for key in ("httpProxy", "httpsProxy", "aiohttp_proxy"):
            value = source.get(key)
            if not value:
                continue
            parts = urlsplit(value)
            if parts.scheme not in ("http", "socks5") or parts.hostname not in ("127.0.0.1", "localhost") or parts.username or parts.password:
                raise ValueError("代理设置必须为无认证的本机地址")
            selected[key] = value
        if section == "ccxt_async_config" and selected.get("httpsProxy"):
            # CCXT uses a separate proxy setting for secure WebSocket connections.
            selected["wssProxy"] = selected["httpsProxy"]
        if selected:
            result[section] = selected
    return result


def safe_config(config):
    if config.get("dry_run") is not True or config.get("trading_mode") != "spot":
        raise ValueError("仅允许现货 Dry-run")
    if config.get("exchange", {}).get("name") != "okx":
        raise ValueError("仅允许 OKX 公开行情")
    if any(config.get("exchange", {}).get(k) for k in FORBIDDEN):
        raise ValueError("禁止交易账户凭据")
    if config.get("api_server", {}).get("listen_ip_address") != "127.0.0.1":
        raise ValueError("模拟接口仅允许本机访问")


class DryRunManager:
    def __init__(self, root=None, executable=None):
        self.root = Path(root or ROOT / ".dry_run_jobs")
        self.executable = Path(executable or os.environ.get("MIAOMIAO_DRYRUN_FREQTRADE_BIN") or shutil.which("freqtrade") or "")
        self.lock = threading.RLock()
        self.process = None
        self.job = None
        self.state_path = self.root / "latest.json"
        try:
            self.job = json.loads(self.state_path.read_text())
            if self.job["state"] in ("starting", "running", "stopping"):
                self.job["state"] = "running" if self._owned_pid() else "interrupted"
        except (OSError, ValueError, KeyError):
            self.job = None

    def _owned_pid(self):
        if not self.job or not self.job.get("pid") or not self.job.get("id"):
            return False
        result = subprocess.run(["ps", "-p", str(self.job["pid"]), "-o", "command="],
                                capture_output=True, text=True)
        return result.returncode == 0 and str(self.root / self.job["id"] / "config.json") in result.stdout

    def _save(self):
        self.root.mkdir(mode=0o700, exist_ok=True)
        tmp = self.root / "latest.tmp"
        tmp.write_text(json.dumps(self.job))
        tmp.replace(self.state_path)

    def start(self, value):
        request = validate(value)
        with self.lock:
            if (self.process and self.process.poll() is None) or self._owned_pid():
                raise RuntimeError("已有模拟交易任务")
            if not self.executable.is_file():
                raise ValueError("Freqtrade 程序不可用")
            self.root.mkdir(mode=0o700, exist_ok=True)
            jobdir = self.root / secrets.token_hex(16)
            jobdir.mkdir(mode=0o700)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            password = secrets.token_urlsafe(32)
            config = {"dry_run": True, "trading_mode": "spot", "dry_run_wallet": request["wallet"],
                      "stake_currency": "USDT", "stake_amount": request["wallet"] * request["allocation"],
                      "max_open_trades": 1, "timeframe": "1m" if request["strategy"] == "SMA001" else "5m",
                      "exchange": {"name": "okx", "key": "", "secret": "", "pair_whitelist": [request["pair"]], "pair_blacklist": []},
                      "pairlists": [{"method": "StaticPairList"}],
                      "entry_pricing": {"price_side": "other", "use_order_book": False},
                      "exit_pricing": {"price_side": "other", "use_order_book": False},
                      "api_server": {"enabled": True, "listen_ip_address": "127.0.0.1", "listen_port": port,
                                     "username": "local", "password": password, "jwt_secret_key": secrets.token_hex(32),
                                     "ws_token": secrets.token_hex(32)},
                      "db_url": "sqlite:///" + str(jobdir / "trades.sqlite"),
                      "user_data_dir": str(jobdir), "initial_state": "running",
                      "stoploss": -request["stoploss"], "cancel_open_orders_on_exit": True}
            config["exchange"].update(local_proxy_settings(self.executable.parents[2] / "config.json"))
            safe_config(config)
            config_path = jobdir / "config.json"
            with os.fdopen(os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                json.dump(config, f)
            log = open(jobdir / "process.log", "w")
            env = os.environ.copy()
            for k in list(env):
                if any(word in k.lower() for word in ("key", "secret", "password", "token", "proxy")):
                    env.pop(k)
            env.update(MIAOMIAO_EVALUATION_START=time.strftime("%Y-%m-%d", time.gmtime()),
                       MIAOMIAO_SMA_START=time.strftime("%Y-%m-%d", time.gmtime()),
                       PYTHONPATH=str(ROOT))
            command = [str(self.executable), "trade", "--config", str(config_path),
                       "--strategy-path", str(ROOT / "ft_strategies"),
                       "--strategy", STRATEGIES[request["strategy"]]]
            try:
                self.process = subprocess.Popen(command, cwd=jobdir, env=env, stdin=subprocess.DEVNULL,
                                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            finally:
                log.close()
            self.job = {"state": "starting", "request": request, "id": jobdir.name,
                        "pid": self.process.pid, "port": port, "started": time.time()}
            self._password = password
            self._save()
            return self.snapshot()

    def stop(self):
        with self.lock:
            if not self._owned_pid() and (not self.process or self.process.poll() is not None):
                raise ValueError("没有运行中的模拟任务")
            self.job["state"] = "stopping"
            self._save()
            os.killpg(self.job["pid"], signal.SIGTERM)
            if self.process:
                threading.Thread(target=self._wait_stop, daemon=True).start()
            else:
                self.job["state"] = "stopped"
                self._save()
            return self.snapshot()

    def _wait_stop(self):
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait()
        with self.lock:
            self.job["state"] = "stopped"
            self._save()

    def snapshot(self):
        with self.lock:
            if not self.job:
                return {"job": None}
            job = {k: v for k, v in self.job.items() if k not in ("pid", "port")}
            if self.process and self.process.poll() is not None and self.job["state"] not in ("stopped", "stopping"):
                self.job["state"] = job["state"] = "exited"
                self._save()
            job["memory_mb"] = 0
            if self.process and self.process.poll() is None:
                result = subprocess.run(["ps", "-o", "rss=", "-p", str(self.process.pid)], capture_output=True, text=True)
                if result.returncode == 0 and result.stdout.strip().isdigit():
                    job["memory_mb"] = round(int(result.stdout) / 1024)
                if job["memory_mb"] > 2048:
                    os.killpg(self.job["pid"], signal.SIGTERM)
                    self.job["state"] = job["state"] = "stopping"
                    self._save()
                try:
                    auth = base64.b64encode(("local:" + self._password).encode()).decode()
                    def get(path):
                        req = Request(f"http://127.0.0.1:{self.job['port']}/api/v1/{path}", headers={"Authorization": "Basic " + auth})
                        with urlopen(req, timeout=1) as response:
                            return json.load(response)
                    cfg = get("show_config")
                    if cfg.get("dry_run") is not True:
                        os.killpg(self.job["pid"], signal.SIGTERM)
                        job["state"] = "stopping"
                    else:
                        job["state"] = self.job["state"] = "running"
                        job["positions"] = get("status")
                        job["trades"] = get("trades?limit=30")
                        job["profit"] = get("profit")
                        job["balance"] = get("balance")
                except (OSError, ValueError, KeyError):
                    pass
            return {"job": job}
