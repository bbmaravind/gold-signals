# Gold Signals

A small personal Telegram bot that posts **GOLD (XAUUSD) buy / sell signals**, Monday to Friday, to every phone that
joined it. It runs by itself on GitHub Actions with online prices (Twelve Data), or on your PC with MetaTrader 5.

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

## Run it on GitHub (no PC needed) - recommended

GitHub runs the bot every 5 minutes on its own servers. Gold prices come from **Twelve Data** (online), so MT5 and
your PC can be off.

1. **Telegram bot**: in Telegram open **@BotFather** → `/newbot` → copy the token.
2. **Twelve Data key**: sign up free at twelvedata.com → copy your API key (free plan: 800 calls a day; the bot uses
   about 300 on a weekday).
3. **Push this folder to GitHub** (see "Push to GitHub" below).
4. On github.com open the repo → **Settings → Secrets and variables → Actions → New repository secret** and add:
   `TELEGRAM_BOT_TOKEN`, `TWELVEDATA_API_KEY`, `ACCESS_CODE` (any code you choose).
5. **Actions** tab → *gold-signals* → **Run workflow** once to start it. After that it runs by itself.
6. On each phone: open your bot in Telegram and send `/start YOURCODE`. Telegram bots cannot message a phone number -
   each phone joins once this way. `/status` (answered at the next run, within ~5 min), `/stop` to leave.

Good to know:
- **Public or private repo.** Public repos get unlimited free Actions minutes (every 5 minutes works). Private repos get
  2,000 free minutes a month - then switch the schedule in `.github/workflows/signals.yml` to every 30 minutes (the
  line is there). Your tokens stay secret either way (they live in GitHub Secrets, not in the code).
- **Delays.** GitHub can start a scheduled run late. A late signal says so and shows the price now - check it before
  entering. SMC limit orders stay valid for hours, so they are barely affected.
- **Memory.** Candles, joined phones and sent signals are kept in GitHub's Actions cache. If it is ever lost, phones
  simply send `/start CODE` again (or put chat ids in the `TELEGRAM_CHAT_IDS` secret so they never need to).
- **Prices.** Twelve Data's gold price is close to XM's but not identical, and has no volume or spread. Tested on the
  2022-2026 XM data without volume and with a fixed $0.32 spread: TREND +0.08R per trade, SMC +0.10R - the same edge.
- GitHub stops scheduled workflows after 60 days without a commit to the repo - push any small change to keep it alive.
- Run it in one place only (GitHub **or** your PC), or both would answer the same Telegram messages.

## Run it on your PC instead (with MT5)

1. Install Python 3.10+ and the MetaTrader 5 terminal (XM), log in and keep it running.
2. Copy `.env.example` to `.env`, set `DATA_SOURCE=mt5`, `TELEGRAM_BOT_TOKEN` and `ACCESS_CODE`.
3. Double-click **run.bat** (first run creates `.venv` and installs the packages).
## Tests

```
.venv\Scripts\python -m pytest -q
```

## Push to GitHub

Create an empty repository named `gold-signals` on github.com (no README, no .gitignore), then in this folder:

```
git remote add origin https://github.com/bbmaravind/gold-signals.git
git push -u origin main
```
