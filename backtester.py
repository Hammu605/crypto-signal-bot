"""Historical backtester that ranks strategies by win rate and profit factor."""

from dataclasses import asdict, dataclass
from typing import Dict, List, Optional
from data_fetcher import Candle
from strategies import IndicatorContext, STRATEGIES, evaluate_strategy


@dataclass
class BacktestResult:
    """Performance metrics for one strategy on one symbol/timeframe."""

    symbol: str
    timeframe: str
    strategy: str
    total_trades: int
    wins: int
    losses: int
    win_rate: float
    profit_factor: float
    net_return_pct: float
    max_drawdown_pct: float

    def to_dict(self) -> dict:
        return asdict(self)


def backtest_strategy(
    symbol: str,
    timeframe: str,
    strategy_name: str,
    candles: List[Candle],
    ctx: IndicatorContext,
    sl_mult: float = 1.5,
    tp_mult: float = 2.5,
    fee_rate: float = 0.001,
) -> BacktestResult:
    """Simulate trades on historical candles using conservative SL-first checking."""
    equity = 1.0
    peak_equity = 1.0
    max_dd = 0.0

    wins = 0
    losses = 0
    gross_profit = 0.0
    gross_loss = 0.0

    position: Optional[dict] = None

    # Use closed candles (exclude last potentially unclosed candle in backtest)
    limit = len(candles) - 1
    for i in range(1, limit):
        candle = candles[i]

        if position is not None:
            side = position["side"]
            entry = position["entry"]
            sl = position["sl"]
            tp = position["tp"]

            exit_price: Optional[float] = None
            if side == "BUY":
                # Conservative: check SL before TP if both touched in same candle
                if candle.low <= sl:
                    exit_price = sl
                elif candle.high >= tp:
                    exit_price = tp
            else:
                if candle.high >= sl:
                    exit_price = sl
                elif candle.low <= tp:
                    exit_price = tp

            if exit_price is not None:
                raw_ret = (
                    (exit_price - entry) / entry
                    if side == "BUY"
                    else (entry - exit_price) / entry
                )
                net_ret = raw_ret - (2.0 * fee_rate)
                equity *= 1.0 + net_ret
                peak_equity = max(peak_equity, equity)
                dd = (peak_equity - equity) / peak_equity
                max_dd = max(max_dd, dd)

                if net_ret > 0:
                    wins += 1
                    gross_profit += net_ret
                else:
                    losses += 1
                    gross_loss += abs(net_ret)
                position = None
                continue

            # Move SL to breakeven (+fees) once trade reaches 50% of the way to TP
            if side == "BUY":
                mid_tp = entry + 0.5 * (tp - entry)
                be_sl = entry * (1.0 + 2.5 * fee_rate)
                if candle.high >= mid_tp and sl < be_sl:
                    position["sl"] = be_sl
            else:
                mid_tp = entry - 0.5 * (entry - tp)
                be_sl = entry * (1.0 - 2.5 * fee_rate)
                if candle.low <= mid_tp and sl > be_sl:
                    position["sl"] = be_sl

        if position is None:
            sig = evaluate_strategy(strategy_name, ctx, i)
            if sig.action in ("BUY", "SELL") and sig.atr_val and sig.atr_val > 0:
                entry = candle.close
                if sig.action == "BUY":
                    sl = entry - sl_mult * sig.atr_val
                    tp = entry + tp_mult * sig.atr_val
                else:
                    sl = entry + sl_mult * sig.atr_val
                    tp = entry - tp_mult * sig.atr_val
                position = {"side": sig.action, "entry": entry, "sl": sl, "tp": tp}

    total_trades = wins + losses
    win_rate = (wins / total_trades * 100.0) if total_trades > 0 else 0.0
    if gross_loss > 0:
        profit_factor = gross_profit / gross_loss
    elif gross_profit > 0:
        profit_factor = 99.99
    else:
        profit_factor = 0.0

    return BacktestResult(
        symbol=symbol,
        timeframe=timeframe,
        strategy=strategy_name,
        total_trades=total_trades,
        wins=wins,
        losses=losses,
        win_rate=round(win_rate, 2),
        profit_factor=round(profit_factor, 2),
        net_return_pct=round((equity - 1.0) * 100.0, 2),
        max_drawdown_pct=round(max_dd * 100.0, 2),
    )


def rank_strategies(
    symbol: str,
    timeframe: str,
    candles: List[Candle],
    min_trades: int = 15,
    sl_mult: float = 2.0,
    tp_mult: float = 3.2,
    fee_rate: float = 0.001,
) -> List[BacktestResult]:
    """Run all strategies and rank by statistical validity, profitability, and win rate."""
    ctx = IndicatorContext(candles)
    results = [
        backtest_strategy(
            symbol=symbol,
            timeframe=timeframe,
            strategy_name=name,
            candles=candles,
            ctx=ctx,
            sl_mult=sl_mult,
            tp_mult=tp_mult,
            fee_rate=fee_rate,
        )
        for name in STRATEGIES
    ]

    results.sort(
        key=lambda r: (
            1 if r.total_trades >= min_trades else 0,
            1 if (r.profit_factor >= 1.2 and r.net_return_pct > 0) else 0,
            r.profit_factor,
            r.win_rate,
            r.net_return_pct,
        ),
        reverse=True,
    )
    return results
