"""Configuration loader for the Crypto Signal Bot."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import List


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
EXAMPLE_CONFIG_PATH = BASE_DIR / "config.example.json"
STATE_PATH = BASE_DIR / "state.json"
BEST_STRATEGIES_PATH = BASE_DIR / "best_strategies.json"


@dataclass
class BotConfig:
    """Runtime configuration for backtesting and live signal scanning."""

    telegram_bot_token: str
    telegram_chat_id: str
    symbols: List[str]
    timeframes: List[str]
    history_limit: int = 1000
    min_trades_for_ranking: int = 6
    min_win_rate_to_alert: float = 52.0
    min_profit_factor_to_alert: float = 1.25
    atr_sl_multiplier: float = 2.0
    atr_tp_multiplier: float = 3.2
    fee_rate: float = 0.001
    check_interval_seconds: int = 900
    backtest_refresh_hours: int = 168

    def has_telegram_credentials(self) -> bool:
        """Return True when both Telegram token and chat ID are configured."""
        return (
            bool(self.telegram_bot_token)
            and bool(self.telegram_chat_id)
            and not self.telegram_bot_token.startswith("YOUR_")
            and not self.telegram_chat_id.startswith("YOUR_")
        )


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> BotConfig:
    """Load configuration from config.json, falling back to config.example.json and env vars."""
    source_path = config_path if config_path.exists() else EXAMPLE_CONFIG_PATH
    raw = {}
    if source_path.exists():
        with source_path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)

    return BotConfig(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", raw.get("telegram_bot_token", "")),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", raw.get("telegram_chat_id", "")),
        symbols=[s.upper() for s in raw.get("symbols", ["BTCUSDT", "ETHUSDT", "SOLUSDT"])],
        timeframes=raw.get("timeframes", ["4h", "1d"]),
        history_limit=int(raw.get("history_limit", 1000)),
        min_trades_for_ranking=int(raw.get("min_trades_for_ranking", 6)),
        min_win_rate_to_alert=float(raw.get("min_win_rate_to_alert", 52.0)),
        min_profit_factor_to_alert=float(raw.get("min_profit_factor_to_alert", 1.25)),
        atr_sl_multiplier=float(raw.get("atr_sl_multiplier", 2.0)),
        atr_tp_multiplier=float(raw.get("atr_tp_multiplier", 3.2)),
        fee_rate=float(raw.get("fee_rate", 0.001)),
        check_interval_seconds=int(raw.get("check_interval_seconds", 900)),
        backtest_refresh_hours=int(raw.get("backtest_refresh_hours", 168)),
    )
