"""FAST-MOVE CHECK: every 5 minutes, how likely is gold to touch +$5 or -$5 from the current price within the next 5 minutes?

Model (gold lab, Dec 2026): LightGBM on XM gold 1-minute candles, decision at every 5-minute close, using the LAST 5
FIVE-MINUTE CANDLES (their ranges, bodies and where they closed) plus the normal range for that time of day and the last
2 hours / day. Trained Jan 2025 - Jun 2026, tested on unseen Jul - Dec 2026: AUC 0.80 and honest confidence -
  bot says 60-80%  -> a $5 touch followed 69% of the time;  80-100% -> 87%;  under 10% -> 6%.
Tick volume was tested too and added nothing (AUC 0.801 vs 0.799), so the model uses price ranges only and works the
same on Twelve Data (no volume) and MT5. Volume is still SHOWN when the feed has it.
Direction: when a $5 move came, up or down first was ~50/50 and nothing in the last candles predicted it (52%), so the
bot gives both levels and never a buy/sell side.
Alerts: START when confidence >= 60% (about 2.7 a day in H2 2026, 70% followed by a $5 move), then a 'still busy' update
every 5 minutes while it stays >= 40%, and QUIET after 2 checks in a row below 40%. No new alerts in server hours 0 and 23
(the daily rollover spread spike). The final model was re-trained on Jan 2025 - Dec 2026."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
META = json.loads((HERE / "move5_meta.json").read_text(encoding="utf-8"))
FEATURES = META["features"]
MOVE = float(META["move"])
ALERT_ON, STAY_BUSY, QUIET_AFTER = float(META["alert_on"]), float(META["stay_busy"]), int(META["quiet_after_checks"])
NO_ALERT_HOURS = (0, 23)
_MODEL = None


def model():
    global _MODEL
    if _MODEL is None:
        import lightgbm as lgb
        _MODEL = lgb.Booster(model_file=str(HERE / "move5_model.txt"))
    return _MODEL


def five_min(d):
    g = d.resample("5min", label="left", closed="left")
    f = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(), "close": g["close"].last(),
                      "volume": g["volume"].sum() if "volume" in d else 0.0, "n": g["close"].count()}).dropna(subset=["close"])
    return f[f["n"] >= 3]


def features(d):
    """d: closed 1-minute candles, server time (XM: London + 2 h). Returns (X, five-minute candles). X is indexed by the
    decision time = the END of the 5-minute candle that just closed; every row uses only candles before that time.
    Identical to the gold-lab training code (move5/feats.py, without the volume columns)."""
    f = five_min(d)
    rng = f["high"] - f["low"]; body = f["close"] - f["open"]
    X = pd.DataFrame(index=f.index)
    for k in range(5):
        X[f"rng{k}"] = rng.shift(k); X[f"body{k}"] = body.shift(k)
        X[f"pos{k}"] = ((f["close"] - f["low"]) / rng.replace(0, np.nan)).shift(k)
    X["rng_sum5"] = sum(X[f"rng{k}"] for k in range(5)); X["rng_max5"] = X[[f"rng{k}" for k in range(5)]].max(axis=1)
    X["net5"] = f["close"] - f["close"].shift(5); X["absnet5"] = X["net5"].abs()
    X["hl25"] = f["high"].rolling(5).max() - f["low"].rolling(5).min()
    X["atr24"] = rng.rolling(24).mean()
    X["atr288"] = rng.rolling(288, min_periods=100).mean()
    X["ratio_2h"] = X["rng_sum5"] / (5 * X["atr24"]); X["ratio_day"] = X["rng_sum5"] / (5 * X["atr288"])
    clock = f.index.hour * 12 + f.index.minute // 5
    day = f.index.normalize()
    piv = pd.Series(rng.values, index=pd.MultiIndex.from_arrays([day, clock])).unstack()
    norm = piv.shift(1).rolling(7, min_periods=4).median().stack().reindex(pd.MultiIndex.from_arrays([day, clock])).values
    X["norm_tod"] = norm; X["ratio_tod"] = X["rng_sum5"] / (5 * X["norm_tod"])
    X["hour"] = f.index.hour; X["minute"] = f.index.minute; X["dow"] = f.index.dayofweek
    X.index = X.index + pd.Timedelta(minutes=5)
    f = f.copy(); f.index = f.index + pd.Timedelta(minutes=5)          # five-minute candles labelled by their END time
    return X.replace([np.inf, -np.inf], np.nan), f


def last_boundary(last_bar):
    """The newest 5-minute boundary whose candle is complete, given the newest closed 1-minute candle (its start time)."""
    return (pd.Timestamp(last_bar) + pd.Timedelta(minutes=1)).floor("5min")


def read(d, at=None, X=None, f=None):
    """The reading at 5-minute boundary `at` (default: the newest complete one). Returns a dict or None."""
    if X is None:
        X, f = features(d)
    at = pd.Timestamp(at) if at is not None else last_boundary(d.index[-1])
    if at not in X.index:
        return None
    row = X.loc[[at], FEATURES]
    if row[["rng0", "atr24", "atr288"]].isna().any(axis=None):
        return None
    p = float(model().predict(row)[0])
    price = float(f.loc[at, "close"])
    c5 = f.loc[:at].tail(5)
    vol = None
    if "volume" in d and float(d["volume"].tail(300).sum()) > 0:
        v = f["volume"].loc[:at].astype(float)
        vol = float(v.tail(5).sum() / (5 * v.tail(288).mean())) if v.tail(288).mean() > 0 else None
    return dict(time=str(at), p=p, price=price, up=price + MOVE, down=price - MOVE,
                candles=[dict(end=str(t), open=float(r["open"]), close=float(r["close"]), high=float(r["high"]), low=float(r["low"]),
                              range=float(r["high"] - r["low"]), volume=float(r["volume"])) for t, r in c5.iterrows()],
                rng_sum5=float(X.loc[at, "rng_sum5"]), norm=float(X.loc[at, "norm_tod"]) if np.isfinite(X.loc[at, "norm_tod"]) else None,
                net5=float(X.loc[at, "net5"]) if np.isfinite(X.loc[at, "net5"]) else 0.0, vol_rel=vol)


def realized(d, prev_time, prev_price, at):
    """Biggest move from the previous check's price during the 5 minutes up to `at` (to show if the last call came true)."""
    w = d[(d.index >= pd.Timestamp(prev_time)) & (d.index < pd.Timestamp(at))]
    if w.empty:
        return None
    return float(max(w["high"].max() - prev_price, prev_price - w["low"].min()))


