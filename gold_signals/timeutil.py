"""XM's MT5 server clock is New York time + 7 hours (it follows New York daylight saving)."""
from datetime import timedelta
from zoneinfo import ZoneInfo

NY, IST = ZoneInfo("America/New_York"), ZoneInfo("Asia/Kolkata")


def server_to_ist(t):
    ny = (t - timedelta(hours=7)).to_pydatetime().replace(tzinfo=NY) if hasattr(t, "to_pydatetime") else (t - timedelta(hours=7)).replace(tzinfo=NY)
    return ny.astimezone(IST)


def ist_str(t, fmt="%H:%M"):
    return server_to_ist(t).strftime(fmt) + " IST"
