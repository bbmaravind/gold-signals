"""Gold Signals service: reads gold from MT5 every few seconds and, on each closed 1-minute candle,
  - sends every NEW signal (TREND every 30 min check, SMC when its setup forms) with entry / stop / target,
  - follows each signal it sent and reports: limit filled, target hit, stop hit, closed after 24 h, order expired,
  - every 30 minutes (Mon-Fri, market open) sends a short status when there is no new trade,
  - after the last status of the day, a summary of the day's signals.
Run:  python -m gold_signals.main      (see README.md)"""
import json
import time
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
        entry = f"<b>{side} now at about {_money(s['entry'])}</b>"
    return (f"{head}\n{entry}\n"
            f"Stop loss: <b>{_money(s['stop'])}</b>  (${dist:.2f} away)\n"
            f"Target: <b>{_money(s['target'])}</b>  (1:{s['rr']:g})\n"
            f"Why: {s['reason']}\n"
            f"Risk: 0.01 lot loses ${dist:.2f} at the stop (lots = your $ risk / {dist * 100:.0f})\n"
            f"<i>Signal at {ist_str(s['time'])} - {s['id']}</i>")


def fmt_update(s, old):
    side = SIDE[s["side"]]; tag = f"GOLD {side} {s['kind']} ({ist_str(s['time'])})"
    st = s["state"]
    if st == "open" and old == "waiting":
        return f"📥 <b>Filled</b>: {tag} at {_money(s['entry'])} - stop {_money(s['stop'])}, target {_money(s['target'])}."
    if st == "target":
        return f"✅ <b>TARGET hit</b>: {tag}  <b>+{s['result_R']:.1f}R</b> ({ist_str(s['exit_time'])})"
    if st == "stop":
        return f"❌ <b>STOP hit</b>: {tag}  <b>{s['result_R']:+.1f}R</b> ({ist_str(s['exit_time'])})"
    if st == "time":
        return f"⌛ <b>Closed after 24 h</b>: {tag}  <b>{s['result_R']:+.1f}R</b>"
    if st == "expired":
        return f"🚫 <b>Expired</b>: {tag} - the limit order was not filled. Cancel it."
    if st == "cancelled":
        return f"🚫 <b>Cancelled</b>: {tag} - the setup no longer qualifies. Cancel the order."
    return None


def fmt_status(d, st, waiting, now):
    rd = core.status(d)
    busy = f"BUSY ({rd['busy_x']:.0f}x the spread)" if rd["busy"] else f"QUIET ({rd['busy_x'] or 0:.1f}x, needs 8x)"
    lines = [f"⚪ <b>{ist_str(now)}</b> · GOLD {_money(rd['price'])} · no new trade",
             f"Market {busy} · 1h {rd['trend_1h']} · 15m {rd['trend_15m']} · 5m VWAP {rd['vwap_5m']} · 4h {rd['trend_4h']}"]
    need = []
    if not rd["busy"]:
        need.append("TREND waits for a busy market")
    elif not (rd["trend_1h"] == rd["trend_15m"] and rd["trend_1h"] in ("UP", "DOWN") and rd["vwap_5m"] == {"UP": "BUY", "DOWN": "SELL"}[rd["trend_1h"]]):
        need.append("TREND waits for 1h, 15m and VWAP to agree")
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

    def step(self):
        """Process the newest closed candle (once). Returns the messages it sent."""
        d = self.feed.bars(self.n); last = d.index[-1]
        if self.st["last_bar"] == str(last):
            return []
        if self.st["started"] is None:
            self.st["started"] = str(last)
        self.st["last_bar"] = str(last)
        sent = []
        sigs = {s["id"]: s for s in core.find_signals(d)}
        # 1) new signals (only those that appeared since the service started, at most 3 minutes old)
        for sid, s in sigs.items():
            if sid in self.st["sent"] or str(s["time"]) < self.st["started"] or (last - s["time"]).total_seconds() > 180:
                continue
            if s["state"] in ("target", "stop", "time"):
                continue
            msg = fmt_signal(s); self.bot.broadcast(msg); sent.append(msg)
            self.st["sent"][sid] = {k: (str(v) if k in ("time", "valid_until", "fill_time", "exit_time") and v is not None else v) for k, v in s.items()}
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
            if now["state"] != old["state"] or (now.get("entry") != old.get("entry") and now["state"] == "open"):
                msg = fmt_update(now, old["state"])
                self.st["sent"][sid] = {k: (str(v) if k in ("time", "valid_until", "fill_time", "exit_time") and v is not None else v) for k, v in now.items()}
                if msg: self.bot.broadcast(msg); sent.append(msg)
        # 3) every 30 minutes (Mon-Fri): status if nothing new was sent on this candle; day summary after the last one
        if last.minute % 30 == 29 and last.dayofweek < 5 and not any(m.startswith(("🟢", "🔴")) for m in sent):
            waiting = [s for s in self.st["sent"].values() if s["state"] in ("waiting", "open")]
            msg = fmt_status(d, self.st, waiting, last); self.bot.broadcast(msg); sent.append(msg)
            if last.hour == 23 and last.minute == 29:
                day = [{**v, "time": _ts(v["time"])} for v in self.st["sent"].values() if v["time"][:10] == str(last.date())]
                msg = fmt_day(day, last); self.bot.broadcast(msg); sent.append(msg)
        self.save()
        return sent


def _ts(x):
    import pandas as pd
    return pd.Timestamp(x)


def main():
    config.load_env()
    from .feed import MT5Feed
    from .telegram import Bot
    feed = MT5Feed(); sym = feed.connect(); bot = Bot()
    if not bot.token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env first (see README.md)")
    svc = Service(feed, bot)
    print(f"Gold Signals running on {sym}. Subscribers: {len(bot.state['chats'])}. Ctrl+C to stop.")
    while True:
        try:
            bot.poll(on_status=svc.status_text)
            for m in svc.step():
                print(datetime.now().strftime("%H:%M:%S"), m.splitlines()[0])
        except KeyboardInterrupt:
            raise
        except Exception:
            traceback.print_exc()
            time.sleep(20)
        time.sleep(10)


if __name__ == "__main__":
    main()
