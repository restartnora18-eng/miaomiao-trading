"""Read-only Freqtrade connection and local OHLCV inventory."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import base64
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


TIMEFRAMES = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}


@dataclass(frozen=True)
class MarketId:
    exchange: str
    market: str
    pair: str
    timeframe: str
    source: str

    def __post_init__(self):
        if self.market not in ("spot", "futures") or self.timeframe not in TIMEFRAMES:
            raise ValueError("Unsupported market or timeframe")
        if not self.exchange or not self.pair or not self.source:
            raise ValueError("Incomplete market identity")


def settings():
    """Environment overrides an optional ignored local JSON file."""
    path = os.environ.get("MIAOMIAO_FREQTRADE_CONFIG") or str(Path(__file__).resolve().parents[1] / "freqtrade.local.json")
    local = json.loads(Path(path).read_text()) if Path(path).is_file() else {}
    return {
        "url": os.environ.get("MIAOMIAO_FREQTRADE_URL", local.get("url", "http://127.0.0.1:8088")),
        "username": os.environ.get("MIAOMIAO_FREQTRADE_USERNAME", local.get("username", "")),
        "password": os.environ.get("MIAOMIAO_FREQTRADE_PASSWORD", local.get("password", "")),
        "data_dir": os.environ.get("MIAOMIAO_FREQTRADE_DATA_DIR", local.get("data_dir", "")),
        "exchange": os.environ.get("MIAOMIAO_FREQTRADE_EXCHANGE", local.get("exchange", "okx")),
        "market": os.environ.get("MIAOMIAO_FREQTRADE_MARKET", local.get("market", "spot")),
    }


class FreqtradeClient:
    def __init__(self, config=None, opener=urlopen):
        self.config = config or settings()
        self.opener = opener
        parts = urlsplit(self.config["url"])
        if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost") or parts.username or parts.password or parts.path not in ("", "/"):
            raise ValueError("Freqtrade URL must be local HTTP")

    def get(self, path, authenticated=False):
        headers = {}
        if authenticated:
            user, password = self.config["username"], self.config["password"]
            if not user or not password:
                return {"ok": False, "status": "credentials_missing"}
            token = base64.b64encode(f"{user}:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        req = Request(self.config["url"].rstrip("/") + path, headers=headers)
        try:
            with self.opener(req, timeout=3) as response:
                response.read(4096)
                return {"ok": True, "status": "connected"}
        except HTTPError as exc:
            return {"ok": False, "status": "unauthorized" if exc.code in (401, 403) else "http_error", "http_status": exc.code}
        except (URLError, TimeoutError, OSError):
            return {"ok": False, "status": "unreachable"}

    def status(self):
        health = self.get("/api/v1/ping")
        auth = self.get("/api/v1/show_config", authenticated=True) if health["ok"] else {"ok": False, "status": "not_checked"}
        return {"health": health, "authentication": auth}


def coverage(config=None):
    """Scan configured Feather candles without writing or invoking Freqtrade."""
    config = config or settings()
    root = Path(config["data_dir"]).expanduser()
    exchange = config["exchange"]
    market = config["market"]
    if not config["data_dir"] or not root.is_dir():
        return {"status": "data_directory_missing", "items": []}
    import pandas as pd
    items = []
    for file in sorted(root.glob("*.feather")):
        stem = file.stem
        if "-" not in stem:
            continue
        symbol, timeframe = stem.rsplit("-", 1)
        if timeframe not in TIMEFRAMES or "_" not in symbol:
            continue
        pair = symbol.replace("_", "/", 1)
        identity = MarketId(exchange, market, pair, timeframe, exchange)
        try:
            frame = pd.read_feather(file, columns=["date"])
            dates = pd.to_datetime(frame["date"], utc=True).sort_values()
            delta = dates.diff().dt.total_seconds().dropna()
            items.append({**asdict(identity), "rows": len(dates),
                          "first_utc": dates.iloc[0].isoformat() if len(dates) else None,
                          "last_utc": dates.iloc[-1].isoformat() if len(dates) else None,
                          "missing_candles": int(((delta / TIMEFRAMES[timeframe]).round().clip(lower=1) - 1).sum()),
                          "duplicates": int(dates.duplicated().sum()),
                          "misaligned_intervals": int((delta % TIMEFRAMES[timeframe] != 0).sum())})
        except (OSError, KeyError, ValueError, IndexError) as exc:
            items.append({**asdict(identity), "error": type(exc).__name__})
    return {"status": "ok", "items": items, "as_of_utc": datetime.now(timezone.utc).isoformat()}
