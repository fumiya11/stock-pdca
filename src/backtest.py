"""過去10年の株価でルールを検証し、月1回だけ設定を見直す（Act）。

- 期間の前半70%（学習期間）で成績が良い設定を選ぶ
- 後半30%（検証期間＝選ぶときに見ていない期間）でも「今の設定」に勝ったときだけ採用する
  → たまたま過去に合っただけの設定（過剰最適化）を避けるため
- AIが出した設定案も候補に入れ、同じ基準で検証する

注意：AIの拒否権と決算回避は過去データで再現できないため、ここではルール部分だけを検証する。
また監視銘柄は「今の大型株」なので、過去に上場廃止・低迷した銘柄が入らず、成績はやや良く出やすい。
"""
import copy
import statistics

import numpy as np
import pandas as pd

from .common import DEFAULT_PARAMS, log
from .scoring import FACTORS, factor_panels, panels, score_panel, zscore_panels

WARMUP = 260  # 指標が揃うまでの日数

WEIGHT_PRESETS = {
    "バランス": DEFAULT_PARAMS["weights"],
    "モメンタム重視": {"mom20": .30, "mom60": .30, "trend": .20, "rsi": .05, "volume": .05, "lowvol": .10},
    "リバーサル重視": {"rev5": .40, "rsi": .20, "lowvol": .20, "trend": .10, "high52": .10},
    "高値圏＋低ボラ": {"high52": .35, "lowvol": .30, "trend": .20, "mom60": .15},
    "低ボラ＋押し目": {"lowvol": .35, "rsi": .25, "rev5": .20, "trend": .20},
}
EXIT_PRESETS = [(1.5, 3.0), (2.0, 4.0), (2.5, 5.0), (3.0, 3.0)]
REGIME_PRESETS = [True, False]


def _full_weights(w):
    w = {k: float(w.get(k, 0)) for k in FACTORS}
    s = sum(w.values()) or 1
    return {k: round(v / s, 3) for k, v in w.items()}


def prepare(prices, cfg, names):
    stock = {c: df for c, df in prices.items() if c in names}
    p = panels(stock)
    fp = factor_panels(p)
    zp = zscore_panels(fp)
    bench = prices[cfg["benchmark"]]["Close"].reindex(p["close"].index).ffill()
    return {"p": p, "fp": fp, "zp": zp, "bench": bench,
            "valid": fp["mom60"].notna() & fp["atr"].notna()}


def simulate(prep, params, cfg):
    p, fp = prep["p"], prep["fp"]
    close = p["close"]
    dates = close.index
    cols = list(close.columns)
    j_of = {c: j for j, c in enumerate(cols)}
    O, H, L, C = (p["open"].reindex(columns=cols).values, p["high"].reindex(columns=cols).values,
                  p["low"].reindex(columns=cols).values, close.values)
    A = fp["atr"].values
    score = score_panel(prep["zp"], params["weights"], prep["valid"])
    bench = prep["bench"].values
    bma = prep["bench"].rolling(params["regime_ma"]).mean().values
    week = dates.to_period("W-FRI")
    is_week_end = np.r_[week[1:] != week[:-1], [False]]  # 最終日は発注しない

    maxpos, hold_limit = cfg["max_positions"], cfg["max_hold_weeks"] * 5
    ks, kt = params["atr_stop_mult"], params["atr_target_mult"]
    cash, pos, buys, sells, trades, eq = 1.0, {}, [], [], [], []

    def close_pos(c, px, i, why):
        nonlocal cash
        q = pos.pop(c)
        cash += q["sh"] * px
        trades.append({"exit": dates[i], "ret": px / q["entry"] - 1, "why": why})

    for i in range(WARMUP, len(dates)):
        for c in sells:  # 週明けの寄付で売り
            if c in pos:
                px = O[i, j_of[c]]
                close_pos(c, px if px > 0 else C[i - 1, j_of[c]], i, "入れ替え")
        sells = []
        if buys:  # 週明けの寄付で買い
            equity = cash + sum(q["sh"] * (C[i - 1, j_of[c]] if C[i - 1, j_of[c]] > 0 else q["entry"])
                                for c, q in pos.items())
            for c, atr in buys:
                px = O[i, j_of[c]]
                if c in pos or len(pos) >= maxpos or not px > 0:
                    continue
                amt = min(cash, equity / maxpos)
                if amt < equity * 0.02:
                    continue
                cash -= amt
                pos[c] = {"sh": amt / px, "entry": px, "stop": px - atr * ks,
                          "target": px + atr * kt, "i0": i}
            buys = []
        for c in list(pos):  # OCO（逆指値の損切り・指値の利確）
            q, j = pos[c], j_of[c]
            o, h, l = O[i, j], H[i, j], L[i, j]
            if not l > 0:
                continue
            first = q["i0"] == i
            if l <= q["stop"]:
                close_pos(c, q["stop"] if (first or o > q["stop"]) else o, i, "損切り")
            elif h >= q["target"]:
                close_pos(c, q["target"] if (first or o < q["target"]) else o, i, "利確")
        eq.append(cash + sum(q["sh"] * (C[i, j_of[c]] if C[i, j_of[c]] > 0 else q["entry"])
                             for c, q in pos.items()))

        if not is_week_end[i]:
            continue
        sells = [c for c, q in pos.items() if i - q["i0"] >= hold_limit]
        if params.get("regime_filter") and bma[i] > 0 and bench[i] < bma[i]:
            continue
        slots = maxpos - len(pos) + len(sells)
        if slots <= 0:
            continue
        row = score.iloc[i].dropna().sort_values(ascending=False)
        buys = [(c, A[i, j_of[c]]) for c in row.index if c not in pos and A[i, j_of[c]] > 0][:slots]
    return pd.Series(eq, index=dates[WARMUP:]), trades


