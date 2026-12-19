"""Gold prices from the MetaTrader 5 terminal on this PC (XM). The terminal must be installed; it is opened and logged in
with the details in .env (MT5_PATH / MT5_LOGIN / MT5_PASSWORD / MT5_SERVER), or used as it is if already logged in."""
import pandas as pd

from . import config


class MT5Feed:
    def __init__(self):
        import MetaTrader5 as mt5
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
