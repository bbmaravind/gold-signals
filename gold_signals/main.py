"""Gold Signals service - the VWAP brain as step-by-step instructions for subscribers (Brain v2 removed 22 Dec 2026).

Each run (every 2 minutes on cron-job.org -> GitHub Actions, or every 10 s on a PC) it processes every new closed
1-minute candle and sends a clear verdict:
  ENTER      a brain opens a trade: buy/sell now, stop loss, no fixed target (we tell you when to close)
  MOVE STOP  the trade is far enough in profit: move the stop to lock profit
  CLOSE NOW  the brain's signal ended (or the 22:00 server-time session end): close at market
  STOP HIT   the stop closed it (your broker does this on its own)
  HOLD       every 10 minutes while a trade is open: where it stands (the bot itself watches the stop it sent, so
             once that stop is touched the HOLD messages stop and WAIT comes every 30 minutes)
  WAIT       every 30 minutes while there is no trade: why (quiet market, no signal ...)
  BUSY       ⚡ when gold's movement of the last 30 min reaches 2x its normal for that time (a busy market is starting:
             bigger moves for 30 min - 2 h, NO direction) and 💤 when it calms down (below 1.2x for 10 min) - see busy.py
A new trade is skipped if another brain holds the opposite trade (only one brain now), so subscribers never get
"buy" and "sell" at the same time. An open trade of a brain that was removed gets one CLOSE NOW message.
Run:  python -m gold_signals.main          (PC, runs forever)
      python -m gold_signals.main --once   (GitHub Actions: process what is new and exit)"""
import json
import sys
import time
import traceback
from datetime import datetime

import pandas as pd

from . import brains, busy, config
from .timeutil import ist_str

SIDE = {1: "BUY", -1: "SELL"}
ICON = {1: "🟢", -1: "🔴"}
WHY = {"VWAP": "VWAP brain: the 5-min VWAP signal turned in a busy market"}
WINDOW = 12000                       # 1-minute candles each run reads (the VWAP brain needs yesterday + today)


def _money(x):
    return f"{x:,.2f}"


REMOVED = {"B2": "Brain v2"}           # brains no longer sending signals (their open trades get one CLOSE NOW)


def _name(t):
    b = brains.BRAINS.get(t["brain"])
    return b["name"] if b else REMOVED.get(t["brain"], t["brain"])


def _tag(t):
    return f"{SIDE[t['side']]} ({_name(t)}, {ist_str(_ts(t['signal_time']))})"


def fmt_enter(t):
    s = t["side"]; dist = abs(t["entry"] - t["stop0"])
    return (f"{ICON[s]} <b>GOLD {SIDE[s]} NOW</b> - {_name(t)}\n"
            f"{SIDE[s]} at market, about <b>{_money(t['entry'])}</b>\n"
            f"Stop loss: <b>{_money(t['stop0'])}</b>  (${dist:.2f} away = ${dist:.2f} risk at 0.01 lot)\n"
            f"No fixed target - <b>hold until we send CLOSE</b>. We tell you when to move the stop to lock profit.\n"
            f"Why: {WHY[t['brain']]}{', and the 1h, 15m and 5m trends all agree' if brains.trend_check_on() else ''}\n"
            f"<i>{ist_str(_ts(t['signal_time']))} · {t['id']}</i>")


def fmt_lock(t):
    return (f"🛡️ <b>MOVE STOP to {_money(t['lock_stop'])}</b> - the {_tag(t)} is well in profit. "
            f"With the stop there the trade can no longer lose. Keep holding until CLOSE.")


def fmt_close_now(t, price):
    pl = (price - t["entry"]) * t["side"]
    reason = {"close hour": "the session ends (22:00 server time)",
              "brain removed": f"{_name(t)} signals have stopped - close this trade"}.get(t.get("why"), "its signal ended")
    return (f"{'✅' if pl > 0 else '❌'} <b>CLOSE NOW</b> - the {_tag(t)}: {reason}. "
            f"Gold about {_money(price)} -> <b>{pl:+.2f} $ per 0.01 lot</b> (entry {_money(t['entry'])}).")


def fmt_stopped(t):
    pl = (t["exit"] - t["entry"]) * t["side"]
    if t["why"] == "locked stop":
        return f"✅ <b>Closed at the locked stop</b> {_money(t['exit'])} - the {_tag(t)}: <b>{pl:+.2f} $ per 0.01 lot</b>."
    return f"❌ <b>STOP HIT</b> at {_money(t['exit'])} - the {_tag(t)}: <b>{pl:+.2f} $ per 0.01 lot</b>. Next signal will follow."


