"""指標とスコア。日次運用とバックテストで同じ計算を使う（ずれを防ぐ）。

日本株向けに、モメンタムだけに頼らず
短期リバーサル・52週高値への近さ・値動きの穏やかさなども組み合わせる。
"""
import math

import numpy as np
import pandas as pd

FACTORS = ["mom20", "mom60", "trend", "rsi", "volume", "lowvol", "rev5", "high52"]

FACTOR_HELP = {
    "mom20": "20営業日の騰落率", "mom60": "60営業日の騰落率",
    "trend": "株価と25日線・75日線の並びと傾き", "rsi": "RSIが55前後（上昇中の押し目）ほど高評価",
    "volume": "直近5日の出来高の増え方", "lowvol": "値動きの穏やかさ",
    "rev5": "直近1週間で下げた銘柄ほど高評価（短期の行き過ぎの戻り）",
    "high52": "52週高値に近いほど高評価",
}


def panels(prices: dict) -> dict:
    """{銘柄: 日足} → {項目: 日付×銘柄 の表}"""
    cols = {k: pd.DataFrame({c: df[k] for c, df in prices.items()}).sort_index()
            for k in ("Open", "High", "Low", "Close", "Volume")}
    close = cols["Close"].ffill(limit=5)
    return {"open": cols["Open"], "high": cols["High"], "low": cols["Low"],
            "close": close, "volume": cols["Volume"]}


def factor_panels(p: dict) -> dict:
    close, high, low, vol = p["close"], p["high"], p["low"], p["volume"]
    ma25, ma75 = close.rolling(25).mean(), close.rolling(75).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    vol20 = close.pct_change(fill_method=None).rolling(20).std() * math.sqrt(252)
    prev = close.shift(1)
    tr = np.fmax(np.fmax(high - low, (high - prev).abs()), (low - prev).abs())
    chg1w = close / close.shift(5) - 1
    return {
        "mom20": close / close.shift(20) - 1,
        "mom60": close / close.shift(60) - 1,
        "trend": (close > ma25).astype(float) + (ma25 > ma75).astype(float)
                 + (ma25 / ma25.shift(5) - 1) * 20,
        "rsi": 1 - (rsi - 55).abs() / 45,
        "volume": np.log(vol.rolling(5).mean().clip(lower=1) / vol.rolling(25).mean().clip(lower=1)),
        "lowvol": -vol20,
        "rev5": -chg1w,
        "high52": close / close.rolling(250, min_periods=120).max(),
        # 表示・損切り計算用
        "rsi_raw": rsi, "vol20": vol20, "chg1w": chg1w,
        "atr": tr.rolling(14).mean(),
        "ma75": ma75,
    }


def zscore_panels(fp: dict) -> dict:
    """日ごとに銘柄間で標準化（−3〜+3）。データが足りない所は0。"""
    out = {}
    for k in FACTORS:
        f = fp[k]
        z = f.sub(f.mean(axis=1), axis=0).div(f.std(axis=1).replace(0, np.nan), axis=0)
        out[k] = z.clip(-3, 3)
    return out


def score_panel(zp: dict, weights: dict, valid: pd.DataFrame) -> pd.DataFrame:
    s = sum(weights.get(k, 0) * zp[k].fillna(0) for k in FACTORS)
    return s.where(valid)


def score_universe(prices: dict, params: dict, names: dict) -> pd.DataFrame:
    """最新日の全銘柄スコア表（スコア順）。"""
    prices = {c: df for c, df in prices.items() if c in names and len(df) >= 80}
    if not prices:
        return pd.DataFrame()
    p = panels(prices)
    fp = factor_panels(p)
    zp = zscore_panels(fp)
    valid = fp["mom60"].notna()
    score = score_panel(zp, params["weights"], valid).iloc[-1]
    last = p["close"].index[-1]
    rows = []
    for code in prices:
        if pd.isna(score.get(code)):
            continue
        rows.append({
            "code": code, "name": names[code], "date": str(last.date()),
            "close": round(float(p["close"][code].iloc[-1]), 1),
            "score": float(score[code]),
            "rsi_raw": round(float(fp["rsi_raw"][code].iloc[-1]), 1),
            "chg1w": float(fp["chg1w"][code].iloc[-1]),
            "mom20": float(fp["mom20"][code].iloc[-1]), "mom60": float(fp["mom60"][code].iloc[-1]),
            "vol20": float(fp["vol20"][code].iloc[-1]),
            "high52": float(fp["high52"][code].iloc[-1]),
            "trend": float(fp["trend"][code].iloc[-1]),
            "atr": float(fp["atr"][code].iloc[-1]),
        })
    return pd.DataFrame(rows).sort_values("score", ascending=False).reset_index(drop=True)


def regime_ok(bench_df: pd.DataFrame, params: dict):
    """地合い判定：TOPIX連動ETFが移動平均より上なら新規買いOK。"""
    if bench_df is None or len(bench_df) < params["regime_ma"]:
        return True, None, None
    c = bench_df["Close"]
    ma = float(c.rolling(params["regime_ma"]).mean().iloc[-1])
    last = float(c.iloc[-1])
    ok = (last >= ma) or not params.get("regime_filter", True)
    return ok, round(last, 1), round(ma, 1)


def candidate_rows(tab: pd.DataFrame, n: int, exclude=()) -> list:
    out = []
    for _, r in tab.iterrows():
        if r["code"] in exclude:
            continue
        out.append({
            "code": r["code"], "name": r["name"], "close": r["close"],
            "score": round(float(r["score"]), 3), "atr": round(float(r["atr"]), 1),
            "mom20_pct": round(r["mom20"] * 100, 1), "mom60_pct": round(r["mom60"] * 100, 1),
            "chg1w_pct": round(r["chg1w"] * 100, 1), "rsi": r["rsi_raw"],
            "volatility_pct": round(r["vol20"] * 100, 1),
            "from_52w_high_pct": round((r["high52"] - 1) * 100, 1),
        })
        if len(out) >= n:
            break
    return out
