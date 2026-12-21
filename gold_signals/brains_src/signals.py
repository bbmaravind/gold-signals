"""
Signals: reads a chart the way a discretionary trader would, with the methods the user picks
(trend, price action, SMC, ICT, Fibonacci, VWAP, RSI, MACD, support/resistance, higher-timeframe trend).

Each method looks only at CLOSED candles and returns
    verdict  BUY / SELL / WAIT
    reasons  plain sentences ("price swept the low at 2342.10 and closed back above it")
    stops    where a stop would go for a buy / a sell according to that method (or None)
    drawings lines, zones and markers for the chart

`analyse()` runs the chosen methods, tells the story of the last candles, combines the verdicts (all must agree,
or all but one) and - only when they agree - builds a trade plan: entry at the current price, the stop from the
methods' structure (below the swing / order block / sweep wick ...), the target from the chosen reward:risk and the
lot size for the US$ the user is ready to lose.

This is a rule-based reading of the chart, not a prediction: our 5-year gold tests showed single methods like these
lose money after the spread on their own. The page says so.
"""
import math

import numpy as np
import pandas as pd

FILTERS = {
    "trend": ("Trend (EMA 20/50/200)", "Is price above or below its moving averages, and are they pointing up or down?"),
    "price_action": ("Price action (candles)", "Engulfing, pin bar / hammer, strong close, inside bar and doji on the last candles."),
    "smc": ("SMC (structure, BOS/CHoCH, order blocks, FVG)", "Smart-money concepts: market structure breaks and the zones institutions left behind."),
    "ict": ("ICT (liquidity sweep, premium/discount, killzones)", "Stop hunts beyond a swing, then a move back; buy in discount, sell in premium."),
    "fib": ("Fibonacci retracement", "Pullback of the last leg into the 38.2-78.6% zone (golden pocket 61.8%)."),
    "vwap": ("VWAP (session)", "Above a rising VWAP = buyers in control; below a falling one = sellers."),
    "rsi": ("RSI (14)", "Momentum above / below 50, overbought / oversold, divergence."),
    "macd": ("MACD (12/26/9)", "Momentum histogram and signal-line crosses."),
    "sr": ("Support / resistance", "Bounce from support / rejection at resistance, or a clean breakout."),
    "mtf": ("Higher-timeframe trend", "Trade with the trend of the next bigger timeframe."),
}
HIGHER = {"M1": "M15", "M5": "H1", "M15": "H1", "M30": "H4", "H1": "H4", "H4": "D1", "D1": "D1"}
RR_CHOICES = [1.0, 1.5, 2.0, 3.0, 4.0, 5.0]
GREEN, RED, BLUE, AMBER, GREY, PURPLE = "#1a7f37", "#cf222e", "#0969da", "#9a6700", "#8c959f", "#8250df"


