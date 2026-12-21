"""The two brains as a signal service. Each brain runs its own trades, one at a time, with the same rules as the
app and its 5-year backtest:
  - entry at the next minute's price when the brain signals (no new trades from 21:00 server time),
  - safety stop 1.5 x the 5-minute range, never more than $4 of price (= $4 at 0.01 lot),
  - PROFIT LOCK: once the trade has been +$20 (at the $4-risk size), the stop moves to keep +$8,
  - EXIT when the brain's signal ends (close at the next minute), at the stop, or at 22:00 server time,
  - after a losing trade it waits (VWAP brain 10 min, Brain v2 3 min).
VWAP brain: 5-min session VWAP steady signal, busy market, no trades inside yesterday's value area.
Brain v2: 8 voters (trend, structure, ADX, price action, RSI, volume) - 7 of 8 must agree.
5-year test on the online feed (no tick volume, $0.32 spread), $4 risk a trade: VWAP +$1,330, Brain v2 +$2,085,
together +$3,415, about 2.5 trades a day (5.3 a day in the last 12 months), ~22% of trades win, worst drop $283."""
import numpy as np
import pandas as pd

from .brains_src import strategies as ST

RISK_USD = 4.0
BRAINS = {
    "VWAP": dict(fn=ST.vwap_brain, params=dict(ST.STRATEGIES["FX_VWAP5"]["params"], skip_va=1, need_cvd=0, need_partner=0), cool=10,
                 name="VWAP brain"),
    "B2": dict(fn=ST.brain2, params=dict(ST.STRATEGIES["FX_BRAIN2"]["params"]), cool=3, name="Brain v2"),
}
LOCK_AT, LOCK_TO, NO_NEW_FROM, CLOSE_AT, MAX_STOP = 20.0, 8.0, 21, 22, 4.0


def atr5(d):
    return ST._closed(ST._atr(ST._rs(d, 5)), 5, d.index).values


def run_brain(d, key, a5=None):
    """All trades of one brain on these candles (server time, closed 1-min candles; spread in points).
    Returns (trades, frame). A trade dict: id, brain, side, signal_time, entry_time, entry, stop0, stop, lots, lock_time,
    lock_stop, exit_time, exit, why ('stop' / 'locked stop' / 'signal' / 'close hour'), usd (at the $4-risk size), R,
    state ('open' / 'closed'), pending ('enter' / 'close' / None) for what to do at the next minute."""
    b = BRAINS[key]; f = b["fn"](d, b["params"])
    O, H, L, C = (d[c].values.astype(float) for c in ("open", "high", "low", "close")); SP = d["spread"].values.astype(float) * 0.01
    hrs = d.index.hour.values; n = len(d); idx = d.index
    a5 = atr5(d) if a5 is None else a5
    E = f["entry"].values.astype(int); XL = f["exit_long"].values.astype(bool); XS = f["exit_short"].values.astype(bool)
    out, i = [], 0
    while i < n:
        s = E[i]
        if s == 0 or not np.isfinite(a5[i]) or hrs[i] >= NO_NEW_FROM:
            i += 1; continue
        dist = min(1.5 * a5[i], MAX_STOP)
        lots = max(0.01, np.floor(RISK_USD / (dist * 100) / 0.01 + 1e-9) * 0.01); per = 100 * lots
        t = dict(id=f"{key}-{idx[i]:%Y%m%d%H%M}-{'B' if s > 0 else 'S'}", brain=key, side=int(s), signal_time=idx[i], lots=round(lots, 2),
                 lock_time=None, lock_stop=None, exit_time=None, exit=None, why=None, usd=None, R=None, pending=None)
        k = i + 1
        if k >= n:                                              # signal on the last closed candle: enter at the next price
            ent = C[i] + (SP[i] if s > 0 else 0.0)
            t.update(entry_time=None, entry=round(ent, 2), stop0=round(ent - s * dist, 2), stop=round(ent - s * dist, 2), state="open", pending="enter")
            out.append(t); break
        ent = O[k] + (SP[k] if s > 0 else 0.0); stp = ent - s * dist; best = 0.0; x = None; m = k
        t.update(entry_time=idx[k], entry=round(ent, 2), stop0=round(stp, 2))
        while m < n:
            lo = L[m] if s > 0 else L[m] + SP[m]; hi = H[m] if s > 0 else H[m] + SP[m]
            if (s > 0 and lo <= stp) or (s < 0 and hi >= stp):
                x = stp; t["why"] = "locked stop" if t["lock_time"] is not None else "stop"; break
            if hrs[m] >= CLOSE_AT and m > k:
                x = C[m] + (0.0 if s > 0 else SP[m]); t["why"] = "close hour"; break
            if XL[m] if s > 0 else XS[m]:
                if m + 1 < n:
                    m += 1; x = O[m] + (0.0 if s > 0 else SP[m]); t["why"] = "signal"; break
                t["pending"] = "close"; break                    # the signal ended on the last candle: close now
            fav = ((hi - ent) if s > 0 else (ent - lo)) * per
            best = max(best, fav)
            if best >= LOCK_AT:
                lv = ent + s * LOCK_TO / per
                nst = max(stp, lv) if s > 0 else min(stp, lv)
                if nst != stp and t["lock_time"] is None:
                    t["lock_time"] = idx[m]; t["lock_stop"] = round(nst, 2)
                stp = nst
            m += 1
        t["stop"] = round(stp, 2)
        if x is None:
            t["state"] = "open"; out.append(t); break
        u = (x - ent) * s * per
        t.update(state="closed", exit_time=idx[m], exit=round(x, 2), usd=round(u, 2), R=round(u / RISK_USD, 2))
        out.append(t)
        i = m + 1 + (b["cool"] if u < 0 else 0)
    return out, f


def run_all(d):
    a5 = atr5(d)
    trades, frames = [], {}
    for key in BRAINS:
        tr, f = run_brain(d, key, a5); trades += tr; frames[key] = f
    trades.sort(key=lambda t: t["signal_time"])
    return trades, frames


def market_view(d, frames):
    """What each brain sees on the last closed candle, for the WAIT status."""
    v = frames["VWAP"].iloc[-1]; b = frames["B2"].iloc[-1]
    sx = float(v.get("swing_x", np.nan)); side = int(v.get("vwap_side", 0))
    lo, hi = v.get("va_lo", np.nan), v.get("va_hi", np.nan); c = float(v["close"])
    inside = bool(np.isfinite(lo) and lo <= c <= hi)
    return dict(price=round(c, 2), swing_x=round(sx, 1) if np.isfinite(sx) else None, busy=bool(np.isfinite(sx) and sx >= 8),
                vwap_signal={1: "BUY", -1: "SELL"}.get(side, "WAIT"), vwap=round(float(v["vwap"]), 2) if np.isfinite(v.get("vwap", np.nan)) else None,
                va=(round(float(lo), 2), round(float(hi), 2)) if np.isfinite(lo) else None, inside_va=inside,
                b2_buys=int(b.get("buys", 0)), b2_sells=int(b.get("sells", 0)))
