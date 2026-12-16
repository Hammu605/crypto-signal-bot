"""CLI and automation runner for the Crypto Signal Bot."""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Dict, Optional

import aiohttp
from tabulate import tabulate

from backtester import BacktestResult, rank_strategies
from config import BEST_STRATEGIES_PATH, BotConfig, STATE_PATH, load_config
from data_fetcher import currency_prefix, fetch_candles, fetch_live_price, format_symbol_label
from paper_trader import (
    check_open_trade_exit,
    format_paper_close_message,
    format_paper_status_message,
    load_paper_state,
    open_paper_trade,
    save_paper_state,
    summarize_paper_performance,
)
from strategies import IndicatorContext, evaluate_strategy
from telegram_bot import format_price_summary_message, format_signal_message, send_telegram_message


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _save_json(path: Path, data: dict) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)


async def run_backtest_all(cfg: BotConfig) -> Dict[str, dict]:
    """Backtest all strategies for every configured symbol and timeframe."""
    best_map: Dict[str, dict] = {}
    table_rows = []

    async with aiohttp.ClientSession() as session:
        for symbol in cfg.symbols:
            for tf in cfg.timeframes:
                key = f"{symbol}_{tf}"
                try:
                    candles = await fetch_candles(session, symbol, tf, cfg.history_limit)
                except Exception as exc:
                    print(f"[ERROR] {key}: {exc}")
                    continue

                ranked = rank_strategies(
                    symbol=symbol,
                    timeframe=tf,
                    candles=candles,
                    min_trades=cfg.min_trades_for_ranking,
                    sl_mult=cfg.atr_sl_multiplier,
                    tp_mult=cfg.atr_tp_multiplier,
                    fee_rate=cfg.fee_rate,
                )
                winner: BacktestResult = ranked[0]
                best_map[key] = winner.to_dict()

                for idx, res in enumerate(ranked):
                    tag = "★ BEST" if idx == 0 else ""
                    table_rows.append(
                        [
                            res.symbol,
                            res.timeframe,
                            res.strategy,
                            res.total_trades,
                            f"{res.win_rate:.1f}%",
                            f"{res.profit_factor:.2f}",
                            f"{res.net_return_pct:+.2f}%",
                            f"{res.max_drawdown_pct:.2f}%",
                            tag,
                        ]
                    )

    if table_rows:
        headers = [
            "Symbol",
            "TF",
            "Strategy",
            "Trades",
            "Win Rate",
            "Profit Factor",
            "Net Return",
            "Max DD",
            "Pick",
        ]
        print("\n=== BACKTEST RESULTS (RANKED BY WIN RATE) ===")
        print(tabulate(table_rows, headers=headers, tablefmt="github"))
        _save_json(
            BEST_STRATEGIES_PATH,
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "best": best_map,
            },
        )
        print(f"\nSaved best strategies to {BEST_STRATEGIES_PATH.name}")
    else:
        print("No backtest results generated.")

    return best_map


def _is_backtest_stale(best_data: dict, refresh_hours: int) -> bool:
    updated_str = best_data.get("updated_at")
    if not updated_str:
        return True
    try:
        updated_dt = datetime.fromisoformat(updated_str)
        if updated_dt.tzinfo is None:
            updated_dt = updated_dt.replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - updated_dt
        return age >= timedelta(hours=refresh_hours)
    except ValueError:
        return True


