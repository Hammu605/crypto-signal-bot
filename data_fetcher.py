"""Async OHLCV candle and live price fetcher for Crypto (Binance/Bybit/OKX) and Stocks/Indices (Yahoo Finance)."""

from dataclasses import dataclass
from typing import List, Tuple
import aiohttp


@dataclass
class Candle:
    """Normalized OHLCV candlestick."""

    open_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time_ms: int


_BYBIT_INTERVAL_MAP = {
    "15m": "15",
    "1h": "60",
    "4h": "240",
    "1d": "D",
}

_OKX_BAR_MAP = {
    "15m": "15m",
    "1h": "1H",
    "4h": "4H",
    "1d": "1D",
}

_CRYPTO_QUOTES = ("USDT", "USDC", "BUSD", "BTC", "ETH")


def is_yahoo_symbol(symbol: str) -> bool:
    """Return True if symbol should be fetched from Yahoo Finance (stocks/indices)."""
    upper = symbol.upper()
    if upper.startswith("^") or "." in upper:
        return True
    return not any(upper.endswith(q) and len(upper) > len(q) for q in _CRYPTO_QUOTES)


def format_symbol_label(symbol: str) -> str:
    """Human-friendly display label for a symbol."""
    if symbol.upper() == "^NSEI":
        return "NIFTY 50 (^NSEI)"
    return symbol


def currency_prefix(symbol: str) -> str:
    """Return ₹ for Indian symbols, $ otherwise."""
    upper = symbol.upper()
    if upper == "^NSEI" or upper.endswith(".NS") or upper.endswith(".BO"):
        return "₹"
    return "$"


def _to_okx_inst_id(symbol: str) -> str:
    if "-" in symbol:
        return symbol
    for quote in ("USDT", "USDC", "BTC", "ETH"):
        if symbol.endswith(quote) and len(symbol) > len(quote):
            base = symbol[: -len(quote)]
            return f"{base}-{quote}"
    return symbol


async def _fetch_binance(
    session: aiohttp.ClientSession, symbol: str, timeframe: str, limit: int
) -> List[Candle]:
    url = "https://api.binance.com/api/v3/klines"
    params = {"symbol": symbol, "interval": timeframe, "limit": min(limit, 1000)}
    async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Binance HTTP {resp.status}")
        data = await resp.json()
        return [
            Candle(
                open_time_ms=int(row[0]),
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
                close_time_ms=int(row[6]),
            )
            for row in data
        ]


async def _fetch_bybit(
    session: aiohttp.ClientSession, symbol: str, timeframe: str, limit: int
) -> List[Candle]:
    interval = _BYBIT_INTERVAL_MAP.get(timeframe)
    if not interval:
        raise ValueError(f"Unsupported Bybit timeframe: {timeframe}")
    url = "https://api.bybit.com/v5/market/kline"
    params = {
        "category": "spot",
        "symbol": symbol,
        "interval": interval,
        "limit": min(limit, 1000),
    }
    async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Bybit HTTP {resp.status}")
        payload = await resp.json()
        if payload.get("retCode") != 0:
            raise RuntimeError(f"Bybit error: {payload.get('retMsg')}")
        rows = payload["result"]["list"]
        candles = []
        for row in reversed(rows):
            open_ms = int(row[0])
            candles.append(
                Candle(
                    open_time_ms=open_ms,
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                    close_time_ms=open_ms,
                )
            )
        return candles


async def _fetch_okx(
    session: aiohttp.ClientSession, symbol: str, timeframe: str, limit: int
) -> List[Candle]:
    bar = _OKX_BAR_MAP.get(timeframe)
    if not bar:
        raise ValueError(f"Unsupported OKX timeframe: {timeframe}")
    url = "https://www.okx.com/api/v5/market/candles"
    inst_id = _to_okx_inst_id(symbol)
    collected: List[Candle] = []
    after_ms: str = ""

    while len(collected) < limit:
        batch_limit = min(limit - len(collected), 300)
        params = {"instId": inst_id, "bar": bar, "limit": batch_limit}
        if after_ms:
            params["after"] = after_ms
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                raise RuntimeError(f"OKX HTTP {resp.status}")
            payload = await resp.json()
            if payload.get("code") != "0":
                raise RuntimeError(f"OKX error: {payload.get('msg')}")
            rows = payload.get("data") or []
            if not rows:
                break
            for row in rows:
                open_ms = int(row[0])
                collected.append(
                    Candle(
                        open_time_ms=open_ms,
                        open=float(row[1]),
                        high=float(row[2]),
                        low=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5]),
                        close_time_ms=open_ms,
                    )
                )
            oldest_ms = rows[-1][0]
            if oldest_ms == after_ms or len(rows) < batch_limit:
                break
            after_ms = oldest_ms

    # OKX returns newest-first; reverse and deduplicate by open_time_ms
    seen = set()
    chronological: List[Candle] = []
    for c in reversed(collected):
        if c.open_time_ms not in seen:
            seen.add(c.open_time_ms)
            chronological.append(c)
    return chronological[-limit:]


