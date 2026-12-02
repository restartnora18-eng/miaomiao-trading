"""Observe public OKX WebSocket and CCXT streams without trading credentials.

Example: python scripts/okx_ws_diagnostic.py --minutes 120 --proxy "$LOCAL_PROXY_URL"
Events are written only to the Git-ignored .dry_run_jobs directory.
"""

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit

import aiohttp
import ccxt.pro


ROOT = Path(__file__).resolve().parents[1]
URL = "wss://ws.okx.com:443/ws/v5/business"
SUBSCRIBE = {"op": "subscribe", "args": [{"channel": "candle1m", "instId": "BTC-USDT"}]}


class Recorder:
    def __init__(self, path):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.file = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w")
        self.start = time.monotonic()
        self.counts = {}
        self.peak_mb = 0

    def event(self, stream, kind, **fields):
        row = {"utc": datetime.now(timezone.utc).isoformat(),
               "elapsed_s": round(time.monotonic() - self.start, 2),
               "stream": stream, "event": kind, **fields}
        self.file.write(json.dumps(row, separators=(",", ":")) + "\n")
        self.file.flush()
        key = f"{stream}.{kind}"
        self.counts[key] = self.counts.get(key, 0) + 1
        if kind in ("disconnect", "recovered"):
            print(row["utc"], stream, kind, fields, flush=True)

    def close(self):
        self.file.close()


def safe_error(error):
    message = str(error).replace(URL, "<okx-websocket>")
    message = re.sub(r"https?://[^\s'\"]+", "<url>", message)
    return {"type": type(error).__name__, "message": message[:180]}


async def tunnel_probe(proxy, recorder, label):
    parts = urlsplit(proxy)
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(parts.hostname, parts.port), timeout=5)
        writer.write(b"CONNECT ws.okx.com:443 HTTP/1.1\r\nHost: ws.okx.com:443\r\n\r\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=8)
        status = line.decode("ascii", "replace").strip().split(" ")[1:2]
        writer.close()
        await writer.wait_closed()
        recorder.event(label, "new_tunnel_probe", status=status[0] if status else "unknown")
    except Exception as error:
        recorder.event(label, "new_tunnel_probe_error", **safe_error(error))


async def direct_probe(recorder):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12), trust_env=False) as session:
            async with session.ws_connect(URL) as ws:
                recorder.event("direct", "connected")
                await ws.close()
    except Exception as error:
        recorder.event("direct", "disconnect", **safe_error(error))


async def raw_stream(proxy, deadline, recorder):
    attempts = 0
    while time.monotonic() < deadline and attempts < 20:
        attempts += 1
        recorder.event("raw", "connect_attempt", number=attempts)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=15), trust_env=False) as session:
                async with session.ws_connect(URL, proxy=proxy, heartbeat=None) as ws:
                    recorder.event("raw", "connected", number=attempts)
                    if attempts > 1:
                        recorder.event("raw", "recovered", number=attempts)
                    await ws.send_json(SUBSCRIBE)
                    last_candle = None
                    last_ping = time.monotonic()
                    pending_ping = None
                    while time.monotonic() < deadline:
                        if pending_ping and time.monotonic() - pending_ping > 36:
                            raise TimeoutError("text ping-pong keepalive timeout")
                        if time.monotonic() - last_ping >= 18:
                            await ws.send_str("ping")
                            recorder.event("raw", "ping")
                            last_ping = time.monotonic()
                            pending_ping = pending_ping or last_ping
                        try:
                            msg = await ws.receive(timeout=5)
                        except asyncio.TimeoutError:
                            continue
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            if msg.data == "pong":
                                recorder.event("raw", "pong")
                                pending_ping = None
                                continue
                            payload = json.loads(msg.data)
                            if payload.get("event") == "subscribe":
                                recorder.event("raw", "subscribed")
                            elif payload.get("event") == "error":
                                recorder.event("raw", "exchange_error", code=str(payload.get("code", ""))[:20])
                            elif payload.get("data"):
                                candle = payload["data"][-1][0]
                                if candle != last_candle:
                                    recorder.event("raw", "candle", timestamp_ms=candle)
                                    last_candle = candle
                        elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            raise ConnectionError(f"websocket message {msg.type.name}; close_code={ws.close_code}")
            if time.monotonic() >= deadline:
                break
        except Exception as error:
            recorder.event("raw", "disconnect", **safe_error(error))
            await tunnel_probe(proxy, recorder, "raw")
            if time.monotonic() < deadline:
                await asyncio.sleep(5)
    if attempts >= 20 and time.monotonic() < deadline:
        recorder.event("raw", "retry_limit_reached", limit=20)


async def ccxt_stream(proxy, deadline, recorder):
    attempts = 0
    while time.monotonic() < deadline and attempts < 20:
        attempts += 1
        recorder.event("ccxt", "connect_attempt", number=attempts)
        exchange = ccxt.pro.okx({"enableRateLimit": True, "httpsProxy": proxy,
                                 "wssProxy": proxy, "timeout": 20000})
        connected = False
        last_candle = None
        try:
            while time.monotonic() < deadline:
                candles = await asyncio.wait_for(exchange.watch_ohlcv("BTC/USDT", "1m"), timeout=45)
                if not connected:
                    recorder.event("ccxt", "connected", number=attempts)
                    if attempts > 1:
                        recorder.event("ccxt", "recovered", number=attempts)
                    connected = True
                if candles:
                    candle = candles[-1][0]
                    if candle != last_candle:
                        recorder.event("ccxt", "candle", timestamp_ms=candle)
                        last_candle = candle
        except Exception as error:
            recorder.event("ccxt", "disconnect", **safe_error(error))
            await tunnel_probe(proxy, recorder, "ccxt")
            if time.monotonic() < deadline:
                await asyncio.sleep(5)
        finally:
            await exchange.close()
    if attempts >= 20 and time.monotonic() < deadline:
        recorder.event("ccxt", "retry_limit_reached", limit=20)


async def resource_stream(deadline, recorder):
    while time.monotonic() < deadline:
        result = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())],
                                capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip().isdigit():
            mb = round(int(result.stdout.strip()) / 1024, 1)
            recorder.peak_mb = max(recorder.peak_mb, mb)
            recorder.event("process", "memory", rss_mb=mb)
        await asyncio.sleep(min(60, max(0, deadline - time.monotonic())))


async def main(args):
    parts = urlsplit(args.proxy)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost") or not parts.port or parts.username or parts.password:
        raise ValueError("Only an unauthenticated local HTTP proxy is allowed")
    path = ROOT / ".dry_run_jobs" / "diagnostics" / (datetime.now(timezone.utc).strftime("okx-ws-%Y%m%dT%H%M%SZ.jsonl"))
    recorder = Recorder(path)
    deadline = time.monotonic() + args.minutes * 60
    try:
        await direct_probe(recorder)
        await tunnel_probe(args.proxy, recorder, "initial")
        await asyncio.gather(raw_stream(args.proxy, deadline, recorder),
                             ccxt_stream(args.proxy, deadline, recorder),
                             resource_stream(deadline, recorder))
        recorder.event("process", "summary", counts=recorder.counts.copy(), peak_mb=recorder.peak_mb)
        print("report", path, "elapsed_s", round(time.monotonic() - recorder.start),
              "peak_mb", recorder.peak_mb, "counts", recorder.counts, flush=True)
    finally:
        recorder.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=int, default=120)
    parser.add_argument("--proxy", required=True)
    options = parser.parse_args()
    if options.minutes < 1 or options.minutes > 180:
        parser.error("minutes must be between 1 and 180")
    asyncio.run(main(options))
