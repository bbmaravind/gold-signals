"""Gold Signals service: reads gold from MT5 every few seconds and, on each closed 1-minute candle,
  - sends every NEW signal (TREND every 30 min check, SMC when its setup forms) with entry / stop / target,
  - follows each signal it sent and reports: limit filled, target hit, stop hit, closed after 24 h, order expired,
  - every 30 minutes (Mon-Fri, market open) sends a short status when there is no new trade,
  - after the last status of the day, a summary of the day's signals.
Run:  python -m gold_signals.main      (see README.md)"""
import json
import sys
import time

import pandas as pd
import traceback
from datetime import datetime

from . import config, core
from .timeutil import ist_str

SIDE = {1: "BUY", -1: "SELL"}
ICON = {1: "🟢", -1: "🔴"}


def _money(x):
    return f"{x:,.2f}"


def fmt_signal(s):
    side = SIDE[s["side"]]; dist = abs(s["entry"] - s["stop"])
    if s["order"] == "limit":
        head = f"{ICON[s['side']]} <b>GOLD {side} - SMC</b> (pending order)"
        entry = f"<b>{side} LIMIT {_money(s['entry'])}</b>\nValid until: {ist_str(s['valid_until'])} (cancel it if not filled by then)"
    else:
        head = f"{ICON[s['side']]} <b>GOLD {side} - TREND</b> (market order now)"
        entry = f"<b>{side} now at about {_money(s['entry'])}</b>\nEnter at market straight away - don't wait for a better price."
    return (f"{head}\n{entry}\n"
            f"Stop loss: <b>{_money(s['stop'])}</b>  (${dist:.2f} away)\n"
            f"Target: <b>{_money(s['target'])}</b>  (1:{s['rr']:g})\n"
            + (f"Protect: when gold reaches <b>{_money(s['be_trigger'])}</b> move the stop to <b>{_money(s['be_price'])}</b> (you'll get a message)\n" if s.get("be_trigger") else "")
            + f"Why: {s['reason']}\n"
            f"Risk: 0.01 lot loses ${dist:.2f} at the stop (lots = your $ risk / {dist * 100:.0f})\n"
            f"<i>Signal at {ist_str(s['time'])} - {s['id']}</i>")


def fmt_update(s, old):
    side = SIDE[s["side"]]; tag = f"GOLD {side} {s['kind']} ({ist_str(s['time'])})"
    st = s["state"]
    if st == "open" and old == "waiting":
        return f"📥 <b>Filled</b>: {tag} at {_money(s['entry'])} - stop {_money(s['stop'])}, target {_money(s['target'])}."
    if st == "target":
        return f"✅ <b>TARGET hit</b>: {tag}  <b>+{s['result_R']:.1f}R</b> ({ist_str(s['exit_time'])})"
    if st == "breakeven":
        return f"🟰 <b>Closed at the moved stop</b>: {tag}  <b>{s['result_R']:+.1f}R</b> (protected, {ist_str(s['exit_time'])})"
    if st == "stop":
        return f"❌ <b>STOP hit</b>: {tag}  <b>{s['result_R']:+.1f}R</b> ({ist_str(s['exit_time'])})"
    if st == "time":
        return f"⌛ <b>Closed after 24 h</b>: {tag}  <b>{s['result_R']:+.1f}R</b>"
    if st == "expired":
        return f"🚫 <b>Expired</b>: {tag} - the limit order was not filled. Cancel it."
    if st == "cancelled":
        return f"🚫 <b>Cancelled</b>: {tag} - the setup no longer qualifies. Cancel the order."
    return None


def fmt_be(s):
    return (f"🛡️ <b>Move stop to {_money(s['be_price'])}</b>: GOLD {SIDE[s['side']]} TREND ({ist_str(s['time'])}) is +1R. "
            f"The trade can no longer lose. Target stays {_money(s['target'])}.")