def metrics(eq, trades, start, end, bench=None):
    seg = eq[(eq.index >= start) & (eq.index <= end)]
    if len(seg) < 20:
        return None
    years = max((seg.index[-1] - seg.index[0]).days / 365.25, 0.1)
    cagr = float((seg.iloc[-1] / seg.iloc[0]) ** (1 / years) - 1)
    dd = float((1 - seg / seg.cummax()).max())
    tr = [float(t["ret"]) for t in trades if start <= t["exit"] <= end]
    wins = [r for r in tr if r > 0]
    losses = [r for r in tr if r <= 0]
    out = {
        "cagr": round(cagr, 4), "max_dd": round(dd, 4),
        "trades": len(tr),
        "win_rate": round(len(wins) / len(tr), 3) if tr else None,
        "expectancy": round(statistics.mean(tr), 4) if tr else None,
        "payoff": round(statistics.mean(wins) / abs(statistics.mean(losses)), 2)
        if wins and losses and statistics.mean(losses) else None,
        "score": round(cagr / max(dd, 0.05), 3),
    }
    if bench is not None:
        b = bench[(bench.index >= start) & (bench.index <= end)].dropna()
        if len(b) > 20:
            out["bench_cagr"] = round(float((b.iloc[-1] / b.iloc[0]) ** (1 / years) - 1), 4)
            out["bench_max_dd"] = round(float((1 - b / b.cummax()).max()), 4)
    return out


def _configs(current, ai_weights):
    yield "現在の設定", copy.deepcopy(current)
    if ai_weights:
        c = copy.deepcopy(current)
        c["weights"] = _full_weights(ai_weights)
        yield "AIの提案（重み）", c
    for wname, w in WEIGHT_PRESETS.items():
        for ks, kt in EXIT_PRESETS:
            for rg in REGIME_PRESETS:
                yield (f"{wname}／損切りATR×{ks}・利確ATR×{kt}／地合い{'あり' if rg else 'なし'}",
                       {**copy.deepcopy(DEFAULT_PARAMS), "weights": _full_weights(w),
                        "atr_stop_mult": ks, "atr_target_mult": kt, "regime_filter": rg})


def run(prices, cfg, names, current, ai_weights=None, run_date=None):
    if cfg["benchmark"] not in prices:
        log("バックテスト：ベンチマークが取得できないためスキップ")
        return None, None
    prep = prepare(prices, cfg, names)
    dates = prep["p"]["close"].index[WARMUP:]
    if len(dates) < 250:
        log("バックテスト：データ期間が短すぎるためスキップ")
        return None, None
    start, end = dates[0], dates[-1]
    cut = start + (end - start) * 0.7
    rows = []
    for label, params in _configs(current, ai_weights):
        eq, trades = simulate(prep, params, cfg)
        rows.append({
            "label": label, "params": params,
            "train": metrics(eq, trades, start, cut, prep["bench"]),
            "valid": metrics(eq, trades, cut, end, prep["bench"]),
            "all": metrics(eq, trades, start, end, prep["bench"]),
        })
    ok = [r for r in rows if r["train"] and r["valid"] and r["train"]["trades"] >= 50]
    ok.sort(key=lambda r: -r["train"]["score"])
    cur = rows[0]
    best = ok[0] if ok else cur

    adopt = False
    if best is cur:
        reason = "今の設定が学習期間で最も良かったため、そのまま続けます"
    elif not (best["valid"] and cur["valid"]):
        reason = "検証期間のデータが足りないため、変更を見送ります"
    elif best["valid"]["trades"] < 20:
        reason = "検証期間の売買回数が少なく判断できないため、変更を見送ります"
    elif best["valid"]["score"] > cur["valid"]["score"] * 1.05 + 0.02:
        adopt = True
        reason = "見ていない期間（検証期間）でも今の設定を上回ったため採用します"
    else:
        reason = "学習期間では良かったものの、検証期間で今の設定に勝てなかったため見送ります（過剰最適化の疑い）"

    new_params = copy.deepcopy(best["params"]) if adopt else copy.deepcopy(current)
    if adopt:
        new_params["source"] = f"{run_date} の過去検証で採用：{best['label']}"

    def slim(r):
        return {"label": r["label"], "train": r["train"], "valid": r["valid"], "all": r["all"]}

    report = {
        "date": str(run_date), "period": [str(start.date()), str(cut.date()), str(end.date())],
        "n_configs": len(rows), "adopted": adopt, "reason": reason,
        "current": slim(cur), "best": slim(best),
        "ranking": [slim(r) for r in ok[:10]],
        "notes": [
            "AIの拒否権と決算回避は過去データで再現できないため、ルール部分だけの検証です。",
            "監視銘柄が今の大型株のため、過去に低迷・上場廃止した銘柄が入らず、成績はやや良く出やすい点に注意してください。",
            "株数は端数ありで計算しています（100株単位の制約は無視）。手数料0円・寄付約定を想定。",
        ],
    }
    log(f"バックテスト：{len(rows)}通りを検証。{reason}")
    return new_params, report
