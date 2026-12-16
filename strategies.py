"""Trading strategies returning BUY, SELL, or HOLD signals per candle."""

from dataclasses import dataclass
from typing import Dict, List, Optional
from data_fetcher import Candle
from indicators import adx, atr, bollinger_bands, ema, macd, rsi, sma, supertrend


@dataclass
class SignalOutput:
    """Signal generated on a specific candle index."""

    action: str  # "BUY", "SELL", or "HOLD"
    reason: str
    rsi_val: Optional[float] = None
    atr_val: Optional[float] = None


class IndicatorContext:
    """Precomputed indicators for a candle series so all strategies share work."""

    def __init__(self, candles: List[Candle]) -> None:
        self.candles = candles
        self.closes = [c.close for c in candles]
        self.opens = [c.open for c in candles]
        self.highs = [c.high for c in candles]
        self.lows = [c.low for c in candles]
        self.volumes = [c.volume for c in candles]

        self.ema20 = ema(self.closes, 20)
        self.ema50 = ema(self.closes, 50)
        self.ema200 = ema(self.closes, 200)
        self.rsi14 = rsi(self.closes, 14)
        self.macd_line, self.macd_sig, self.macd_hist = macd(self.closes, 12, 26, 9)
        self.bb_upper, self.bb_mid, self.bb_lower = bollinger_bands(self.closes, 20, 2.0)
        self.atr14 = atr(self.highs, self.lows, self.closes, 14)
        self.st_line, self.st_dir = supertrend(self.highs, self.lows, self.closes, 10, 3.0)
        self.adx14 = adx(self.highs, self.lows, self.closes, 14)
        self.vol_sma20 = sma(self.volumes, 20)


def _has_volume_confirm(ctx: IndicatorContext, i: int, mult: float = 0.85) -> bool:
    """Require reasonable volume when volume data is available (skip for zero-volume index feeds)."""
    v_sma = ctx.vol_sma20[i]
    v_now = ctx.volumes[i]
    if v_sma is None or v_sma <= 0 or v_now <= 0:
        return True
    return v_now >= mult * v_sma


def _ema_rsi_pullback(ctx: IndicatorContext, i: int) -> SignalOutput:
    if i < 1:
        return SignalOutput("HOLD", "")
    e20, e50, e200 = ctx.ema20[i], ctx.ema50[i], ctx.ema200[i]
    r_now, r_prev = ctx.rsi14[i], ctx.rsi14[i - 1]
    a_val = ctx.atr14[i]
    adx_val = ctx.adx14[i]
    price, open_p = ctx.closes[i], ctx.opens[i]

    if None in (e20, e50, e200, r_now, r_prev, a_val, adx_val):
        return SignalOutput("HOLD", "", r_now, a_val)

    if adx_val < 18 or not _has_volume_confirm(ctx, i):
        return SignalOutput("HOLD", "", r_now, a_val)

    if price > e200 and e20 > e50 and r_prev < 45 <= r_now < 65 and price > open_p:
        return SignalOutput(
            "BUY",
            f"Uptrend pullback (ADX {adx_val:.1f}, Price>EMA200) + RSI bounce ({r_now:.1f})",
            r_now,
            a_val,
        )
    if price < e200 and e20 < e50 and r_prev > 55 >= r_now > 35 and price < open_p:
        return SignalOutput(
            "SELL",
            f"Downtrend pullback (ADX {adx_val:.1f}, Price<EMA200) + RSI drop ({r_now:.1f})",
            r_now,
            a_val,
        )
    return SignalOutput("HOLD", "", r_now, a_val)


def _supertrend_rsi(ctx: IndicatorContext, i: int) -> SignalOutput:
    if i < 1:
        return SignalOutput("HOLD", "")
    d_now, d_prev = ctx.st_dir[i], ctx.st_dir[i - 1]
    r_now = ctx.rsi14[i]
    a_val = ctx.atr14[i]
    adx_val = ctx.adx14[i]
    e200 = ctx.ema200[i]
    price = ctx.closes[i]

    if None in (d_now, d_prev, r_now, a_val, adx_val, e200):
        return SignalOutput("HOLD", "", r_now, a_val)

    if adx_val < 20 or not _has_volume_confirm(ctx, i):
        return SignalOutput("HOLD", "", r_now, a_val)

    if d_prev == -1 and d_now == 1 and price > e200 and 48 <= r_now <= 70:
        return SignalOutput(
            "BUY",
            f"Supertrend bullish above EMA200 (ADX {adx_val:.1f}, RSI {r_now:.1f})",
            r_now,
            a_val,
        )
    if d_prev == 1 and d_now == -1 and price < e200 and 30 <= r_now <= 52:
        return SignalOutput(
            "SELL",
            f"Supertrend bearish below EMA200 (ADX {adx_val:.1f}, RSI {r_now:.1f})",
            r_now,
            a_val,
        )
    return SignalOutput("HOLD", "", r_now, a_val)


