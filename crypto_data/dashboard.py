"""Local, read-only-market dashboard for the existing data layer."""
import argparse
import json
from threading import Lock

import pandas as pd
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from .sma_backtest import run as run_sma001
from .cb_backtest import run as run_cb001
from .layer import ASSETS, STEPS, validate
from .research import ResearchStore, collect
from .freqtrade_adapter import FreqtradeClient, coverage
from .freqtrade_download import DownloadManager
from .strategy_manager import BacktestManager
from .hyperopt_manager import HyperoptManager
from .dry_run_manager import DryRunManager

WEB_ASSETS = Path(__file__).with_name("web")
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"),
          "/research.js": ("research.js", "text/javascript"),
          "/backtest.js": ("backtest.js", "text/javascript"),
          "/freqtrade.js": ("freqtrade.js", "text/javascript"),
          "/freqtrade-download.js": ("freqtrade-download.js", "text/javascript"),
          "/strategy-manager.js": ("strategy-manager.js", "text/javascript"),
          "/hyperopt.js": ("hyperopt.js", "text/javascript"),
          "/dry-run.js": ("dry-run.js", "text/javascript")}


def handler(store):
    backtest_lock = Lock()
    downloads = DownloadManager()
    strategy_backtests = BacktestManager(execution_lock=backtest_lock)
    hyperopt = HyperoptManager(execution_lock=backtest_lock)
    dry_run = DryRunManager()
    locks = {asset: Lock() for asset in ASSETS}
    class Dashboard(BaseHTTPRequestHandler):
        def reply(self, status, content, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def send_json(self, status, obj):
            self.reply(status, json.dumps(obj, default=str, allow_nan=False).encode(), "application/json")

        def selection(self, params):
            symbol, market, interval = (params.get(key, [default])[0] for key, default in
                                        (("symbol", "BTCUSDT"), ("market", "spot"), ("interval", "1h")))
            validate(symbol, market)
            if interval not in STEPS:
                raise ValueError("无效的 K 线周期")
            return symbol, market, interval

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/api/freqtrade/download":
                self.send_json(200, downloads.snapshot())
                return
            if url.path == "/api/strategies":
                self.send_json(200, strategy_backtests.snapshot())
                return
            if url.path == "/api/dry-run":
                self.send_json(200, dry_run.snapshot())
                return
            if url.path == "/api/hyperopt":
                self.send_json(200, hyperopt.snapshot())
                return
            if url.path == "/api/strategies/history":
                try:
                    self.send_json(200, strategy_backtests.history_result(parse_qs(url.query).get("id", [""])[0]))
                except ValueError as exc:
                    self.send_json(404, {"error": str(exc)})
                return
            if url.path == "/api/freqtrade/status":
                try:
                    self.send_json(200, {"connection": FreqtradeClient().status(), "coverage": coverage()})
                except (ValueError, OSError, json.JSONDecodeError):
                    self.send_json(500, {"error": "Freqtrade 本地配置无效"})
                return
            if url.path in STATIC:
                name, mime = STATIC[url.path]
                self.reply(200, (WEB_ASSETS / name).read_bytes(), mime)
                return
            if url.path in ("/api/catalog", "/api/series"):
                params = parse_qs(url.query)
                asset = params.get("asset", ["BTC"])[0]
                try:
                    if url.path == "/api/catalog":
                        result = store.catalog(asset)
                    else:
                        result = store.read_series(
                            asset, params.get("feed", ["ticker"])[0],
                            params.get("start", [None])[0], params.get("end", [None])[0],
                            int(params.get("limit", ["240"])[0]),
                        )
                    self.send_json(200, result)
                except ValueError as exc:
                    self.send_json(400, {"error": str(exc)})
                return
            if url.path != "/api/market":
                self.send_error(404)
                return
            try:
                symbol, market, interval = self.selection(parse_qs(url.query))
                bars = store.read(symbol, market, "bars", interval).tail(240)
                frames = {"bars": bars, "quote": store.read(symbol, market, "quote").tail(1)}
                if market == "perp":
                    for kind in ("mark", "open_interest", "funding"):
                        frames[kind] = store.read(symbol, market, kind).tail(1)
                self.send_json(200, {key: json.loads(frame.to_json(orient="records", date_format="iso"))
                                     for key, frame in frames.items()})
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})

        def do_POST(self):
            url = urlsplit(self.path)
            if url.path not in ("/api/refresh", "/api/research-refresh", "/api/backtest", "/api/cb001", "/api/freqtrade/download", "/api/strategies/backtest", "/api/hyperopt", "/api/hyperopt/cancel", "/api/dry-run", "/api/dry-run/stop"):
                self.send_error(404)
                return
            # A browser on a foreign origin cannot trigger local ingestion.
            origin = self.headers.get("Origin")
            if origin and origin != f"http://{self.headers.get('Host')}":
                self.send_json(403, {"error": "请求必须来自本地页面"})
                return
            if url.path in ("/api/dry-run", "/api/dry-run/stop"):
                try:
                    if url.path.endswith("/stop"):
                        self.send_json(200, dry_run.stop())
                    else:
                        size = int(self.headers.get("Content-Length", "0"))
                        if size < 1 or size > 4096:
                            raise ValueError("无效模拟交易请求")
                        self.send_json(202, dry_run.start(json.loads(self.rfile.read(size))))
                except (ValueError, json.JSONDecodeError) as exc:
                    self.send_json(400, {"error": str(exc)})
                except RuntimeError as exc:
                    self.send_json(409, {"error": str(exc)})
                return
            if url.path in ("/api/hyperopt", "/api/hyperopt/cancel"):
                try:
                    if url.path.endswith("/cancel"):
                        self.send_json(200, hyperopt.cancel())
                    else:
                        size = int(self.headers.get("Content-Length", "0"))
                        if size < 1 or size > 4096: raise ValueError("无效优化请求")
                        self.send_json(202, hyperopt.start(json.loads(self.rfile.read(size))))
                except ValueError as exc:
                    self.send_json(400, {"error": str(exc)})
                except RuntimeError as exc:
                    self.send_json(409, {"error": str(exc)})
                return
            if url.path == "/api/freqtrade/download":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if size < 1 or size > 4096:
                        raise ValueError("无效的下载请求")
                    request = json.loads(self.rfile.read(size))
                    self.send_json(202, downloads.start(request))
                except (ValueError, json.JSONDecodeError) as exc:
                    self.send_json(400, {"error": str(exc)})
                except RuntimeError as exc:
                    self.send_json(409, {"error": str(exc)})
                return
            if url.path == "/api/strategies/backtest":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if size < 1 or size > 4096: raise ValueError("无效的回测请求")
                    self.send_json(202, strategy_backtests.start(json.loads(self.rfile.read(size))))
                except ValueError as exc:
                    self.send_json(400, {"error": str(exc)})
                except RuntimeError as exc:
                    self.send_json(409, {"error": str(exc)})
                return
            if url.path in ("/api/backtest", "/api/cb001"):
                if not backtest_lock.acquire(blocking=False):
                    self.send_json(409, {"error": "已有回测正在运行"})
                    return
                try:
                    args = parse_qs(url.query)
                    runner = run_cb001 if url.path == "/api/cb001" else run_sma001
                    result = runner(store, {key: values[0] for key,values in args.items()})
                    self.send_json(200, result)
                except ValueError as exc:
                    self.send_json(400, {"error": str(exc)})
                except HTTPError as exc:
                    self.send_json(502, {"error": f"Binance 返回 HTTP {exc.code}，无法补齐回测行情。"})
                except (URLError, TimeoutError):
                    self.send_json(502, {"error": "连接 Binance 失败，无法补齐回测行情。"})
                finally:
                    backtest_lock.release()
                return
            if url.path == "/api/research-refresh":
                asset = parse_qs(url.query).get("asset", ["BTC"])[0]
                if asset not in locks:
                    self.send_json(400, {"error": "仅支持 BTC、ETH、XRP 和 LTC"})
                    return
                lock = locks[asset]
                if not lock.acquire(blocking=False):
                    self.send_json(409, {"error": "该标的正在更新"})
                    return
                try:
                    self.send_json(200, collect(store, asset))
                finally:
                    lock.release()
                return
            try:
                symbol, market, interval = self.selection(parse_qs(url.query))
                step = pd.Timedelta(milliseconds=STEPS[interval])
                end = pd.Timestamp.now(tz="UTC").floor(step)
                report = store.sync(symbol, market, end - 120 * step, end, interval)
                store.snapshot(symbol, market)
                if market == "perp":
                    store.snapshot(symbol, market, "mark")
                    store.snapshot(symbol, market, "open_interest")
                    store.sync(symbol, market, end - pd.Timedelta(days=3), end, kind="funding")
                self.send_json(200, report)
            except HTTPError as exc:
                self.send_json(502, {"error": f"Binance 返回 HTTP {exc.code}。页面会保留本地已有数据。"})
            except (URLError, TimeoutError):
                self.send_json(502, {"error": "连接 Binance 失败。请检查网络后重试。"})
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})

    return Dashboard


def main():
    parser = argparse.ArgumentParser(description="Local crypto market dashboard")
    parser.add_argument("--dir", default="data")
    parser.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler(ResearchStore(args.dir))) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
