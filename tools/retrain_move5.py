"""Re-train the fast-move model on fresh XM gold candles (run on your PC with the XM MT5 terminal open and logged in).
Gold's volatility changes over the months (a $5 move in 5 minutes happened in 1% of windows in 2024, 31% in 2026), so
re-train every month or two:
    .venv\\Scripts\\python tools\\retrain_move5.py              # candles from 2025-01-01 to now
    .venv\\Scripts\\python tools\\retrain_move5.py 2025-06-01   # another start date
It tests first (trains on all but the last 4 months, reports accuracy on those 4 months), then trains on everything and
writes gold_signals/move5_model.txt + move5_meta.json. Commit and push them; GitHub uses them from the next run."""
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from gold_signals import move5  # noqa: E402


def candles(start):
    import MetaTrader5 as mt5
    if not mt5.initialize():
        raise SystemExit(f"MT5 did not start: {mt5.last_error()}")
    names = {s.name for s in mt5.symbols_get()}
    sym = next((x for x in ("GOLD", "XAUUSD", "XAUUSD.", "XAUUSDm") if x in names), None)
    mt5.symbol_select(sym, True)
    parts, a = [], pd.Timestamp(start)
    while a < pd.Timestamp.now():
        b = a + pd.Timedelta(days=30)
        r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M1, a.to_pydatetime(), b.to_pydatetime())
        if r is not None and len(r):
            parts.append(pd.DataFrame(r))
        a = b
    d = pd.concat(parts); d["time"] = pd.to_datetime(d["time"], unit="s")
    d = d.drop_duplicates("time").set_index("time").sort_index().rename(columns={"tick_volume": "volume"})
    return d[["open", "high", "low", "close", "volume"]].astype(float)


def targets(d, times, move):
    pos = d.index.searchsorted(times) - 1
    H, L, C, idx = d["high"].values, d["low"].values, d["close"].values, d.index
    hit = np.full(len(times), np.nan)
    for j, p in enumerate(pos):
        if p < 0 or p + 5 >= len(C) or (idx[p + 5] - idx[p]) > pd.Timedelta(minutes=8):
            continue
        hit[j] = float(H[p + 1:p + 6].max() - C[p] >= move or C[p] - L[p + 1:p + 6].min() >= move)
    return pd.Series(hit, index=times)


def main():
    import lightgbm as lgb
    from sklearn.metrics import roc_auc_score
    start = sys.argv[1] if len(sys.argv) > 1 else "2025-01-01"
    d = candles(start)
    X, _ = move5.features(d)
    y = targets(d, X.index, move5.MOVE)
    D = X.assign(hit=y).dropna(subset=["hit", "atr288", "norm_tod"])
    D = D[(D["hour"] >= 1) & (D["hour"] < 23)]
    P = dict(objective="binary", learning_rate=0.03, num_leaves=31, min_data_in_leaf=300, feature_fraction=0.8, bagging_fraction=0.8,
             bagging_freq=1, lambda_l2=5, verbose=-1, seed=7)
    cut = D.index[-1] - pd.Timedelta(days=120)
    tr, te = D.index < cut, D.index >= cut
    m = lgb.train(P, lgb.Dataset(D.loc[tr, move5.FEATURES], D.loc[tr, "hit"]), num_boost_round=400)
    p = m.predict(D.loc[te, move5.FEATURES]); T = D[te].assign(p=p)
    print(f"test on the last 4 months: AUC {roc_auc_score(T.hit, T.p):.3f}, $5 moves in {T.hit.mean() * 100:.1f}% of 5-min windows")
    for a, b in ((0, .2), (.2, .4), (.4, .6), (.6, .8), (.8, 1.01)):
        k = (T.p >= a) & (T.p < b)
        print(f"  said {a:.0%}-{min(b, 1):.0%}: a $5 move came {T.hit[k].mean() * 100:.0f}% of the time (n={k.sum()})")
    m = lgb.train(P, lgb.Dataset(D[move5.FEATURES], D["hit"]), num_boost_round=400)
    m.save_model(str(ROOT / "gold_signals" / "move5_model.txt"))
    meta = dict(move5.META, trained_on=f"XM gold 1-min, {D.index[0]:%Y-%m-%d} .. {D.index[-1]:%Y-%m-%d} (server time London+2)",
                n=int(len(D)), base_rate=round(float(D.hit.mean()), 4), retrained=datetime.now().strftime("%Y-%m-%d %H:%M"),
                test=f"last 4 months held out: AUC {roc_auc_score(T.hit, T.p):.3f}")
    (ROOT / "gold_signals" / "move5_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print("saved gold_signals/move5_model.txt and move5_meta.json - commit and push them")


if __name__ == "__main__":
    main()
