# Crypto Swing Signal Bot (Auto-Backtesting + Telegram Alerts)

An automated Python crypto signal bot for **4H** and **1D** swing trading. It backtests 5 technical indicator strategies on historical candle data, automatically selects the strategy with the **highest historical win rate** per coin/timeframe, and sends **BUY / SELL** alerts (with Entry, Stop Loss, and Take Profit) to your Telegram.

## Strategies Included
1. **EMA_RSI_Pullback**: Trend following (`Price > EMA200`, `EMA20 > EMA50`) + RSI pullback bounce.
2. **Supertrend_RSI**: Supertrend direction flip + RSI confirmation filter.
3. **MACD_EMA200**: MACD histogram crossover aligned with the 200-EMA trend.
4. **Bollinger_RSI_Reversion**: Bollinger Band outer-band rejection/bounce + RSI overbought/oversold.
5. **Triple_Trend_ADX**: EMA20/50 + MACD + ADX (>20) trend strength alignment.

## Setup

1. **Create a Telegram Bot**:
   - Open `@BotFather` in Telegram, send `/newbot`, and copy your **Bot Token**.
   - Start a chat with your new bot, then get your **Chat ID** from `@userinfobot` (or `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates`).

2. **Configure `config.json`**:
   ```bash
   cp config.example.json config.json
   ```
   Edit `config.json` and fill in `telegram_bot_token` and `telegram_chat_id`. (Alternatively, export `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` environment variables.)

## Usage

- **Test Telegram connection**:
  ```bash
  python3 main.py --test-telegram
  ```

- **Run Backtest (ranks all strategies by Win Rate and saves the best)**:
  ```bash
  python3 main.py --backtest
  ```

- **Run a one-time market scan**:
  ```bash
  python3 main.py --scan
  ```

- **Start continuous automation (checks every 15 min by default, re-backtests every 24h)**:
  ```bash
  python3 main.py --watch
  ```

> **Disclaimer:** Historical backtest win rates do not guarantee future performance. Always use proper position sizing and risk management.
