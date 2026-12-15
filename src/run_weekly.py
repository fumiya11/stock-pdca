"""毎週土曜に実行

Check → Act（月1回：過去10年の検証で設定を見直し）→ Plan（ルールで候補）
→ 3AIの審査（拒否権）→ 来週の注文
"""
import datetime as dt
import os

from . import ai_council, backtest, paper
from .build_site import build
from .common import (DATA, add_event, load_config, load_json, load_params, load_state, log,
                     names_map, save_json, today)
from .evaluate import update_scoreboard, weekly_check
from .market import fetch_disclosures, fetch_news, fetch_prices, fundamentals, next_earnings
from .notify import notify_weekly
from .scoring import FACTOR_HELP, candidate_rows, regime_ok, score_universe


def monthly_act(cfg, names, params, prev, d):
    """月の最初の週次（または検証結果がまだ無いとき）だけ、過去10年で設定を検証する。"""
    last = load_json(DATA / "backtest.json")
    due = (last is None or d.day <= 7 or os.environ.get("FORCE_BACKTEST") == "1"
           or (dt.date.fromisoformat(last["date"]) < d - dt.timedelta(days=35)))
    if not due:
        return params, None
    log("月次の設定見直し：過去10年の株価で検証します")
    prices10 = fetch_prices(list(names) + [cfg["benchmark"]], "10y")
    ai_w = ai_council.median_weights(prev.get("opinions") if prev else None)
    new_params, report = backtest.run(prices10, cfg, names, params, ai_w, d)
    if report is None:
        return params, None
    save_json(DATA / "backtest.json", report)
    if report["adopted"]:
        hist = load_json(DATA / "params_history.json", [])
        hist.append({"date": str(d), "before": params, "after": new_params,
                     "changes": [f"{report['best']['label']} に切り替え"], "reason": report["reason"]})
        save_json(DATA / "params_history.json", hist[-36:])
        save_json(DATA / "params.json", new_params)
    return new_params, report


