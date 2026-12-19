"""Gold signal logic (XAUUSD, 1-minute candles in MT5 server time = New York + 7 h).

Two kinds of signal, both tested on 5 years of XM gold (2022-2026) with the real spread:

TREND (checked every 10 minutes, Monday-Friday): the market is busy (5-min ATR at least 8 x the spread), the 4-hour,
  1-hour and 15-minute trends (EMA20 vs EMA50 on closed candles) and the 5-minute VWAP signal all point the same way.
  Market order at the next price; stop 1.5 x the 5-min ATR, never more than $6 (else no trade); target 1:3.
  When the trade is 1R in profit the stop moves to entry + 0.1R. At most 2 trend trades open at once.
  Backtest 2022-2026: ~3.1 a day, 18% hit the target, 31% closed near entry after the stop move, 51% lost; +0.07 R a trade.

SMC (whenever its setup forms): 4-hour trend (last break of structure + EMA50 slope agree) -> a 15-minute liquidity
  sweep in that direction -> a 15-minute fair value gap within 12 candles -> a LIMIT order at the edge of the gap,
  valid for 24 fifteen-minute candles (6 h); stop just beyond the sweep, never more than $6; target 1:2.
  One SMC trade at a time. Backtest: ~0.3 a day, 37% won, +0.11 R a trade.

find_signals(bars) gives every signal on the bars (each with its outcome so far), exactly as in the backtests.
"""
import numpy as np
import pandas as pd

POINT = 0.01                     # XM gold: spread is in points of $0.01
MAX_STOP = 6.0                   # $ - signals with a wider stop are skipped
TREND_EVERY = 10                 # minutes between TREND checks
TREND_RR, TREND_MAX_OPEN = 3.0, 2
BE_AT, BE_TO = 1.0, 0.1          # TREND: at +1R move the stop to entry + 0.1R


# ------------------------------------------------------------------------------------------------ helpers
def rs(d, m):
    g = d.resample(f"{m}min")
    return pd.DataFrame({"open": g.open.first(), "high": g.high.max(), "low": g.low.min(), "close": g.close.last(),
                         "volume": g.volume.sum()}).dropna()


def closed(s, tf, idx):
    """A higher-timeframe value is only known once its candle has closed."""
    s = s.copy(); s.index = s.index + pd.Timedelta(minutes=tf)
    return s.reindex(idx, method="ffill")