async def scan_once(cfg: BotConfig, send_alerts: bool = True) -> None:
    """Scan latest closed candles using the highest win-rate strategy per pair."""
    best_data = _load_json(BEST_STRATEGIES_PATH)
    best_map = best_data.get("best", {})
    missing = any(f"{s}_{tf}" not in best_map for s in cfg.symbols for tf in cfg.timeframes)
    if not best_map or missing or _is_backtest_stale(best_data, cfg.backtest_refresh_hours):
        print("Running backtest to update best strategies...")
        best_map = await run_backtest_all(cfg)

    state = _load_json(STATE_PATH)
    paper_state = load_paper_state()
    scan_rows = []

    async with aiohttp.ClientSession() as session:
        for symbol in cfg.symbols:
            for tf in cfg.timeframes:
                key = f"{symbol}_{tf}"
                meta: Optional[dict] = best_map.get(key)
                if not meta:
                    continue

                try:
                    candles = await fetch_candles(session, symbol, tf, 260)
                except Exception as exc:
                    print(f"[ERROR] {key}: {exc}")
                    continue

                if len(candles) < 210:
                    print(f"[WARN] {key}: insufficient candles ({len(candles)})")
                    continue

                # Evaluate the latest CLOSED candle (len - 2)
                closed_idx = len(candles) - 2
                closed_candle = candles[closed_idx]

                # 1) Check if an open paper trade hit TP, SL, or trailed to breakeven
                prev_sl = (paper_state.get("open_trades", {}).get(key) or {}).get("stop_loss")
                closed_paper = check_open_trade_exit(
                    paper_state, key, closed_candle, fee_rate=cfg.fee_rate
                )
                new_sl = (paper_state.get("open_trades", {}).get(key) or {}).get("stop_loss")
                if closed_paper is not None:
                    save_paper_state(paper_state)
                    summary = summarize_paper_performance(paper_state)
                    print(
                        f"[PAPER CLOSED] {key} {closed_paper['outcome']} "
                        f"({closed_paper['pnl_pct']:+.2f}%)"
                    )
                    if send_alerts and cfg.has_telegram_credentials():
                        try:
                            await send_telegram_message(
                                session,
                                cfg.telegram_bot_token,
                                cfg.telegram_chat_id,
                                format_paper_close_message(closed_paper, summary),
                            )
                        except Exception as exc:
                            print(f"[TELEGRAM ERROR] paper close {key}: {exc}")
                elif new_sl != prev_sl:
                    save_paper_state(paper_state)
                    print(f"[PAPER BE] {key} SL moved to breakeven ({new_sl:.4f})")

                ctx = IndicatorContext(candles)
                sig = evaluate_strategy(meta["strategy"], ctx, closed_idx)

                price = closed_candle.close
                atr_val = sig.atr_val or (price * 0.02)
                if sig.action == "BUY":
                    sl = price - cfg.atr_sl_multiplier * atr_val
                    tp = price + cfg.atr_tp_multiplier * atr_val
                elif sig.action == "SELL":
                    sl = price + cfg.atr_sl_multiplier * atr_val
                    tp = price - cfg.atr_tp_multiplier * atr_val
                else:
                    sl = 0.0
                    tp = 0.0

                cur = currency_prefix(symbol)
                scan_rows.append(
                    [
                        format_symbol_label(symbol),
                        tf,
                        meta["strategy"],
                        f"{meta['win_rate']:.1f}%",
                        f"{cur}{price:,.4f}" if price < 100 else f"{cur}{price:,.2f}",
                        f"{sig.rsi_val:.1f}" if sig.rsi_val is not None else "-",
                        sig.action,
                    ]
                )

                if sig.action in ("BUY", "SELL"):
                    if (
                        meta["total_trades"] < cfg.min_trades_for_ranking
                        or meta["win_rate"] < cfg.min_win_rate_to_alert
                        or meta["profit_factor"] < cfg.min_profit_factor_to_alert
                    ):
                        print(
                            f"[SKIP] {key} {sig.action} filtered out "
                            f"(Win Rate {meta['win_rate']:.1f}% < {cfg.min_win_rate_to_alert:.1f}% "
                            f"or PF {meta['profit_factor']:.2f} < {cfg.min_profit_factor_to_alert:.2f})"
                        )
                        continue

                    last_sent = state.get(key)
                    if last_sent == closed_candle.open_time_ms:
                        print(f"[INFO] {key} {sig.action} already alerted for this candle.")
                        continue

                    opened = open_paper_trade(
                        state=paper_state,
                        key=key,
                        symbol=symbol,
                        timeframe=tf,
                        side=sig.action,
                        strategy=meta["strategy"],
                        entry_price=price,
                        stop_loss=sl,
                        take_profit=tp,
                        candle_time_ms=closed_candle.open_time_ms,
                    )
                    if opened is not None:
                        save_paper_state(paper_state)

                    print(f"\n[SIGNAL] {key}: {sig.action} @ {price} | {sig.reason}")
                    if send_alerts and cfg.has_telegram_credentials():
                        msg = format_signal_message(
                            symbol=symbol,
                            timeframe=tf,
                            action=sig.action,
                            price=price,
                            stop_loss=sl,
                            take_profit=tp,
                            strategy=meta["strategy"],
                            win_rate=meta["win_rate"],
                            profit_factor=meta["profit_factor"],
                            total_trades=meta["total_trades"],
                            reason=sig.reason,
                            candle_time_ms=closed_candle.open_time_ms,
                        )
                        try:
                            await send_telegram_message(
                                session, cfg.telegram_bot_token, cfg.telegram_chat_id, msg
                            )
                            state[key] = closed_candle.open_time_ms
                            _save_json(STATE_PATH, state)
                            print(f"[TELEGRAM] Sent {sig.action} alert for {key}")
                        except Exception as exc:
                            print(f"[TELEGRAM ERROR] {key}: {exc}")
                    elif send_alerts:
                        print("[WARN] Telegram not configured in config.json; skipping alert.")

    if scan_rows:
        print("\n=== LIVE MARKET SCAN ===")
        print(
            tabulate(
                scan_rows,
                headers=["Symbol", "TF", "Strategy", "Win Rate", "Close", "RSI", "Signal"],
                tablefmt="github",
            )
        )

    if send_alerts:
        await maybe_send_scheduled_digest(cfg)


