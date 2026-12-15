"""仮想売買（ペーパートレード）

想定する人間の操作は「週1回、証券会社に注文を入れる」だけ。
- 買い: 週明けの寄付（始値）で成行買い
- 同時に OCO 注文（損切りの逆指値 + 利確の指値。幅は銘柄ごとのATR基準）を入れておく
- 売り提案: 週明けの寄付で成行売り
これを日足データで再現する。手数料は0円（主要ネット証券の国内株手数料無料プラン想定）。
"""
import datetime as dt

from .common import add_event


def _d(s) -> dt.date:
    return dt.date.fromisoformat(str(s))


def equity_value(state: dict) -> float:
    return state["cash"] + sum(p["shares"] * p.get("last_price", p["entry_price"])
                               for p in state["positions"])


def close_position(state, pos, price, date, reason):
    state["cash"] += pos["shares"] * price
    pnl = (price - pos["entry_price"]) * pos["shares"]
    state["trades"].append({
        "code": pos["code"], "name": pos["name"], "shares": pos["shares"],
        "entry_date": pos["entry_date"], "entry_price": round(pos["entry_price"], 1),
        "exit_date": str(date), "exit_price": round(price, 1),
        "pnl": round(pnl), "pnl_pct": round(price / pos["entry_price"] - 1, 4),
        "reason": reason, "votes": pos.get("votes", []),
    })
    state["positions"].remove(pos)
    add_event(state, f"売却 {pos['name']} {pos['shares']}株 @{price:,.0f}（{reason}）損益 {pnl:+,.0f}円", date)


def fill_pending(state, prices, params, cfg):
    lot = 1 if cfg.get("allow_odd_lot") else cfg["lot_size"]
    remaining = []
    orders = sorted(state["pending_orders"], key=lambda o: o["side"] != "sell")  # 売りを先に
    budget_base = None
    for o in orders:
        df = prices.get(o["code"])
        if df is None:
            remaining.append(o)
            continue
        after = df[df.index.date > _d(o["created"])]
        if after.empty:
            remaining.append(o)  # まだ翌営業日が来ていない
            continue
        ts = after.index[0]
        px = float(after.iloc[0]["Open"])
        held = next((p for p in state["positions"] if p["code"] == o["code"]), None)

        if o["side"] == "sell":
            if held:
                close_position(state, held, px, ts.date(), o.get("reason", "売り提案"))
            continue

        if held or len(state["positions"]) >= cfg["max_positions"]:
            continue
        if budget_base is None:
            budget_base = equity_value(state)
        target = min(state["cash"], budget_base / cfg["max_positions"])
        shares = int(target // (px * lot)) * lot
        if shares <= 0:
            add_event(state, f"資金不足で見送り {o['name']}（{lot}株で{px * lot:,.0f}円）", ts.date())
            continue
        # 損切り・利確幅は「その銘柄の普段の値動き（ATR）」に合わせる
        atr = o.get("atr") or px * 0.03
        stop = round(px - atr * o.get("atr_stop_mult", params["atr_stop_mult"]), 1)
        target = round(px + atr * o.get("atr_target_mult", params["atr_target_mult"]), 1)
        state["cash"] -= shares * px
        state["positions"].append({
            "code": o["code"], "name": o["name"], "shares": shares,
            "entry_price": px, "entry_date": str(ts.date()),
            "stop_price": stop, "target_price": target,
            "last_price": px, "checked_until": None,
            "votes": o.get("votes", []), "proposed": o["created"],
        })
        add_event(state, f"購入 {o['name']} {shares}株 @{px:,.0f}（損切り{stop:,.0f} / 利確{target:,.0f}）", ts.date())
    state["pending_orders"] = remaining


def check_exits(state, prices):
    """OCO（逆指値の損切り・指値の利確）が約定したかを日足の高値・安値で判定。"""
    for pos in list(state["positions"]):
        df = prices.get(pos["code"])
        if df is None:
            continue
        start = _d(pos["entry_date"])
        bars = df[df.index.date >= start]
        if pos.get("checked_until"):
            bars = bars[bars.index.date > _d(pos["checked_until"])]
        for ts, bar in bars.iterrows():
            d = ts.date()
            first = d == start
            o, h, l, c = bar["Open"], bar["High"], bar["Low"], bar["Close"]
            stop, target = pos["stop_price"], pos["target_price"]
            if l <= stop:  # 同じ日に両方触れた場合は保守的に損切り扱い
                px = stop if (first or o > stop) else o  # 窓を開けて下落したら始値で約定
                close_position(state, pos, px, d, "損切り（逆指値）")
                break
            if h >= target:
                px = target if (first or o < target) else o
                close_position(state, pos, px, d, "利確（指値）")
                break
            pos["checked_until"] = str(d)
            pos["last_price"] = float(c)


def mark_to_market(state, prices, bench_code):
    for pos in state["positions"]:
        df = prices.get(pos["code"])
        if df is not None:
            pos["last_price"] = float(df["Close"].iloc[-1])
    bdf = prices.get(bench_code)
    if bdf is None:
        return
    rec = {"date": str(bdf.index[-1].date()), "equity": round(equity_value(state)),
           "bench": round(float(bdf["Close"].iloc[-1]), 2)}
    hist = state["equity_history"]
    if hist and hist[-1]["date"] == rec["date"]:
        hist[-1] = rec
    elif not hist or hist[-1]["date"] < rec["date"]:
        hist.append(rec)


def process_day(state, prices, params, cfg, today):
    if not state.get("paper_start"):
        state["paper_start"] = str(today)
        add_event(state, f"仮想売買を開始（初期資金 {cfg['initial_cash']:,}円）", today)
    fill_pending(state, prices, params, cfg)
    check_exits(state, prices)
    mark_to_market(state, prices, cfg["benchmark"])
