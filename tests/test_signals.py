"""Run:  python -m pytest -q   (no MT5 or Telegram needed - uses made-up prices)"""
import json
import numpy as np
import pandas as pd

from gold_signals import core
from gold_signals.main import Service, fmt_signal, fmt_status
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
    d = fake_bars(8000)
    s = {"kind": "TREND", "side": 1, "time": d.index[-1], "order": "market", "entry": 2900.0, "stop": 2896.0,
         "target": 2912.0, "rr": 3, "valid_until": None, "reason": "test", "id": "TREND-x-B"}
    m = fmt_signal(s)
    assert "BUY" in m and "2,896.00" in m and "2,912.00" in m and "1:3" in m
    assert "GOLD" in fmt_status(d, {}, [], d.index[-1])


class FakeFeed:
    def __init__(self, d): self.d, self.i = d, 0
    def bars(self, n): return self.d.iloc[max(0, self.i - n):self.i]


class FakeBot:
    def __init__(self): self.out = []
    def broadcast(self, t): self.out.append(t); return 1


def test_service_replay(tmp_path):
    d = fake_bars(12000); f, b = FakeFeed(d), FakeBot()
    svc = Service(f, b, state_file=tmp_path / "state.json", bars=8000)
    for k in range(8000, 9500):
        f.i = k; svc.step()
    assert not any(m.startswith("⚪") for m in b.out)      # no idle status: messages only about trades
    st = json.loads((tmp_path / "state.json").read_text())
    assert st["last_bar"]
    n = len(b.out); svc.step(); assert len(b.out) == n    # same candle twice -> nothing new


def test_bot_join_needs_code(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCESS_CODE", "gold123")
    bot = Bot(token="x", store=tmp_path / "subs.json"); sent = []
    msgs = [{"update_id": 1, "message": {"chat": {"id": 11}, "text": "/start"}},
            {"update_id": 2, "message": {"chat": {"id": 22, "first_name": "Me"}, "text": "/start gold123"}}]
    bot.call = lambda method, **p: {"result": msgs} if method == "getUpdates" else sent.append(p) or {"ok": True}
    bot.poll()
    assert list(bot.state["chats"]) == ["22"] and bot.state["offset"] == 3


def test_catch_up_same_as_every_minute(tmp_path):
    d = fake_bars(12000)
    runs = {}
    for every in (1, 7):
        f, b = FakeFeed(d), FakeBot()
        svc = Service(f, b, state_file=tmp_path / f"s{every}.json", bars=8000)
        for k in range(8000, 10000, every):
            f.i = k; svc.step()
        f.i = 10000; svc.step()
        runs[every] = {k: v["state"] for k, v in svc.st["sent"].items()}
    assert runs[1] == runs[7]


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
    assert len(d) == 2999 and d.spread.iloc[0] == 32           # forming candle dropped
    utc = idx[-2]; srv = d.index[-1]
    assert abs((srv - utc).total_seconds() / 3600) in (2, 3)  # server = New York + 7h = UTC + 2/3h
    d2 = f.bars(60000); assert "start_date" in calls[-1] and len(d2) == 2999