def fmt_hold(opened, price, now):
    rows = [f"⏱️ <b>{ist_str(now)}</b> · GOLD {_money(price)} · <b>HOLD</b>"]
    for t in opened:
        pl = (price - t["entry"]) * t["side"]; stop = t.get("lock_stop") if t.get("lock_sent") else t["stop0"]
        rows.append(f"{SIDE[t['side']]} ({_name(t)}) from {_money(t['entry'])}: <b>{pl:+.2f} $ per 0.01 lot</b> · stop {_money(stop)} · wait for CLOSE")
    return "\n".join(rows)


def fmt_wait(mv, now):
    lines = [f"⚪ <b>{ist_str(now)}</b> · GOLD {_money(mv['price'])} · <b>WAIT - no trade now</b>"]
    why = []
    if not mv["busy"]:
        why.append(f"market quiet ({mv['swing_x'] or 0:.1f}x the spread, needs 8x)")
    if mv["vwap_signal"] == "WAIT":
        why.append("no VWAP signal")
    else:
        why.append(f"VWAP signal {mv['vwap_signal']} (enters only when it turns, in a busy market)")
    if mv.get("trend_check") and mv.get("trend"):
        arrow = {1: "up", -1: "down", 0: "flat"}
        tl = ", ".join(f"{k} {arrow[v]}" for k, v in mv["trend"].items())
        vals = set(mv["trend"].values())
        why.append(f"trend {tl}" + (" - all agree" if len(vals) == 1 and 0 not in vals else " - signals only when 1h, 15m and 5m all agree"))
    lines.append(" · ".join(why))
    lines.append("Next check in 30 min - an ENTER message comes as soon as the brain signals.")
    return "\n".join(lines)


