"""Gold prices from the MetaTrader 5 terminal on this PC (XM). The terminal must be installed; it is opened and logged in
with the details in .env (MT5_PATH / MT5_LOGIN / MT5_PASSWORD / MT5_SERVER), or used as it is if already logged in."""
import pandas as pd

from . import config


class MT5Feed:
    def __init__(self):
        import MetaTrader5 as mt5  # Windows only
        self.mt5 = mt5; self.symbol = None

    def connect(self):
        kw = {}
        if config.get("MT5_PATH"):
            kw["path"] = config.get("MT5_PATH")
        if config.get("MT5_LOGIN"):
            kw.update(login=int(config.get("MT5_LOGIN")), password=config.get("MT5_PASSWORD"), server=config.get("MT5_SERVER"))
        if not self.mt5.initialize(**kw):
            raise RuntimeError(f"MT5 did not start: {self.mt5.last_error()} - check MT5_PATH / login details in .env")
        want = config.get("SYMBOL")
        names = [s.name for s in self.mt5.symbols_get()]
        for cand in ([want] if want else []) + ["GOLD", "XAUUSD", "XAUUSD.", "XAUUSDm"]:
            if cand in names:
                self.symbol = cand; break
        if not self.symbol:
            gold = [x for x in names if "XAU" in x.upper() or x.upper().startswith("GOLD")]
            if not gold:
                raise RuntimeError("No gold symbol found in this MT5 account - set SYMBOL= in .env")
            self.symbol = gold[0]
        self.mt5.symbol_select(self.symbol, True)
        return self.symbol

    def bars(self, count=60000):
        """Closed 1-minute candles (server time). The newest candle MT5 gives is still forming, so it is dropped."""
        r = self.mt5.copy_rates_from_pos(self.symbol, self.mt5.TIMEFRAME_M1, 0, count + 1)
        if r is None or len(r) < 100:
            self.connect()
            r = self.mt5.copy_rates_from_pos(self.symbol, self.mt5.TIMEFRAME_M1, 0, count + 1)
            if r is None or len(r) < 100:
                raise RuntimeError(f"No candles from MT5: {self.mt5.last_error()}")
        d = pd.DataFrame(r); d["time"] = pd.to_datetime(d["time"], unit="s")
        d = d.rename(columns={"tick_volume": "volume"}).set_index("time")[["open", "high", "low", "close", "volume", "spread"]]
        return d.iloc[:-1]

    def spread_now(self):
        t = self.mt5.symbol_info_tick(self.symbol); i = self.mt5.symbol_info(self.symbol)
        return round(t.ask - t.bid, 2) if t and i else None


class TwelveDataFeed:
    """Gold 1-minute prices from Twelve Data (https://twelvedata.com, free key: 8 calls a minute, 800 a day).
    No MT5 needed, so it runs anywhere (GitHub Actions). Candles are kept in data/bars.pkl and only the new ones are
    downloaded each run. Twelve Data has no tick volume or spread: the VWAP is time-weighted and the spread is a fixed
    $0.55 (XM's typical gold spread in 2026; it was $0.32 before 23 Dec 2026) - tested on 2022-2026 with the same rules, the results held (see README)."""
    URL = "https://api.twelvedata.com/time_series"

    def __init__(self, key=None, symbol=None, cache=None, spread_points=55):
        self.key = key or config.get("TWELVEDATA_API_KEY")
        self.symbol = symbol or config.get("TD_SYMBOL", "XAU/USD")
        self.cache = cache or (config.DATA / "bars.pkl")
        self.spread = spread_points; self.calls = 0

    def connect(self):
        if not self.key:
            raise RuntimeError("Set TWELVEDATA_API_KEY (free key from twelvedata.com)")
        return self.symbol

    def _get(self, **params):
        import time as _t
        import requests
        if self.calls and self.calls % 7 == 0:
            _t.sleep(62)                                           # free plan: 8 calls a minute
        self.calls += 1
        r = requests.get(self.URL, params=dict(symbol=self.symbol, interval="1min", timezone="UTC", order="asc",
                                                apikey=self.key, **params), timeout=30).json()
        if r.get("status") != "ok":
            if r.get("code") == 400 and "No data" in str(r.get("message", "")):
                return pd.DataFrame()
            raise RuntimeError(f"Twelve Data: {r.get('code')} {r.get('message')}")
        d = pd.DataFrame(r["values"])
        d["time"] = pd.to_datetime(d["datetime"]); d = d.set_index("time")[["open", "high", "low", "close"]].astype(float)
        return d

    @staticmethod
    def to_server(idx_utc):
        """UTC -> XM server time (New York + 7 h), the clock the rules were tested on."""
        ny = idx_utc.tz_localize("UTC").tz_convert("America/New_York").tz_localize(None)
        return ny + pd.Timedelta(hours=7)

    def bars(self, count=60000):
        have = pd.read_pickle(self.cache) if self.cache.exists() else pd.DataFrame()
        if len(have):
            start = (have.index[-1] - pd.Timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M:%S")
            new = self._get(start_date=start, outputsize=5000)
            if len(new) >= 5000:                                   # too long since the last run: start fresh
                have = pd.DataFrame()
            else:
                have = pd.concat([have, new]); have = have[~have.index.duplicated(keep="last")].sort_index()
        if not len(have):                                                      # first run: walk back ~60,000 candles (about 13 calls)
            parts, end = [], None
            while sum(map(len, parts)) < count:
                p = self._get(outputsize=5000, **({"end_date": end} if end else {}))
                if p.empty or (parts and p.index[0] >= parts[-1].index[0]):
                    break
                parts.append(p); end = (p.index[0] - pd.Timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
            have = pd.concat(parts[::-1]); have = have[~have.index.duplicated()].sort_index()
        now = pd.Timestamp.now("UTC").tz_localize(None).floor("min")
        have = have[have.index < now].iloc[-count:]                # drop the candle still forming
        self.cache.parent.mkdir(parents=True, exist_ok=True); have.to_pickle(self.cache)
        d = have.copy(); d.index = self.to_server(d.index)
        d["volume"] = 0; d["spread"] = self.spread
        return d


def make_feed():
    src = (config.get("DATA_SOURCE") or ("twelvedata" if config.get("TWELVEDATA_API_KEY") else "mt5")).lower()
    return TwelveDataFeed() if src.startswith("twelve") else MT5Feed()
