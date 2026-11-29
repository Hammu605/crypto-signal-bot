"""Telegram Bot API helper for sending formatted trade signal and market price alerts."""

from datetime import datetime, timezone
import html
from typing import List, Tuple
import aiohttp

from data_fetcher import currency_prefix, format_symbol_label


def _fmt_price(price: float) -> str:
    if price >= 1000:
        return f"{price:,.2f}"
    if price >= 1:
        return f"{price:.4f}"
    return f"{price:.6f}"


def format_signal_message(
    symbol: str,
    timeframe: str,
    action: str,
    price: float,
    stop_loss: float,
    take_profit: float,
    strategy: str,
    win_rate: float,
    profit_factor: float,
    total_trades: int,
    reason: str,
    candle_time_ms: int,
) -> str:
    """Build an HTML-formatted Telegram signal alert."""
    emoji = "🟢" if action == "BUY" else "🔴"
    cur = currency_prefix(symbol)
    label = format_symbol_label(symbol)
    dt = datetime.fromtimestamp(candle_time_ms / 1000.0, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )
    risk_pct = abs(price - stop_loss) / price * 100.0
    reward_pct = abs(take_profit - price) / price * 100.0

    return (
        f"{emoji} <b>{action} SIGNAL: {html.escape(label)}</b> ({html.escape(timeframe)})\n\n"
        f"<b>Entry Price:</b> <code>{cur}{_fmt_price(price)}</code>\n"
        f"<b>Stop Loss:</b> <code>{cur}{_fmt_price(stop_loss)}</code> (-{risk_pct:.2f}%)\n"
        f"<b>Take Profit:</b> <code>{cur}{_fmt_price(take_profit)}</code> (+{reward_pct:.2f}%)\n\n"
        f"<b>Best Strategy:</b> {html.escape(strategy)}\n"
        f"<b>Backtest Win Rate:</b> {win_rate:.1f}% ({total_trades} trades, PF {profit_factor:.2f})\n"
        f"<b>Reason:</b> {html.escape(reason)}\n"
        f"<b>Candle Close:</b> {dt}\n\n"
        f"<i>Note: Automated technical signal, not financial advice. Always manage risk.</i>"
    )


def format_price_summary_message(
    items: List[Tuple[str, float, float, str]],
    paper_summary: dict,
    title: str = "📊 Market Update & Key Levels",
) -> str:
    """Build an HTML-formatted live price, RSI mood, and paper-trading summary."""
    lines = [f"<b>{html.escape(title)}</b>\n"]
    for symbol, price, chg_pct, mood in items:
        cur = currency_prefix(symbol)
        label = format_symbol_label(symbol)
        arrow = "🟢" if chg_pct >= 0 else "🔴"
        lines.append(
            f"{arrow} <b>{html.escape(label)}:</b> <code>{cur}{_fmt_price(price)}</code> ({chg_pct:+.2f}%) | {html.escape(mood)}"
        )

    lines.append(
        "\n💼 <b>Paper Wallet:</b> "
        f"<code>${paper_summary['usd_balance']:,.2f}</code> | "
        f"<code>₹{paper_summary['inr_balance']:,.2f}</code> "
        f"(Open: {paper_summary['open_count']}, Win Rate: {paper_summary['win_rate']:.1f}%)"
    )
    lines.append("<i>Signals only fire on 55%+ win-rate setups.</i>")
    return "\n".join(lines)


async def send_telegram_message(
    session: aiohttp.ClientSession,
    bot_token: str,
    chat_id: str,
    text: str,
) -> bool:
    """Send an HTML message via Telegram Bot API."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp:
        if resp.status != 200:
            body = await resp.text()
            raise RuntimeError(f"Telegram API error {resp.status}: {body}")
        data = await resp.json()
        return bool(data.get("ok"))