class Service:
    def __init__(self, feed, bot, state_file=None, bars=WINDOW):
        self.feed, self.bot, self.n = feed, bot, bars
        self.file = state_file or (config.DATA / "state.json")
        self.st = {"trades": {}, "last_bar": None, "started": None, "status": ""}
        if self.file.exists():
            old = json.loads(self.file.read_text(encoding="utf-8"))
            if "trades" in old:                                   # state of the older TREND/SMC version is not reused
                self.st.update(old)

    def save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(self.st, indent=1, default=str), encoding="utf-8")

    def status_text(self):
        return self.st.get("status") or "Starting - the first status comes with the next run."

    def _send(self, msg, out):
        self.bot.broadcast(msg); out.append(msg)

    def step(self, max_catch_up=120):
        d = self.feed.bars(self.n); last = d.index[-1]
        if self.st["last_bar"] == str(last):
            return []
        if self.st["started"] is None or self.st["last_bar"] is None:
            self.st["started"] = str(last); todo = [len(d) - 1]
        else:
            prev = pd.Timestamp(self.st["last_bar"])
            todo = [i for i in range(max(0, len(d) - max_catch_up), len(d)) if d.index[i] > prev]
        sent, hold_due, wait_due = [], False, False
        br = busy.ratio(d) if busy_on() else None
        for i in todo:
            w = d.iloc[: i + 1]
            mv = self._candle(w, sent)
            b = w.index[-1]
            if br is not None:                                         # busy-market alert: start / end messages
                ev = busy.update(self.st.setdefault("busy", {}), b, br[i], float(w["close"].iloc[-1]), float(w["high"].iloc[-1]), float(w["low"].iloc[-1]))
                if ev and str(b) >= (self.st["started"] or ""):
                    kind, info = ev
                    self._send(busy.fmt_start(info, br[i], ist_str) if kind == "start" else busy.fmt_end(info, ist_str), sent)
            hold_due = hold_due or b.minute % 10 == 9
            wait_due = wait_due or (b.minute % 30 == 29 and b.dayofweek < 5)
        self.st["last_bar"] = str(last)
        price = float(d["close"].iloc[-1])
        opened = [t for t in self.st["trades"].values() if t["state"] == "open"]
        self.st["status"] = fmt_hold(opened, price, last) if opened else fmt_wait(mv, last)
        if self.st.get("busy", {}).get("on"):
            self.st["status"] += f"\n⚡ Busy market since {ist_str(pd.Timestamp(self.st['busy']['start']))}"
        new_msg = any(m.startswith(("🟢", "🔴", "🛡️", "✅", "❌")) for m in sent)
        if opened and hold_due and not new_msg:
            self._send(fmt_hold(opened, price, last), sent)
        elif not opened and wait_due and not new_msg:
            self._send(fmt_wait(mv, last), sent)
        self.save()
        return sent

    def _candle(self, w, sent):
        trades, frames = brains.run_all(w)
        now = {t["id"]: t for t in trades}; price = float(w["close"].iloc[-1]); last = w.index[-1]
        book = self.st["trades"]
        # 1) follow the trades subscribers hold
        for tid, old in list(book.items()):
            if old["state"] != "open":
                continue
            if old["brain"] not in brains.BRAINS:                      # its brain was removed: tell subscribers to close it
                old.update(state="closed", why="brain removed", close_sent=True, exit=price, exit_time=str(last))
                self._send(fmt_close_now(old, price), sent)
                continue
            # The stop subscribers actually set is the one in our ENTER / MOVE STOP message. The brain re-computes the trade
            # with the real next-minute entry, so its own stop can be a little different - then XM closed the trade while
            # the brain still saw it open and the bot kept sending HOLD every 10 minutes. So the bot checks THIS stop
            # itself on every candle after the entry (same $0.20 buffer for the feed / broker price difference).
            stop_now = float(old["lock_stop"] if old.get("lock_sent") and old.get("lock_stop") is not None else old["stop0"])
            if last > _ts(old["signal_time"]):
                # the first stop: every candle since the entry (also closes a trade left open by the older bot version);
                # a locked stop: from now on
                seg = w[w.index > _ts(old["signal_time"])] if not old.get("lock_sent") else w.iloc[-1:]
                lo_s, hi_s = seg["low"].astype(float), seg["high"].astype(float) + seg["spread"].astype(float) * 0.01
                hit = (lo_s <= stop_now + brains.STOP_BUFFER) if old["side"] > 0 else (hi_s >= stop_now - brains.STOP_BUFFER)
                if bool(hit.any()):
                    when = hit[hit].index[0]
                    old.update(state="closed", exit=stop_now, why="locked stop" if old.get("lock_sent") else "stop", exit_time=str(when))
                    self._send(fmt_stopped(old), sent)
                    continue
            t = now.get(tid)
            if t is None:                                              # the brain no longer lists it: end it by its own rules
                side_now = int(frames["VWAP"]["vwap_side"].iloc[-1]) if "VWAP" in frames and "vwap_side" in frames["VWAP"] else old["side"]
                why = "close hour" if last.hour >= brains.CLOSE_AT else ("signal" if side_now != old["side"] else None)
                if why:
                    old.update(state="closed", why=why, close_sent=True, exit=price, exit_time=str(last))
                    self._send(fmt_close_now(old, price), sent)
                continue
            if t.get("lock_time") is not None and not old.get("lock_sent"):
                old.update(lock_stop=t["lock_stop"], lock_sent=True)
                if t["state"] == "open" or t.get("exit_time") != t.get("lock_time"):
                    self._send(fmt_lock(old), sent)
            if t["state"] == "closed":
                old.update(state="closed", exit=t["exit"], why=t["why"], exit_time=str(t["exit_time"]))
                if t["why"] in ("stop", "locked stop"):
                    self._send(fmt_stopped(old), sent)
                elif not old.get("close_sent"):                       # signal / session end not announced yet
                    self._send(fmt_close_now(dict(old, why=t["why"]), t["exit"]), sent)
            elif t.get("pending") == "close" and not old.get("close_sent"):
                old["close_sent"] = True
                self._send(fmt_close_now(old, price), sent)
        # 2) new trades: a brain signalled on this candle
        for t in trades:
            if t.get("pending") != "enter" or t["id"] in book or str(t["signal_time"]) < self.st["started"]:
                continue
            against = [o for o in book.values() if o["state"] == "open" and o["brain"] != t["brain"] and o["side"] != t["side"]]
            rec = {k: (str(v) if isinstance(v, pd.Timestamp) else v) for k, v in t.items()}
            if against:
                rec["state"] = "skipped"; book[t["id"]] = rec; continue
            rec["state"] = "open"; book[t["id"]] = rec
            self._send(fmt_enter(rec), sent)
        # keep the book small: drop closed trades older than 3 days
        cut = str(last - pd.Timedelta(days=3))
        for tid in [k for k, v in book.items() if v["state"] != "open" and str(v.get("signal_time")) < cut]:
            book.pop(tid)
        return brains.market_view(w, frames)


def busy_on():
    return (config.get("BUSY_ALERTS", "1") or "1").lower() not in ("0", "off", "no", "false")


def _ts(x):
    return pd.Timestamp(x)


def main():
    config.load_env()
    from .feed import make_feed
    from .telegram import Bot
    once = "--once" in sys.argv
    feed = make_feed(); sym = feed.connect(); bot = Bot()
    if not bot.token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN first (see README.md)")
    svc = Service(feed, bot)
    print(f"Gold Signals (VWAP brain) on {sym} ({type(feed).__name__}). Subscribers: {len(bot.state['chats'])}.")
    while True:
        try:
            for m in svc.step():
                print(datetime.now().strftime("%H:%M:%S"), m.splitlines()[0])
            bot.poll(on_status=svc.status_text)                 # answers /status from this run - no extra price download
            if once:
                print("done, last candle", svc.st["last_bar"]); return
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
