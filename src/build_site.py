"""画面（docs/index.html）が読む docs/data.json を作る"""
import datetime as dt

from .common import DATA, DOCS, JST, load_config, load_json, load_params, load_state, save_json, today
from .paper import equity_value


def build():
    cfg = load_config()
    state = load_state(cfg)
    index = load_json(DATA / "weeks" / "index.json", [])
    latest = load_json(DATA / "weeks" / f"{index[-1]}.json") if index else None
    weeks_elapsed = None
    if state.get("paper_start"):
        weeks_elapsed = (today() - dt.date.fromisoformat(state["paper_start"])).days // 7 + 1

    save_json(DOCS / "data.json", {
        "generated": dt.datetime.now(JST).strftime("%Y-%m-%d %H:%M"),
        "mode": cfg["mode"], "paper_start": state.get("paper_start"), "weeks_elapsed": weeks_elapsed,
        "initial_cash": cfg["initial_cash"], "max_positions": cfg["max_positions"],
        "labels": {k: v["label"] for k, v in cfg["ai"].items()},
        "portfolio": {"cash": round(state["cash"]), "equity": round(equity_value(state)),
                      "positions": state["positions"], "pending": state["pending_orders"]},
        "equity_history": state["equity_history"],
        "trades": state["trades"][-40:][::-1],
        "events": state.get("events", [])[-30:][::-1],
        "latest_week": latest,
        "params": load_params(),
        "scoreboard": load_json(DATA / "ai_scoreboard.json", {}),
        "backtest": load_json(DATA / "backtest.json", None),
        "params_history": load_json(DATA / "params_history.json", [])[-12:][::-1],
        "daily": load_json(DATA / "daily_latest.json", None),
    })


if __name__ == "__main__":
    build()
