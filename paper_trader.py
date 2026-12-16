"""Virtual paper trading engine tracking open/closed trades in USD and INR."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from data_fetcher import Candle, currency_prefix, format_symbol_label, is_yahoo_symbol


PAPER_STATE_PATH = Path(__file__).resolve().parent / "paper_trades.json"


@dataclass
class PaperTrade:
    """Single virtual position."""

    key: str
    symbol: str
    timeframe: str
    side: str
    strategy: str
    entry_price: float
    stop_loss: float
    take_profit: float
    position_size: float
    opened_at_ms: int
    currency: str  # "USD" or "INR"


def _default_state() -> dict:
    return {
        "balances": {"USD": 10000.0, "INR": 100000.0},
        "initial_balances": {"USD": 10000.0, "INR": 100000.0},
        "open_trades": {},
        "closed_trades": [],
    }


def load_paper_state(path: Path = PAPER_STATE_PATH) -> dict:
    """Load paper trading state from disk or initialize defaults."""
    if not path.exists():
        return _default_state()
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    defaults = _default_state()
    for k, v in defaults.items():
        data.setdefault(k, v)
    return data


def save_paper_state(state: dict, path: Path = PAPER_STATE_PATH) -> None:
    """Persist paper trading state to disk."""
    with path.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2)


def _trade_currency(symbol: str) -> str:
    return "INR" if is_yahoo_symbol(symbol) and currency_prefix(symbol) == "₹" else "USD"


def check_open_trade_exit(
    state: dict,
    key: str,
    candle: Candle,
    fee_rate: float = 0.001,
) -> Optional[dict]:
    """Check if an open paper trade hit SL or TP on the latest closed candle."""
    trade_raw = state["open_trades"].get(key)
    if not trade_raw:
        return None

    side = trade_raw["side"]
    entry = trade_raw["entry_price"]
    sl = trade_raw["stop_loss"]
    tp = trade_raw["take_profit"]

    exit_price: Optional[float] = None
    outcome = ""
    if side == "BUY":
        if candle.low <= sl:
            exit_price = sl
            outcome = "SL_HIT"
        elif candle.high >= tp:
            exit_price = tp
            outcome = "TP_HIT"
    else:
        if candle.high >= sl:
            exit_price = sl
            outcome = "SL_HIT"
        elif candle.low <= tp:
            exit_price = tp
            outcome = "TP_HIT"

    if exit_price is None:
        # Trail SL to breakeven (+fees) once price reaches 50% of the way to TP
        if side == "BUY":
            mid_tp = entry + 0.5 * (tp - entry)
            be_sl = entry * (1.0 + 2.5 * fee_rate)
            if candle.high >= mid_tp and sl < be_sl:
                trade_raw["stop_loss"] = be_sl
        else:
            mid_tp = entry - 0.5 * (entry - tp)
            be_sl = entry * (1.0 - 2.5 * fee_rate)
            if candle.low <= mid_tp and sl > be_sl:
                trade_raw["stop_loss"] = be_sl
        return None

    raw_ret = (
        (exit_price - entry) / entry if side == "BUY" else (entry - exit_price) / entry
    )
    net_ret = raw_ret - (2.0 * fee_rate)
    pos_size = trade_raw["position_size"]
    pnl_amount = pos_size * net_ret
    cur_code = trade_raw["currency"]
    state["balances"][cur_code] = round(state["balances"][cur_code] + pnl_amount, 2)

    closed_record = {
        **trade_raw,
        "exit_price": exit_price,
        "outcome": outcome,
        "pnl_pct": round(net_ret * 100.0, 2),
        "pnl_amount": round(pnl_amount, 2),
        "closed_at_ms": candle.open_time_ms,
        "closed_iso": datetime.now(timezone.utc).isoformat(),
    }
    state["closed_trades"].append(closed_record)
    del state["open_trades"][key]
    return closed_record


def open_paper_trade(
    state: dict,
    key: str,
    symbol: str,
    timeframe: str,
    side: str,
    strategy: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    candle_time_ms: int,
    allocation_pct: float = 0.10,
) -> Optional[PaperTrade]:
    """Open a virtual trade if one is not already open for this symbol/timeframe."""
    if key in state["open_trades"]:
        return None

    cur_code = _trade_currency(symbol)
    balance = state["balances"][cur_code]
    if balance <= 0:
        return None

    position_size = round(balance * allocation_pct, 2)
    trade = PaperTrade(
        key=key,
        symbol=symbol,
        timeframe=timeframe,
        side=side,
        strategy=strategy,
        entry_price=entry_price,
        stop_loss=stop_loss,
        take_profit=take_profit,
        position_size=position_size,
        opened_at_ms=candle_time_ms,
        currency=cur_code,
    )
    state["open_trades"][key] = asdict(trade)
    return trade


def summarize_paper_performance(state: dict) -> dict:
    """Return aggregate paper trading statistics."""
    closed: List[dict] = state.get("closed_trades", [])
    wins = sum(1 for t in closed if t.get("pnl_amount", 0) > 0)
    total = len(closed)
    win_rate = (wins / total * 100.0) if total > 0 else 0.0
    return {
        "usd_balance": state["balances"]["USD"],
        "inr_balance": state["balances"]["INR"],
        "open_count": len(state.get("open_trades", {})),
        "closed_count": total,
        "wins": wins,
        "win_rate": round(win_rate, 1),
    }


def format_paper_close_message(closed: dict, summary: dict) -> str:
    """Format an HTML Telegram message when a paper trade hits TP or SL."""
    symbol = closed["symbol"]
    cur = currency_prefix(symbol)
    label = format_symbol_label(symbol)
    is_win = closed["pnl_amount"] > 0
    emoji = "✅" if is_win else "❌"
    tag = "TAKE PROFIT HIT" if closed["outcome"] == "TP_HIT" else "STOP LOSS HIT"
    bal_val = (
        summary["inr_balance"] if closed["currency"] == "INR" else summary["usd_balance"]
    )

    return (
        f"{emoji} <b>PAPER TRADE CLOSED ({tag})</b>\n\n"
        f"<b>Asset:</b> {label} ({closed['timeframe']})\n"
        f"<b>Side:</b> {closed['side']} | <b>Strategy:</b> {closed['strategy']}\n"
        f"<b>Entry:</b> <code>{cur}{closed['entry_price']:,.2f}</code> → "
        f"<b>Exit:</b> <code>{cur}{closed['exit_price']:,.2f}</code>\n"
        f"<b>P&amp;L:</b> <code>{closed['pnl_pct']:+.2f}%</code> ({cur}{closed['pnl_amount']:+,.2f})\n\n"
        f"<b>Virtual Balance ({closed['currency']}):</b> <code>{cur}{bal_val:,.2f}</code>\n"
        f"<b>Paper Win Rate:</b> {summary['win_rate']:.1f}% ({summary['wins']}/{summary['closed_count']} trades)"
    )


def format_paper_status_message(state: dict) -> str:
    """Format an HTML summary of current virtual portfolio and open trades."""
    s = summarize_paper_performance(state)
    lines = [
        "💼 <b>PAPER TRADING PORTFOLIO</b>\n",
        f"<b>Crypto Wallet (USD):</b> <code>${s['usd_balance']:,.2f}</code> (Start: $10,000.00)",
        f"<b>India Wallet (INR):</b> <code>₹{s['inr_balance']:,.2f}</code> (Start: ₹100,000.00)",
        f"<b>Closed Trades:</b> {s['closed_count']} | <b>Win Rate:</b> {s['win_rate']:.1f}%",
        f"<b>Open Positions:</b> {s['open_count']}",
    ]
    for trade in state.get("open_trades", {}).values():
        cur = currency_prefix(trade["symbol"])
        label = format_symbol_label(trade["symbol"])
        lines.append(
            f"• {label} ({trade['timeframe']}) {trade['side']} @ <code>{cur}{trade['entry_price']:,.2f}</code>"
        )
    return "\n".join(lines)