def _aggregate_to_4h(hourly: List[Candle]) -> List[Candle]:
    """Aggregate 1H candles into 4H candles."""
    if not hourly:
        return []
    grouped: List[Candle] = []
    bucket: List[Candle] = []
    bucket_ms = 4 * 3600 * 1000
    current_slot = hourly[0].open_time_ms // bucket_ms

    for c in hourly:
        slot = c.open_time_ms // bucket_ms
        if slot != current_slot and bucket:
            grouped.append(
                Candle(
                    open_time_ms=bucket[0].open_time_ms,
                    open=bucket[0].open,
                    high=max(x.high for x in bucket),
                    low=min(x.low for x in bucket),
                    close=bucket[-1].close,
                    volume=sum(x.volume for x in bucket),
                    close_time_ms=bucket[-1].close_time_ms,
                )
            )
            bucket = []
            current_slot = slot
        bucket.append(c)

    if bucket:
        grouped.append(
            Candle(
                open_time_ms=bucket[0].open_time_ms,
                open=bucket[0].open,
                high=max(x.high for x in bucket),
                low=min(x.low for x in bucket),
                close=bucket[-1].close,
                volume=sum(x.volume for x in bucket),
                close_time_ms=bucket[-1].close_time_ms,
            )
        )
    return grouped


async def _fetch_yahoo_raw(
    session: aiohttp.ClientSession, symbol: str, interval: str, yrange: str
) -> Tuple[dict, List[Candle]]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    params = {"interval": interval, "range": yrange}
    headers = {"User-Agent": "Mozilla/5.0"}
    async with session.get(
        url, params=params, headers=headers, timeout=aiohttp.ClientTimeout(total=15)
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Yahoo HTTP {resp.status}")
        payload = await resp.json()
        result = payload["chart"]["result"][0]
        meta = result.get("meta", {})
        timestamps = result.get("timestamp", [])
        quote = result["indicators"]["quote"][0]
        opens = quote.get("open", [])
        highs = quote.get("high", [])
        lows = quote.get("low", [])
        closes = quote.get("close", [])
        volumes = quote.get("volume", [])

        candles: List[Candle] = []
        for ts, o, h, l, c, v in zip(timestamps, opens, highs, lows, closes, volumes):
            if None in (o, h, l, c):
                continue
            ms = int(ts) * 1000
            candles.append(
                Candle(
                    open_time_ms=ms,
                    open=float(o),
                    high=float(h),
                    low=float(l),
                    close=float(c),
                    volume=float(v or 0.0),
                    close_time_ms=ms,
                )
            )
        return meta, candles


async def _fetch_yahoo(
    session: aiohttp.ClientSession, symbol: str, timeframe: str, limit: int
) -> List[Candle]:
    if timeframe == "1d":
        _, candles = await _fetch_yahoo_raw(session, symbol, "1d", "2y")
    elif timeframe == "4h":
        _, hourly = await _fetch_yahoo_raw(session, symbol, "1h", "730d")
        candles = _aggregate_to_4h(hourly)
    elif timeframe == "1h":
        _, candles = await _fetch_yahoo_raw(session, symbol, "1h", "60d")
    elif timeframe == "15m":
        _, candles = await _fetch_yahoo_raw(session, symbol, "15m", "10d")
    else:
        raise ValueError(f"Unsupported Yahoo timeframe: {timeframe}")
    return candles[-limit:] if len(candles) > limit else candles


async def fetch_candles(
    session: aiohttp.ClientSession,
    symbol: str,
    timeframe: str,
    limit: int = 500,
) -> List[Candle]:
    """Fetch OHLCV candles from Yahoo Finance (stocks/indices) or Binance/Bybit/OKX (crypto)."""
    if is_yahoo_symbol(symbol):
        candles = await _fetch_yahoo(session, symbol, timeframe, limit)
        if not candles:
            raise RuntimeError(f"No Yahoo Finance candles returned for {symbol}")
        return candles

    errors: List[str] = []
    for name, fn in (
        ("Binance", _fetch_binance),
        ("Bybit", _fetch_bybit),
        ("OKX", _fetch_okx),
    ):
        try:
            candles = await fn(session, symbol, timeframe, limit)
            if candles:
                return candles
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise RuntimeError(f"Failed to fetch {symbol} ({timeframe}): {'; '.join(errors)}")


async def fetch_live_price(
    session: aiohttp.ClientSession, symbol: str
) -> Tuple[float, float]:
    """Return (current_price, 24h_or_prev_change_pct) for a symbol."""
    if is_yahoo_symbol(symbol):
        meta, candles = await _fetch_yahoo_raw(session, symbol, "1d", "5d")
        price = float(meta.get("regularMarketPrice") or candles[-1].close)
        prev_close = float(
            meta.get("chartPreviousClose")
            or meta.get("previousClose")
            or (candles[-2].close if len(candles) >= 2 else price)
        )
        chg_pct = ((price - prev_close) / prev_close * 100.0) if prev_close else 0.0
        return price, chg_pct

    candles = await fetch_candles(session, symbol, "1d", limit=3)
    price = candles[-1].close
    prev = candles[-2].close if len(candles) >= 2 else price
    chg_pct = ((price - prev) / prev * 100.0) if prev else 0.0
    return price, chg_pct
