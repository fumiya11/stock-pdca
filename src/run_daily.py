"""毎営業日の引け後に実行：情報収集 → 仮想売買の約定判定 → 画面更新"""
import csv

from . import paper
from .build_site import build
from .common import DATA, load_config, load_params, load_state, log, names_map, save_json, today
from .market import fetch_prices
from .scoring import score_universe


def main():
    cfg, params = load_config(), load_params()
    state = load_state(cfg)
    d = today()
    codes = [u["code"] for u in cfg["universe"]] + [cfg["benchmark"]]
    prices = fetch_prices(codes, "1y")

    bdf = prices.get(cfg["benchmark"])
    last_bar = str(bdf.index[-1].date()) if bdf is not None else None
    if state["equity_history"] and state["equity_history"][-1]["date"] == last_bar:
        log("新しい営業日のデータがありません（休場日）")
    paper.process_day(state, prices, params, cfg, d)

    # 毎日の情報：全銘柄のスコアを記録（後からPDCAで振り返れるように）
    tab = score_universe(prices, params, names_map(cfg))
    if not tab.empty and last_bar:
        path = DATA / "history" / "scores.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        exists = path.exists()
        with path.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if not exists:
                w.writerow(["date", "code", "close", "score", "rsi", "chg1w"])
            for _, r in tab.iterrows():
                w.writerow([last_bar, r["code"], r["close"], round(r["score"], 3),
                            r["rsi_raw"], round(r["chg1w"], 4)])
        save_json(DATA / "daily_latest.json", {
            "date": last_bar,
            "top": tab.head(10)[["code", "name", "close", "score", "rsi_raw", "chg1w"]].to_dict("records"),
        })

    save_json(DATA / "portfolio.json", state)
    build()
    log("日次処理 完了")


if __name__ == "__main__":
    main()
