"""Pure-Python technical indicators aligned to input candle indices."""

import math
from typing import List, Optional, Tuple


OptSeries = List[Optional[float]]


def sma(values: List[float], period: int) -> OptSeries:
    """Simple Moving Average."""
    out: OptSeries = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    window_sum = sum(values[:period])
    out[period - 1] = window_sum / period
    for i in range(period, len(values)):
        window_sum += values[i] - values[i - period]
        out[i] = window_sum / period
    return out


def ema(values: List[float], period: int) -> OptSeries:
    """Exponential Moving Average seeded with the first SMA."""
    out: OptSeries = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2.0 / (period + 1)
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1.0 - k)
        out[i] = prev
    return out


def rsi(closes: List[float], period: int = 14) -> OptSeries:
    """Relative Strength Index using Wilder's smoothing."""
    n = len(closes)
    out: OptSeries = [None] * n
    if n <= period:
        return out

    gains = [0.0] * n
    losses = [0.0] * n
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        if diff > 0:
            gains[i] = diff
        else:
            losses[i] = -diff

    avg_gain = sum(gains[1 : period + 1]) / period
    avg_loss = sum(losses[1 : period + 1]) / period

    def _calc_rsi(ag: float, al: float) -> float:
        if al == 0.0:
            return 100.0 if ag > 0 else 50.0
        rs = ag / al
        return 100.0 - (100.0 / (1.0 + rs))

    out[period] = _calc_rsi(avg_gain, avg_loss)
    for i in range(period + 1, n):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        out[i] = _calc_rsi(avg_gain, avg_loss)
    return out


def macd(
    closes: List[float], fast: int = 12, slow: int = 26, signal_period: int = 9
) -> Tuple[OptSeries, OptSeries, OptSeries]:
    """MACD line, Signal line, and Histogram."""
    n = len(closes)
    fast_ema = ema(closes, fast)
    slow_ema = ema(closes, slow)
    macd_line: OptSeries = [None] * n

    valid_macd_values: List[float] = []
    valid_indices: List[int] = []
    for i in range(n):
        f_val = fast_ema[i]
        s_val = slow_ema[i]
        if f_val is not None and s_val is not None:
            val = f_val - s_val
            macd_line[i] = val
            valid_macd_values.append(val)
            valid_indices.append(i)

    signal_line: OptSeries = [None] * n
    hist_line: OptSeries = [None] * n
    sig_raw = ema(valid_macd_values, signal_period)
    for idx, sig_val in zip(valid_indices, sig_raw):
        if sig_val is not None and macd_line[idx] is not None:
            signal_line[idx] = sig_val
            hist_line[idx] = macd_line[idx] - sig_val

    return macd_line, signal_line, hist_line


def bollinger_bands(
    closes: List[float], period: int = 20, std_mult: float = 2.0
) -> Tuple[OptSeries, OptSeries, OptSeries]:
    """Upper, Middle (SMA), and Lower Bollinger Bands."""
    n = len(closes)
    mid = sma(closes, period)
    upper: OptSeries = [None] * n
    lower: OptSeries = [None] * n

    for i in range(period - 1, n):
        m = mid[i]
        if m is None:
            continue
        window = closes[i - period + 1 : i + 1]
        variance = sum((x - m) ** 2 for x in window) / period
        std = math.sqrt(variance)
        upper[i] = m + std_mult * std
        lower[i] = m - std_mult * std

    return upper, mid, lower


def atr(
    highs: List[float], lows: List[float], closes: List[float], period: int = 14
) -> OptSeries:
    """Average True Range using Wilder's smoothing."""
    n = len(closes)
    out: OptSeries = [None] * n
    if n <= period:
        return out

    tr = [0.0] * n
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        tr[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )

    first_atr = sum(tr[1 : period + 1]) / period
    out[period] = first_atr
    prev = first_atr
    for i in range(period + 1, n):
        prev = (prev * (period - 1) + tr[i]) / period
        out[i] = prev
    return out


def supertrend(
    highs: List[float],
    lows: List[float],
    closes: List[float],
    period: int = 10,
    multiplier: float = 3.0,
) -> Tuple[OptSeries, List[Optional[int]]]:
    """Supertrend value and trend direction (+1 bullish, -1 bearish)."""
    n = len(closes)
    atr_vals = atr(highs, lows, closes, period)
    st_line: OptSeries = [None] * n
    direction: List[Optional[int]] = [None] * n

    final_upper = [0.0] * n
    final_lower = [0.0] * n
    started = False

    for i in range(n):
        a = atr_vals[i]
        if a is None:
            continue
        hl2 = (highs[i] + lows[i]) / 2.0
        basic_upper = hl2 + multiplier * a
        basic_lower = hl2 - multiplier * a

        if not started:
            final_upper[i] = basic_upper
            final_lower[i] = basic_lower
            direction[i] = 1 if closes[i] >= hl2 else -1
            st_line[i] = final_lower[i] if direction[i] == 1 else final_upper[i]
            started = True
            continue

        prev_upper = final_upper[i - 1]
        prev_lower = final_lower[i - 1]
        prev_close = closes[i - 1]

        final_upper[i] = (
            basic_upper
            if (basic_upper < prev_upper or prev_close > prev_upper)
            else prev_upper
        )
        final_lower[i] = (
            basic_lower
            if (basic_lower > prev_lower or prev_close < prev_lower)
            else prev_lower
        )

        prev_dir = direction[i - 1] or 1
        if prev_dir == 1:
            if closes[i] < final_lower[i]:
                direction[i] = -1
                st_line[i] = final_upper[i]
            else:
                direction[i] = 1
                st_line[i] = final_lower[i]
        else:
            if closes[i] > final_upper[i]:
                direction[i] = 1
                st_line[i] = final_lower[i]
            else:
                direction[i] = -1
                st_line[i] = final_upper[i]

    return st_line, direction


def adx(
    highs: List[float], lows: List[float], closes: List[float], period: int = 14
) -> OptSeries:
    """Average Directional Index (ADX)."""
    n = len(closes)
    out: OptSeries = [None] * n
    if n < period * 2 + 1:
        return out

    tr = [0.0] * n
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n

    for i in range(1, n):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm[i] = up_move if (up_move > down_move and up_move > 0) else 0.0
        minus_dm[i] = down_move if (down_move > up_move and down_move > 0) else 0.0
        tr[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )

    sm_tr = sum(tr[1 : period + 1])
    sm_plus = sum(plus_dm[1 : period + 1])
    sm_minus = sum(minus_dm[1 : period + 1])

    dx_values: List[Tuple[int, float]] = []
    for i in range(period, n):
        if i > period:
            sm_tr = sm_tr - (sm_tr / period) + tr[i]
            sm_plus = sm_plus - (sm_plus / period) + plus_dm[i]
            sm_minus = sm_minus - (sm_minus / period) + minus_dm[i]
        if sm_tr == 0:
            dx = 0.0
        else:
            pdi = 100.0 * (sm_plus / sm_tr)
            mdi = 100.0 * (sm_minus / sm_tr)
            denom = pdi + mdi
            dx = 100.0 * abs(pdi - mdi) / denom if denom != 0 else 0.0
        dx_values.append((i, dx))

    if len(dx_values) < period:
        return out

    first_adx = sum(val for _, val in dx_values[:period]) / period
    first_idx = dx_values[period - 1][0]
    out[first_idx] = first_adx
    prev_adx = first_adx
    for idx, dx in dx_values[period:]:
        prev_adx = (prev_adx * (period - 1) + dx) / period
        out[idx] = prev_adx

    return out
