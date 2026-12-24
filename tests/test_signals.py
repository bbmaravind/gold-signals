"""Run:  python -m pytest -q   (no MT5 or Telegram needed - uses made-up prices)"""
import json
import numpy as np
import pandas as pd

from gold_signals import brains, core
from gold_signals.main import Service
from gold_signals.telegram import Bot


def fake_bars(n=20000, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2025-03-03 01:00", periods=n, freq="1min")
    idx = idx[idx.dayofweek < 5][:n]
    steps = rng.normal(0, 0.6, len(idx)) + np.sin(np.arange(len(idx)) / 900) * 0.08
    c = 2900 + np.cumsum(steps)
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) + rng.random(len(idx)) * 0.8
    l = np.minimum(o, c) - rng.random(len(idx)) * 0.8
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": 100, "spread": 30}, index=idx)


def test_signals_have_levels_and_no_future_peeking():
    d = fake_bars()
    sigs = core.find_signals(d)
    assert sigs, "expected some signals on 20,000 made-up candles"
    for s in sigs:
        risk = abs(s["entry"] - s["stop"])
        assert risk > 0 and abs(abs(s["target"] - s["entry"]) - s["rr"] * risk) < 0.05
        assert (s["target"] > s["entry"]) == (s["side"] == 1)
    cut = d.index[len(d) * 2 // 3]
    early = {s["id"] for s in core.find_signals(d.loc[:cut]) if s["time"] <= cut - pd.Timedelta(minutes=30)}
    later = {s["id"] for s in sigs}
    assert len(early & later) >= 0.9 * len(early)      # signals don't change when more candles arrive


def test_messages():
    from gold_signals.main import fmt_enter, fmt_wait
    tr = {"id": "VWAP-x-B", "brain": "VWAP", "side": 1, "signal_time": pd.Timestamp("2026-12-08 10:00"), "entry": 2900.0, "stop0": 2896.0}
    m = fmt_enter(tr)
    assert "BUY NOW" in m and "2,896.00" in m and "CLOSE" in m
    mv = {"price": 2900.0, "busy": False, "swing_x": 5.0, "vwap_signal": "SELL", "inside_va": True, "va": (2890.0, 2910.0)}
    w = fmt_wait(mv, pd.Timestamp("2026-12-08 10:29"))
    assert "WAIT" in w and "Brain v2" not in w and "value area" not in w


def test_only_vwap_without_filters():
    from gold_signals import brains
    assert list(brains.BRAINS) == ["VWAP"]
    p = brains.BRAINS["VWAP"]["params"]
    assert p["skip_va"] == 0 and p["need_cvd"] == 0 and p["need_partner"] == 0


def test_open_brain2_trade_gets_close_now(tmp_path):
    import json
    d = fake_bars(13000)
    st = {"trades": {"B2-old-S": {"id": "B2-old-S", "brain": "B2", "side": -1, "signal_time": str(d.index[-50]), "entry": 2900.0,
                                  "stop0": 2904.0, "state": "open"}}, "last_bar": str(d.index[-2]), "started": str(d.index[-100]), "status": ""}
    (tmp_path / "state.json").write_text(json.dumps(st))
    f, b = FakeFeed(d), FakeBot(); f.i = len(d)
    out = Service(f, b, state_file=tmp_path / "state.json", bars=12000).step()
    msg = [m for m in out if "CLOSE NOW" in m and "Brain v2" in m]
    assert len(msg) == 1 and "signals have stopped" in msg[0]
    assert json.loads((tmp_path / "state.json").read_text())["trades"]["B2-old-S"]["state"] == "closed"


class FakeFeed:
    def __init__(self, d): self.d, self.i = d, 0
    def bars(self, n): return self.d.iloc[max(0, self.i - n):self.i]


class FakeBot:
    def __init__(self): self.out = []
    def broadcast(self, t): self.out.append(t); return 1


def test_service_replay(tmp_path):
    d = fake_bars(16000); f, b = FakeFeed(d), FakeBot()
    svc = Service(f, b, state_file=tmp_path / "state.json", bars=12000)
    for k in range(12000, 13500, 2):
        f.i = k; svc.step()
    assert any(m.startswith("⚪") for m in b.out)          # 30-minute WAIT status when there is no trade
    st = json.loads((tmp_path / "state.json").read_text())
    assert st["last_bar"] and st["status"]
    n = len(b.out); svc.step(); assert len(b.out) == n    # same candle twice -> nothing new
    opens = [m for m in b.out if m.startswith(("🟢", "🔴"))]
    if opens:                                              # every ENTER is followed by a way out (close / stop) or is still open
        assert any(m.startswith(("✅", "❌", "⏱️")) for m in b.out)


def test_brains_match_their_own_trades_on_a_shorter_window():
    from gold_signals import brains
    d = fake_bars(30000)
    full = {t["id"]: t for t in brains.run_all(d)[0] if t["state"] == "closed"}
    assert full, "expected trades on made-up candles"
    late = [t for t in full.values() if d.index.get_loc(t["exit_time"]) >= 11999]   # needs a full 12,000-candle window before it
    assert late, "expected a trade late enough in the made-up candles"
    last = late[-1]
    end = d.index.get_loc(last["exit_time"])
    part = {t["id"]: t for t in brains.run_all(d.iloc[end - 11999:end + 1])[0]}
    assert last["id"] in part and abs(part[last["id"]]["usd"] - last["usd"]) < 0.02


def test_catch_up_same_as_every_minute(tmp_path):
    d = fake_bars(15000)
    runs = {}
    for every in (1, 3):
        f, b = FakeFeed(d), FakeBot()
        svc = Service(f, b, state_file=tmp_path / f"s{every}.json", bars=12000)
        for k in range(12000, 13200, every):
            f.i = k; svc.step()
        f.i = 13200; svc.step()
        runs[every] = sorted(m.splitlines()[0] for m in b.out if m.startswith(("🟢", "🔴", "🛡️", "✅", "❌")))
    assert runs[1] == runs[3]


def test_twelvedata_feed(tmp_path, monkeypatch):
    from gold_signals.feed import TwelveDataFeed
    f = TwelveDataFeed(key="x", cache=tmp_path / "bars.pkl")
    now = pd.Timestamp.now("UTC").tz_localize(None).floor("min")
    idx = pd.date_range(end=now, periods=3000, freq="1min")
    fake = pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}, index=idx)
    calls = []
    def get(**p):
        calls.append(p)
        if "end_date" in p:
            return pd.DataFrame()
        if "start_date" in p:
            return fake[fake.index >= pd.Timestamp(p["start_date"])]
        return fake
    f._get = get
    d = f.bars(60000)
    assert len(d) == 2999 and d.spread.iloc[0] == 55           # forming candle dropped
    utc = idx[-2]; srv = d.index[-1]
    assert abs((srv - utc).total_seconds() / 3600) in (2, 3)  # server = New York + 7h = UTC + 2/3h
    d2 = f.bars(60000); assert "start_date" in calls[-1] and len(d2) == 2999


