"""Gold fast-move alerts: features use only the past, the alert state machine, the whole service on a fake feed, the XM
server clock (London + 2 h) and the Telegram texts (no buy / sell anywhere)."""
import json

import numpy as np
import pandas as pd

from gold_signals import move5, telegram
from gold_signals.main import Service
from gold_signals.timeutil import ist_str, utc_index_to_server


def fake_bars(days=10, seed=3, burst_at=None, burst_minutes=60, calm=0.25, wild=2.5):
    """1-minute gold candles, server time, weekdays only. Quiet ($0.25 a minute) with an optional wild burst ($2.5 a minute)."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-12-01 01:00", periods=days * 1440, freq="1min")
    idx = idx[(idx.dayofweek < 5) & (idx.hour >= 1) & (idx.hour < 23)]
    sd = np.full(len(idx), calm)
    if burst_at is not None:
        k = idx.searchsorted(pd.Timestamp(burst_at)); sd[k:k + burst_minutes] = wild
    c = 4000 + np.cumsum(rng.normal(0, sd))
    o = np.r_[c[0], c[:-1]]
    hi = np.maximum(o, c) + np.abs(rng.normal(0, sd / 2)); lo = np.minimum(o, c) - np.abs(rng.normal(0, sd / 2))
    return pd.DataFrame({"open": o, "high": hi, "low": lo, "close": c, "volume": rng.integers(50, 150, len(idx)).astype(float)}, index=idx)


def test_features_use_only_the_past():
    d = fake_bars()
    X, f = move5.features(d)
    t = X.index[-200]
    X2, _ = move5.features(d[d.index < t])                    # the same moment computed without any later candle
    a, b = X.loc[t, move5.FEATURES].astype(float), X2.loc[t, move5.FEATURES].astype(float)
    assert np.allclose(a.fillna(-9), b.fillna(-9))


def test_reading_has_levels_and_last_5_candles():
    d = fake_bars()
    r = move5.read(d)
    assert r is not None and 0 <= r["p"] <= 1 and len(r["candles"]) == 5
    assert abs(r["up"] - r["price"] - 5) < 1e-9 and abs(r["price"] - r["down"] - 5) < 1e-9
    assert pd.Timestamp(r["time"]) == move5.last_boundary(d.index[-1])


def test_state_machine_start_busy_quiet():
    st = {}
    base = dict(price=4000.0, candles=[dict(high=4001.0, low=3999.0)])
    r = lambda t, p: dict(base, time=t, p=p)
    assert move5.update(st, r("2026-12-02 10:00", 0.35)) is None                 # quiet: nothing said
    assert move5.update(st, r("2026-12-02 10:05", 0.65)) == "start"
    assert move5.update(st, r("2026-12-02 10:10", 0.45), moved=6.0) == "busy"     # stays busy at 40%+
    assert move5.update(st, r("2026-12-02 10:15", 0.30)) == "busy"                # one check below 40%: still busy
    assert move5.update(st, r("2026-12-02 10:20", 0.32)) == "quiet"               # two in a row: quiet
    assert st["hits"] == 1 and st["checks"] == 3
    assert move5.update(st, r("2026-12-02 10:25", 0.2)) is None


def test_no_new_alert_in_rollover_hours():
    st = {}
    assert move5.update(st, dict(time="2026-12-02 23:10", p=0.9, price=4000.0, candles=[])) is None
    assert move5.update(st, dict(time="2026-12-02 00:20", p=0.9, price=4000.0, candles=[])) is None


class Feed:
    def __init__(self, d): self.d, self.now = d, None
    def bars(self, n): return self.d[self.d.index < self.now].iloc[-n:]


class Bot:
    def __init__(self): self.msgs = []
    def broadcast(self, m): self.msgs.append(m); return 1


def test_service_alerts_on_a_burst_then_quiet(tmp_path):
    d = fake_bars(burst_at="2026-12-10 15:00")
    feed, bot = Feed(d), Bot()
    svc = Service(feed, bot, state_file=tmp_path / "state.json")
    for now in pd.date_range("2026-12-10 13:00", "2026-12-10 19:00", freq="2min"):
        feed.now = now
        svc.step(now=now + pd.Timedelta(seconds=20))
    kinds = [m.split("</b>")[0] for m in bot.msgs]
    assert any("GOLD BUSY" in k for k in kinds), bot.msgs[:3]
    first = kinds.index(next(k for k in kinds if "GOLD BUSY" in k))
    assert any("GOLD BUSY" in k for k in kinds[first:]) and any("GOLD QUIET" in k for k in kinds[first:]) and not any("Still busy" in k for k in kinds)
    assert sum("GOLD BUSY" in k for k in kinds) == sum("GOLD QUIET" in k for k in kinds)   # one BUSY + one QUIET per move
    assert all("BUY" not in m and "SELL" not in m for m in bot.msgs)
    st = svc.status_text()
    assert ("GOLD QUIET" in st or "GOLD BUSY" in st) and len(st.splitlines()) <= 2
    saved = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert saved["version"] == 2 and saved["last_check"]


def test_late_run_does_not_announce_an_old_check(tmp_path):
    d = fake_bars(burst_at="2026-12-10 15:00")
    feed, bot = Feed(d), Bot()
    svc = Service(feed, bot, state_file=tmp_path / "state.json")
    feed.now = pd.Timestamp("2026-12-10 15:40")
    svc.step(now=pd.Timestamp("2026-12-10 16:10"))                # GitHub started the run 30 minutes late
    assert bot.msgs == []


def test_old_buy_sell_memory_is_ignored(tmp_path):
    f = tmp_path / "state.json"
    f.write_text(json.dumps({"trades": {"x": {"state": "open"}}, "last_bar": "2026-12-01"}), encoding="utf-8")
    svc = Service(Feed(fake_bars()), Bot(), state_file=f)
    assert "trades" not in svc.st and svc.st["version"] == 2


def test_server_clock_is_london_plus_two():
    # 20 Mar 2026: US already on summer time, UK not yet. 14:30 UTC = 16:30 server (London+2), 20:00 IST.
    assert str(utc_index_to_server([pd.Timestamp("2026-03-20 14:30")])[0]) == "2026-03-20 16:30:00"
    assert ist_str(pd.Timestamp("2026-03-20 16:30")) == "20:00 IST"
    # July: London BST (UTC+1) -> server UTC+3; 16:30 server = 13:30 UTC = 19:00 IST
    assert ist_str(pd.Timestamp("2026-07-15 16:30")) == "19:00 IST"


def test_welcome_text_has_no_buy_sell():
    w = telegram.WELCOME
    assert "GOLD BUSY" in w and "GOLD QUIET" in w and "BUY" not in w and "SELL" not in w
