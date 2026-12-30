# Gold fast-move alerts

A small personal Telegram bot for **GOLD (XAUUSD)**. It sends **no buy or sell signals**. Every 5 minutes it estimates
how likely gold is to move fast - to touch **+$5 or -$5 from the current price within the next 5 minutes** - and tells
you when a fast market starts, while it lasts, and when it is quiet again. It runs by itself on GitHub Actions with
online prices (Twelve Data), or on your PC with MetaTrader 5.

## What it sends

| Message | When |
|---|---|
| ⚡ **GOLD FAST MOVE LIKELY** | the confidence reaches **60%**: the price, the two levels (+$5 / -$5) and the last 5 five-minute candles |
| ⚡ **Still busy** | every 5 minutes after that while the confidence stays at **40%+**, with how far gold moved in the last 5 minutes (✅ when it reached $5) |
| 💤 **GOLD MARKET QUIET** | after 2 checks in a row below 40%: how long the fast market lasted and where gold went - then nothing until the next fast move |
| 📊 `/status` | any time: busy or quiet, the confidence now, both levels, the last 5 five-minute candles (with tick volume on MT5) |

It never says up or down - see "Direction" below.

## How it decides (`gold_signals/move5.py`)

At every 5-minute candle close the model looks at **the last 5 five-minute candles** - their ranges, bodies and where
they closed - plus the normal range for that time of day (median of the previous 7 days) and the last 2 hours / day.
It is a LightGBM model trained on XM gold 1-minute candles.

**Tested honestly:** trained on Jan 2025 - Jun 2026, then run on unseen Jul - Dec 2026 (AUC 0.80):

| The bot says | A ±$5 touch within 5 minutes really came |
|---|---|
| under 10% | 6% |
| 20-40% | 27% |
| 40-60% | 50% |
| 60-80% | 69% |
| 80-100% | 87% |

- With the 60% / 40% settings: about **2.7 alerts a day**; after an alert a $5 move followed **70%** of the time
  (typical biggest move $6.9). While quiet, a $5 move still happens in ~16% of 5-minute windows (2026 gold is lively).
- **Tick volume** was tested and added nothing (AUC 0.801 vs 0.799): the candle ranges already carry it. So the model
  uses price only and works the same on Twelve Data (no volume) and MT5. Volume is still shown when available.
- **Direction:** when a $5 move came, up first and down first were 48% / 52%, and nothing in the last candles predicted
  it (52% right at best). So the bot gives both levels and no side.
- No new alerts in server hours 0 and 23 (the daily rollover, when the spread jumps).
- The shipped model was re-trained on Jan 2025 - Dec 2026. Gold's volatility changes (a $5 move in 5 minutes: 1% of
  windows in 2024, 10% in 2025, 31% in 2026), so **re-train every month or two** (below).
- XM's server clock is **London + 2 hours** (European daylight saving); times are shown in IST.

## Run it on GitHub (no PC needed) - recommended

cron-job.org starts the bot on GitHub every 2 minutes. Gold prices come from **Twelve Data**, so MT5 and your PC can be off.

1. **Telegram bot**: in Telegram open **@BotFather** → `/newbot` → copy the token.
2. **Twelve Data key**: sign up free at twelvedata.com → copy your API key (free plan: 800 calls a day; the bot uses one
   call per run, about 720 a day at every 2 minutes; personal use only).
3. Push this folder to GitHub.
4. On github.com: repo → **Settings → Secrets and variables → Actions** → add `TELEGRAM_BOT_TOKEN`, `TWELVEDATA_API_KEY`,
   `ACCESS_CODE` (any code you choose), optional `TELEGRAM_CHAT_IDS`.
5. **cron-job.org every 2 minutes**: a fine-grained GitHub token with *Actions: Read and write* on this repo only, and a
   job `POST https://api.github.com/repos/<you>/gold-signals/actions/workflows/signals.yml/dispatches` with headers
   `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, body
   `{"ref":"main"}` (answer 204).
6. On each phone: open the bot and send `/start YOURCODE`. `/status` any time (answered at the next run, within ~2 min),
   `/stop` to leave.

Good to know: runs can start late on GitHub - a check older than 10 minutes when the run finally happens is not announced
(the next one is). The first run after a long pause downloads ~8 days of 1-minute candles (about 3 Twelve Data calls),
because "normal for this time of day" needs the previous 7 days. Run it in one place only (GitHub **or** your PC).

## Run it on your PC instead (with MT5)

1. Install Python 3.10+ and the XM MetaTrader 5 terminal, log in and keep it running.
2. Copy `.env.example` to `.env`, set `DATA_SOURCE=mt5`, `TELEGRAM_BOT_TOKEN` and `ACCESS_CODE`.
3. Double-click **run.bat** (the first run creates `.venv` and installs the packages).

## Re-train the model

With MT5 open on your PC: `.venv\Scripts\python tools\retrain_move5.py` (needs `pip install lightgbm scikit-learn`).
It tests on the last 4 months first, then trains on everything since 2025 and writes `gold_signals/move5_model.txt`
and `move5_meta.json` - commit and push them.

## Tests

```
.venv\Scripts\python -m pytest -q
```

*A volatility alert for personal use, not financial advice.*