def test_bot_join_needs_code(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCESS_CODE", "gold123")
    bot = Bot(token="x", store=tmp_path / "subs.json"); sent = []
    msgs = [{"update_id": 1, "message": {"chat": {"id": 11}, "text": "/start"}},
            {"update_id": 2, "message": {"chat": {"id": 22, "first_name": "Me"}, "text": "/start gold123"}}]
    bot.call = lambda method, **p: {"result": msgs} if method == "getUpdates" else sent.append(p) or {"ok": True}
    bot.poll()
    assert list(bot.state["chats"]) == ["22"] and bot.state["offset"] == 3


def test_trend_check_uses_finished_candles_only():
    d = fake_bars(6000, seed=4)
    full = brains.trends(d)
    part = brains.trends(d.iloc[:4000])
    assert (full.iloc[3000:4000].values == part.iloc[3000:4000].values).all()   # later candles never change earlier trends
    assert set(full.columns) == {"1h", "15m", "5m"}


def test_trend_check_keeps_only_trades_with_all_three_trends(monkeypatch):
    d = fake_bars(20000, seed=2)
    monkeypatch.setenv("TREND_CHECK", "0")
    every, _ = brains.run_brain(d, "VWAP")
    monkeypatch.setenv("TREND_CHECK", "1")
    kept, _ = brains.run_brain(d, "VWAP")
    tr = brains.trends(d)
    assert every and len(kept) < len(every)
    for t in kept:
        row = tr.loc[pd.Timestamp(t["signal_time"])]
        assert all(row[c] == t["side"] for c in ("1h", "15m", "5m")), (t["id"], row.to_dict())


def test_wait_message_shows_the_trends():
    from gold_signals.main import fmt_wait
    mv = dict(price=2900.0, swing_x=9.0, busy=True, vwap_signal="BUY", vwap=2899.0, va=None, inside_va=False,
              trend={"1h": -1, "15m": 1, "5m": 1}, trend_check=True)
    w = fmt_wait(mv, pd.Timestamp("2026-12-23 10:00"))
    assert "1h down" in w and "all agree" in w


def test_stop_counts_when_price_comes_within_the_buffer(monkeypatch):
    monkeypatch.setenv("TREND_CHECK", "0")
    d = fake_bars(3000, seed=7)
    def one_buy(dd, p):
        f = pd.DataFrame(index=dd.index); f["entry"] = 0; f["exit_long"] = False; f["exit_short"] = False
        f.iloc[2000, 0] = 1; f["close"] = dd["close"]; f["vwap"] = dd["close"]
        return f
    monkeypatch.setitem(brains.BRAINS, "VWAP", dict(brains.BRAINS["VWAP"], fn=one_buy))
    d.loc[d.index[2001]:, "low"] = d["low"].iloc[2001:].clip(lower=d["close"].iloc[2001] - 0.01)   # nothing near the stop yet
    d.loc[d.index[2001]:, "high"] = d[["high", "low"]].iloc[2001:].max(axis=1)
    t0 = brains.run_brain(d, "VWAP")[0][0]
    stop = t0["stop0"]
    d2 = d.copy(); d2.loc[d2.index[2050], "low"] = stop + brains.STOP_BUFFER / 2         # XM would be at the stop, our feed 10 cents above
    t = brains.run_brain(d2, "VWAP")[0][0]
    assert t["state"] == "closed" and t["why"] == "stop" and t["exit"] == stop and t["exit_time"] == d2.index[2050]


def test_no_hold_messages_after_a_stop(tmp_path):
    d = fake_bars(20000, seed=3); f, b = FakeFeed(d), FakeBot()
    svc = Service(f, b, state_file=tmp_path / "state.json", bars=12000)
    for k in range(12000, 16000, 2):
        f.i = k; svc.step()
    open_now = False; bad = []
    for m in b.out:
        if m.startswith(("🟢", "🔴")): open_now = True
        elif m.startswith(("✅", "❌")) or "CLOSE" in m[:40]: open_now = False
        elif m.startswith("⏱️") and not open_now: bad.append(m[:80])
    assert not bad, bad
    assert any(m.startswith("⚪") for m in b.out)          # back to the 30-minute WAIT updates


def test_stop_in_our_message_ends_the_trade_even_if_the_brain_still_holds_it(tmp_path, monkeypatch):
    """XM closes the trade at the stop we SENT. If the brain's own copy of the trade still looks open (its re-computed
    entry / stop differ a little), the bot must still say STOP HIT once, then only WAIT every 30 min - no more HOLD."""
    d = fake_bars(20000, seed=5)
    assert len(d) > 12500
    sig = d.index[12100]
    entry = float(d["close"].iloc[12100]); stop = round(entry - 3.0, 2)
    def fake_run_all(w):
        last = w.index[-1]
        if last < sig:
            return [], {"VWAP": pd.DataFrame({"vwap_side": [1], "close": [w["close"].iloc[-1]], "swing_x": [9.0], "vwap": [entry],
                                               "va_lo": [np.nan], "va_hi": [np.nan]}, index=[last])}
        s0 = stop if last == sig else round(stop - 1.0, 2)          # what we SENT vs the brain's later re-computed stop
        t = dict(id="VWAP-test-B", brain="VWAP", side=1, signal_time=sig, entry=entry, stop0=s0, stop=s0,
                 lots=0.01, lock_time=None, lock_stop=None, exit_time=None, exit=None, why=None, usd=None, R=None, state="open",
                 pending="enter" if last == sig else None)
        f = pd.DataFrame({"vwap_side": [1], "close": [w["close"].iloc[-1]], "swing_x": [9.0], "vwap": [entry], "va_lo": [np.nan], "va_hi": [np.nan]}, index=[last])
        return [t], {"VWAP": f}                                     # the brain keeps the trade open (its stop is $1 lower)
    monkeypatch.setattr(brains, "run_all", fake_run_all)
    d.loc[d.index[12101]:, "low"] = np.maximum(d["low"].iloc[12101:], stop + 0.5)
    d.loc[d.index[12150], "low"] = stop                             # our stop touched 50 minutes after the entry
    d["high"] = d[["high", "low", "open", "close"]].max(axis=1)
    f, b = FakeFeed(d), FakeBot()
    svc = Service(f, b, state_file=tmp_path / "state.json", bars=12000)
    for k in range(12090, 12400):
        f.i = k; svc.step()
    enters = [m for m in b.out if m.startswith("🟢")]
    stops = [i for i, m in enumerate(b.out) if "STOP HIT" in m]
    assert len(enters) == 1 and len(stops) == 1, b.out
    after = b.out[stops[0] + 1:]
    assert not any(m.startswith("⏱️") for m in after), after       # no HOLD after the stop
    assert any(m.startswith("⚪") for m in after)                   # WAIT every 30 min instead
    assert json.loads((tmp_path / "state.json").read_text())["trades"]["VWAP-test-B"]["state"] == "closed"


def test_trade_left_open_by_the_old_version_is_closed_on_the_next_run(tmp_path):
    """A trade stuck as open in the bot's memory whose sent stop was touched an hour ago: STOP HIT at the next run."""
    d = fake_bars(20000, seed=9).iloc[:13000].copy()
    sig = d.index[-90]; entry = float(d["close"].iloc[-90]); stop = round(entry - 3.0, 2)
    d.loc[d.index[-60], "low"] = stop - 0.5                       # touched 60 minutes ago
    d.loc[d.index[-59]:, ["open", "high", "low", "close"]] = entry + 5     # and far away now
    st = {"trades": {"VWAP-old-B": {"id": "VWAP-old-B", "brain": "VWAP", "side": 1, "signal_time": str(sig), "entry": entry,
                                    "stop0": stop, "state": "open"}}, "last_bar": str(d.index[-2]), "started": str(d.index[-200]), "status": ""}
    (tmp_path / "state.json").write_text(json.dumps(st))
    f, b = FakeFeed(d), FakeBot(); f.i = len(d)
    out = Service(f, b, state_file=tmp_path / "state.json", bars=12000).step()
    assert any("STOP HIT" in m for m in out) and not any(m.startswith("⏱️") for m in out), out
    assert json.loads((tmp_path / "state.json").read_text())["trades"]["VWAP-old-B"]["state"] == "closed"


def _burst_bars():
    d = fake_bars(20000, seed=11).iloc[:13000].copy()
    k0 = 12600                                                      # a 40-minute burst: ranges x5 and a $15 move
    while d.index[k0].hour < 9: k0 += 1
    seg = slice(k0, k0 + 40)
    mid = (d["high"] + d["low"]) / 2
    d.iloc[seg, d.columns.get_loc("close")] = d["close"].iloc[seg] + np.linspace(0, 15, 40)
    d.iloc[seg, d.columns.get_loc("open")] = d["open"].iloc[seg] + np.linspace(0, 15, 40)
    span = (d["high"] - d["low"]).iloc[seg] * 5
    d.iloc[seg, d.columns.get_loc("high")] = d[["open", "close"]].iloc[seg].max(axis=1) + span / 2
    d.iloc[seg, d.columns.get_loc("low")] = d[["open", "close"]].iloc[seg].min(axis=1) - span / 2
    d.iloc[k0 + 40:, d.columns.get_loc("close")] += 15; d.iloc[k0 + 40:, d.columns.get_loc("open")] += 15
    d.iloc[k0 + 40:, d.columns.get_loc("high")] += 15; d.iloc[k0 + 40:, d.columns.get_loc("low")] += 15
    return d, k0


def test_busy_ratio_uses_only_the_past():
    from gold_signals import busy
    d, k0 = _burst_bars()
    full = busy.ratio(d); part = busy.ratio(d.iloc[: k0 + 20])
    assert np.allclose(full[: k0 + 20], part, equal_nan=True)        # adding later candles never changes an earlier value
    assert np.nanmax(full[k0: k0 + 40]) >= 2.0 and np.nanmedian(full[k0 - 300: k0]) < 1.5


def test_busy_start_and_end_messages_once(tmp_path, monkeypatch):
    monkeypatch.setenv("TREND_CHECK", "0")
    d, k0 = _burst_bars(); f, b = FakeFeed(d), FakeBot()
    svc = Service(f, b, state_file=tmp_path / "state.json", bars=12000)
    for k in range(k0 - 60, k0 + 200, 2):                           # every 2 minutes like GitHub Actions
        f.i = k; svc.step()
    starts = [m for m in b.out if m.startswith("⚡")]; ends = [m for m in b.out if m.startswith("💤")]
    assert len(starts) == 1 and len(ends) == 1, [m[:60] for m in b.out]
    assert "BUSY MARKET STARTS" in starts[0] and "No direction" in starts[0] and "IST" in starts[0]
    assert "BUSY MARKET ENDED" in ends[0] and "lasted" in ends[0]
    assert b.out.index(starts[0]) < b.out.index(ends[0])


def test_no_busy_start_at_the_reopen():
    from gold_signals import busy
    st = {}
    assert busy.update(st, pd.Timestamp("2026-12-08 01:05"), 5.0, 100, 101, 99) is None
    assert busy.update(st, pd.Timestamp("2026-12-08 02:30"), 5.0, 100, 101, 99) is None
    assert busy.update(st, pd.Timestamp("2026-12-08 10:00"), 2.1, 100, 101, 99)[0] == "start"