async def watch_loop(cfg: BotConfig) -> None:
    """Continuously scan on interval and refresh backtests every 24 hours."""
    last_backtest_ts = 0.0
    print(f"Starting watch mode (interval={cfg.check_interval_seconds}s)...")
    while True:
        now = asyncio.get_running_loop().time()
        if last_backtest_ts == 0.0 or (now - last_backtest_ts) >= 86400:
            await run_backtest_all(cfg)
            last_backtest_ts = now
        await scan_once(cfg, send_alerts=True)
        print(f"\nSleeping {cfg.check_interval_seconds}s until next scan...")
        await asyncio.sleep(cfg.check_interval_seconds)


async def send_price_summary(cfg: BotConfig, title: str) -> None:
    """Fetch live prices, RSI mood, and paper wallet summary and send to Telegram."""
    items = []
    paper_summary = summarize_paper_performance(load_paper_state())
    async with aiohttp.ClientSession() as session:
        for symbol in cfg.symbols:
            try:
                price, chg_pct = await fetch_live_price(session, symbol)
                mood = "RSI -"
                try:
                    candles = await fetch_candles(session, symbol, "4h", 60)
                    if len(candles) >= 20:
                        ctx = IndicatorContext(candles)
                        r = ctx.rsi14[-2] if len(candles) >= 2 else ctx.rsi14[-1]
                        if r is not None:
                            if r <= 35:
                                mood = f"RSI {r:.0f} (Oversold 🔥)"
                            elif r >= 68:
                                mood = f"RSI {r:.0f} (Overbought ⚠️)"
                            elif r >= 55:
                                mood = f"RSI {r:.0f} (Bullish)"
                            else:
                                mood = f"RSI {r:.0f} (Neutral)"
                except Exception:
                    pass

                items.append((symbol, price, chg_pct, mood))
                cur = currency_prefix(symbol)
                print(
                    f"{format_symbol_label(symbol)}: {cur}{price:,.2f} ({chg_pct:+.2f}%) | {mood}"
                )
            except Exception as exc:
                print(f"[ERROR] live price {symbol}: {exc}")

        if not items:
            print("No live prices fetched.")
            return

        if cfg.has_telegram_credentials():
            msg = format_price_summary_message(items, paper_summary=paper_summary, title=title)
            ok = await send_telegram_message(
                session, cfg.telegram_bot_token, cfg.telegram_chat_id, msg
            )
            print("Price summary sent to Telegram!" if ok else "Failed to send price summary.")
        else:
            print("[WARN] Telegram not configured; skipping Telegram send.")


