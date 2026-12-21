"""
Forex starter strategies. Each takes bars (server time, BID prices) and returns the frame with:
  entry  : +1 buy / -1 sell on that bar's close (the trade opens at the next bar)
  stop   : stop-loss price, target: take-profit price
Rules use only closed bars. These are STARTING POINTS - run them through the Forex backtester first.
"""
import numpy as np
import pandas as pd


def _atr(d, n=14):
    tr = pd.concat([d.high - d.low, (d.high - d.close.shift()).abs(), (d.low - d.close.shift()).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def _rsi(c, n=14):
    ch = c.diff(); up = ch.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(); dn = (-ch.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def asia_breakout(d, p):
    """London-open breakout of the Asian range: range = high/low between asia_start and asia_end (server hours);
    first close beyond it between entry_from and entry_to -> trade the break. Stop: middle (or far side) of the range."""
    d = d.copy(); h = d.index.hour; day = d.index.date
    asia = (h >= p["asia_start"]) & (h < p["asia_end"])
    rng = d[asia].groupby(day[asia]).agg(hi=("high", "max"), lo=("low", "min"))
    d["rh"] = pd.Series(day, index=d.index).map(rng.hi).values; d["rl"] = pd.Series(day, index=d.index).map(rng.lo).values
    d["atr"] = _atr(d)
    width = d.rh - d.rl
    ok = (h >= p["entry_from"]) & (h < p["entry_to"]) & width.notna() & (width <= p["max_range_atr"] * d.atr * 4) & (width >= p["min_range_atr"] * d.atr)
    up = ok & (d.close > d.rh) & (d.close.shift() <= d.rh)
    dn = ok & (d.close < d.rl) & (d.close.shift() >= d.rl)
    d["entry"] = 0
    d.loc[up, "entry"] = 1; d.loc[dn, "entry"] = -1
    first = d.entry.ne(0).groupby(day).cumsum()
    d.loc[first > 1, "entry"] = 0                                     # one trade a day
    mid = (d.rh + d.rl) / 2
    d["stop"] = np.where(d.entry == 1, np.where(p["stop_mid"], mid, d.rl), np.where(p["stop_mid"], mid, d.rh))
    risk = (d.close - d.stop).abs()
    d["target"] = d.close + np.sign(d.entry) * p["rr"] * risk
    return d


def ema_pullback(d, p):
    """Trend pullback: EMA fast > EMA slow (trend), price dips to EMA 20 and closes back above it on a bullish bar.
    Stop below the last N bars' low, target rr x risk. Mirror for shorts."""
    d = d.copy(); h = d.index.hour
    e20, ef, es = (d.close.ewm(span=n, adjust=False).mean() for n in (20, p["fast"], p["slow"]))
    ok = (h >= p["hour_from"]) & (h < p["hour_to"])
    up = ok & (ef > es) & (d.low <= e20) & (d.close > e20) & (d.close > d.open)
    dn = ok & (ef < es) & (d.high >= e20) & (d.close < e20) & (d.close < d.open)
    d["entry"] = np.where(up, 1, np.where(dn, -1, 0))
    lo, hi = d.low.rolling(p["swing"]).min(), d.high.rolling(p["swing"]).max()
    d["stop"] = np.where(d.entry == 1, lo, hi)
    d["target"] = d.close + np.sign(d.entry) * p["rr"] * (d.close - d.stop).abs()
    return d


def bb_revert(d, p):
    """Quiet-hours mean reversion: close outside the Bollinger band with RSI stretched -> trade back to the middle band."""
    d = d.copy(); h = d.index.hour
    m = d.close.rolling(20).mean(); sd = d.close.rolling(20).std()
    lo_b, hi_b = m - p["bb_k"] * sd, m + p["bb_k"] * sd
    r = _rsi(d.close); atr = _atr(d)
    ok = (h >= p["hour_from"]) & (h < p["hour_to"])
    up = ok & (d.close < lo_b) & (r < p["rsi_lo"])
    dn = ok & (d.close > hi_b) & (r > 100 - p["rsi_lo"])
    d["entry"] = np.where(up, 1, np.where(dn, -1, 0))
    d["stop"] = d.close - np.sign(d.entry) * p["stop_atr"] * atr
    d["target"] = m
    return d


# ---------------------------------------------------------------------------------------------------------
# Main strategies (EURUSD and XAUUSD). All hours are MT5 SERVER time (XM: GMT+2 winter / GMT+3 summer):
#   London open = 10:00 server, New York open (8:30 ET) = 15:30 server, all year round.
# ---------------------------------------------------------------------------------------------------------

def _day_count(flag, day):
    """How many signals so far today including this bar (to cap trades per day)."""
    return pd.Series(flag.astype(int), index=day).groupby(level=0).cumsum().values


def vwap_bounce(d, p):
    """VWAP trend pullback. Daily VWAP (anchored at the server day start, tick volume). In an up-trend day
    (VWAP rising over the last `slope_bars`, previous close above VWAP) a bar dips to VWAP and closes back above it
    as a bullish bar -> BUY. Stop: bar low - stop_atr x ATR. Target: rr x risk. Mirror for SELL.
    At most `max_per_day` trades per symbol a day, only between hour_from and hour_to."""
    d = d.copy(); h = d.index.hour; day = d.index.normalize()
    tp = (d.high + d.low + d.close) / 3; v = d.volume.clip(lower=1)
    d["vwap"] = (tp * v).groupby(day).cumsum() / v.groupby(day).cumsum()
    atr = _atr(d); d["atr"] = atr
    slope = d.vwap - d.vwap.shift(int(p["slope_bars"]))
    ok = (h >= p["hour_from"]) & (h < p["hour_to"]) & atr.notna()
    tol = p["touch_atr"] * atr
    up = ok & (slope > 0) & (d.close.shift() > d.vwap.shift()) & (d.low <= d.vwap + tol) & (d.close > d.vwap) & (d.close > d.open)
    dn = ok & (slope < 0) & (d.close.shift() < d.vwap.shift()) & (d.high >= d.vwap - tol) & (d.close < d.vwap) & (d.close < d.open)
    d["entry"] = np.where(up, 1, np.where(dn, -1, 0))
    d.loc[_day_count(d.entry != 0, day) > p["max_per_day"], "entry"] = 0
    d["stop"] = np.where(d.entry == 1, d.low - p["stop_atr"] * atr, d.high + p["stop_atr"] * atr)
    d["target"] = d.close + np.sign(d.entry) * p["rr"] * (d.close - d.stop).abs()
    return d


def price_action(d, p):
    """Price action: break and retest of the previous day's high / low with a rejection candle.
    BUY: earlier today a bar CLOSED above yesterday's high; now price comes back to that level (low within
    touch_atr x ATR of it), closes above it, and the bar is a bullish pin bar (lower wick >= wick_pct of the range)
    or a bullish engulfing bar. Stop: bar low - stop_atr x ATR. Target: rr x risk. Mirror for SELL at yesterday's low."""
    d = d.copy(); h = d.index.hour; day = d.index.normalize()
    daily = d.groupby(day).agg(hi=("high", "max"), lo=("low", "min"))
    prev = daily.shift()
    d["pdh"] = day.map(prev.hi).values; d["pdl"] = day.map(prev.lo).values
    atr = _atr(d); d["atr"] = atr
    above = (d.close > d.pdh).astype(int); below = (d.close < d.pdl).astype(int)
    broke_up = above.groupby(day).cummax().groupby(day).shift().fillna(0).astype(bool)      # before this bar
    broke_dn = below.groupby(day).cummax().groupby(day).shift().fillna(0).astype(bool)
    rng = (d.high - d.low).replace(0, np.nan); body_lo = np.minimum(d.open, d.close); body_hi = np.maximum(d.open, d.close)
    pin_up = (body_lo - d.low) / rng >= p["wick_pct"]; pin_dn = (d.high - body_hi) / rng >= p["wick_pct"]
    po, pc = d.open.shift(), d.close.shift()
    eng_up = (pc < po) & (d.close > d.open) & (d.close >= po) & (d.open <= pc)
    eng_dn = (pc > po) & (d.close < d.open) & (d.close <= po) & (d.open >= pc)
    ok = (h >= p["hour_from"]) & (h < p["hour_to"]) & atr.notna() & d.pdh.notna()
    tol = p["touch_atr"] * atr
    up = ok & broke_up & (d.low <= d.pdh + tol) & (d.close > d.pdh) & (d.close > d.open) & (pin_up | eng_up)
    dn = ok & broke_dn & (d.high >= d.pdl - tol) & (d.close < d.pdl) & (d.close < d.open) & (pin_dn | eng_dn)
    d["entry"] = np.where(up, 1, np.where(dn, -1, 0))
    d.loc[_day_count(d.entry != 0, day) > p["max_per_day"], "entry"] = 0
    d["stop"] = np.where(d.entry == 1, d.low - p["stop_atr"] * atr, d.high + p["stop_atr"] * atr)
    d["target"] = d.close + np.sign(d.entry) * p["rr"] * (d.close - d.stop).abs()
    return d


def ict_sweep_fvg(d, p):
    """ICT: liquidity sweep + displacement + fair value gap, inside the kill zones.
    1. Asian range = high / low between asia_start and asia_end (server time) - resting liquidity.
    2. In a kill zone (London kz1_from-kz1_to, New York kz2_from-kz2_to) price runs BELOW the Asian low (sell-side
       liquidity taken) within the last `lookback` bars,
    3. then a strong bullish displacement bar (body >= disp_atr x ATR) leaves a bullish FVG (this bar's low > the
       high two bars back) and price is back above the Asian low -> BUY on that close.
    Stop: below the sweep's lowest low - buffer_atr x ATR. Target: rr x risk. Mirror for SELL above the Asian high.
    One trade a day per symbol. (Real ICT traders often wait for a limit fill inside the FVG; this enters at once.)"""
    d = d.copy(); h = d.index.hour; day = d.index.normalize()
    asia = (h >= p["asia_start"]) & (h < p["asia_end"])
    rng = d[asia].groupby(day[asia]).agg(hi=("high", "max"), lo=("low", "min"))
    d["ah"] = day.map(rng.hi).values; d["al"] = day.map(rng.lo).values
    atr = _atr(d); d["atr"] = atr
    n = int(p["lookback"])
    after_asia = h >= p["asia_end"]
    low_n = d.low.rolling(n).min(); high_n = d.high.rolling(n).max()
    swept_lo = after_asia & (low_n < d.al); swept_hi = after_asia & (high_n > d.ah)
    body = (d.close - d.open).abs().shift()                          # displacement = the middle bar of the FVG
    disp_up = (d.close.shift() > d.open.shift()) & (body >= p["disp_atr"] * atr)
    disp_dn = (d.close.shift() < d.open.shift()) & (body >= p["disp_atr"] * atr)
    fvg_up = d.low > d.high.shift(2); fvg_dn = d.high < d.low.shift(2)
    kz = ((h >= p["kz1_from"]) & (h < p["kz1_to"])) | ((h >= p["kz2_from"]) & (h < p["kz2_to"]))
    ok = kz & atr.notna() & d.al.notna()
    up = ok & swept_lo & disp_up & fvg_up & (d.close > d.al)
    dn = ok & swept_hi & disp_dn & fvg_dn & (d.close < d.ah)
    d["entry"] = np.where(up, 1, np.where(dn, -1, 0))
    d.loc[_day_count(d.entry != 0, day) > 1, "entry"] = 0
    d["stop"] = np.where(d.entry == 1, low_n - p["buffer_atr"] * atr, high_n + p["buffer_atr"] * atr)
    d["target"] = d.close + np.sign(d.entry) * p["rr"] * (d.close - d.stop).abs()
    return d


def scalp_2candle(d, p):
    """1-minute two-candle momentum scalp.
    BUY: candle 1 closes up (e.g. open 100, close 110); candle 2 OPENS above the middle of candle 1's body (> 105)
    and CLOSES above candle 1's close (> 110) -> the up-trend is confirmed, buy at the next candle's open.
    HOLD while the trend continues. EXIT at the first sign of reversal: the first candle that closes red, or closes
    below the previous candle's close -> out at the next candle's open (and a SELL can open at once if the mirror
    pattern is there). SELL is the exact mirror. No fixed target.
    Safety stop: beyond the 2 signal candles' low (buy) / high (sell) + stop_buffer_atr x ATR; the lot size comes from it.
    Settings: mid_frac (where in candle 1's body candle 2 must open, 0.5 = middle), min_body_atr (candle 1's body at
    least this x ATR, 0 = any), hours (server time)."""
    d = d.copy()
    atr = _atr(d); d["atr"] = atr
    o, c = d.open, d.close
    o1, c1 = o.shift(), c.shift()
    body1 = (c1 - o1)
    big = body1.abs() >= float(p["min_body_atr"]) * atr.shift()
    f = float(p["mid_frac"])
    up = (body1 > 0) & big & (o > o1 + f * body1) & (c > c1)
    dn = (body1 < 0) & big & (o < o1 + f * body1) & (c < c1)
    h = d.index.hour
    ok = (h >= p["hour_from"]) & (h < p["hour_to"]) & atr.notna()
    d["entry"] = np.where(up & ok, 1, np.where(dn & ok, -1, 0))
    d["exit_long"] = (c < o) | (c < c1)                 # first sign of reversal for a buy
    d["exit_short"] = (c > o) | (c > c1)                # ... and for a sell
    buf = float(p["stop_buffer_atr"]) * atr
    d["stop"] = np.where(d.entry == 1, np.minimum(d.low, d.low.shift()) - buf, np.maximum(d.high, d.high.shift()) + buf)
    d["target"] = np.nan                                 # no target: ride it until the trend fails
    return d

def gold_orb(d, p):
    """Gold opening-range breakout (research on your XM data, Dec 2025 - Dec 2026, and gold 2017-18).
    Range = high / low of the first `range_min` minutes after start_hour:start_min server time (03:00 XM time = when
    Shanghai gold trading opens). Then, for `window_min` minutes, the FIRST 5-minute close above the range -> BUY,
    below -> SELL (one trade a day). Stop = the other side of the range. No target: the trade is closed at
    eod_hour server time (22:00). On XM data: ~220 trades a year, about 40% winners, +0.5R a trade after the spread.
    Small account: stop_usd > 0 puts the stop that many $ away instead (e.g. 3 = $3 at 0.01 lot) and target_r > 0 adds a
    take-profit at that multiple (e.g. 5 = $15). Tested: $3 stop + $15 target +$0.2 to +$0.55 a trade; a $2 stop does not
    hold up (gold's normal noise is bigger than $2)."""
    d = d.copy()
    idx = d.index; day = idx.normalize(); tod = idx.hour * 60 + idx.minute
    s0 = int(p["start_hour"]) * 60 + int(p["start_min"]); r_end = s0 + int(p["range_min"])
    inr = (tod >= s0) & (tod < r_end)
    g = d[inr].groupby(day[inr]).agg(hi=("high", "max"), lo=("low", "min"), n=("high", "size"))
    need = max(1, int(p["range_min"]) // 5 - 1)                       # the range must really be there
    g = g[g.n >= need]
    hi = pd.Series(day.map(g.hi).values, index=idx); lo = pd.Series(day.map(g.lo).values, index=idx)
    after = (tod >= r_end) & (tod < r_end + int(p["window_min"]))
    e = np.where(after & (d.close > hi), 1, np.where(after & (d.close < lo), -1, 0))
    first = pd.Series((e != 0).astype(int), index=idx).groupby(day).cumsum().values
    d["entry"] = np.where(first == 1, e, 0)
    usd = float(p.get("stop_usd", 0) or 0)
    if usd > 0:                       # small account: fixed $ stop (0.01 lot of gold = $1 per $1 move) instead of the range
        d["stop"] = np.where(d.entry == 1, d.close - usd, np.where(d.entry == -1, d.close + usd, np.nan))
    else:
        d["stop"] = np.where(d.entry == 1, lo, np.where(d.entry == -1, hi, np.nan))
    tr = float(p.get("target_r", 0) or 0)
    d["target"] = d.close + np.sign(d.entry) * tr * (d.close - d.stop).abs() if tr > 0 else np.nan
    late = idx.hour >= int(p["eod_hour"])
    d["exit_long"] = late; d["exit_short"] = late
    return d


def gold_channel(d, p):
    """Gold channel breakout on 1-hour candles (trend following). BUY when the close breaks above the highest high
    of the last N candles, SELL below the lowest low. Stop = stop_atr x ATR(14); target = rr x the stop.
    On XM data +0.6R a trade (about 40 a year), on gold 2017-18 +0.3R."""
    d = d.copy()
    atr = _atr(d); N = int(p["N"])
    hh, ll = d.high.rolling(N).max().shift(), d.low.rolling(N).min().shift()
    d["entry"] = np.where(d.close > hh, 1, np.where(d.close < ll, -1, 0))
    dist = float(p["stop_atr"]) * atr
    d["stop"] = d.close - np.sign(d.entry) * dist
    d["target"] = d.close + np.sign(d.entry) * float(p["rr"]) * dist
    d.loc[d.entry == 0, ["stop", "target"]] = np.nan
    return d


def gold_price_action(d, p):
    """Price action (all the classic ideas together) on 30-minute gold candles:
    1. TREND: 1-hour close above a rising EMA 50 = up-trend (only buys); below a falling EMA 50 = down-trend (only sells).
    2. LEVEL: the candle touches a level that matters - yesterday's high / low, the Asian session's high / low
       (03:00-09:00 server, used after 09:00) or a round $10 price - and closes back on the right side of it.
    3. CANDLE: a bullish engulfing candle at support (bearish engulfing at resistance); pin bars too if use_pin = 1.
    4. SESSION: only London (10-13 server) and New York (15-19 server).
    Stop: beyond the signal candle's wick + 0.1 ATR. Target: rr x the risk. Closed at 22:00 server time if still open.
    Tested on your XM year + gold 2017-18: about break-even (+0.03 to +0.12R a trade) - not a proven edge."""
    d = d.copy(); idx = d.index; day = idx.normalize(); h = idx.hour
    a = _atr(d)
    h1 = d.resample("60min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    e50 = h1.close.ewm(span=50, adjust=False).mean()
    tr = pd.Series(np.where((h1.close > e50) & (e50 > e50.shift(5)), 1, np.where((h1.close < e50) & (e50 < e50.shift(5)), -1, 0)),
                   index=h1.index + pd.Timedelta(hours=1))                       # known once the hour has closed
    trend = tr.reindex(idx, method="ffill").fillna(0).values
    dly = d.groupby(day).agg(hi=("high", "max"), lo=("low", "min")).shift()
    m = (h >= 3) & (h < 9)
    asia = d[m].groupby(day[m]).agg(hi=("high", "max"), lo=("low", "min"))
    levels = [day.map(dly.hi).values, day.map(dly.lo).values,
              np.where(h >= 9, day.map(asia.hi).values, np.nan), np.where(h >= 9, day.map(asia.lo).values, np.nan)]
    o, hi, lo, c = d.open.values, d.high.values, d.low.values, d.close.values
    tol = float(p["tol_atr"]) * a.values; step = float(p["round_step"])
    sup = np.zeros(len(d), bool); res = np.zeros(len(d), bool)
    for lv in levels:
        lv = np.asarray(lv, float); ok = np.isfinite(lv); v = np.nan_to_num(lv)
        sup |= ok & ((np.abs(lo - v) <= tol) | (lo < v)) & (c > v) & (lo >= v - tol * 3)
        res |= ok & ((np.abs(hi - v) <= tol) | (hi > v)) & (c < v) & (hi <= v + tol * 3)
    rl = np.floor(lo / step) * step; ru = np.ceil(hi / step) * step
    sup |= (lo <= rl + tol) & (c > rl); res |= (hi >= ru - tol) & (c < ru)
    po, pc = np.r_[np.nan, o[:-1]], np.r_[np.nan, c[:-1]]
    bull = (pc < po) & (c > o) & (c >= po) & (o <= pc); bear = (pc > po) & (c < o) & (c <= po) & (o >= pc)
    if int(p["use_pin"]):
        rng = hi - lo; body = np.abs(c - o); lw = np.minimum(o, c) - lo; uw = hi - np.maximum(o, c)
        bull |= (lw >= 2 * body) & (lw >= 0.5 * rng) & (c >= lo + 0.6 * rng)
        bear |= (uw >= 2 * body) & (uw >= 0.5 * rng) & (c <= hi - 0.6 * rng)
    sess = ((h >= 10) & (h < 13)) | ((h >= 15) & (h < 19))
    d["entry"] = np.where(sess & (trend == 1) & sup & bull, 1, np.where(sess & (trend == -1) & res & bear, -1, 0))
    buf = 0.1 * a.values
    d["stop"] = np.where(d.entry == 1, lo - buf, np.where(d.entry == -1, hi + buf, np.nan))
    d["target"] = d.close + np.sign(d.entry) * float(p["rr"]) * (d.close - d.stop).abs()
    late = h >= 22
    d["exit_long"] = late; d["exit_short"] = late
    return d


# ------------------------------------------------------------------------------------------------- the "brain"
BRAIN_VOTERS = ["trend15", "trend5", "structure15", "vwap", "volume", "priceaction3", "ict5", "rsi1", "macd5"]
BRAIN_VOTERS_FAST = ["trend3", "trend5", "structure5", "vwap", "volume", "priceaction1", "ict5", "rsi1", "macd3"]


def _closed(s, tf, idx):
    """A higher-timeframe value is only known once its bar has closed."""
    s = s.copy(); s.index = s.index + pd.Timedelta(minutes=tf)
    return s.reindex(idx, method="ffill")


def _rs(d, m):
    g = d.resample(f"{m}min")
    return pd.DataFrame({"open": g.open.first(), "high": g.high.max(), "low": g.low.min(), "close": g.close.last(),
                         "volume": g.volume.sum()}).dropna()


def brain_votes(d, fast=False):
    """The 9 voters on 1-minute gold, each +1 (buy) / -1 (sell) / 0, using only closed candles of each timeframe.
    fast=False: trend on 15 and 5 min, structure 15 min, price action 3 min, MACD 5 min.
    fast=True : everything on 1, 3 and 5 minutes - trend on 3 and 5 min, structure 5 min, price action 1 min, MACD 3 min."""
    T1, T2, S, M, P = (3, 5, 5, 3, 1) if fast else (15, 5, 15, 5, 3)
    i1 = d.index; V = {}
    ema = lambda x, n: x.ewm(span=n, adjust=False).mean()
    R = lambda m: d if m == 1 else _rs(d, m)
    C = lambda s, m: s if m == 1 else _closed(s, m, i1)
    ta, tb, ms, mm, mp = R(T1), R(T2), R(S), R(M), R(P)
    V[f"trend{T1}"] = C(np.sign(ema(ta.close, 20) - ema(ta.close, 50)), T1)
    V[f"trend{T2}"] = C(np.sign(ema(tb.close, 20) - ema(tb.close, 50)), T2)
    hi, lo = ms.high, ms.low
    swh = hi.where(hi == hi.rolling(5, center=True).max()).shift(2); swl = lo.where(lo == lo.rolling(5, center=True).min()).shift(2)
    sh, sl = swh.ffill(), swl.ffill()
    shp = swh.dropna().shift().reindex(ms.index).ffill(); slp = swl.dropna().shift().reindex(ms.index).ffill()
    V[f"structure{S}"] = C(pd.Series(np.where((sh > shp) & (sl > slp), 1, np.where((sh < shp) & (sl < slp), -1, 0)), index=ms.index), S)
    day = i1.normalize(); tp = (d.high + d.low + d.close) / 3; vol = d.volume.clip(lower=1)
    vwap = (tp * vol).groupby(day).cumsum() / vol.groupby(day).cumsum()
    V["vwap"] = pd.Series(np.where((d.close > vwap) & (vwap > vwap.shift(5)), 1, np.where((d.close < vwap) & (vwap < vwap.shift(5)), -1, 0)), index=i1)
    spike = d.volume > 1.5 * d.volume.rolling(20).mean().shift()
    V["volume"] = pd.Series(np.where(spike & (d.close > d.open), 1, np.where(spike & (d.close < d.open), -1, 0)), index=i1)
    r3 = (mp.close - mp.low) / (mp.high - mp.low).replace(0, np.nan); po, pc = mp.open.shift(), mp.close.shift()
    eu = (pc < po) & (mp.close > mp.open) & (mp.close >= po); ed = (pc > po) & (mp.close < mp.open) & (mp.close <= po)
    V[f"priceaction{P}"] = C(pd.Series(np.where((r3 > 0.7) | eu, 1, np.where((r3 < 0.3) | ed, -1, 0)), index=mp.index), P)
    m5 = _rs(d, 5); a5 = _atr(m5); body = m5.close.shift() - m5.open.shift()
    fu = (m5.low > m5.high.shift(2)) & (body > 0.7 * a5) & (m5.low.rolling(12).min() < m5.low.rolling(48).min().shift(12))
    fd = (m5.high < m5.low.shift(2)) & (-body > 0.7 * a5) & (m5.high.rolling(12).max() > m5.high.rolling(48).max().shift(12))
    V["ict5"] = _closed(pd.Series(np.where(fu, 1, np.where(fd, -1, 0)), index=m5.index).replace(0, np.nan).ffill(limit=6).fillna(0), 5, i1)
    r = _rsi(d.close); V["rsi1"] = pd.Series(np.where(r > 55, 1, np.where(r < 45, -1, 0)), index=i1)
    macd = ema(mm.close, 12) - ema(mm.close, 26); hist = macd - ema(macd, 9)
    V[f"macd{M}"] = C(pd.Series(np.where((hist > 0) & (hist > hist.shift()), 1, np.where((hist < 0) & (hist < hist.shift()), -1, 0)), index=mm.index), M)
    cols = BRAIN_VOTERS_FAST if fast else BRAIN_VOTERS
    return pd.DataFrame(V).reindex(columns=cols).fillna(0).astype(int), _closed(a5, 5, i1)


def brain(d, p):
    """The brain (EXPERIMENTAL): 9 voters on gold, each votes buy (+1), sell (-1) or nothing.
    fast_voters 1 (default): every voter on 1, 3 and 5-minute candles - 3 and 5-min trend, 5-min structure, VWAP,
    volume spike, 1-min price action, 5-min ICT sweep + fair value gap, 1-min RSI, 3-min MACD.
    fast_voters 0: the older, slower set - 15 and 5-min trend, 15-min structure, 3-min price action, 5-min MACD.
    count_mode 1 (default): BUY when at least `enter` voters say BUY (7 of 9; SELL votes do not cancel them) in
    `entry_need` of the last 3 minutes (2 = 2 of 3); HOLD until `exit_count` voters (7) say SELL in 2 of 3 - which can
    open the SELL. Mirror for sells. count_mode 0: the net score (BUY minus SELL votes) must reach `enter`; close when
    it turns to `exit_at` (-3). No fixed target.
    Safety stop stop_atr x the 5-minute ATR, but never more than `max_stop` dollars of gold price ($4 = $4 loss at
    0.01 lot); if the account's risk per trade is smaller, the app pulls the stop in to fit it (`fit_stop` 1).
    After a losing trade it waits `wait_after_loss` minutes (3) before the next entry.
    Tested on your XM gold year (fast voters, 7 BUY / 7 SELL, $4 stop, 3-min pause): about 6 trades a day, 13% win,
    avg win ~$29 / avg loss ~$3.70, about +$700 over the year, 10 of 13 months up, worst drop ~$500.
    It LOST on gold 2017-18 - experimental, demo only. Expect long runs of small losses before a big win."""
    V, a5 = brain_votes(d, fast=bool(int(p.get("fast_voters", 0) or 0)))
    return _brain_rules(d, V, a5, p)


def _adx_dmi5(d, m=5):
    """m-minute ADX / DMI (Brain v2 uses 3 minutes): +1 when +DI > -DI and ADX > 20 (a real up-trend), -1 the other
    way, 0 = no trend."""
    m5 = _rs(d, m); h, l, c = m5.high, m5.low, m5.close
    upm, dnm = h.diff(), -l.diff()
    pdm = np.where((upm > dnm) & (upm > 0), upm, 0.0); ndm = np.where((dnm > upm) & (dnm > 0), dnm, 0.0)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1); atr14 = tr.ewm(alpha=1 / 14, adjust=False).mean()
    pdi = 100 * pd.Series(pdm, index=m5.index).ewm(alpha=1 / 14, adjust=False).mean() / atr14
    ndi = 100 * pd.Series(ndm, index=m5.index).ewm(alpha=1 / 14, adjust=False).mean() / atr14
    adx = (100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)).ewm(alpha=1 / 14, adjust=False).mean()
    v = pd.Series(np.where((pdi > ndi) & (adx > 20), 1, np.where((ndi > pdi) & (adx > 20), -1, 0)), index=m5.index)
    return _closed(v, m, d.index).fillna(0).astype(int)


def _volume3(d, n=3, k=1.5):
    """Volume over the last 3 minutes together: +1 when their total is more than 1.5x a normal 3 minutes and price rose over
    them, -1 when it fell, 0 otherwise. Steadier than a single 1-minute spike (one big order)."""
    v = d.volume; vn = v.rolling(n).sum(); normal = (v.rolling(100).mean() * n).shift(n); move = d.close - d.open.shift(n - 1)
    big = vn > k * normal
    return pd.Series(np.where(big & (move > 0), 1, np.where(big & (move < 0), -1, 0)), index=d.index)


BRAIN2_VOTERS = ["trend3", "trend10", "structure5", "adx3", "priceaction1", "priceaction3", "rsi1", "volume3"]


def brain2_votes(d, adx_min=3):
    """Brain v2's 8 voters, each +1 / -1 / 0, from closed candles only. ADX on `adx_min`-minute candles (3)."""
    adx_min = int(adx_min or 3)
    Vf, a5 = brain_votes(d, fast=True); Vs, _ = brain_votes(d, fast=False)
    m10 = _rs(d, 10); ema = lambda x, n: x.ewm(span=n, adjust=False).mean()
    trend10 = _closed(np.sign(ema(m10.close, 20) - ema(m10.close, 50)), 10, d.index)       # faster than the 15-min trend
    V = pd.DataFrame({"trend3": Vf["trend3"], "trend10": trend10, "structure5": Vf["structure5"], f"adx{adx_min}": _adx_dmi5(d, adx_min),
                      "priceaction1": Vf["priceaction1"], "priceaction3": Vs["priceaction3"], "rsi1": Vf["rsi1"], "volume3": _volume3(d)})
    cols = [f"adx{adx_min}" if c == "adx3" else c for c in BRAIN2_VOTERS]
    return V[cols].fillna(0).astype(int), a5


def brain2(d, p):
    """Brain v2 (EXPERIMENTAL): 8 voters on gold - 3-min trend, 10-min trend (20/50 EMA; it replaced the slower
    15-min trend - turns ~40% sooner, same profit in the test, better after Aug), 5-min structure (higher highs / lower
    lows), 3-min ADX/DMI (is there a real trend and which side is stronger; `adx_min` 3 - was 5 min), 1-min and 3-min price action (candle
    strength / engulfing), 1-min RSI and 3-minute volume (total of the last 3 minutes vs normal; replaced the 1-min
    spike - +$1,946 instead of +$1,590 over the test year, better after Aug). Each votes buy (+1), sell (-1) or nothing.
    BUY when at least `enter` voters (7 of 8) say BUY in `entry_need` of the last 3 minutes (2 = 2 of 3); HOLD until
    `exit_count` (7) say SELL in 2 of 3 - which can open the SELL. Mirror for sells. No fixed target.
    Safety stop stop_atr x the 5-minute ATR, never more than `max_stop` dollars ($4 = $4 at 0.01 lot); pulled in to
    fit the max loss per trade if needed (`fit_stop` 1). After a losing trade it waits `wait_after_loss` minutes (3).
    PROFIT LOCK: once a trade has been `lock_at` dollars in profit ($20), its stop moves to keep at least `lock_to`
    ($8) - a trade that reached +$20 can no longer end in a loss (0 = off). Tested: +$1,631 over the year instead of
    +$2,035, win rate 21% instead of 14%, worst drop $203 instead of $253.
    MARKET CHECK: new trades only when the 5-minute swing (ATR) is at least `min_swing_x` (8) times the spread; in
    quiet markets it sits out. Tested 2022-2026: 5-year result +$1,797 instead of +$513, worst drop $404 instead of
    $2,033, 2022-24 about break-even instead of -$1,677 (0 = off).
    NO NEW TRADES FROM 18:00 SERVER TIME (`hour_to` 18 = 21:30 IST in winter, 20:30 IST in summer; open trades are
    still managed): trades opened later lost money in 2022-25 AND in 2026 (thin late-US-session drift). 5 years +$2,390
    instead of +$2,108, worst drop $206 instead of $242, every year equal or better (chosen on 2022-25, checked on 2026).
    ADX ON 3-MIN CANDLES (Dec 2026): chosen on 2022-25 from 26 candle-size changes (one voter at a time), checked on
    2026: 2022-25 +$367 instead of +$161, 2026 +$1,741 instead of +$1,635, 5 years +$2,108 instead of +$1,797, worst
    drop $242 instead of $404 (all with the market check). Every other voter was already at or near its best size.
    Found by a search of ~40,000 voter sets on the months before Aug 2026, checked after: about 4 trades a day, 14% win,
    avg win ~$37 / avg loss ~$3.70, about +$2,000 over the XM gold year at $4 risk, worst drop ~$250, every quarter
    up; after Aug +$578. Gold 2017-18 still lost (-$0.51 a trade) - experimental, demo only."""
    V, a5 = brain2_votes(d, p.get("adx_min", 3))
    return _brain_rules(d, V, a5, p)


def _brain_rules(d, V, a5, p):
    """Shared by both brains: votes -> entries, stop and exits."""
    d = d.copy()
    score = V.sum(axis=1)
    for c in V:
        d["v_" + c] = V[c].values
    d["score"] = score.values
    h = d.index.hour
    ok = (h >= p["hour_from"]) & (h < p["hour_to"]) & np.isfinite(a5.values)
    e = int(p["enter"]); x = int(p["exit_at"])
    en, xn = int(p.get("entry_need", 1)), int(p.get("exit_need", 1))
    w_e, w_x = (1 if en <= 1 else 3), (1 if xn <= 1 else 3)
    nb, ns = (V > 0).sum(axis=1), (V < 0).sum(axis=1)                    # how many voters say BUY / SELL
    d["buys"] = nb.values; d["sells"] = ns.values
    counts = bool(int(p.get("count_mode", 0) or 0))
    if counts:      # count the BUY votes on their own: a few SELL votes do not cancel them
        up = ((nb >= e) & (nb > ns)).astype(int).rolling(w_e).sum() >= en; dn = ((ns >= e) & (ns > nb)).astype(int).rolling(w_e).sum() >= en
    else:           # net score = BUY votes minus SELL votes
        up = (score >= e).astype(int).rolling(w_e).sum() >= en; dn = (score <= -e).astype(int).rolling(w_e).sum() >= en
    # MARKET CHECK: only trade when gold's 5-minute swing (ATR) is at least `min_swing_x` times the spread - in quiet
    # markets the spread eats the edge (Brain v2 lost in 2022-24 without it). 0 = off.
    if "spread" in d:
        sp_price = d["spread"].astype(float).values * float(p.get("point", 0.01))
        d["swing_x"] = np.where(sp_price > 0, a5.values / np.where(sp_price > 0, sp_price, 1.0), np.nan)
    else:
        d["swing_x"] = np.nan
    mx = float(p.get("min_swing_x", 0) or 0)
    if mx > 0:
        ok = ok & ~(np.nan_to_num(d["swing_x"].values, nan=0.0) < mx)
    d["entry"] = np.where(ok & up.values, 1, np.where(ok & dn.values, -1, 0))
    dist = float(p["stop_atr"]) * a5.values
    if float(p.get("max_stop", 0) or 0) > 0:                                # never a wider stop than max_stop dollars of price
        dist = np.minimum(dist, float(p["max_stop"]))
    d["stop"] = np.where(d.entry != 0, d.close - np.sign(d.entry) * dist, np.nan)
    d["target"] = np.nan
    if counts:      # hold a BUY until `exit_count` voters say SELL (and the other way round)
        xc = int(p.get("exit_count", e))
        d["exit_long"] = ((ns >= xc).astype(int).rolling(w_x).sum() >= xn).values
        d["exit_short"] = ((nb >= xc).astype(int).rolling(w_x).sum() >= xn).values
    else:
        d["exit_long"] = ((score <= x).astype(int).rolling(w_x).sum() >= xn).values      # reversal confirmed
        d["exit_short"] = ((score >= -x).astype(int).rolling(w_x).sum() >= xn).values
    return d


PARTNERS = {"eu_close": "EURUSD", "si_close": "SILVER"}       # need_partner: the dollar and silver next to gold


def add_partners(bars, fetch):
    """bars + the closes of EURUSD and SILVER on the same minutes (fetch(symbol) -> bars or None; gaps up to 5 min filled)."""
    out = bars.copy()
    for col, sym in PARTNERS.items():
        try:
            x = fetch(sym)
        except Exception:
            x = None
        out[col] = x["close"].reindex(out.index).ffill(limit=5).values if x is not None and len(x) else np.nan
    return out


def vwap_brain(d, p):
    """VWAP brain (5-min candles, gold): the Signals page's VWAP method as its own engine, next to Brain v2.
    READING on every closed 5-min candle (session VWAP from server midnight, with +-2 standard-deviation bands):
      BUY  when price is above VWAP and VWAP is rising (vs 5 candles ago) and price is not beyond +2 sd (stretched);
      SELL when price is below VWAP and VWAP is not rising and price is not beyond -2 sd; otherwise WAIT.
    STEADY SIGNAL (signals.latch): a BUY stays on through WAIT readings until the reading turns SELL, or a 5-min candle
    closes below the level the reading gave when it started (VWAP - 0.3 ATR, or 0.5 ATR below price) - the idea failed.
    TRADE: when the steady signal TURNS buy / sell in a busy market (`min_swing_x`), or when the market TURNS busy while
    the signal is on (`enter_when_busy`, the user's idea: +$2,255 over 5 years instead of +$1,119) - and before
    `hour_to`; stop min(1.5 x 5-min ATR, $4); no target - the trade is closed when the steady signal ends; lock +$8 at
    +$20; 10-min pause after a loss. 5 years of XM gold (picked from 5,704 versions of the Signals methods): +$1,119,
    every year but 2022 up, 42/60 months up; next to Brain v2 the two together made +$3,509 vs +$2,390 (correlation 0.23)."""
    from . import signals as sig
    d = d.copy(); idx = d.index
    m5 = _rs(d, 5)
    tp = (m5.high + m5.low + m5.close) / 3; v = m5.volume.replace(0, np.nan).fillna(1.0)
    key = m5.index.normalize().values
    cv = v.groupby(key).cumsum(); vw = (tp * v).groupby(key).cumsum() / cv
    sd = np.sqrt(((tp - vw) ** 2 * v).groupby(key).cumsum() / cv)
    A = sig.atr(m5.rename(columns={})).values
    px, vwv, sdv = m5.close.values, vw.values, sd.values
    rising = np.r_[np.zeros(5, bool), (vwv[5:] - vwv[:-5]) > 0]
    buy = (px > vwv) & rising & ~(px > vwv + 2 * sdv)
    sell = (px < vwv) & ~rising & ~(px < vwv - 2 * sdv)
    raw = np.where(buy, 1, np.where(sell, -1, 0)).astype(np.int8)
    bs = np.where(buy, np.minimum(vwv - 0.3 * A, px - 0.5 * A), np.nan)
    ss = np.where(sell, np.maximum(vwv + 0.3 * A, px + 0.5 * A), np.nan)
    side5, _, _ = sig.latch(raw, bs, ss, px)
    # TIMING MATTERS here (tested): the 5-min reading is used on the candle's LAST 1-min bar (minute 5 of 5) - once that
    # minute has closed the 5-min candle is complete, so the trade goes in right at the 5-min close. One minute later
    # cut the 5-year result from +$1,119 to +$389, two minutes later to a loss.
    s5 = pd.Series(side5.astype(float), index=m5.index + pd.Timedelta(minutes=4))
    side = s5.reindex(idx, method="ffill").fillna(0).values.astype(int)    # live, a half-built 5-min candle sits past the last row
    d["vwap"] = pd.Series(vwv, index=m5.index + pd.Timedelta(minutes=4)).reindex(idx, method="ffill").values
    a5 = _closed(_atr(_rs(d, 5)), 5, idx)
    h = idx.hour
    ok = (h >= p["hour_from"]) & (h < p["hour_to"]) & np.isfinite(a5.values)
    mx = float(p.get("min_swing_x", 0) or 0)
    if "spread" in d:
        sp_price = d["spread"].astype(float).values * float(p.get("point", 0.01))
        d["swing_x"] = np.where(sp_price > 0, a5.values / np.where(sp_price > 0, sp_price, 1.0), np.nan)
        if mx > 0:
            ok = ok & ~(np.nan_to_num(d["swing_x"].values, nan=0.0) < mx)
    prev = np.r_[0, side[:-1]]
    new = (side != 0) & (side != prev)
    # ...or the market TURNS busy while the signal is on (checked on each 5-min close, i.e. the candle's last minute):
    # a signal that started in a quiet market is taken once the market gets busy. 5 years: +$2,255 instead of +$1,119.
    late = np.zeros(len(idx), bool)
    if int(p.get("enter_when_busy", 1) or 0) and "swing_x" in d and mx > 0:
        pos = np.nonzero(idx.minute % 5 == 4)[0]
        b_e = np.nan_to_num(d["swing_x"].values[pos], nan=0.0) >= mx; s_e = side[pos]
        late[pos] = (s_e != 0) & b_e & ~np.r_[False, b_e[:-1]] & (s_e == np.r_[0, s_e[:-1]])
    d["vwap_side"] = side
    # --- options (tested on 5 years of XM gold, 0.01 lot): skip_va = no new trade while price is inside YESTERDAY's value area
    # (the 70% of yesterday's tick volume around its most-traded price - there gold tends to swing back and forth and the trend
    # signal gets whipsawed): +$2,296 from 2,039 trades vs +$2,247 from 3,901, worst drop $259 vs $341. need_cvd = the
    # session's cumulative tick-volume delta (close position in the candle x tick volume) must have moved the trade's way over
    # the last 30 minutes: with skip_va +$2,196, worst drop $167. Tick volume is the broker's quote count, not real volume.
    C1, H1, L1 = d.close.values, d.high.values, d.low.values
    vol1 = d.volume.values.astype(float) if "volume" in d else np.ones(len(d))
    vw1 = np.where(vol1 > 0, vol1, 1.0); dkey = idx.normalize().values
    va_lo = np.full(len(d), np.nan); va_hi = np.full(len(d), np.nan); poc_ = np.full(len(d), np.nan)
    days = pd.unique(dkey); prev = None
    starts = np.searchsorted(dkey, days); ends_ = np.r_[starts[1:], len(d)]
    for j, (a0, a1) in enumerate(zip(starts, ends_)):
        if prev is not None and j >= 2:            # day 0 of the data may be cut short, so day 1 has no reliable "yesterday"
            va_lo[a0:a1], va_hi[a0:a1], poc_[a0:a1] = prev
        b_ = np.round(C1[a0:a1]); u, inv = np.unique(b_, return_inverse=True); w = np.bincount(inv, vw1[a0:a1])
        o = np.argsort(-w, kind="stable"); cum = np.cumsum(w[o]) / w.sum(); inva = u[o[:np.searchsorted(cum, 0.7) + 1]]
        prev = (inva.min(), inva.max(), u[o[0]])
    d["va_lo"], d["va_hi"], d["poc"] = va_lo, va_hi, poc_
    rng1 = H1 - L1
    clv = np.where(rng1 > 0, ((C1 - L1) - (H1 - C1)) / np.where(rng1 > 0, rng1, 1.0), 0.0)
    cvd = pd.Series(clv * vol1, index=idx).groupby(dkey).cumsum()
    d["cvd30"] = (cvd - cvd.shift(30)).values
    want = ok & (new | late)
    inside = (C1 >= va_lo) & (C1 <= va_hi)
    block = np.full(len(d), "", dtype=object)
    if int(p.get("skip_va", 0) or 0):
        b1 = want & inside
        block[b1] = [f"inside yesterday's value area {lo:.2f} - {hi:.2f}" for lo, hi in zip(va_lo[b1], va_hi[b1])]
        want = want & ~inside
    if int(p.get("need_cvd", 0) or 0):
        b2 = want & ~(np.sign(np.nan_to_num(d["cvd30"].values)) == side)
        block[b2] = "tick-volume delta (CVD, 30 min) is against the trade"
        want = want & ~b2
    # need_partner: the dollar (EURUSD) OR silver must have moved the gold trade's way over the last 60 minutes (EURUSD up =
    # dollar weaker = good for a gold BUY). Gold moves with no partner behind them were the weakest. 5 years with skip_va +
    # need_cvd: +$2,285 from about 1.1 trades a day, worst drop $142, every year 2022-2026 up. Needs the columns eu_close /
    # si_close (added by add_partners); if a partner's price is missing the check does not block.
    for col, out in (("eu_close", "eu_chg"), ("si_close", "si_chg")):
        if col in d:
            x = d[col].astype(float); d[out] = ((x / x.shift(60) - 1) * 100).values
        else:
            d[out] = np.nan
    if int(p.get("need_partner", 0) or 0):
        eu, si = d["eu_chg"].values, d["si_chg"].values
        known = np.isfinite(eu) | np.isfinite(si)
        agree = (np.sign(np.nan_to_num(eu)) == side) | (np.sign(np.nan_to_num(si)) == side)
        b3 = want & known & ~agree
        word_ = np.where(side > 0, "rose", "fell")
        block[b3] = [f"neither the dollar nor silver backs it (last hour: EURUSD {e:+.2f}%, silver {s:+.2f}%)"
                     for e, s in zip(np.nan_to_num(eu[b3]), np.nan_to_num(si[b3]))]
        want = want & ~b3
    d["vwap_block"] = block
    d["entry"] = np.where(want, side, 0)
    dist = np.minimum(float(p["stop_atr"]) * a5.values, float(p.get("max_stop", 0) or 1e9) if float(p.get("max_stop", 0) or 0) > 0 else 1e9)
    d["stop"] = np.where(d.entry != 0, d.close - np.sign(d.entry) * dist, np.nan)
    d["target"] = np.nan
    d["exit_long"] = side <= 0
    d["exit_short"] = side >= 0
    return d


def _smc_events(h, l, c, k=2):
    """Market structure on one timeframe, known at each candle's CLOSE (no look-ahead): fractal swings confirmed
    `k` candles later; BOS / CHoCH = a close beyond the last confirmed swing (+1 up / -1 down); sweep = a candle that
    trades beyond a swing confirmed before it and closes back inside (+1 sell-side swept = bullish / -1).
    Returns (bos, choch, sweep, last swing low, last swing high) per candle."""
    n = len(h); bos = np.zeros(n, np.int8); ch = np.zeros(n, np.int8); sw = np.zeros(n, np.int8)
    SL = np.full(n, np.nan); SH = np.full(n, np.nan)
    lh = ll = np.nan; uh = ul = False; trend = 0
    for i in range(n):
        j = i - k
        if j >= k:
            w_h, w_l = h[j - k:j + k + 1], l[j - k:j + k + 1]
            if h[j] >= w_h.max() and h[j] > h[j - k:j].max():
                lh, uh = h[j], False
            if l[j] <= w_l.min() and l[j] < l[j - k:j].min():
                ll, ul = l[j], False
        SL[i], SH[i] = ll, lh
        if lh == lh and not uh and c[i] > lh:
            if trend >= 0: bos[i] = 1
            else: ch[i] = 1
            trend, uh = 1, True
        elif ll == ll and not ul and c[i] < ll:
            if trend <= 0: bos[i] = -1
            else: ch[i] = -1
            trend, ul = -1, True
        if i >= 3:
            pl, ph = SL[i - 3], SH[i - 3]
            if pl == pl and l[i] < pl and c[i] > pl: sw[i] = 1
            elif ph == ph and h[i] > ph and c[i] < ph: sw[i] = -1
    return bos, ch, sw, SL, SH


def _smc_bars(d, m):
    D = d.resample(f"{m}min", label="left", closed="left").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    h, l, c = (D[x].values.astype(float) for x in ("high", "low", "close"))
    pc = np.r_[c[0], c[:-1]]
    atr = pd.Series(np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))).ewm(span=14, adjust=False).mean().values
    return D, h, l, c, atr


def smc_topdown(d, p):
    """SMC / ICT top-down (gold, 1-min bars; OFF by default). 1) BIAS on 4-hour candles: the last break of structure
    (BOS / CHoCH) and the EMA50 slope must agree - otherwise sideways, no trades. 2) On 15-min candles a liquidity
    SWEEP in that direction (for a buy: a candle dips below a swing low and closes back above it), then within
    `fvg_window` candles a FAIR VALUE GAP in the same direction (at least `min_fvg` x ATR). 3) Wait up to `expiry`
    15-min candles for price to come back INTO the gap. 4) Enter on a 1-minute CHoCH in the bias direction within
    `confirm_min` minutes of that retest (cancelled if a 1-min candle closes beyond the sweep first). STOP just beyond
    the sweep (+0.1 x 15-min ATR + spread); TARGET 1:3 (the strategy's reward:risk, default 3). No other exit, no lock,
    holds overnight. 5 years of XM gold (2022-2026): 662 trades (~11 a month), 30% won, +0.16R a trade, every year up
    (+28 / +10 / +20 / +15 / +32 R), worst drop 25R, losing runs up to 16. Its stops are wide (typical $7.50, 1 in 10
    over $23 of gold price), so it needs a few thousand dollars at 0.5-1% risk - on a small account most trades are
    skipped (the smallest lot would lose more than allowed)."""
    d = d.copy(); idx = d.index; n = len(d)
    O, H, L, C = (d[x].values.astype(float) for x in ("open", "high", "low", "close"))
    SP = d["spread"].values.astype(float) * float(p.get("point", 0.01)) if "spread" in d else np.zeros(n)
    k_end = lambda D, m: pd.Series(np.arange(len(D)), index=D.index + pd.Timedelta(minutes=m - 1))   # a bar is known at its last minute
    # 1) 4-hour bias
    D4, h4, l4, c4, _ = _smc_bars(d, 240)
    b4, ch4, _, _, _ = _smc_events(h4, l4, c4)
    tr4 = pd.Series(np.where(b4 != 0, b4, np.where(ch4 != 0, ch4, np.nan))).ffill().fillna(0).values
    ema = pd.Series(c4).ewm(span=50, adjust=False).mean().values
    slope = np.sign(ema - np.r_[ema[:5], ema[:-5]])
    bias = pd.Series(np.where(tr4 == slope, tr4, 0).astype(float), index=D4.index + pd.Timedelta(minutes=239)).reindex(idx, method="ffill").fillna(0).values.astype(int)
    # 2) 15-min sweeps / gaps, 1-min CHoCH
    D15, h15, l15, c15, a15 = _smc_bars(d, 15)
    _, _, sw15, _, _ = _smc_events(h15, l15, c15)
    end15 = np.searchsorted(idx.values, (D15.index + pd.Timedelta(minutes=14)).values)
    _, ch1, _, _, _ = _smc_events(H, L, C)
    fw, exp_, cm = int(p.get("fvg_window", 12)), int(p.get("expiry", 24)), int(p.get("confirm_min", 60))
    mf, mx, rr = float(p.get("min_fvg", 0.2)), float(p.get("max_stop_atr", 4.0)), float(p.get("rr", 3.0))
    entry = np.zeros(n, int); stop = np.full(n, np.nan); target = np.full(n, np.nan)
    busy_until = -1; step = "no 15-min sweep in the 4-hour trend's direction yet"; zone = (np.nan, np.nan)
    for i in range(2, len(D15) - 1):
        s = int(sw15[i]); e1 = int(end15[i])
        if s == 0 or e1 >= n or e1 <= busy_until or bias[e1] != s:
            continue
        sweep = l15[i] if s > 0 else h15[i]; word = "BUY" if s > 0 else "SELL"
        z = None
        for j in range(i + 2, min(i + 2 + fw, len(D15))):
            if end15[j] >= n:
                step = f"{word} idea: sweep at {sweep:.2f} ({idx[e1]:%d %b %H:%M}) - waiting for a 15-min fair value gap"; break
            if s > 0 and l15[j] > h15[j - 2] and l15[j] - h15[j - 2] >= mf * a15[j]:
                z = (h15[j - 2], l15[j], j); break
            if s < 0 and h15[j] < l15[j - 2] and l15[j - 2] - h15[j] >= mf * a15[j]:
                z = (h15[j], l15[j - 2], j); break
            if (s > 0 and l15[j] < sweep) or (s < 0 and h15[j] > sweep):
                break
        if z is None:
            continue
        zb, zt, j = z; start = int(end15[j]) + 1; last = int(end15[min(j + exp_, len(D15) - 1)])
        stop_t = min(last, n - 2) if last < n else n
        if start >= n:
            step = f"{word} idea: gap {zb:.2f} - {zt:.2f} just formed - waiting for price to come back into it"; zone = (zb, zt); continue
        seg = slice(start, min(stop_t, n))
        touch = np.nonzero((L[seg] <= zt) if s > 0 else (H[seg] >= zb))[0]
        if len(touch) == 0:
            if stop_t >= n - 1:
                step = f"{word} idea: gap {zb:.2f} - {zt:.2f} - waiting for price to come back into it"; zone = (zb, zt)
            continue
        t0 = start + int(touch[0]); seg2 = np.arange(t0, min(t0 + cm, stop_t, n))
        bad = np.nonzero((C[seg2] < sweep) if s > 0 else (C[seg2] > sweep))[0]; ok = np.nonzero(ch1[seg2] == s)[0]
        if len(ok) == 0 or (len(bad) and bad[0] < ok[0]):
            if len(bad) == 0 and t0 + cm >= n and stop_t >= n - 1:
                step = f"{word} idea: price is back in the gap {zb:.2f} - {zt:.2f} - waiting for a 1-min CHoCH {'up' if s > 0 else 'down'}"; zone = (zb, zt)
            continue
        q = int(seg2[ok[0]])                                     # the CHoCH candle: trade at the next price
        est = (O[q + 1] if q + 1 < n else C[q]) + (SP[q] if s > 0 else 0.0)
        stp = sweep - s * (0.1 * a15[i] + SP[q]); risk = (est - stp) * s
        if risk <= 3 * SP[q] or risk > mx * a15[i]:
            continue
        entry[q], stop[q], target[q] = s, stp, est + s * rr * risk
        # follow the trade the way the backtest does, so the next idea waits until this one is over
        m_ = q + 1; tgt = est + s * rr * risk
        while m_ < n:
            lo = L[m_] if s > 0 else L[m_] + SP[m_]; hi = H[m_] if s > 0 else H[m_] + SP[m_]
            if (s > 0 and (lo <= stp or hi >= tgt)) or (s < 0 and (hi >= stp or lo <= tgt)):
                break
            m_ += 1
        busy_until = m_
        if m_ >= n:
            step = f"{word} trade from {idx[q]:%d %b %H:%M}: stop {stp:.2f}, target {tgt:.2f}"; zone = (zb, zt)
    if bias[-1] == 0:
        step = "4-hour trend: SIDEWAYS (structure and EMA50 slope disagree) - no trades"
    d["entry"] = entry; d["stop"] = stop; d["target"] = target
    d["exit_long"] = False; d["exit_short"] = False
    d["smc_bias"] = bias; d["smc_step"] = ""; d.iloc[-1, d.columns.get_loc("smc_step")] = step
    d["smc_zone_lo"], d["smc_zone_hi"] = zone
    return d


STRATEGIES = {
    "FX_GOLD_ORB": dict(fn=gold_orb, name="Gold opening-range breakout (03:00 server, 45 min)", main=True, tf="M5", symbols=["XAUUSD"],
                        params=dict(start_hour=3, start_min=0, range_min=45, window_min=120, eod_hour=22, stop_usd=0.0, target_r=0.0)),
    "FX_BRAIN": dict(fn=brain, name="Brain (experimental): 9 fast voters on 1/3/5-min gold, buy at 7 BUY, hold until 7 SELL", main=True,
                     tf="M1", bars=4000, symbols=["XAUUSD"], params=dict(enter=7, count_mode=1, exit_count=7, fast_voters=1, entry_need=2, exit_at=-3, exit_need=2, stop_atr=1.5, max_stop=4.0,
                                                                         fit_stop=1, wait_after_loss=3, hour_from=0, hour_to=24)),
    "FX_BRAIN2": dict(fn=brain2, name="Brain v2: 8 voters (3/10-min trend, structure, 3-min ADX, 1/3-min price action, RSI, 3-min volume), buy at 7 of 8", main=True,
                      tf="M1", bars=4000, symbols=["XAUUSD"], params=dict(enter=7, count_mode=1, exit_count=7, entry_need=2, exit_at=-3, exit_need=2,
                                                                          stop_atr=1.5, max_stop=4.0, fit_stop=1, wait_after_loss=3, lock_at=20.0, lock_to=8.0,
                                                                          min_swing_x=8.0, point=0.01, adx_min=3,
                                                                          hour_from=0, hour_to=18)),
    "FX_VWAP5": dict(fn=vwap_brain, name="VWAP brain: 5-min session VWAP, steady signal, runs next to Brain v2", main=True,
                     tf="M1", bars=6000, symbols=["XAUUSD"], params=dict(stop_atr=1.5, max_stop=4.0, fit_stop=1, wait_after_loss=10, lock_at=20.0,
                                                                         lock_to=8.0, min_swing_x=8.0, enter_when_busy=1, point=0.01, hour_from=0, hour_to=21,
                                                                         be_at=0.0, skip_va=0, need_cvd=0, need_partner=0)),
    "FX_SMC_TD": dict(fn=smc_topdown, name="SMC top-down: 4h trend, 15-min sweep + FVG retest, 1-min CHoCH, 1:3 (needs a few $1000s)", main=True,
                      tf="M1", bars=60000, symbols=["XAUUSD"],
                      cfg=dict(rr=3.0, risk_usd=25.0, capital_pct=100.0, daily_loss_pct=100.0, together_pct=100.0, max_open=1, virtual_usd=50.0),
                      params=dict(fvg_window=12, expiry=24, confirm_min=60, min_fvg=0.2, max_stop_atr=4.0, rr=3.0, fit_stop=0,
                                  wait_after_loss=0, lock_at=0.0, hold_overnight=1, point=0.01)),
    "FX_GOLD_PA": dict(fn=gold_price_action, name="Gold price action: trend + level + engulfing (30 min)", main=True, tf="M30",
                       symbols=["XAUUSD"], cfg=dict(rr=3.0), params=dict(tol_atr=0.3, round_step=10.0, use_pin=0, rr=3.0)),
    "FX_SCALP_2C": dict(fn=scalp_2candle, name="1-minute scalp: 2-candle trend, exit at the first reversal", main=True, tf="M1",
                        params=dict(mid_frac=0.5, min_body_atr=0.0, stop_buffer_atr=0.1, hour_from=0, hour_to=24)),
}


# Dropped strategies (kept here for reference, not shown or traded): they did not survive costs in testing.
ARCHIVE = {
    "FX_GOLD_CHANNEL": dict(fn=gold_channel, name="Gold 1-hour channel breakout (20 candles, 3 ATR stop, 1:4)", main=True, tf="H1",
                            symbols=["XAUUSD"], cfg=dict(rr=4.0), params=dict(N=20, stop_atr=3.0, rr=4.0)),
    "FX_VWAP": dict(fn=vwap_bounce, name="VWAP trend pullback", main=True,
                    params=dict(slope_bars=6, touch_atr=0.1, stop_atr=0.3, rr=2.0, hour_from=10, hour_to=20, max_per_day=2)),
    "FX_PRICE_ACTION": dict(fn=price_action, name="Price action: break & retest of yesterday's high/low", main=True,
                            params=dict(touch_atr=0.2, wick_pct=0.5, stop_atr=0.2, rr=2.0, hour_from=10, hour_to=20, max_per_day=1)),
    "FX_ICT": dict(fn=ict_sweep_fvg, name="ICT: Asian liquidity sweep + FVG in the kill zones", main=True,
                   params=dict(asia_start=3, asia_end=9, kz1_from=9, kz1_to=12, kz2_from=15, kz2_to=18, lookback=12,
                               disp_atr=0.8, buffer_atr=0.1, rr=2.0)),

    "FX_ASIA_BREAKOUT": dict(fn=asia_breakout, name="(old starter) London-open breakout of the Asian range",
                             params=dict(asia_start=0, asia_end=8, entry_from=9, entry_to=13, rr=1.5, stop_mid=1,
                                         max_range_atr=10, min_range_atr=1.0)),
    "FX_EMA_PULLBACK": dict(fn=ema_pullback, name="(old starter) Trend pullback to EMA 20",
                            params=dict(fast=50, slow=200, swing=5, rr=2.0, hour_from=9, hour_to=20)),
    "FX_BB_REVERT": dict(fn=bb_revert, name="(old starter) Quiet-hours Bollinger + RSI reversion",
                         params=dict(bb_k=2.0, rsi_lo=25, stop_atr=1.5, hour_from=0, hour_to=8)),
}


def params_for(sid, overrides=None):
    p = dict(STRATEGIES[sid]["params"])
    p.update({k: v for k, v in (overrides or {}).items() if k in p})
    return p


def signals(sid, bars, overrides=None):
    return STRATEGIES[sid]["fn"](bars, params_for(sid, overrides))