def fmt_open(trades, price, now):
    rows = [f"⏱️ <b>{ist_str(now)}</b> · GOLD {_money(price)}"]
    for s in trades:
        risk = abs(s["entry"] - s["stop"]) or 1.0; pl = (price - s["entry"]) * s["side"]
        stop = s["be_price"] if s.get("be_time") else s["stop"]
        rows.append(f"{SIDE[s['side']]} {s['kind']} from {_money(s['entry'])}: <b>{pl / risk:+.1f}R</b> (${pl:+.2f} per 0.01 lot) · "
                    f"stop {_money(stop)} · target {_money(s['target'])}")
    return "\n".join(rows)


def fmt_status(d, st, waiting, now):
    rd = core.status(d)
    busy = f"BUSY ({rd['busy_x']:.0f}x the spread)" if rd["busy"] else f"QUIET ({rd['busy_x'] or 0:.1f}x, needs 8x)"
    lines = [f"⚪ <b>{ist_str(now)}</b> · GOLD {_money(rd['price'])}",
             f"Market {busy} · 1h {rd['trend_1h']} · 15m {rd['trend_15m']} · 5m VWAP {rd['vwap_5m']} · 4h {rd['trend_4h']}"]
    need = []
    if not rd["busy"]:
        need.append("TREND waits for a busy market")
    elif not (rd["trend_1h"] == rd["trend_15m"] == rd["trend_4h"] and rd["trend_1h"] in ("UP", "DOWN") and rd["vwap_5m"] == {"UP": "BUY", "DOWN": "SELL"}[rd["trend_1h"]]):
        need.append("TREND waits for 4h, 1h, 15m and VWAP to agree")
    else:
        need.append("TREND: conditions met - checks every 10 min (stop must be under $6)")
    need.append("SMC waits for a sweep + fair value gap" if rd["trend_4h"] != "SIDEWAYS" else "SMC: 4h trend sideways - no SMC trades")
    lines.append(" · ".join(need))
    for s in waiting:
        what = "limit waiting" if s["state"] == "waiting" else "open"
        lines.append(f"Open: {SIDE[s['side']]} {s['kind']} {what} @ {_money(s['entry'])} (stop {_money(s['stop'])}, target {_money(s['target'])})")
    return "\n".join(lines)


def fmt_day(day_sigs, now):
    if not day_sigs:
        return f"📊 <b>Day summary {now:%a %d %b}</b>: no signals today."
    done = [s for s in day_sigs if s.get("result_R") is not None]
    tot = sum(s["result_R"] for s in done)
    rows = [f"{SIDE[s['side']]} {s['kind']} {ist_str(s['time'])}: " + (f"{s['result_R']:+.1f}R" if s.get("result_R") is not None else s["state"]) for s in day_sigs]
    return f"📊 <b>Day summary {now:%a %d %b}</b>: {len(day_sigs)} signals, {len(done)} closed, <b>{tot:+.1f}R</b>\n" + "\n".join(rows)


