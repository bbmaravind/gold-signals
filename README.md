# Gold Signals

A small personal Telegram bot that posts **GOLD (XAUUSD) buy / sell signals**, Monday to Friday, to every phone that
joined it. It runs by itself on GitHub Actions with online prices (Twelve Data), or on your PC with MetaTrader 5.

## What it sends

| Signal | When | Order | Stop | Target | Backtest 2022-2026 |
|---|---|---|---|---|---|
| **TREND** | checked every 10 min | market, now | 1.5 x the 5-min range, **max $6** | **1:3**, stop to entry at +1R | ~3.1 a day |
| **SMC** | when the setup forms | LIMIT at the fair value gap, valid ~6 h | beyond the sweep, **max $6** | **1:2** | ~0.4 a day |

- **TREND** needs a busy market (5-min range at least 8x the spread) and the 4-hour, 1-hour and 15-minute trends and the
  5-minute VWAP all pointing the same way. At most 2 TREND trades open at once. Not after 21:00 server time.
- **SMC** needs the 4-hour trend, a 15-minute liquidity sweep against it and a fair value gap back in the trend direction.
- Together, 2022-2026 (Twelve Data-like prices: no volume, $0.32 spread): **~3.5 signals a day; 20% hit the target,
  28% closed near entry after the stop was moved, 52% lost; never more than $6 lost per 0.01 lot; +0.07R a signal,
  about +$22 a month at 0.01 lot; worst drop -$363; 2023 was a losing year.** Entering 5 minutes late cost about a
  quarter of the profit; waiting for a better price (limit orders) turned it into a loss - enter at market.
- Messages only when there is a trade: the signal, a "move stop" alert at +1R, an update every 10 minutes while a
  trade is open, and how it closed. Nothing while there is no trade - send `/status` for the market now.

Backtests are not a promise. Not financial advice.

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
