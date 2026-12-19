"""Settings from the .env file next to the project (never committed)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def load_env(path=None):
    p = Path(path or os.environ.get("GOLD_SIGNALS_ENV") or ROOT / ".env")
    if p.exists():
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def get(key, default=""):
    return (os.environ.get(key) or default).strip()
