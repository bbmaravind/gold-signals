"""Gold fast-move alerts (30 Dec 2026: every buy / sell signal removed - this bot only says when gold is about to move fast).

Every 5 minutes (at each 5-minute candle close) it asks the model in move5.py: how likely is gold to touch +$5 or -$5
from the current price within the next 5 minutes? - from the last 5 five-minute candles.
  ⚡ FAST MOVE LIKELY   confidence reached 60%: the two levels (+$5 / -$5) and the last 5 candles
  ⚡ Still busy          every 5 minutes after that while it stays at 40%+ (with how far gold moved in the last 5 min)
  💤 MARKET QUIET        after 2 checks in a row below 40% - then silence until the next fast move
  /status              the reading right now: busy or quiet, the confidence, the last 5 candles (and tick volume on MT5)
No direction is given: in the tests up and down were about 50/50.
Run:  python -m gold_signals.main          (PC, runs forever)
      python -m gold_signals.main --once   (GitHub Actions every 2 minutes: check what is new and exit)"""
import json
import sys
import time
import traceback
from datetime import datetime

import pandas as pd

from . import config, move5
from .timeutil import ist_str

WINDOW = 15000                  # 1-minute candles each run reads: the 'normal for this time' needs the previous 7 days
STALE_MIN = 10                  # a check older than this when the run finally happens is not announced (GitHub delays)


class Service:
    def __init__(self, feed, bot, state_file=None, bars=WINDOW):
        self.feed, self.bot, self.n = feed, bot, bars
        self.file = state_file or (config.DATA / "state.json")
        self.st = {"move": {}, "last_check": None, "status": "", "version": 2}
        if self.file.exists():
            old = json.loads(self.file.read_text(encoding="utf-8"))
            if old.get("version") == 2:                     # the old buy/sell bot's memory is not reused
                self.st.update(old)

    def save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(self.st, indent=1, default=str), encoding="utf-8")

    def status_text(self):
        return self.st.get("status") or "Starting - the first reading comes with the next 5-minute check."

    def _send(self, msg, out):
        self.bot.broadcast(msg); out.append(msg)

    def step(self, now=None):
        if now is None:                                    # server-clock 'now' (London + 2 h), like the candles
            from .timeutil import utc_index_to_server
            now = utc_index_to_server([pd.Timestamp.now("UTC").tz_localize(None)])[0]
        d = self.feed.bars(self.n)
        last_bar = d.index[-1]
        newest = move5.last_boundary(last_bar)
        X, f = move5.features(d)
        sent = []
        prev = pd.Timestamp(self.st["last_check"]) if self.st.get("last_check") else None
        todo = [t for t in X.index if (prev is None and t == newest) or (prev is not None and prev < t <= newest)][-3:]
        for t in todo:
            r = move5.read(d, t, X, f)
            if r is None:
                continue
            last = self.st.get("last_reading")
            moved = move5.realized(d, last["time"], last["price"], t) if last else None
            ev = move5.update(self.st["move"], r, moved)
            fresh = pd.Timestamp(now) - t <= pd.Timedelta(minutes=STALE_MIN)
            if ev and fresh and t == todo[-1]:
                if ev == "start":
                    self._send(move5.fmt_start(r, ist_str), sent)
                elif ev == "busy":
                    self._send(move5.fmt_busy(r, self.st["move"], moved, ist_str), sent)
                elif ev == "quiet":
                    self._send(move5.fmt_quiet(r, self.st["move"], ist_str), sent)
            self.st["last_reading"] = {k: r[k] for k in ("time", "price", "p")}
            self.st["last_check"] = str(t)
            self.st["reading"] = r
        r = self.st.get("reading")
        stale = (pd.Timestamp(now) - pd.Timestamp(r["time"])).total_seconds() / 60 if r else None
        self.st["status"] = move5.fmt_status(r, self.st["move"], ist_str, stale)
        self.save()
        return sent


def main():
    config.load_env()
    from .feed import make_feed
    from .telegram import Bot
    once = "--once" in sys.argv
    feed = make_feed(); sym = feed.connect(); bot = Bot()
    if not bot.token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN first (see README.md)")
    svc = Service(feed, bot)
    print(f"Gold fast-move alerts on {sym} ({type(feed).__name__}). Subscribers: {len(bot.state['chats'])}.")
    while True:
        try:
            for m in svc.step():
                print(datetime.now().strftime("%H:%M:%S"), m.splitlines()[0])
            bot.poll(on_status=svc.status_text)                 # answers /status from this run - no extra price download
            if once:
                print("done, last check", svc.st.get("last_check")); return
        except KeyboardInterrupt:
            raise
        except Exception:
            traceback.print_exc()
            if once:
                raise SystemExit(1)
            time.sleep(20)
        time.sleep(10)


if __name__ == "__main__":
    main()