def _macd_ema200(ctx: IndicatorContext, i: int) -> SignalOutput:
    if i < 1:
        return SignalOutput("HOLD", "")
    e200 = ctx.ema200[i]
    h_now, h_prev = ctx.macd_hist[i], ctx.macd_hist[i - 1]
    r_now = ctx.rsi14[i]
    a_val = ctx.atr14[i]
    adx_val = ctx.adx14[i]
    price = ctx.closes[i]

    if None in (e200, h_now, h_prev, r_now, a_val, adx_val):
        return SignalOutput("HOLD", "", r_now, a_val)

    if adx_val < 20 or not _has_volume_confirm(ctx, i, mult=0.9):
        return SignalOutput("HOLD", "", r_now, a_val)

    if price > e200 and h_prev <= 0 < h_now and 45 <= r_now <= 68:
        return SignalOutput(
            "BUY",
            f"MACD bullish crossover above EMA200 (ADX {adx_val:.1f}, RSI {r_now:.1f})",
            r_now,
            a_val,
        )
    if price < e200 and h_prev >= 0 > h_now and 32 <= r_now <= 55:
        return SignalOutput(
            "SELL",
            f"MACD bearish crossover below EMA200 (ADX {adx_val:.1f}, RSI {r_now:.1f})",
            r_now,
            a_val,
        )
    return SignalOutput("HOLD", "", r_now, a_val)


def _bollinger_rsi_reversion(ctx: IndicatorContext, i: int) -> SignalOutput:
    if i < 1:
        return SignalOutput("HOLD", "")
    up_now, up_prev = ctx.bb_upper[i], ctx.bb_upper[i - 1]
    lo_now, lo_prev = ctx.bb_lower[i], ctx.bb_lower[i - 1]
    r_now = ctx.rsi14[i]
    a_val = ctx.atr14[i]
    adx_val = ctx.adx14[i]
    c_now, c_prev = ctx.closes[i], ctx.closes[i - 1]
    open_p = ctx.opens[i]

    if None in (up_now, up_prev, lo_now, lo_prev, r_now, a_val, adx_val):
        return SignalOutput("HOLD", "", r_now, a_val)

    # Mean reversion only works in non-trending / range-bound markets (ADX < 28)
    if adx_val >= 28:
        return SignalOutput("HOLD", "", r_now, a_val)

    if c_prev <= lo_prev and c_now > lo_now and c_now > open_p and r_now < 38:
        return SignalOutput(
            "BUY",
            f"Bollinger lower-band bounce in range (ADX {adx_val:.1f}, RSI {r_now:.1f})",
            r_now,
            a_val,
        )
    if c_prev >= up_prev and c_now < up_now and c_now < open_p and r_now > 62:
        return SignalOutput(
            "SELL",
            f"Bollinger upper-band rejection in range (ADX {adx_val:.1f}, RSI {r_now:.1f})",
            r_now,
            a_val,
        )
    return SignalOutput("HOLD", "", r_now, a_val)


def _triple_trend_adx(ctx: IndicatorContext, i: int) -> SignalOutput:
    if i < 1:
        return SignalOutput("HOLD", "")
    e20, e50, e200 = ctx.ema20[i], ctx.ema50[i], ctx.ema200[i]
    e20_p, e50_p = ctx.ema20[i - 1], ctx.ema50[i - 1]
    m_now, s_now = ctx.macd_line[i], ctx.macd_sig[i]
    m_prev, s_prev = ctx.macd_line[i - 1], ctx.macd_sig[i - 1]
    adx_val = ctx.adx14[i]
    r_now = ctx.rsi14[i]
    a_val = ctx.atr14[i]
    price = ctx.closes[i]

    if None in (e20, e50, e200, e20_p, e50_p, m_now, s_now, m_prev, s_prev, adx_val, r_now, a_val):
        return SignalOutput("HOLD", "", r_now, a_val)

    if not _has_volume_confirm(ctx, i):
        return SignalOutput("HOLD", "", r_now, a_val)

    bull_now = price > e200 and e20 > e50 and m_now > s_now and adx_val > 22 and 45 <= r_now <= 68
    bull_prev = e20_p > e50_p and m_prev > s_prev
    if bull_now and not bull_prev:
        return SignalOutput(
            "BUY",
            f"Triple alignment above EMA200: EMA20>50, MACD bullish, ADX {adx_val:.1f}, RSI {r_now:.1f}",
            r_now,
            a_val,
        )

    bear_now = price < e200 and e20 < e50 and m_now < s_now and adx_val > 22 and 32 <= r_now <= 55
    bear_prev = e20_p < e50_p and m_prev < s_prev
    if bear_now and not bear_prev:
        return SignalOutput(
            "SELL",
            f"Triple alignment below EMA200: EMA20<50, MACD bearish, ADX {adx_val:.1f}, RSI {r_now:.1f}",
            r_now,
            a_val,
        )
    return SignalOutput("HOLD", "", r_now, a_val)


STRATEGIES: Dict[str, callable] = {
    "EMA_RSI_Pullback": _ema_rsi_pullback,
    "Supertrend_RSI": _supertrend_rsi,
    "MACD_EMA200": _macd_ema200,
    "Bollinger_RSI_Reversion": _bollinger_rsi_reversion,
    "Triple_Trend_ADX": _triple_trend_adx,
}


def evaluate_strategy(
    strategy_name: str, ctx: IndicatorContext, index: int
) -> SignalOutput:
    """Run a named strategy at a specific candle index."""
    fn = STRATEGIES[strategy_name]
    return fn(ctx, index)
