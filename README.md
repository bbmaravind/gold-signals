# Gold Signals

A small personal Telegram bot that posts **GOLD (XAUUSD) buy / sell signals** from your XM MetaTrader 5 prices,
Monday to Friday. It runs on your Windows PC next to MT5 and messages every phone that joined the bot.

## What it sends

| Signal | When | Order | Stop | Target | Backtest 2022-2026 (XM 1-min data) |
|---|---|---|---|---|---|
| **TREND** | checked every 30 min (:00 / :30) | market, now | 1.5 x the 5-min range | **1:3** | ~2.4 a day, 27% won, +0.06R per trade |
| **SMC** | whenever the setup forms | LIMIT at the fair value gap, valid ~6 h | below/above the sweep | **1:2** | ~3 a week, 37% won, +0.10R per trade |

- **TREND** needs a busy market (the last moves at least 8x the spread) and the 1-hour trend, 15-min trend and
  5-min VWAP all pointing the same way. Not after 21:00 server time (~01:30 IST).
- **SMC** needs the 4-hour trend (structure + EMA50 slope), a 15-min liquidity sweep against it and a fair value gap
  back in the trend direction.
- Every signal is followed: you get a message when a limit order fills, hits the target, hits the stop, closes after
  24 h, or expires. Every 30 minutes without a new trade you get a one-line market status. A day summary follows the
  last status of the day.

**Read this:** about 2 of every 3 signals lose. The edge comes from winners being 2-3x the losers, and it was small
(2023 was a losing year for TREND). Risk the same small amount on every signal. Backtests are not a promise.
Personal use only - not financial advice.

## Setup (once)

1. **Create the bot**: in Telegram open **@BotFather** → `/newbot` → pick a name → copy the token.
2. **Install** Python 3.10+ and the MetaTrader 5 terminal (XM), log in and keep it running.
3. Copy `.env.example` to `.env` and fill in `TELEGRAM_BOT_TOKEN` and an `ACCESS_CODE` of your choice.
   Never put the token in code or commit it.
4. Double-click **run.bat** (first run creates `.venv` and installs the packages).
5. On each phone: open your bot in Telegram (search its username) and send `/start YOURCODE`.
   Telegram bots cannot message a phone number - each phone joins once this way.
   Commands: `/status` (market now), `/stop` (leave).

Keep the PC on and MT5 open while you want signals. Joined chats and sent signals are kept in `data/`.

## Tests

```
.venv\Scripts\python -m pytest -q
```

## Push to GitHub

Create an **empty private** repository on github.com (no README), then in this folder:

```
git remote add origin https://github.com/<you>/gold-signals.git
git push -u origin main
```

GitHub only stores the code - it cannot run this bot, because it needs the MT5 terminal on Windows.
