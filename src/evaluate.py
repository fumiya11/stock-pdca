"""Check: 仮想売買の成績と、先週の判断の答え合わせ

- ルールのみ（スコア上位）と最終判断（AIの拒否後）の、提案から1週間後の平均騰落率
- AIごとの「拒否の目利き」：拒否しなかった候補の平均 − 拒否した候補の平均
  （プラスなら、そのAIは実際に下がる銘柄をうまく避けられている）
"""
import datetime as dt
import statistics

from .common import DATA, load_json, save_json


def _ret(a, b):
    return round(b / a - 1, 4) if a else None


def _at_or_before(hist, date):
    best = None
    for h in hist:
        if h["date"] <= str(date):
            best = h
    return best


def weekly_check(state, prices, prev_week, cfg, today):
    hist = state["equity_history"]
    res = {"date": str(today)}
    if hist:
        now = hist[-1]
        wk = _at_or_before(hist, today - dt.timedelta(days=7)) or hist[0]
        res.update({
            "equity": now["equity"],
            "week_return": _ret(wk["equity"], now["equity"]),
            "bench_week_return": _ret(wk["bench"], now["bench"]),
            "cum_return": _ret(cfg["initial_cash"], now["equity"]),
            "bench_cum_return": _ret(hist[0]["bench"], now["bench"]),
        })
    trades = state["trades"]
    res["closed_trades"] = len(trades)
    if trades:
        rets = [t["pnl_pct"] for t in trades]
        wins = [r for r in rets if r > 0]
        losses = [r for r in rets if r <= 0]
        res["win_rate"] = round(len(wins) / len(rets), 3)
        res["avg_trade_return"] = round(statistics.mean(rets), 4)  # 期待値（1回あたり）
        if wins and losses and statistics.mean(losses):
            res["payoff"] = round(statistics.mean(wins) / abs(statistics.mean(losses)), 2)
    res["recent_trades"] = [t for t in trades if t["exit_date"] > str(today - dt.timedelta(days=7))]

    res["proposal_eval"], res["veto_edge"] = {}, {}
    if prev_week and prev_week.get("candidates"):
        ref = {c["code"]: c["close"] for c in prev_week["candidates"]}
        fwd = {}
        for code, p0 in ref.items():
            df = prices.get(code)
            if df is not None and p0:
                fwd[code] = float(df["Close"].iloc[-1]) / p0 - 1

        def avg(codes):
            r = [fwd[c] for c in codes if c in fwd]
            return round(statistics.mean(r), 4) if r else None

        n = cfg["max_positions"]
        res["proposal_eval"] = {k: v for k, v in {
            "rule": avg([c["code"] for c in prev_week["candidates"][:n]]),
            "final": avg([b["code"] for b in prev_week.get("decision", {}).get("buy", [])]),
        }.items() if v is not None}
        for ai, op in prev_week.get("opinions", {}).items():
            vetoed = {str(v.get("code", "")) for v in op.get("veto") or [] if isinstance(v, dict)}
            vetoed = {c if c.endswith(".T") else c + ".T" for c in vetoed}
            bad, good = avg([c for c in fwd if c in vetoed]), avg([c for c in fwd if c not in vetoed])
            if bad is not None and good is not None:
                res["veto_edge"][ai] = round(good - bad, 4)
    return res


def _push(board, key, value, week_date):
    e = board.setdefault(key, {"weeks": 0, "sum": 0.0, "wins": 0, "history": []})
    e["weeks"] += 1
    e["sum"] = round(e["sum"] + value, 4)
    e["wins"] += int(value > 0)
    e["avg"] = round(e["sum"] / e["weeks"], 4)
    e["history"] = (e["history"] + [{"week": str(week_date), "ret": value}])[-26:]


def update_scoreboard(check, week_date):
    sb = load_json(DATA / "ai_scoreboard.json", {})
    if "picks" not in sb:
        sb = {"picks": {}, "veto_edge": {}}
    for k, v in check.get("proposal_eval", {}).items():
        _push(sb["picks"], k, v, week_date)
    for k, v in check.get("veto_edge", {}).items():
        _push(sb["veto_edge"], k, v, week_date)
    save_json(DATA / "ai_scoreboard.json", sb)
    return sb
