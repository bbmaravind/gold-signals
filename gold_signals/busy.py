"""BUSY-MARKET ALERTS: tells subscribers when gold is about to move more than usual (no direction), and when it calms down.

Measured on 5 years of XM gold 1-minute candles (2022 - Dec 2026, gold lab, Dec 2026):
  ratio = sum of the last 30 one-minute candle ranges / the normal sum for that same clock time (median of the previous
          7 trading days). It works on PRICE RANGES, so no tick volume is needed (Twelve Data has none).
  ratio 1.5-2x -> the next hour moves >= 1.5x normal 38% of the time; 2-3x -> 71%; 3x or more -> 94% (normally 13%).
  START when ratio >= 2.0 (not before 03:00 server: the daily reopen spike), END when ratio < 1.2 for 10 minutes in a row
  (or at 23:00 server / a new day). Checked with this module on XM data: about 0.7 alerts a day; a busy spell lasts about 2 hours (median 112 min),
  and price typically gets ~$11 away from the start ($6-8 in 2022-24, $15 in 2025, $27 in 2026).
  It says nothing about the SIDE: in busy markets up and down are ~50/50 and a $2 stop is touched ~65% of the time.
"""
import numpy as np
import pandas as pd

START_AT, END_BELOW, END_MINUTES, NORMAL_DAYS = 2.0, 1.2, 10, 7
NO_START_HOURS = (0, 1, 2)           # server hours: the daily reopen and its spike (most false alerts started there)
END_HOUR = 23


def ratio(d):
    """Busy ratio for every closed 1-min candle of d (server time), using only candles up to and including it."""
    rng = (d["high"] - d["low"]).astype(float).values
    s30 = pd.Series(rng).rolling(30).sum().values
    day = d.index.normalize(); clock = (d.index.hour * 60 + d.index.minute).values
    days, di = np.unique(day.values, return_inverse=True)
    M = np.full((len(days), 1440), np.nan); M[di, clock] = s30          # one row per day, one column per clock minute
    norm = pd.DataFrame(M).shift(1).rolling(NORMAL_DAYS, min_periods=4).median().values   # previous 7 days at that minute
    return s30 / norm[di, clock]


def update(state, t, r, price, hi, lo):
    """One closed candle. state: dict kept between runs. Returns ('start'|'end', info) or None."""
    on = state.get("on", False)
    if not on:
        if np.isfinite(r) and r >= START_AT and t.hour not in NO_START_HOURS and t.hour < END_HOUR - 1:
            state.clear(); state.update(on=True, start=str(t), start_price=price, hi=hi, lo=lo, peak=float(r), below=0)
            return "start", dict(state)
        return None
    state["hi"] = max(state["hi"], hi); state["lo"] = min(state["lo"], lo)
    if np.isfinite(r):
        state["peak"] = max(state["peak"], float(r))
        state["below"] = state["below"] + 1 if r < END_BELOW else 0
    if state["below"] >= END_MINUTES or t.hour >= END_HOUR or pd.Timestamp(state["start"]).normalize() != t.normalize():
        info = dict(state, end=str(t), end_price=price)
        state.clear(); state["on"] = False
        return "end", info
    return None


def _dur(a, b):
    m = int((pd.Timestamp(b) - pd.Timestamp(a)).total_seconds() // 60)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def fmt_start(info, r, ist_str):
    t = pd.Timestamp(info["start"])
    return (f"⚡ <b>GOLD BUSY MARKET STARTS</b> - {ist_str(t)} · gold {info['start_price']:,.2f}\n"
            f"Gold moved <b>{r:.1f}x</b> its normal for this time in the last 30 min. Expect bigger moves for the next "
            f"30 min to 2 hours (typical: about $11 away from here, up OR down).\n"
            f"<i>No direction - this is a volatility alert, not a buy/sell signal. Use wider stops, avoid tight-stop entries.</i>")


def fmt_end(info, ist_str):
    t = pd.Timestamp(info["end"]); ch = info["end_price"] - info["start_price"]
    return (f"💤 <b>GOLD BUSY MARKET ENDED</b> - {ist_str(t)} · gold {info['end_price']:,.2f}\n"
            f"It lasted {_dur(info['start'], info['end'])} (from {ist_str(pd.Timestamp(info['start']))}): high-low "
            f"${info['hi'] - info['lo']:.2f}, from {info['start_price']:,.2f} to {info['end_price']:,.2f} ({ch:+.2f}). Movement back to normal.")
