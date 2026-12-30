"""XM's MT5 server clock is LONDON time + 2 hours (it follows EUROPEAN daylight saving), checked on 5 years of XM data in
Dec 2026 - not New York + 7 h, which is wrong for about 3 weeks a year (US and EU switch on different dates)."""
from datetime import timedelta
from zoneinfo import ZoneInfo

import pandas as pd

LONDON, IST, UTC = ZoneInfo("Europe/London"), ZoneInfo("Asia/Kolkata"), ZoneInfo("UTC")


def server_to_ist(t):
    t = pd.Timestamp(t) - pd.Timedelta(hours=2)                     # = London local time
    return t.tz_localize(LONDON, ambiguous=True, nonexistent="shift_forward").tz_convert(IST)


def ist_str(t, fmt="%H:%M"):
    return server_to_ist(t).strftime(fmt) + " IST"


def utc_index_to_server(idx_utc):
    """UTC timestamps (naive) -> XM server time (naive): London local time + 2 hours."""
    lon = pd.DatetimeIndex(idx_utc).tz_localize("UTC").tz_convert(LONDON).tz_localize(None)
    return lon + timedelta(hours=2)