def main():
    cfg, params = load_config(), load_params()
    state = load_state(cfg)
    d = today()
    names = names_map(cfg)
    prices = fetch_prices(list(names) + [cfg["benchmark"]], "2y")
    paper.process_day(state, prices, params, cfg, d)

    # ---------- Check ----------
    index = load_json(DATA / "weeks" / "index.json", [])
    prev = load_json(DATA / "weeks" / f"{index[-1]}.json") if index else None
    check = weekly_check(state, prices, prev, cfg, d)
    scoreboard = update_scoreboard(check, d) if prev else load_json(DATA / "ai_scoreboard.json", {})

    # ---------- Act（月1回） ----------
    params, bt_report = monthly_act(cfg, names, params, prev, d)
    changes = ([f"過去検証により「{bt_report['best']['label']}」に切り替え"]
               if bt_report and bt_report["adopted"] else [])

    # ---------- Plan（ルールで候補を並べる） ----------
    ok, bench_last, bench_ma = regime_ok(prices.get(cfg["benchmark"]), params)
    tab = score_universe(prices, params, names)
    equity = paper.equity_value(state)
    lot = 1 if cfg.get("allow_odd_lot") else cfg["lot_size"]
    per_slot = equity / cfg["max_positions"]
    held_codes = {p["code"] for p in state["positions"]}

    candidates, skipped_earnings = [], []
    if ok and not tab.empty:
        pool = candidate_rows(tab[tab["close"] * lot <= per_slot], cfg["candidates_to_ai"] * 2,
                              exclude=held_codes)
        for c in pool:  # 決算発表が近い銘柄は買わない
            e = next_earnings(c["code"])
            c["earnings"] = str(e) if e else None
            if e and (e - d).days <= cfg["earnings_buffer_days"]:
                skipped_earnings.append({"code": c["code"], "name": c["name"], "earnings": str(e)})
                continue
            candidates.append(c)
            if len(candidates) >= cfg["candidates_to_ai"]:
                break
        for c in candidates:
            c["fundamentals"] = fundamentals(c["code"])
            c["disclosures"] = fetch_disclosures(c["code"])
            c["news"] = fetch_news(c["code"])

    holdings, earnings_sell = [], {}
    for p in state["positions"]:
        e = next_earnings(p["code"])
        if e and (e - d).days <= cfg["earnings_exit_days"]:
            earnings_sell[p["code"]] = str(e)
        holdings.append({
            "code": p["code"], "name": p["name"], "shares": p["shares"],
            "entry_price": round(p["entry_price"], 1), "last_price": round(p["last_price"], 1),
            "pnl_pct": round((p["last_price"] / p["entry_price"] - 1) * 100, 2),
            "days_held": (d - dt.date.fromisoformat(p["entry_date"])).days,
            "stop_price": p["stop_price"], "target_price": p["target_price"],
            "earnings": str(e) if e else None,
            "disclosures": fetch_disclosures(p["code"]), "news": fetch_news(p["code"]),
        })

    # ---------- 3つのAIの審査 ----------
    context = {
        "date": str(d),
        "style": "日本株スイングトレード。週1回発注し、買いと同時に損切り逆指値・利確指値（ATR基準のOCO）を置く",
        "market": {"topix_etf_close": bench_last, f"ma{params['regime_ma']}": bench_ma,
                   "new_buys_allowed": ok},
        "capital": {"equity_yen": round(equity), "cash_yen": round(state["cash"]),
                    "max_positions": cfg["max_positions"],
                    "open_slots": cfg["max_positions"] - len(holdings)},
        "params": {k: v for k, v in params.items() if k != "source"},
        "factor_help": FACTOR_HELP,
        "performance": {k: v for k, v in check.items() if k != "recent_trades"},
        "recent_trades": check.get("recent_trades", []),
        "track_record": scoreboard,
        "holdings": holdings,
        "candidates": candidates,
        "skipped_for_earnings": skipped_earnings,
    }
    opinions, errors = ai_council.ask_all(context, cfg)
    decision = ai_council.aggregate(opinions, candidates, holdings, cfg, earnings_sell, ok)

    # ---------- 来週の注文 ----------
    ks, kt = params["atr_stop_mult"], params["atr_target_mult"]
    for s in decision["sell"]:
        s["order"] = "寄付で成行売り（先に、置いてあるOCO注文を取り消す）"
        state["pending_orders"].append({"side": "sell", "code": s["code"], "name": s["name"],
                                        "created": str(d), "reason": s["reason"]})
    for b in decision["buy"]:
        b["shares"] = max(int(per_slot // (b["ref_price"] * lot)) * lot, 0)
        b["stop_price"] = round(b["ref_price"] - b["atr"] * ks)
        b["target_price"] = round(b["ref_price"] + b["atr"] * kt)
        b["order"] = f"寄付で成行買い {b['shares']}株 → 約定後にOCO"
        state["pending_orders"].append({
            "side": "buy", "code": b["code"], "name": b["name"], "created": str(d),
            "atr": b["atr"], "atr_stop_mult": ks, "atr_target_mult": kt,
            "votes": [v["ai"] for v in b["objections"]],
        })
    add_event(state, f"週次提案：買い{len(decision['buy'])}件・売り{len(decision['sell'])}件"
                     + ("（地合いフィルターで買い停止）" if not ok else ""), d)

    week = {
        "date": str(d), "mode": cfg["mode"], "check": check, "candidates": candidates,
        "skipped_earnings": skipped_earnings,
        "market": {"ok": ok, "bench": bench_last, "ma": bench_ma, "ma_days": params["regime_ma"],
                   "filter_on": params.get("regime_filter", True)},
        "opinions": opinions, "errors": errors,
        "labels": {k: v["label"] for k, v in cfg["ai"].items()},
        "decision": decision, "param_changes": changes, "params_used": params,
    }
    save_json(DATA / "weeks" / f"{d}.json", week)
    if str(d) not in index:
        index.append(str(d))
    save_json(DATA / "weeks" / "index.json", index)
    save_json(DATA / "portfolio.json", state)
    build()
    notify_weekly(week)
    log("週次処理 完了")


if __name__ == "__main__":
    main()