# ----------------------------------------------------------------------------------------------- helpers
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def atr(d, n=14):
    pc = d.close.shift()
    tr = pd.concat([d.high - d.low, (d.high - pc).abs(), (d.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def rsi(c, n=14):
    dlt = c.diff()
    up = dlt.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-dlt).clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def swings(d, k=2):
    """Fractal swing points confirmed by k candles each side: list of (position, price, 'H'/'L')."""
    h, l = d.high.values, d.low.values; n = len(h)
    if n < 2 * k + 1:
        return []
    from numpy.lib.stride_tricks import sliding_window_view as win
    Hw, Lw = win(h, 2 * k + 1), win(l, 2 * k + 1)
    mid = np.arange(k, n - k)
    is_h = (h[mid] == Hw.max(1)) & (h[mid] > Hw[:, :k].max(1))
    is_l = (l[mid] == Lw.min(1)) & (l[mid] < Lw[:, :k].min(1))
    out = []
    for j in np.nonzero(is_h | is_l)[0]:
        i = int(mid[j])
        if is_h[j]:
            out.append((i, float(h[i]), "H"))
        if is_l[j]:
            out.append((i, float(l[i]), "L"))
    return out


class Ctx:
    """What every method needs: the closed candles, ATR, swings and price formatting."""

    def __init__(self, d, digits, times, bid, ask):
        self.d, self.digits, self.times, self.bid, self.ask = d, digits, times, bid, ask
        self.a = atr(d)
        self.atr = float(self.a.iloc[-1])
        self.sw = swings(d)
        self.last = d.iloc[-1]
        self.n = len(d)

    def f(self, x):
        return f"{x:,.{self.digits}f}"

    def t(self, i):
        return int(self.times[i])

    def last_swing(self, kind, before=None):
        for i, p, k in reversed(self.sw):
            if k == kind and (before is None or i < before):
                return i, p
        return None


def res(verdict, reasons, buy_stop=None, sell_stop=None, levels=(), markers=(), lines=(), note=""):
    return {"verdict": verdict, "reasons": list(reasons), "buy_stop": buy_stop, "sell_stop": sell_stop,
            "levels": list(levels), "markers": list(markers), "lines": list(lines), "note": note}


def lvl(price, label, color, style=2):
    return {"price": float(price), "label": label, "color": color, "style": style}


def mark(time, side, text, color):
    return {"time": time, "position": "belowBar" if side > 0 else "aboveBar", "shape": "arrowUp" if side > 0 else "arrowDown",
            "color": color, "text": text}


# ----------------------------------------------------------------------------------------------- methods
def m_trend(c):
    d = c.d; e20, e50, e200 = ema(d.close, 20), ema(d.close, 50), ema(d.close, 200)
    px, a, b, z = float(d.close.iloc[-1]), float(e20.iloc[-1]), float(e50.iloc[-1]), float(e200.iloc[-1])
    slope = float(e50.iloc[-1] - e50.iloc[-6]) if c.n > 6 else 0.0
    lines = [{"name": "EMA 20", "color": BLUE, "values": e20}, {"name": "EMA 50", "color": AMBER, "values": e50},
             {"name": "EMA 200", "color": PURPLE, "values": e200}]
    big = "above" if px > z else "below"
    if a > b and px > b and slope > 0:
        return res("BUY", [f"EMA 20 ({c.f(a)}) is above EMA 50 ({c.f(b)}), the EMA 50 is rising and price {c.f(px)} is above it - an up-trend"
                           + (" (price is pulling back below the EMA 20 - a dip in the trend)." if px < a else "."),
                           f"Price is {big} the EMA 200 ({c.f(z)})" + (" too, so the bigger trend agrees." if big == "above" else " - the bigger trend is still down, so be careful.")],
                   buy_stop=b - 0.3 * c.atr, lines=lines)
    if a < b and px < b and slope < 0:
        return res("SELL", [f"EMA 20 ({c.f(a)}) is below EMA 50 ({c.f(b)}), the EMA 50 is falling and price {c.f(px)} is below it - a down-trend"
                           + (" (price is bouncing above the EMA 20 - a rally in the trend)." if px > a else "."),
                            f"Price is {big} the EMA 200 ({c.f(z)})" + (" too, so the bigger trend agrees." if big == "below" else " - the bigger trend is still up, so be careful.")],
                   sell_stop=b + 0.3 * c.atr, lines=lines)
    return res("WAIT", [f"The averages are mixed (price {c.f(px)}, EMA 20 {c.f(a)}, EMA 50 {c.f(b)}) - no clean trend to follow."], lines=lines)


def m_price_action(c):
    d = c.d; o, h, l, cl = d.open.values, d.high.values, d.low.values, d.close.values
    i = c.n - 1; A = c.atr
    body, rng = abs(cl[i] - o[i]), h[i] - l[i]
    up_w, lo_w = h[i] - max(o[i], cl[i]), min(o[i], cl[i]) - l[i]
    lo10, hi10 = l[max(0, i - 10):i].min(), h[max(0, i - 10):i].max()
    t = c.t(i)
    if cl[i - 1] < o[i - 1] and cl[i] > o[i] and cl[i] >= o[i - 1] and o[i] <= cl[i - 1]:
        return res("BUY", [f"Bullish engulfing: the last candle opened at {c.f(o[i])} and closed at {c.f(cl[i])}, swallowing the previous red candle."],
                   buy_stop=min(l[i], l[i - 1]), markers=[mark(t, 1, "Engulfing", GREEN)])
    if cl[i - 1] > o[i - 1] and cl[i] < o[i] and cl[i] <= o[i - 1] and o[i] >= cl[i - 1]:
        return res("SELL", [f"Bearish engulfing: the last candle closed at {c.f(cl[i])}, swallowing the previous green candle."],
                   sell_stop=max(h[i], h[i - 1]), markers=[mark(t, -1, "Engulfing", RED)])
    if rng > 0 and lo_w >= 2 * max(body, rng * 0.05) and up_w <= max(body, rng * 0.15) and l[i] <= lo10 + 0.5 * A:
        return res("BUY", [f"Hammer / bullish pin bar near the recent low ({c.f(lo10)}): sellers pushed to {c.f(l[i])} but buyers closed it back at {c.f(cl[i])}."],
                   buy_stop=l[i], markers=[mark(t, 1, "Pin bar", GREEN)])
    if rng > 0 and up_w >= 2 * max(body, rng * 0.05) and lo_w <= max(body, rng * 0.15) and h[i] >= hi10 - 0.5 * A:
        return res("SELL", [f"Shooting star / bearish pin bar near the recent high ({c.f(hi10)}): rejected at {c.f(h[i])}, closed at {c.f(cl[i])}."],
                   sell_stop=h[i], markers=[mark(t, -1, "Pin bar", RED)])
    if rng >= 1.2 * A and body >= 0.7 * rng:
        if cl[i] > o[i]:
            return res("BUY", [f"Strong bullish candle: {c.f(rng)} range (bigger than normal) closing near its high at {c.f(cl[i])}."],
                       buy_stop=l[i], markers=[mark(t, 1, "Strong", GREEN)])
        return res("SELL", [f"Strong bearish candle: {c.f(rng)} range (bigger than normal) closing near its low at {c.f(cl[i])}."],
                   sell_stop=h[i], markers=[mark(t, -1, "Strong", RED)])
    if h[i] <= h[i - 1] and l[i] >= l[i - 1]:
        return res("WAIT", [f"Inside bar: the last candle stayed inside the previous one ({c.f(l[i - 1])} - {c.f(h[i - 1])}). Wait for a close outside it."],
                   levels=[lvl(h[i - 1], "Inside-bar high", GREY), lvl(l[i - 1], "Inside-bar low", GREY)])
    if rng > 0 and body <= 0.1 * rng:
        return res("WAIT", ["Doji: open and close almost equal - buyers and sellers are undecided."])
    return res("WAIT", ["No clear candle pattern on the last candle."])


def _structure(c):
    """Walk the closes: every close beyond the last confirmed swing is a break of structure (BOS) in the trend's
    direction or a change of character (CHoCH) against it. Returns events and the current trend (+1/-1/0)."""
    d = c.d; cl = d.close.values; sw = c.sw; k = 2
    events, trend = [], 0
    last_h = last_l = None; used_h = used_l = None
    ptr = 0
    for i in range(c.n):
        while ptr < len(sw) and sw[ptr][0] + k <= i:          # a swing is known k candles after it
            j, p, kind = sw[ptr]
            if kind == "H":
                last_h = (j, p)
            else:
                last_l = (j, p)
            ptr += 1
        if last_h and last_h != used_h and cl[i] > last_h[1]:
            events.append((i, "BOS" if trend >= 0 else "CHoCH", 1, last_h[1], last_h[0])); trend = 1; used_h = last_h
        elif last_l and last_l != used_l and cl[i] < last_l[1]:
            events.append((i, "BOS" if trend <= 0 else "CHoCH", -1, last_l[1], last_l[0])); trend = -1; used_l = last_l
    return events, trend


def _order_block(c, ev):
    """The last opposite-colour candle at the start of the move that broke structure (around the swing the move
    started from). Valid until a later candle closes through it."""
    d = c.d; o, cl, h, l = d.open.values, d.close.values, d.high.values, d.low.values
    i, _, side, _, _ = ev
    origin = c.last_swing("L" if side > 0 else "H", before=i)
    if origin is None:
        return None
    for j in range(origin[0], max(-1, origin[0] - 6), -1):
        if (side > 0 and cl[j] < o[j]) or (side < 0 and cl[j] > o[j]):
            top, bot = float(h[j]), float(l[j])
            after = cl[j + 1:]
            if (side > 0 and (after < bot).any()) or (side < 0 and (after > top).any()):
                return None
            return j, top, bot
    return None


def _fvgs(c, side, keep=2):
    d = c.d; h, l = d.high.values, d.low.values; out = []
    for i in range(2, c.n):
        if side > 0 and l[i] > h[i - 2]:
            bot, top = float(h[i - 2]), float(l[i])
            if not (l[i + 1:] <= bot).any():
                out.append((i - 1, top, bot))
        if side < 0 and h[i] < l[i - 2]:
            top, bot = float(l[i - 2]), float(h[i])
            if not (h[i + 1:] >= top).any():
                out.append((i - 1, top, bot))
    big = [x for x in out if x[1] - x[2] >= 0.15 * c.atr]
    return big[-keep:]


def m_smc(c):
    events, trend = _structure(c)
    px = float(c.d.close.iloc[-1]); A = c.atr
    markers = [mark(c.t(i), s, f"{kind}", GREEN if s > 0 else RED) for i, kind, s, _, _ in events[-4:]]
    levels = []
    if not events:
        return res("WAIT", ["No break of structure yet in the loaded candles."])
    i, kind, s, broke, _ = events[-1]
    word = "up" if s > 0 else "down"
    reasons = [f"Last structure event: {kind} {word} - a close {'above' if s > 0 else 'below'} the swing at {c.f(broke)}, "
               f"{c.n - 1 - i} candle(s) ago. Structure is bullish." if s > 0 else
               f"Last structure event: {kind} {word} - a close below the swing at {c.f(broke)}, {c.n - 1 - i} candle(s) ago. Structure is bearish."]
    ob = _order_block(c, events[-1])
    fv = _fvgs(c, s)
    zones = []
    if ob:
        j, top, bot = ob; zones.append(("order block", top, bot))
        levels += [lvl(top, "OB top", GREEN if s > 0 else RED, 0), lvl(bot, "OB bottom", GREEN if s > 0 else RED, 0)]
    for j, top, bot in fv:
        zones.append(("fair value gap", top, bot)); levels += [lvl(top, "FVG", BLUE, 1), lvl(bot, "FVG", BLUE, 1)]
    if not zones:
        reasons.append("No untouched order block or fair value gap is left to trade from - wait for a new one.")
        return res("WAIT", reasons, levels=levels, markers=markers)
    inside = [z for z in zones if z[2] - 0.25 * A <= px <= z[1] + 0.25 * A]
    if inside:
        name, top, bot = inside[0]
        if s > 0:
            reasons.append(f"Price {c.f(px)} is back in the bullish {name} {c.f(bot)} - {c.f(top)} (a discount area after the break).")
            return res("BUY", reasons, buy_stop=bot, levels=levels, markers=markers)
        reasons.append(f"Price {c.f(px)} is back in the bearish {name} {c.f(bot)} - {c.f(top)} (a premium area after the break).")
        return res("SELL", reasons, sell_stop=top, levels=levels, markers=markers)
    near = min(zones, key=lambda z: abs(px - (z[1] + z[2]) / 2))
    reasons.append(f"Price {c.f(px)} is away from the zones; wait for a pull-back into the {near[0]} {c.f(near[2])} - {c.f(near[1])}.")
    return res("WAIT", reasons, levels=levels, markers=markers)


def killzone(server_ts):
    """ICT killzones in New York time (XM server time = New York + 7 h all year)."""
    ny = pd.Timestamp(server_ts) - pd.Timedelta(hours=7)
    m = ny.hour * 60 + ny.minute
    if 120 <= m < 300:
        return "London killzone"
    if 420 <= m < 600:
        return "New York killzone"
    if 1200 <= m or m < 0:
        return "Asian session"
    return ""


def m_ict(c):
    d = c.d; h, l, cl = d.high.values, d.low.values, d.close.values; A = c.atr; px = float(cl[-1])
    sh, sl_ = c.last_swing("H"), c.last_swing("L")
    if not sh or not sl_:
        return res("WAIT", ["Not enough swings to mark a dealing range."])
    top, bot = sh[1], sl_[1]
    eq = (top + bot) / 2
    levels = [lvl(top, "Range high (buy-side liquidity)", RED, 2), lvl(bot, "Range low (sell-side liquidity)", GREEN, 2), lvl(eq, "Equilibrium 50%", GREY, 3)]
    zone = "discount" if px < eq else "premium"
    kz = killzone(c.d.index[-1])
    reasons = [f"Dealing range {c.f(bot)} - {c.f(top)}; price {c.f(px)} is in the {zone} half" + (f"; time is the {kz}." if kz else "; outside the London / New York killzones (lower odds).")]
    # sweep in the last 3 closed candles of a swing formed before them
    for back in range(1, 4):
        i = c.n - back
        prev_l = c.last_swing("L", before=i - 2); prev_h = c.last_swing("H", before=i - 2)
        if prev_l and l[i] < prev_l[1] and cl[i] > prev_l[1]:
            reasons.insert(0, f"Sell-side liquidity sweep: a candle dipped to {c.f(l[i])}, below the swing low {c.f(prev_l[1])}, and closed back above it - stops taken, then bought.")
            mk = [mark(c.t(i), 1, "Sweep", GREEN)]
            if px <= eq + 0.1 * (top - bot):
                return res("BUY", reasons, buy_stop=float(l[i]), levels=levels, markers=mk)
            reasons.append("But price is already in premium - late for a buy.")
            return res("WAIT", reasons, levels=levels, markers=mk)
        if prev_h and h[i] > prev_h[1] and cl[i] < prev_h[1]:
            reasons.insert(0, f"Buy-side liquidity sweep: a candle spiked to {c.f(h[i])}, above the swing high {c.f(prev_h[1])}, and closed back below it - stops taken, then sold.")
            mk = [mark(c.t(i), -1, "Sweep", RED)]
            if px >= eq - 0.1 * (top - bot):
                return res("SELL", reasons, sell_stop=float(h[i]), levels=levels, markers=mk)
            reasons.append("But price is already in discount - late for a sell.")
            return res("WAIT", reasons, levels=levels, markers=mk)
    reasons.append("No liquidity sweep in the last 3 candles - wait for a stop hunt beyond the range high or low.")
    return res("WAIT", reasons, levels=levels)


def m_fib(c):
    sh, sl_ = c.last_swing("H"), c.last_swing("L"); A = c.atr
    if not sh or not sl_:
        return res("WAIT", ["No clear swing high and low to measure."])
    hi, lo = sh[1], sl_[1]; size = hi - lo
    px = float(c.d.close.iloc[-1]); last = c.d.iloc[-1]
    if size < 3 * A:
        return res("WAIT", [f"The last leg ({c.f(lo)} - {c.f(hi)}) is too small to trade a retracement."])
    up = sl_[0] < sh[0]
    lv = {}
    for r in (0.382, 0.5, 0.618, 0.786):
        lv[r] = hi - r * size if up else lo + r * size
    ext = (lo + 1.272 * size) if up else (hi - 1.272 * size)
    levels = [lvl(v, f"Fib {r * 100:.1f}%", AMBER if r in (0.5, 0.618) else GREY, 2) for r, v in lv.items()]
    levels += [lvl(hi if up else lo, "Fib 0% (leg end)", GREY, 3), lvl(lo if up else hi, "Fib 100% (leg start)", GREY, 3), lvl(ext, "Fib 127.2% target", BLUE, 3)]
    retr = (hi - px) / size if up else (px - lo) / size
    leg = f"Last leg {'up' if up else 'down'} from {c.f(lo if up else hi)} to {c.f(hi if up else lo)}; price has pulled back {retr * 100:.0f}% of it."
    if 0.382 <= retr <= 0.786:
        green = last.close > last.open
        if up and green:
            return res("BUY", [leg, f"It is in the 38.2-78.6% buy zone ({c.f(lv[0.786])} - {c.f(lv[0.382])}; golden pocket around {c.f(lv[0.618])}) and the last candle closed green."],
                       buy_stop=min(lv[0.786], float(last.low)) - 0.1 * A, levels=levels)
        if not up and not green:
            return res("SELL", [leg, f"It is in the 38.2-78.6% sell zone ({c.f(lv[0.382])} - {c.f(lv[0.786])}; golden pocket around {c.f(lv[0.618])}) and the last candle closed red."],
                       sell_stop=max(lv[0.786], float(last.high)) + 0.1 * A, levels=levels)
        return res("WAIT", [leg, "It is in the golden zone, but the last candle has not turned yet - wait for a candle in the leg's direction."], levels=levels)
    if retr < 0.382:
        return res("WAIT", [leg, "Not a deep enough pull-back yet (wait for 38.2-61.8%)."], levels=levels)
    return res("WAIT", [leg, "The pull-back is deeper than 78.6% - the leg may be failing."], levels=levels)


def _session_key(d, tf):
    """VWAP session: the day on M1-M30, the week on H1/H4, the month on D1."""
    if tf in ("M1", "M5", "M15", "M30"):
        return d.index.normalize().values
    if tf in ("H1", "H4"):
        return d.index.to_period("W").start_time.values
    return d.index.to_period("M").start_time.values


def vwap(d, tf):
    tp = (d.high + d.low + d.close) / 3
    v = d.volume.replace(0, np.nan).fillna(1.0)
    g = pd.Series(_session_key(d, tf), index=d.index)
    cpv = (tp * v).groupby(g.values).cumsum(); cv = v.groupby(g.values).cumsum()
    vw = cpv / cv
    var = ((tp - vw) ** 2 * v).groupby(g.values).cumsum() / cv
    return vw, np.sqrt(var)


def m_vwap(c, tf):
    vw, sd = vwap(c.d, tf); px = float(c.d.close.iloc[-1]); v, s = float(vw.iloc[-1]), float(sd.iloc[-1])
    rising = float(vw.iloc[-1] - vw.iloc[-6]) > 0 if c.n > 6 else False
    new = _session_key(c.d, tf); new = (new != np.roll(new, 1)); new[0] = False     # the line breaks where a session starts
    lines = [{"name": "VWAP", "color": PURPLE, "values": vw, "breaks": new}, {"name": "VWAP +2sd", "color": GREY, "values": vw + 2 * sd, "breaks": new},
             {"name": "VWAP -2sd", "color": GREY, "values": vw - 2 * sd, "breaks": new}]
    if px > v and rising:
        if px > v + 2 * s:
            return res("WAIT", [f"Price {c.f(px)} is above a rising VWAP ({c.f(v)}) but stretched beyond +2 standard deviations - wait for a dip toward VWAP."], lines=lines)
        return res("BUY", [f"Price {c.f(px)} is above the session VWAP ({c.f(v)}) and VWAP is rising - buyers are in control today."],
                   buy_stop=min(v - 0.3 * c.atr, px - 0.5 * c.atr), lines=lines)
    if px < v and not rising:
        if px < v - 2 * s:
            return res("WAIT", [f"Price {c.f(px)} is below a falling VWAP ({c.f(v)}) but stretched beyond -2 standard deviations - wait for a bounce toward VWAP."], lines=lines)
        return res("SELL", [f"Price {c.f(px)} is below the session VWAP ({c.f(v)}) and VWAP is falling - sellers are in control today."],
                   sell_stop=max(v + 0.3 * c.atr, px + 0.5 * c.atr), lines=lines)
    return res("WAIT", [f"Price {c.f(px)} and VWAP ({c.f(v)}) disagree on direction - no clear side."], lines=lines)


def m_rsi(c):
    r = rsi(c.d.close); now, before = float(r.iloc[-1]), float(r.iloc[-4])
    cl = c.d.close.values; reasons = [f"RSI is {now:.0f} ({'rising' if now > before else 'falling'} from {before:.0f} three candles ago)."]
    # simple divergence over the last two swing highs / lows
    hs = [x for x in c.sw if x[2] == "H"][-2:]; ls = [x for x in c.sw if x[2] == "L"][-2:]
    if len(hs) == 2 and hs[1][1] > hs[0][1] and r.iloc[hs[1][0]] < r.iloc[hs[0][0]]:
        reasons.append("Bearish divergence: a higher high in price but a lower high in RSI - momentum is fading.")
    if len(ls) == 2 and ls[1][1] < ls[0][1] and r.iloc[ls[1][0]] > r.iloc[ls[0][0]]:
        reasons.append("Bullish divergence: a lower low in price but a higher low in RSI - selling is fading.")
    if now >= 70:
        return res("WAIT", reasons + ["Overbought (70+) - late to buy, too early to sell."])
    if now <= 30:
        return res("WAIT", reasons + ["Oversold (30-) - late to sell, too early to buy."])
    if now > 55 and now > before:
        return res("BUY", reasons + ["Momentum is with the buyers."])
    if now < 45 and now < before:
        return res("SELL", reasons + ["Momentum is with the sellers."])
    return res("WAIT", reasons + ["Momentum is neutral (45-55 or turning)."])


def m_macd(c):
    m = ema(c.d.close, 12) - ema(c.d.close, 26); sig = ema(m, 9); hist = m - sig
    h0, h1 = float(hist.iloc[-1]), float(hist.iloc[-2])
    cross_up = (hist.iloc[-3:] > 0).any() and (hist.iloc[-4:-1] <= 0).any() and h0 > 0
    cross_dn = (hist.iloc[-3:] < 0).any() and (hist.iloc[-4:-1] >= 0).any() and h0 < 0
    f = lambda x: f"{x:.{c.digits}f}"
    if cross_up or (h0 > 0 and h0 > h1):
        return res("BUY", [("MACD just crossed above its signal line. " if cross_up else "") + f"Histogram {f(h0)} is positive and growing - upward momentum."])
    if cross_dn or (h0 < 0 and h0 < h1):
        return res("SELL", [("MACD just crossed below its signal line. " if cross_dn else "") + f"Histogram {f(h0)} is negative and growing - downward momentum."])
    return res("WAIT", [f"Histogram {f(h0)} is shrinking - momentum is fading, no fresh signal."])


def sr_levels(c, tol_atr=0.35):
    pts = sorted(p for _, p, _ in c.sw)
    out, grp = [], []
    for p in pts:
        if grp and p - grp[-1] > tol_atr * c.atr:
            if len(grp) >= 2:
                out.append((float(np.mean(grp)), len(grp)))
            grp = []
        grp.append(p)
    if len(grp) >= 2:
        out.append((float(np.mean(grp)), len(grp)))
    return out


def m_sr(c):
    d = c.d; last = d.iloc[-1]; prev = d.iloc[-2]; px = float(last.close); A = c.atr
    lv = sr_levels(c)
    sup = max([x for x in lv if x[0] < px], default=None, key=lambda x: x[0])
    resi = min([x for x in lv if x[0] > px], default=None, key=lambda x: x[0])
    levels = ([lvl(sup[0], f"Support ({sup[1]} touches)", GREEN, 0)] if sup else []) + ([lvl(resi[0], f"Resistance ({resi[1]} touches)", RED, 0)] if resi else [])
    body, rng = abs(last.close - last.open), last.high - last.low
    # breakouts of the level just crossed
    for lvp, n in lv:
        if prev.close <= lvp < last.close and body >= 0.6 * rng and rng >= A:
            return res("BUY", [f"Breakout: the last candle closed strongly above the level {c.f(lvp)} ({n} touches)."], buy_stop=lvp - 0.3 * A, levels=levels)
        if prev.close >= lvp > last.close and body >= 0.6 * rng and rng >= A:
            return res("SELL", [f"Breakdown: the last candle closed strongly below the level {c.f(lvp)} ({n} touches)."], sell_stop=lvp + 0.3 * A, levels=levels)
    if sup and px - sup[0] <= 0.6 * A and last.close > last.open and (min(last.open, last.close) - last.low) >= body * 0.5:
        return res("BUY", [f"Bounce: price is just above support {c.f(sup[0])} ({sup[1]} touches) and the last candle rejected it (green, with a lower wick)."],
                   buy_stop=sup[0] - 0.3 * A, levels=levels)
    if resi and resi[0] - px <= 0.6 * A and last.close < last.open and (last.high - max(last.open, last.close)) >= body * 0.5:
        return res("SELL", [f"Rejection: price is just below resistance {c.f(resi[0])} ({resi[1]} touches) and the last candle was pushed down from it."],
                   sell_stop=resi[0] + 0.3 * A, levels=levels)
    where = []
    if sup: where.append(f"support {c.f(sup[0])}")
    if resi: where.append(f"resistance {c.f(resi[0])}")
    return res("WAIT", [f"Price {c.f(px)} is between " + (" and ".join(where) if where else "no clear levels") + " - nothing to act on at a level."], levels=levels)


def m_mtf(hd, tf_hi, digits):
    if hd is None or len(hd) < 60:
        return res("WAIT", [f"Not enough {tf_hi} candles for the higher-timeframe trend."])
    e20, e50 = ema(hd.close, 20), ema(hd.close, 50); px = float(hd.close.iloc[-1]); a, b = float(e20.iloc[-1]), float(e50.iloc[-1])
    f = lambda x: f"{x:,.{digits}f}"
    if px > a > b:
        return res("BUY", [f"On {tf_hi}, price {f(px)} is above the EMA 20 ({f(a)}) and EMA 50 ({f(b)}) - the bigger trend is up."])
    if px < a < b:
        return res("SELL", [f"On {tf_hi}, price {f(px)} is below the EMA 20 ({f(a)}) and EMA 50 ({f(b)}) - the bigger trend is down."])
    return res("WAIT", [f"On {tf_hi} the averages are mixed - no clear bigger trend."])


# ----------------------------------------------------------------------------------------------- the story
def story(c, spread_price):
    d = c.d.iloc[-5:]; n = len(d)
    ups = int((d.close > d.open).sum()); moved = float(d.close.iloc[-1] - d.open.iloc[0])
    avg_rng = float((c.d.high - c.d.low).iloc[-50:].mean()); now_rng = float((d.high - d.low).mean())
    pace = "busier than usual" if now_rng > 1.3 * avg_rng else ("quieter than usual" if now_rng < 0.7 * avg_rng else "about normal")
    last = c.d.iloc[-1]; rng = last.high - last.low
    pos = (last.close - last.low) / rng if rng > 0 else 0.5
    where = "near its high" if pos > 0.7 else ("near its low" if pos < 0.3 else "in the middle of its range")
    s = [f"Last {n} candles: {ups} up, {n - ups} down; price {'rose' if moved > 0 else 'fell'} {c.f(abs(moved))} ({abs(moved) / c.atr:.1f}x a normal candle).",
         f"The last candle was {'green' if last.close > last.open else 'red'} and closed {where} at {c.f(last.close)}.",
         f"Candles are {pace} (average range {c.f(now_rng)} vs {c.f(avg_rng)}).",
         f"Recent high {c.f(float(c.d.high.iloc[-20:].max()))}, recent low {c.f(float(c.d.low.iloc[-20:].min()))} (last 20 candles)."]
    share = spread_price / c.atr if c.atr > 0 else 0
    quiet = share > 0.125
    s.append(f"The spread ({c.f(spread_price)}) is {share * 100:.0f}% of a normal candle"
             + (" - QUIET market: the spread eats small moves, signals here are weak." if quiet else " - fine."))
    return s, quiet


# ----------------------------------------------------------------------------------------------- main
STRUCTURAL = ("price_action", "smc", "ict", "fib", "sr")


def run_method(f, c, tf, higher):
    if f == "trend": r = m_trend(c)
    elif f == "price_action": r = m_price_action(c)
    elif f == "smc": r = m_smc(c)
    elif f == "ict": r = m_ict(c)
    elif f == "fib": r = m_fib(c)
    elif f == "vwap": r = m_vwap(c, tf)
    elif f == "rsi": r = m_rsi(c)
    elif f == "macd": r = m_macd(c)
    elif f == "sr": r = m_sr(c)
    else: r = m_mtf(higher, HIGHER.get(tf, tf), c.digits)
    r["id"], r["name"] = f, FILTERS[f][0]
    return r


def combine(sides, need):
    """sides: list of +1/-1/0 (one per method). -> +1 / -1 / 0. 'all_but_one': one method may wait or disagree."""
    n = len(sides); want = n if need == "all" else max(1, n - 1)
    b = sum(1 for s in sides if s > 0); s_ = sum(1 for s in sides if s < 0)
    if b >= want and b > s_:
        return 1
    if s_ >= want and s_ > b:
        return -1
    return 0


# ----------------------------------------------------------------------------------------------- steady signals
WINDOW = 300            # candles each reading looks at - the live page and the backtest use the same


def higher_asof(higher, tf_hi_minutes, bar_close):
    """Closed higher-timeframe candles known when a candle closes at `bar_close`."""
    if higher is None or not len(higher):
        return None
    closes = higher.index + pd.Timedelta(minutes=tf_hi_minutes)
    k = int(np.searchsorted(closes.values, np.datetime64(bar_close), side="right"))
    return higher.iloc[max(0, k - 300):k] if k else None


TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}


def replay(df, tf, filters, digits, higher=None, positions=None, progress=None):
    """Raw reading of each method as of each closed candle (only the WINDOW candles up to it).
    -> {f: {"v": int8 array (+1 buy / -1 sell / 0 wait), "bs": buy stop array, "ss": sell stop array}}"""
    n = len(df)
    pos = list(positions) if positions is not None else list(range(WINDOW - 1, n))
    out = {f: {"v": np.zeros(n, np.int8), "bs": np.full(n, np.nan), "ss": np.full(n, np.nan)} for f in filters}
    dummy = np.arange(WINDOW)
    dur = pd.Timedelta(minutes=TF_MIN.get(tf, 15)); hi_min = TF_MIN.get(HIGHER.get(tf, tf), 60)
    for k, i in enumerate(pos):
        if i < 60:
            continue
        d = df.iloc[max(0, i - WINDOW + 1):i + 1]
        c = Ctx(d, digits, dummy[-len(d):], 0.0, 0.0)
        hd = higher_asof(higher, hi_min, df.index[i] + dur) if "mtf" in filters else None
        for f in filters:
            try:
                r = run_method(f, c, tf, hd)
            except Exception:
                continue
            o = out[f]; o["v"][i] = 1 if r["verdict"] == "BUY" else (-1 if r["verdict"] == "SELL" else 0)
            if r.get("buy_stop") is not None: o["bs"][i] = r["buy_stop"]
            if r.get("sell_stop") is not None: o["ss"][i] = r["sell_stop"]
        if progress and k % 50 == 0:
            progress(k / max(1, len(pos)))
    return out


def latch(v, bs, ss, close):
    """Steady signal: a BUY / SELL stays on until the method gives the opposite signal, or a candle closes beyond the
    stop level the method gave when the signal started (the idea is proven wrong). A WAIT in between does not end it.
    After a signal is proven wrong, the same side only comes back after the method has read something else first
    (no switching straight back on from the same old reading).
    -> (side array, start position array (-1 = none), invalidation level array)"""
    n = len(v); side = np.zeros(n, np.int8); start = np.full(n, -1); inv = np.full(n, np.nan)
    cur, st, lv, blocked = 0, -1, np.nan, 0
    for i in range(n):
        r = int(v[i])
        if blocked and r != blocked:
            blocked = 0
        if r != 0 and r != cur and r != blocked:
            cur, st = r, i; lv = bs[i] if r > 0 else ss[i]
        elif cur != 0 and np.isfinite(lv) and ((cur > 0 and close[i] < lv) or (cur < 0 and close[i] > lv)):
            blocked = cur; cur, st, lv = 0, -1, np.nan
        side[i], start[i], inv[i] = cur, st, lv
    return side, start, inv


def choose_stop(entry, side, cands, A, spread, min_extra=0.0):
    """cands: [(method id, name, stop price)]. The stop just beyond the structure that cancels the idea (swing, order
    block, sweep wick, pattern, level) - indicator stops (EMA, VWAP) only if no structure stop fits; the tightest one
    at a sensible distance; a structure stop inside normal noise is moved out to the minimum distance.
    -> (stop, distance, from, note or '')"""
    buf = max(spread, 0.1 * A)
    min_d, max_d = max(0.5 * A, spread * 3, min_extra), 4.0 * A
    best = None
    for group in (STRUCTURAL, None):
        for fid, name, p in cands:
            if p is None or not np.isfinite(p) or (group and fid not in group) or (not group and fid in STRUCTURAL):
                continue
            stop = p - buf if side > 0 else p + buf
            dist = (entry - stop) * side
            who = name
            if 0 < dist < min_d and group:
                dist, stop = min_d, entry - side * min_d
                who = f"{name} - moved out to the minimum distance outside normal candle noise"
            if min_d <= dist <= max_d and (best is None or dist < best[1]):
                best = (float(stop), float(dist), who)
        if best:
            return best + ("",)
    dist = 1.5 * A
    return (float(entry - side * dist), float(dist), "1.5 x the average candle (no structure stop at a sensible distance)",
            "The methods' stops were too close (inside normal noise) or too far, so a volatility stop is used." if cands else "")


# ----------------------------------------------------------------------------------------------- live page
def analyse(d, tf, chosen, digits, bid, ask, times, higher=None, need="all", rr=2.0, risk_usd=10.0, spec=None, lot_fn=None, steady=None):
    """d: CLOSED candles (oldest first). times: chart timestamps (same length). steady: {f: {"side", "since", "bars",
    "level"}} from the replay of the last candles - the verdicts shown and combined are these steady ones."""
    chosen = [f for f in chosen if f in FILTERS] or ["trend", "price_action"]
    c = Ctx(d, digits, times, bid, ask)
    out = []
    for f in chosen:
        r = run_method(f, c, tf, higher)
        r["raw"] = r["verdict"]
        s = (steady or {}).get(f)
        if s is not None:
            sv = "BUY" if s["side"] > 0 else ("SELL" if s["side"] < 0 else "WAIT")
            if sv != "WAIT":
                if r["raw"] == sv:
                    r["reasons"].append(f"{sv} since {s['since']} ({s['bars']} candle{'s' if s['bars'] != 1 else ''} ago)" + (" - new on this candle." if s["bars"] == 0 else "."))
                else:
                    r["reasons"].insert(0, f"Holding {sv} since {s['since']} ({s['bars']} candles ago): no opposite signal yet"
                                        + (f" and no close beyond {c.f(s['level'])}." if s.get("level") is not None else ".")
                                        + f" Right now it reads {r['raw']}:")
                    if s.get("level") is not None:
                        r["buy_stop" if sv == "BUY" else "sell_stop"] = s["level"]
            r["verdict"], r["since"], r["bars"] = sv, s.get("since"), s.get("bars")
        for ln in r["lines"]:                        # a line that restarts (VWAP each session) is drawn as separate pieces
            vals = ln.pop("values"); brk = ln.pop("breaks", None); segs, cur = [], []
            for k, (t, v) in enumerate(zip(times, vals.values)):
                if brk is not None and brk[k] and cur:
                    segs.append(cur); cur = []
                if np.isfinite(v):
                    cur.append({"time": int(t), "value": round(float(v), digits)})
            if cur:
                segs.append(cur)
            ln["segments"] = segs
        out.append(r)
    spread_price = max(ask - bid, 0.0)
    st, quiet = story(c, spread_price)
    sides = [1 if r["verdict"] == "BUY" else (-1 if r["verdict"] == "SELL" else 0) for r in out]
    side = combine(sides, need)
    nb, ns = sides.count(1), sides.count(-1); n = len(out); want = n if need == "all" else max(1, n - 1)
    if side:
        against = ns if side > 0 else nb
        decision = {"action": "BUY" if side > 0 else "SELL", "text": f"ENTER {'BUY' if side > 0 else 'SELL'} - {nb if side > 0 else ns} of {n} methods agree"
                    + (f" (1 says {'sell' if side > 0 else 'buy'})" if against else "")}
    elif nb and ns:
        decision = {"action": "CONFLICT", "text": f"WAIT - methods disagree ({nb} buy, {ns} sell)"}
    else:
        k = max(nb, ns); lean = "buy" if nb > ns else ("sell" if ns else "")
        decision = {"action": "WAIT", "text": f"WAIT - {k} of {n} methods say {lean} (need {want})" if k else f"WAIT - no method has a signal ({n} checked)"}
    plan = make_plan(c, side, out, bid, ask, rr, risk_usd, spec, lot_fn, quiet) if side else None
    return {"filters": out, "decision": decision, "plan": plan, "story": st, "quiet": quiet, "atr": round(c.atr, digits)}


def make_plan(c, side, out, bid, ask, rr, risk_usd, spec, lot_fn, quiet):
    A = c.atr; spread = max(ask - bid, 0.0)
    entry = ask if side > 0 else bid
    key = "buy_stop" if side > 0 else "sell_stop"
    cands = [(r["id"], r["name"], r.get(key)) for r in out if r.get(key) is not None]
    extra = spec["stops_level"] * spec["point"] + spread if spec and spec.get("stops_level") else 0.0
    stop, dist, who, note = choose_stop(entry, side, cands, A, spread, extra)
    notes = [note] if note else []
    target = entry + side * rr * dist
    lots = float(lot_fn(dist, risk_usd)) if lot_fn else 0.0
    per_lot = (dist / spec["tick_size"] * spec["tick_value"]) if spec else 0.0
    real_risk = lots * per_lot if lots else 0.0
    if spec and not lots:
        notes.append(f"Even the smallest size ({spec['vol_min']:g} lot) would risk ${spec['vol_min'] * per_lot:,.2f} here - more than your ${risk_usd:,.2f}. Skip it or risk more.")
    if spread > 0.25 * dist:
        notes.append(f"The spread is {spread / dist * 100:.0f}% of the stop distance - costly; a wider timeframe may suit better.")
    lv = sr_levels(c)
    block = [p for p, _ in lv if (side > 0 and entry < p < target) or (side < 0 and target < p < entry)]
    if block:
        p = block[0] if side > 0 else block[-1]
        notes.append(f"There is a {'resistance' if side > 0 else 'support'} level at {c.f(p)} before the target - price may stall there.")
    if quiet:
        notes.append("Quiet market: in our tests, signals in quiet markets lost money after the spread.")
    d = c.digits
    return {"side": "BUY" if side > 0 else "SELL", "entry": round(entry, d), "stop": round(stop, d), "target": round(target, d),
            "dist": round(dist, d), "rr": rr, "stop_from": who, "lots": lots, "risk": round(real_risk, 2), "reward": round(real_risk * rr, 2),
            "spread_cost": round(lots * (spread / spec["tick_size"] * spec["tick_value"]), 2) if spec and lots else 0.0, "notes": notes}
