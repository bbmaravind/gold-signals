# Gold Signals

A small personal Telegram bot that posts **GOLD (XAUUSD) buy / sell signals**, Monday to Friday, to every phone that
joined it. It runs by itself on GitHub Actions with online prices (Twelve Data), or on your PC with MetaTrader 5.

## What it sends

The VWAP brain (the same rules as the Algo_Trade app) watches gold every minute and sends step-by-step instructions:

| Message | Meaning |
|---|---|
| 🟢 / 🔴 **BUY / SELL NOW** | enter at market, with the stop loss (never more than $4 away = $4 risk at 0.01 lot). No fixed target. |
| 🛡️ **MOVE STOP** | the trade has been far in profit: move the stop to the given price - it can no longer lose |
| ✅ / ❌ **CLOSE NOW** | the brain's signal ended (or 22:00 server time): close at market |
| ❌ **STOP HIT** | the stop closed the trade (your broker does it on its own) |
| ⏱️ **HOLD** | every 10 minutes while a trade is open |
| ⚪ **WAIT** | every 30 minutes while there is no trade, with the reason (quiet market, no signal) |
| ⚡ **BUSY MARKET STARTS** | gold moved 2x its normal for that time in the last 30 min: bigger moves likely for the next 30 min - 2 h (**no direction**) |
| 💤 **BUSY MARKET ENDED** | movement back to normal (below 1.2x for 10 minutes), with how long it lasted and how far gold went |

- **VWAP brain:** the 5-minute session VWAP steady signal; enters when it turns BUY/SELL in a busy market (5-min range
  at least 8x the spread). No value-area or volume filter (more signals). Exits when the signal ends.
- Stop 1.5x the 5-min range, max $4; profit lock (stop to +$8 once +$20 at the $4-risk size); no new trades from 21:00
  server time; waits 10 minutes after a losing trade.
- **Busy-market alerts** (`busy.py`, on by default; `BUSY_ALERTS=0` turns them off): measured on 5 years of XM gold, when the
  last 30 minutes moved 2-3x the normal for that time, the next hour was busy 71% of the time (3x or more: 94%; normally 13%).
  About 0.7 alerts a day, typically lasting ~2 hours, with gold ~$11 away from the start at some point (2026: ~$27). No
  alerts start before 03:00 server time (the daily reopen spike). They say nothing about up or down.
- Brain v2 was removed on 22 Dec 2026 (an open Brain v2 trade gets one CLOSE NOW message).

**Backtest Jan 2022 - Dec 2026 on this bot's own data** (Twelve Data-like: no tick volume, $0.32 spread), each trade
risking $4: about **2.6 trades a day** (5.8 a day in the last 12 months), **about 1 trade in 5 wins** (losers about $4,
winners often $20-50+), **+$1,092 over 5 years**, worst drop **$719**, **37 of 60 months up**. By year: 2022 +$75,
2023 -$13, 2024 +$357, 2025 +$1, 2026 +$673. At 0.01 lot every trade risks the stop distance (up to $4), so a small
account can be wiped out by a long losing streak - use a demo account. Backtests are not a promise. Not financial advice.

## Run it on GitHub (no PC needed) - recommended

cron-job.org starts the bot on GitHub every 2 minutes (GitHub's own schedule ran only every few hours). Gold prices come from **Twelve Data** (online), so MT5 and
your PC can be off.

1. **Telegram bot**: in Telegram open **@BotFather** → `/newbot` → copy the token.
2. **Twelve Data key**: sign up free at twelvedata.com → copy your API key. The free plan allows 800 calls a day; the
   bot uses one call per run (about 720 a day at every 2 minutes). The free plan is for personal use only - a paid
   service needs one of Twelve Data's business plans.
3. **Push this folder to GitHub** (see "Push to GitHub" below).
4. On github.com open the repo → **Settings → Secrets and variables → Actions → New repository secret** and add:
   `TELEGRAM_BOT_TOKEN`, `TWELVEDATA_API_KEY`, `ACCESS_CODE` (any code you choose).
5. **Start it every 2 minutes from cron-job.org** (GitHub's own schedule ran only every few hours): a fine-grained
   GitHub token with *Actions: Read and write* on this repo only, and a cron-job.org job every 2 minutes:
   `POST https://api.github.com/repos/<you>/gold-signals/actions/workflows/signals.yml/dispatches`, headers
   `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`,
   body `{"ref":"main"}` - the answer must be 204.
6. On each phone: open your bot in Telegram and send `/start YOURCODE`. Telegram bots cannot message a phone number -
   each phone joins once this way. `/status` (answered at the next run, within ~2 min), `/stop` to leave.

Good to know:
- **Public repo** (unlimited free Actions minutes). A run every 2 minutes is far beyond a private repo's 2,000 free
  minutes a month. Tokens stay secret either way (GitHub Secrets). GitHub Actions is meant for software projects - a
  paid service should run on its own small server.
- **Delays.** Runs can start late. An instruction always shows the price at that moment - check it before acting.
- **Memory.** Candles, joined phones and open trades are kept in GitHub's Actions cache. If it is ever lost, phones
  simply send `/start CODE` again (or put chat ids in the `TELEGRAM_CHAT_IDS` secret so they never need to).
- **Prices.** Twelve Data's gold price is close to XM's but not identical and has no tick volume; the brains were
  tested on exactly that (see above).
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