_IST = timezone(timedelta(hours=5, minutes=30))
_DIGEST_SLOTS = (
    ("morning", 8 * 60, 12 * 60 + 30, "🌅 Morning Market Update (IST)"),
    ("afternoon", 13 * 60 + 30, 17 * 60 + 30, "☀️ Afternoon Market Update (IST)"),
    ("night", 19 * 60 + 30, 23 * 60 + 55, "🌙 Night Market Update (IST)"),
)


async def maybe_send_scheduled_digest(cfg: BotConfig) -> None:
    """Send 3x daily IST digest once per time window even if cron is delayed."""
    now_ist = datetime.now(_IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    minutes_now = now_ist.hour * 60 + now_ist.minute

    state = _load_json(STATE_PATH)
    digest_state = state.setdefault("daily_digest", {})

    for slot_name, start_min, end_min, title in _DIGEST_SLOTS:
        if start_min <= minutes_now <= end_min:
            if digest_state.get(slot_name) == today_str:
                return
            await send_price_summary(cfg, title=title)
            digest_state[slot_name] = today_str
            _save_json(STATE_PATH, state)
            return


async def show_paper_status(cfg: BotConfig) -> None:
    """Print and send current paper trading portfolio status to Telegram."""
    paper_state = load_paper_state()
    msg = format_paper_status_message(paper_state)
    print(msg.replace("<b>", "").replace("</b>", "").replace("<code>", "").replace("</code>", ""))
    if cfg.has_telegram_credentials():
        async with aiohttp.ClientSession() as session:
            await send_telegram_message(
                session, cfg.telegram_bot_token, cfg.telegram_chat_id, msg
            )
            print("Paper trading status sent to Telegram!")


async def test_telegram(cfg: BotConfig) -> None:
    """Send a test message to verify Telegram bot credentials."""
    if not cfg.has_telegram_credentials():
        print("Error: Please set telegram_bot_token and telegram_chat_id in config.json first.")
        return
    async with aiohttp.ClientSession() as session:
        ok = await send_telegram_message(
            session,
            cfg.telegram_bot_token,
            cfg.telegram_chat_id,
            "✅ <b>Crypto Signal Bot</b> is connected and ready to send Buy/Sell alerts!",
        )
        print("Telegram test message sent successfully!" if ok else "Telegram test failed.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Crypto Swing Signal Bot with Auto-Backtesting")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--backtest",
        action="store_true",
        help="Backtest all strategies and save the highest win-rate strategy per coin/timeframe",
    )
    group.add_argument(
        "--scan",
        action="store_true",
        help="Run a one-time scan on the latest closed candles and send Telegram alerts",
    )
    group.add_argument(
        "--watch",
        action="store_true",
        help="Run continuously in the background, scanning every check_interval_seconds",
    )
    group.add_argument(
        "--price-summary",
        action="store_true",
        help="Fetch current live prices (including NIFTY 50) and send summary to Telegram",
    )
    group.add_argument(
        "--paper-status",
        action="store_true",
        help="Show and send current paper trading portfolio status to Telegram",
    )
    group.add_argument(
        "--test-telegram",
        action="store_true",
        help="Send a test message to verify Telegram bot configuration",
    )
    parser.add_argument(
        "--title",
        default="📊 Live Market Price Update",
        help="Custom title for --price-summary Telegram message",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    if args.backtest:
        asyncio.run(run_backtest_all(cfg))
    elif args.scan:
        asyncio.run(scan_once(cfg, send_alerts=True))
    elif args.watch:
        asyncio.run(watch_loop(cfg))
    elif args.price_summary:
        asyncio.run(send_price_summary(cfg, title=args.title))
    elif args.paper_status:
        asyncio.run(show_paper_status(cfg))
    elif args.test_telegram:
        asyncio.run(test_telegram(cfg))


if __name__ == "__main__":
    main()
