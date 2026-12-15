"""共通ユーティリティ（パス、JSON入出力、日付、初期値）"""
import copy
import datetime as dt
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DOCS = ROOT / "docs"
JST = dt.timezone(dt.timedelta(hours=9))

# 売買ルールの設定（月1回、過去検証で良かったものに切り替わる）
DEFAULT_PARAMS = {
    "weights": {
        "mom20": 0.10,   # 20営業日モメンタム
        "mom60": 0.10,   # 60営業日モメンタム
        "trend": 0.15,   # 移動平均トレンド
        "rsi": 0.10,     # RSI（押し目度合い）
        "volume": 0.05,  # 出来高の増加
        "lowvol": 0.15,  # 値動きの穏やかさ
        "rev5": 0.20,    # 短期リバーサル（直近1週間で下げた銘柄の戻り）
        "high52": 0.15,  # 52週高値への近さ
    },
    "atr_stop_mult": 2.0,    # 損切り = 買値 − ATR × この倍率
    "atr_target_mult": 4.0,  # 利確   = 買値 + ATR × この倍率
    "regime_filter": True,   # TOPIXが移動平均を下回る週は新規買いを止める
    "regime_ma": 75,
    "source": "初期値",
}


def today() -> dt.date:
    """今日（日本時間）。テスト時は STOCKPDCA_MOCK_DATE で上書きできる。"""
    mock = os.environ.get("STOCKPDCA_MOCK_DATE")
    if mock:
        return dt.date.fromisoformat(mock)
    return dt.datetime.now(JST).date()


def log(msg: str) -> None:
    print(f"[{dt.datetime.now(JST):%H:%M:%S}] {msg}", flush=True)


def load_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return copy.deepcopy(default)
    return json.loads(p.read_text(encoding="utf-8"))


def save_json(path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def load_config() -> dict:
    return load_json(ROOT / "config.json")


def load_params() -> dict:
    return load_json(DATA / "params.json", DEFAULT_PARAMS)


def load_state(cfg: dict) -> dict:
    return load_json(DATA / "portfolio.json", {
        "paper_start": None,
        "cash": cfg["initial_cash"],
        "positions": [],
        "pending_orders": [],
        "trades": [],
        "equity_history": [],
        "events": [],
    })


def add_event(state: dict, text: str, date=None) -> None:
    state.setdefault("events", []).append({"date": str(date or today()), "text": text})
    state["events"] = state["events"][-80:]
    log(text)


def names_map(cfg: dict) -> dict:
    return {u["code"]: u["name"] for u in cfg["universe"]}