class Service:
    def __init__(self, feed, bot, state_file=None, bars=60000):
        self.feed, self.bot, self.n = feed, bot, bars
        self.file = state_file or (config.DATA / "state.json")
        self.st = {"sent": {}, "last_bar": None, "started": None}
        if self.file.exists():
            self.st.update(json.loads(self.file.read_text(encoding="utf-8")))

    def save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(self.st, indent=1, default=str), encoding="utf-8")

    def status_text(self):
        d = self.feed.bars(self.n)
        return fmt_status(d, self.st, [s for s in self.st["sent"].values() if s["state"] in ("waiting", "open")], d.index[-1])

    def step(self, max_catch_up=120):
        """Process every closed candle since the last run (one per minute on a PC; a batch when run every few
        minutes on GitHub). Returns the messages it sent."""
        d = self.feed.bars(self.n); last = d.index[-1]; self._last_px = float(d["close"].iloc[-1])
        if self.st["last_bar"] == str(last):
            return []
        if self.st["started"] is None or self.st["last_bar"] is None:
            self.st["started"] = str(last); todo = [len(d) - 1]
        else:
            prev = pd.Timestamp(self.st["last_bar"])
            todo = [i for i in range(max(0, len(d) - max_catch_up), len(d)) if d.index[i] > prev]
        sent, update_due = [], False
        for i in todo:
            w = d.iloc[: i + 1]; b = w.index[-1]
            sent += self._candle(w, late_min=(len(d) - 1 - i))
            update_due = update_due or b.minute % 10 == 9
        self.st["last_bar"] = str(last)
        opened = [s for s in self.st["sent"].values() if s["state"] == "open"]
        if update_due and opened and not any(m.startswith(("🟢", "🔴", "⏱️")) for m in sent):
            msg = fmt_open(opened, self._last_px, last); self.bot.broadcast(msg); sent.append(msg)
        self.save()
        return sent

    def _candle(self, d, late_min=0):
        last = d.index[-1]; sent = []
        sigs = {s["id"]: s for s in core.find_signals(d)}
        # 1) new signals (only those that appeared since the service started, at most 3 minutes old at that candle)
        for sid, s in sigs.items():
            if sid in self.st["sent"] or str(s["time"]) < self.st["started"] or (last - s["time"]).total_seconds() > 180:
                continue
            if s["state"] in ("target", "stop", "time"):
                continue
            msg = fmt_signal(s)
            if late_min >= 3:
                msg += f"\n⚠️ <b>Sent {late_min} min late</b> (cloud delay) - gold is now {_money(self.feed_last)}. Check before entering."
            self.bot.broadcast(msg); sent.append(msg)
            self.st["sent"][sid] = _store(s)
        # 2) follow the signals already sent
        for sid, old in list(self.st["sent"].items()):
            if old["state"] not in ("waiting", "open"):
                continue
            now = sigs.get(sid)
            if now is None:
                if old["state"] == "waiting":
                    vu = old.get("valid_until")
                    new_state = "expired" if vu and str(last) >= vu[:19] else "cancelled"
                    upd = dict(old, state=new_state); msg = fmt_update({**upd, "time": _ts(old["time"])}, old["state"])
                    self.st["sent"][sid] = upd
                    if msg: self.bot.broadcast(msg); sent.append(msg)
                continue
            if now.get("be_time") is not None and not old.get("be_time") and now["state"] in ("open", "breakeven", "target", "time"):
                if now["state"] == "open" or now["be_time"] != now.get("exit_time"):
                    msg = fmt_be({**now, **{k: old[k] for k in ("be_price", "target", "time") if k in old}, "time": _ts(old["time"])}); self.bot.broadcast(msg); sent.append(msg)
            if now["state"] != old["state"] or (now.get("be_time") is not None) != bool(old.get("be_time")):
                msg = fmt_update(now, old["state"]) if now["state"] != old["state"] else None
                keep = {k: old[k] for k in ("entry", "stop", "target", "be_price", "be_trigger") if k in old} if old["order"] == "market" else {}
                self.st["sent"][sid] = {**_store(now), **keep}            # keep the levels the subscribers were sent
                if msg: self.bot.broadcast(msg); sent.append(msg)
        return sent

    @property
    def feed_last(self):
        return getattr(self, "_last_px", 0.0)


def _store(s):
    return {k: (str(v) if k in ("time", "valid_until", "fill_time", "exit_time", "be_time") and v is not None else v) for k, v in s.items()}


def _ts(x):
    import pandas as pd
    return pd.Timestamp(x)


def main():
    """python -m gold_signals.main          run forever (PC)
       python -m gold_signals.main --once   process what is new and exit (GitHub Actions, every 5 minutes)"""
    config.load_env()
    from .feed import make_feed
    from .telegram import Bot
    once = "--once" in sys.argv
    feed = make_feed(); sym = feed.connect(); bot = Bot()
    if not bot.token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN first (see README.md)")
    svc = Service(feed, bot)
    print(f"Gold Signals on {sym} ({type(feed).__name__}). Subscribers: {len(bot.state['chats'])}.")
    while True:
        try:
            bot.poll(on_status=svc.status_text)
            for m in svc.step():
                print(datetime.now().strftime("%H:%M:%S"), m.splitlines()[0])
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