def update(state, r, moved=None):
    """One 5-minute check. state: dict kept between runs. Returns 'start' | 'busy' | 'quiet' | None (quiet, nothing to say)."""
    t = pd.Timestamp(r["time"]); p = r["p"]
    if not state.get("busy"):
        if p >= ALERT_ON and t.hour not in NO_ALERT_HOURS:
            state.clear(); state.update(busy=True, since=r["time"], start_price=r["price"], hi=r["price"], lo=r["price"], below=0,
                                        checks=0, hits=0, peak=p)
            return "start"
        return None
    state["checks"] = state.get("checks", 0) + 1
    last = r["candles"][-1] if r.get("candles") else {"high": r["price"], "low": r["price"]}
    state["hi"] = max(state["hi"], last["high"]); state["lo"] = min(state["lo"], last["low"])
    if moved is not None and moved >= MOVE:
        state["hits"] = state.get("hits", 0) + 1
    state["peak"] = max(state.get("peak", 0), p)
    state["below"] = state.get("below", 0) + 1 if (p < STAY_BUSY or t.hour in NO_ALERT_HOURS) else 0
    if state["below"] >= QUIET_AFTER or pd.Timestamp(state["since"]).normalize() != t.normalize():
        state["busy"] = False
        return "quiet"
    return "busy"


# ------------------------------------------------------------------ messages (times shown in IST)
def _m(x):
    return f"{x:,.2f}"


def _candles_line(r):
    parts = []
    for c in r["candles"]:
        arrow = "▲" if c["close"] > c["open"] else ("▼" if c["close"] < c["open"] else "•")
        parts.append(f"{arrow}${c['range']:.1f}")
    return " ".join(parts)


def _context(r):
    norm = f" (normal for this time ${r['norm']:.1f} each)" if r.get("norm") else ""
    vol = f" · tick volume {r['vol_rel']:.1f}x normal" if r.get("vol_rel") else ""
    return (f"Last 5 five-min candles: {_candles_line(r)}{norm} · net {r['net5']:+.2f}{vol}")


def fmt_start(r, ist):
    return (f"🔥 <b>GOLD BUSY</b> - {ist(pd.Timestamp(r['time']))}\n"
            f"Gold {_m(r['price'])}. A big move (about $5) is likely in the next few minutes.\n"
            f"It can go UP or DOWN - wait for the direction before trading.")


def fmt_busy(r, state, moved, ist):          # no longer sent: one BUSY and one QUIET message per move
    return fmt_start(r, ist)


def fmt_quiet(r, state, ist):
    return (f"😴 <b>GOLD QUIET</b> - {ist(pd.Timestamp(r['time']))}\n"
            f"Gold {_m(r['price'])}. The fast move is over. No buy or sell now.")


def fmt_status(r, state, ist, stale_min=None):
    if r is None or (stale_min is not None and stale_min > 15):
        return "😴 <b>GOLD: market closed or no fresh prices.</b> Try again later."
    t = ist(pd.Timestamp(r["time"]))
    if state.get("busy") or r["p"] >= ALERT_ON:
        return (f"🔥 <b>GOLD BUSY</b> - {t} · gold {_m(r['price'])}\n"
                f"A big move is likely soon. It can go UP or DOWN.")
    return f"😴 <b>GOLD QUIET</b> - {t} · gold {_m(r['price'])}\nNo big move expected. No buy or sell now."