def atr_mean(d, n=14):
    tr = pd.concat([d.high - d.low, (d.high - d.close.shift()).abs(), (d.low - d.close.shift()).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def atr_ewm(d, n=14):
    pc = d.close.shift()
    tr = pd.concat([d.high - d.low, (d.high - pc).abs(), (d.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def latch(v, bs, ss, close):
    """Steady signal: a BUY / SELL stays on until the opposite reading, or a close beyond the level it started with."""
    n = len(v); side = np.zeros(n, np.int8)
    cur, lv, blocked = 0, np.nan, 0
    for i in range(n):
        r = int(v[i])
        if blocked and r != blocked:
            blocked = 0
        if r != 0 and r != cur and r != blocked:
            cur = r; lv = bs[i] if r > 0 else ss[i]
        elif cur != 0 and np.isfinite(lv) and ((cur > 0 and close[i] < lv) or (cur < 0 and close[i] > lv)):
            blocked = cur; cur, lv = 0, np.nan
        side[i] = cur
    return side


def vwap_side(d):
    """5-minute session VWAP steady signal (+1 buy / -1 sell / 0), known on each 5-min candle's last minute."""
    m5 = rs(d, 5)
    tp = (m5.high + m5.low + m5.close) / 3; v = m5.volume.replace(0, np.nan).fillna(1.0); key = m5.index.normalize().values
    cv = v.groupby(key).cumsum(); vw = ((tp * v).groupby(key).cumsum() / cv).values
    sd = np.sqrt(((tp - vw) ** 2 * v).groupby(key).cumsum() / cv).values
    A = atr_ewm(m5).values; px = m5.close.values
    rising = np.r_[np.zeros(5, bool), (vw[5:] - vw[:-5]) > 0]
    buy = (px > vw) & rising & ~(px > vw + 2 * sd); sell = (px < vw) & ~rising & ~(px < vw - 2 * sd)
    raw = np.where(buy, 1, np.where(sell, -1, 0)).astype(np.int8)
    bs = np.where(buy, np.minimum(vw - 0.3 * A, px - 0.5 * A), np.nan); ss = np.where(sell, np.maximum(vw + 0.3 * A, px + 0.5 * A), np.nan)
    s5 = latch(raw, bs, ss, px)
    return pd.Series(s5.astype(float), index=m5.index + pd.Timedelta(minutes=4)).reindex(d.index, method="ffill").fillna(0).values.astype(int)


def ema_trend(d, m):
    r = rs(d, m)
    t = np.sign(r.close.ewm(span=20, adjust=False).mean() - r.close.ewm(span=50, adjust=False).mean())
    return closed(t, m, d.index).fillna(0).values.astype(int)


def smc_events(h, l, c, k=2):
    """Structure known at each candle's close: (bos, choch, sweep) per candle, +1 bullish / -1 bearish."""
    n = len(h); bos = np.zeros(n, np.int8); ch = np.zeros(n, np.int8); sw = np.zeros(n, np.int8); SL = np.full(n, np.nan); SH = np.full(n, np.nan)
    lh = ll = np.nan; uh = ul = False; trend = 0
    for i in range(n):
        j = i - k
        if j >= k:
            if h[j] >= h[j - k:j + k + 1].max() and h[j] > h[j - k:j].max():
                lh, uh = h[j], False
            if l[j] <= l[j - k:j + k + 1].min() and l[j] < l[j - k:j].min():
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
    return bos, ch, sw


def bars_tf(d, m):
    D = d.resample(f"{m}min", label="left", closed="left").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    h, l, c = (D[x].values.astype(float) for x in ("high", "low", "close"))
    pc = np.r_[c[0], c[:-1]]
    atr = pd.Series(np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))).ewm(span=14, adjust=False).mean().values
    return D, h, l, c, atr


# ------------------------------------------------------------------------------------------------ outcome walk
def _walk(H, L, C, SP, k, s, ent, stp, tgt, last):
    """From bar k: (result $ per 0.01 lot = price move, exit bar, 'target'/'stop'/'time', or None if still open at the end)."""
    n = len(C)
    for m in range(k, min(n, last)):
        lo = L[m] if s > 0 else L[m] + SP[m]; hi = H[m] if s > 0 else H[m] + SP[m]
        if (s > 0 and lo <= stp) or (s < 0 and hi >= stp):
            return (stp - ent) * s, m, "stop"
        if (s > 0 and hi >= tgt) or (s < 0 and lo <= tgt):
            return (tgt - ent) * s, m, "target"
    if last <= n:
        m = last - 1
        return ((C[m] + (0.0 if s > 0 else SP[m])) - ent) * s, m, "time"
    return None, None, None


def _walk_be(H, L, C, SP, k, s, ent, stp, tgt, last, be_at, be_to):
    """Like _walk, but once the trade is be_at x risk in profit the stop moves to entry + be_to x risk.
    Returns (result $, exit bar, why, bar where the stop moved or None)."""
    n = len(C); risk = (ent - stp) * s; moved = None
    for m in range(k, min(n, last)):
        lo = L[m] if s > 0 else L[m] + SP[m]; hi = H[m] if s > 0 else H[m] + SP[m]
        if (s > 0 and lo <= stp) or (s < 0 and hi >= stp):
            return (stp - ent) * s, m, ("breakeven" if moved is not None else "stop"), moved
        if (s > 0 and hi >= tgt) or (s < 0 and lo <= tgt):
            return (tgt - ent) * s, m, "target", moved
        if moved is None and ((hi - ent) if s > 0 else (ent - lo)) >= be_at * risk:
            stp = ent + s * be_to * risk; moved = m
    if last <= n:
        m = last - 1
        return ((C[m] + (0.0 if s > 0 else SP[m])) - ent) * s, m, "time", moved
    return None, None, None, moved


# ------------------------------------------------------------------------------------------------ signals
def find_signals(d, trend=True, smc=True):
    """All signals on these 1-minute bars (index = server time; columns open/high/low/close/volume/spread).
    Each signal: kind, side, time (when it is known = the close of that bar), order ('market'/'limit'), entry, stop,
    target, rr, valid_until (limit orders), and its outcome on the bars so far: state 'waiting' (limit not filled yet),
    'open', 'target', 'stop', 'time' (closed after 24 h), 'expired' (limit never filled), fill_time, exit_time, result_R."""
    d = d.copy(); idx = d.index; n = len(d)
    O, H, L, C = (d[x].values.astype(float) for x in ("open", "high", "low", "close"))
    SP = d["spread"].values.astype(float) * POINT
    hrs = idx.hour.values; mins = hrs * 60 + idx.minute.values; dow = idx.dayofweek.values
    out = []
    if trend:
        a5 = closed(atr_mean(rs(d, 5)), 5, idx).values
        sx = np.where(SP > 0, a5 / np.where(SP > 0, SP, 1.0), np.nan)
        s5 = vwap_side(d); t15 = ema_trend(d, 15); t60 = ema_trend(d, 60); t240 = ema_trend(d, 240)
        ends = []
        for q in np.nonzero(((mins % TREND_EVERY) == TREND_EVERY - 1) & (dow < 5))[0]:
            if hrs[q] >= 21 or not np.isfinite(a5[q]) or not (np.nan_to_num(sx[q]) >= 8):
                continue
            s = int(s5[q])
            if s == 0 or t60[q] != s or t15[q] != s or t240[q] != s:
                continue
            ends = [x for x in ends if x >= q]
            if len(ends) >= TREND_MAX_OPEN:
                continue
            k = q + 1
            ent = (O[k] + (SP[k] if s > 0 else 0.0)) if k < n else (C[q] + (SP[q] if s > 0 else 0.0))
            stp = ent - s * 1.5 * a5[q]; risk = (ent - stp) * s
            if risk < 1.0 or risk > MAX_STOP:
                continue
            tgt = ent + s * TREND_RR * risk
            sig = dict(kind="TREND", side=s, time=idx[q], order="market", entry=round(ent, 2), stop=round(stp, 2), target=round(tgt, 2),
                       rr=TREND_RR, valid_until=None, be_price=round(ent + s * BE_TO * risk, 2), be_trigger=round(ent + s * BE_AT * risk, 2),
                       reason=f"busy market ({sx[q]:.0f}x the spread), 4h + 1h + 15m trend and 5-min VWAP all {'UP' if s > 0 else 'DOWN'}")
            if k >= n:
                sig.update(state="open", fill_time=None, exit_time=None, result_R=None, be_time=None); out.append(sig); ends.append(n + 10 ** 6); continue
            r, xm, why, mv = _walk_be(H, L, C, SP, k, s, ent, stp, tgt, k + 1440, BE_AT, BE_TO)
            sig.update(fill_time=idx[k], state="open" if r is None else why, exit_time=None if r is None else idx[xm],
                       result_R=None if r is None else round(r / risk, 2), be_time=None if mv is None else idx[mv])
            out.append(sig); ends.append(n + 10 ** 6 if r is None else xm)
    if smc:
        D4, h4, l4, c4, _ = bars_tf(d, 240)
        b4, ch4, _ = smc_events(h4, l4, c4)
        tr4 = pd.Series(np.where(b4 != 0, b4, np.where(ch4 != 0, ch4, np.nan))).ffill().fillna(0).values
        ema = pd.Series(c4).ewm(span=50, adjust=False).mean().values; slope = np.sign(ema - np.r_[ema[:5], ema[:-5]])
        bias = pd.Series(np.where(tr4 == slope, tr4, 0).astype(float), index=D4.index + pd.Timedelta(minutes=239)).reindex(idx, method="ffill").fillna(0).values.astype(int)
        D15, h15, l15, c15, a15 = bars_tf(d, 15)
        _, _, sw15 = smc_events(h15, l15, c15)
        end15 = np.searchsorted(idx.values, (D15.index + pd.Timedelta(minutes=14)).values)
        busy_until = -1; n15 = len(D15)
        for i in range(2, n15 - 1):
            s = int(sw15[i]); e1 = int(end15[i])
            if s == 0 or e1 >= n or e1 <= busy_until or bias[e1] != s:
                continue
            sweep = l15[i] if s > 0 else h15[i]
            z = None
            for j in range(i + 2, min(i + 14, n15)):
                if end15[j] >= n: break
                if s > 0 and l15[j] > h15[j - 2] and l15[j] - h15[j - 2] >= 0.2 * a15[j]: z = (h15[j - 2], l15[j], j); break
                if s < 0 and h15[j] < l15[j - 2] and l15[j - 2] - h15[j] >= 0.2 * a15[j]: z = (h15[j], l15[j - 2], j); break
                if (s > 0 and l15[j] < sweep) or (s < 0 and h15[j] > sweep): break
            if z is None:
                continue
            zb, zt, j = z; known = int(end15[j]); start = known + 1
            if j + 24 <= n15 - 1:
                last = int(end15[j + 24])                                # the order's 6 hours are inside these bars
            else:
                last = n + 10 ** 6                                       # live: still valid beyond the last bar
            expiry = D15.index[j] + pd.Timedelta(minutes=15 * 25 - 1)
            edge = zt if s > 0 else zb
            stop_t = min(last, n - 2) if last < n else n
            if start >= stop_t and last < n:
                continue
            reason = f"4h trend {'UP' if s > 0 else 'DOWN'}, 15-min sweep at {sweep:.2f}, fair value gap {zb:.2f} - {zt:.2f}"
            touch = np.nonzero((L[start:stop_t] <= zt) if s > 0 else (H[start:stop_t] >= zb))[0]
            if len(touch) == 0:
                if last < n:
                    continue                                            # expired unfilled -> never a trade (as in the backtest)
                sp_now = SP[known]; ent_plan = edge + (sp_now if s > 0 else 0.0)        # live: the pending limit order
                stp = sweep - s * (0.1 * a15[i] + sp_now); risk = (ent_plan - stp) * s
                if risk <= 3 * sp_now or risk > 4 * a15[i] or risk > MAX_STOP:
                    continue
                out.append(dict(kind="SMC", side=s, time=idx[known], order="limit", entry=round(ent_plan, 2), stop=round(stp, 2),
                                target=round(ent_plan + s * 2.0 * risk, 2), rr=2.0, valid_until=expiry, reason=reason,
                                state="waiting", fill_time=None, exit_time=None, result_R=None))
                busy_until = n; continue
            t0 = start + int(touch[0])
            ent = edge + (SP[t0] if s > 0 else 0.0)
            if (s > 0 and O[t0] < zt) or (s < 0 and O[t0] > zb):
                ent = O[t0] + (SP[t0] if s > 0 else 0.0)
            stp2 = sweep - s * (0.1 * a15[i] + SP[t0]); risk2 = (ent - stp2) * s
            if risk2 <= 3 * SP[t0] or risk2 > 4 * a15[i] or risk2 > MAX_STOP:
                continue
            tgt2 = ent + s * 2.0 * risk2
            sig = dict(kind="SMC", side=s, time=idx[known], order="limit", entry=round(ent, 2), stop=round(stp2, 2), target=round(tgt2, 2),
                       rr=2.0, valid_until=expiry, reason=reason)
            r, xm, why = _walk(H, L, C, SP, t0, s, ent, stp2, tgt2, t0 + 3000 if t0 + 3000 < n else n + 1)
            sig.update(fill_time=idx[t0], state="open" if r is None else why, exit_time=None if r is None else idx[xm],
                       result_R=None if r is None else round(r / risk2, 2))
            out.append(sig); busy_until = n if r is None else xm
    out.sort(key=lambda x: x["time"])
    for x in out:
        x["id"] = f"{x['kind']}-{x['time']:%Y%m%d%H%M}-{'B' if x['side'] > 0 else 'S'}"
    return out


def status(d):
    """Plain-language reading of the market on the last closed bar, for the 30-minute updates."""
    idx = d.index; SP = d["spread"].values.astype(float) * POINT
    a5 = closed(atr_mean(rs(d, 5)), 5, idx).values; sx = a5[-1] / SP[-1] if SP[-1] > 0 else np.nan
    s5 = vwap_side(d)[-1]; t15 = ema_trend(d, 15)[-1]; t60 = ema_trend(d, 60)[-1]
    word = {1: "UP", -1: "DOWN", 0: "FLAT"}; vw = {1: "BUY", -1: "SELL", 0: "WAIT"}
    D4, h4, l4, c4, _ = bars_tf(d, 240); b4, ch4, _ = smc_events(h4, l4, c4)
    tr4 = pd.Series(np.where(b4 != 0, b4, np.where(ch4 != 0, ch4, np.nan))).ffill().fillna(0).values
    ema = pd.Series(c4).ewm(span=50, adjust=False).mean().values; slope = np.sign(ema - np.r_[ema[:5], ema[:-5]])
    b4n = int(tr4[-2]) if len(tr4) > 1 and tr4[-2] == slope[-2] else 0          # last CLOSED 4-hour candle
    return {"price": round(float(d.close.values[-1]), 2), "busy_x": None if not np.isfinite(sx) else round(float(sx), 1), "busy": bool(np.isfinite(sx) and sx >= 8),
            "trend_1h": word[int(t60)], "trend_15m": word[int(t15)], "vwap_5m": vw[int(s5)], "trend_4h": word[b4n] if b4n else "SIDEWAYS"}
