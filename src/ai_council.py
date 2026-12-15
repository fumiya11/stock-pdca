"""3つのAI（ChatGPT / Gemini / Claude）に「拒否権」を持たせる。

AIは株価の予測より、文章（決算短信・適時開示・ニュース）を読むのが得意。
そこで銘柄選びは過去検証済みのルールに任せ、AIには
- 悪材料のある候補の拒否（veto）
- 保有銘柄の売り警告（sell_alerts）
- 振り返りと設定の改善案（改善案は月1回のバックテストを通ったときだけ採用）
を担当させる。拒否・売りは、既定で3つ中2つ以上がそろったときだけ実行する。
"""
import json
import os
import statistics
import time
from collections import defaultdict

import requests

from .common import log
from .scoring import FACTORS

TIMEOUT = 180

SYSTEM_PROMPT = """あなたは日本株スイングトレード（保有は数日〜6週間）のリスク審査担当です。
買い候補は、過去10年で検証したルールのスコア順に並んでいます。あなたの仕事は数字の予測ではなく、
材料（適時開示の見出し・ニュース見出し・PBR/PER・決算日・指標）を読んで、次を判断することです。

1) veto：候補のうち「今は買うべきでない」銘柄。例：業績の下方修正、公募増資や売出し（希薄化）、
   不祥事・行政処分・訴訟、TOBや上場廃止の可能性、決算発表が直近に迫っている、急騰直後で過熱、など。
   根拠が材料に見当たらなければ拒否しない（迷ったら拒否しないのが原則）。
2) sell_alerts：保有銘柄のうち、悪材料などで来週の寄付で手放すべきもの。
3) review：先週の結果の振り返り（何が効き、何が裏目に出たか）。
4) param_suggestions：スコアの重みの改善案。8項目すべて、合計1。月1回、過去10年のデータで検証して、
   今の設定に勝ったときだけ採用されます。

守ること：
- 銘柄コードは与えられたものだけを使う。材料にない事実を作らない。
- 出力は次のJSONだけ。前置きやコードブロックは不要。

{
  "review": "250字以内",
  "veto": [{"code": "7203.T", "reason": "60字以内"}],
  "sell_alerts": [{"code": "保有銘柄のコード", "reason": "60字以内"}],
  "param_suggestions": {"weights": {"mom20": 0.1, "mom60": 0.1, "trend": 0.15, "rsi": 0.1,
                                    "volume": 0.05, "lowvol": 0.15, "rev5": 0.2, "high52": 0.15}},
  "risk_note": "今週気をつけること（100字以内）"
}"""


def _extract_json(text: str) -> dict:
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or e < 0:
        raise ValueError("JSONが見つかりません")
    return json.loads(text[s:e + 1])


def _post(url, headers, body):
    last = None
    for attempt in range(3):
        try:
            r = requests.post(url, headers=headers, json=body, timeout=TIMEOUT)
            if r.status_code in (429, 500, 502, 503, 529):
                last = f"HTTP {r.status_code}"
                time.sleep(15 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
            return r.json()
        except requests.RequestException as e:
            last = str(e)
            time.sleep(10 * (attempt + 1))
    raise RuntimeError(last)


def ask_openai(model, user):
    key = os.environ["OPENAI_API_KEY"]
    data = _post("https://api.openai.com/v1/chat/completions",
                 {"Authorization": f"Bearer {key}"},
                 {"model": model, "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                               {"role": "user", "content": user}]})
    return data["choices"][0]["message"]["content"]


def ask_gemini(model, user):
    key = os.environ["GEMINI_API_KEY"]
    data = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                 {"x-goog-api-key": key},
                 {"systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                  "contents": [{"role": "user", "parts": [{"text": user}]}],
                  "generationConfig": {"responseMimeType": "application/json"}})
    parts = data["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts)


def ask_claude(model, user):
    key = os.environ["ANTHROPIC_API_KEY"]
    data = _post("https://api.anthropic.com/v1/messages",
                 {"x-api-key": key, "anthropic-version": "2023-06-01"},
                 {"model": model, "max_tokens": 4000, "system": SYSTEM_PROMPT,
                  "messages": [{"role": "user", "content": user}]})
    return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")


ASKERS = {"openai": (ask_openai, "OPENAI_API_KEY"),
          "gemini": (ask_gemini, "GEMINI_API_KEY"),
          "claude": (ask_claude, "ANTHROPIC_API_KEY")}


def _mock_opinion(ai, context):
    """テスト用：AIごとに少しずつ違う判断をする疑似回答。"""
    offset = {"openai": 0, "gemini": 1, "claude": 2}[ai]
    cands = context["candidates"]
    return {
        "review": f"（テスト用の疑似回答：{ai}）",
        "veto": [{"code": c["code"], "reason": "テスト用の拒否"} for c in cands[offset:offset + 2]],
        "sell_alerts": [{"code": h["code"], "reason": "勢いが鈍化"} for h in context["holdings"]
                        if h["pnl_pct"] < -3],
        "param_suggestions": {"weights": {**context["params"]["weights"], "rev5": 0.3}},
        "risk_note": "テスト",
    }


def ask_all(context, cfg):
    user = "今週の材料です。\n" + json.dumps(context, ensure_ascii=False, indent=1, default=str)
    opinions, errors = {}, {}
    for ai, conf in cfg["ai"].items():
        if not conf.get("enabled"):
            continue
        fn, env = ASKERS[ai]
        if os.environ.get("STOCKPDCA_MOCK_AI") == "1":
            opinions[ai] = _mock_opinion(ai, context)
            continue
        if not os.environ.get(env):
            errors[ai] = f"{env} が未設定のためスキップ"
            log(errors[ai])
            continue
        try:
            log(f"{conf['label']}（{conf['model']}）に問い合わせ中…")
            opinions[ai] = _extract_json(fn(conf["model"], user))
        except Exception as e:
            errors[ai] = f"{type(e).__name__}: {str(e)[:300]}"
            log(f"{conf['label']} エラー: {errors[ai]}")
    return opinions, errors


def _norm_code(code) -> str:
    code = str(code).strip().upper()
    return code if code.endswith(".T") else code + ".T"


def _votes(opinions, key, allowed):
    votes = defaultdict(list)
    for ai, op in opinions.items():
        for x in op.get(key) or []:
            if not isinstance(x, dict):
                continue
            code = _norm_code(x.get("code", ""))
            if code in allowed and ai not in [v["ai"] for v in votes[code]]:
                votes[code].append({"ai": ai, "reason": str(x.get("reason", ""))[:120]})
    return votes


def aggregate(opinions, candidates, holdings, cfg, earnings_sell, regime_ok):
    """candidates はスコア順・決算回避済み。上から順に、拒否されていない銘柄で空き枠を埋める。"""
    cand = {c["code"]: c for c in candidates}
    held = {h["code"]: h for h in holdings}
    n_ai = len(opinions)
    need = min(cfg.get("veto_votes", 2), max(n_ai, 1))

    # --- 売り ---
    alerts = _votes(opinions, "sell_alerts", held)
    sells = []
    for code, h in held.items():
        v = alerts.get(code, [])
        if n_ai and len(v) >= need:
            sells.append({"code": code, "name": h["name"], "votes": v, "reason": "AIの売り警告（多数決）"})
        elif code in earnings_sell:
            sells.append({"code": code, "name": h["name"], "votes": v,
                          "reason": f"決算発表（{earnings_sell[code]}）の前に手仕舞い"})
        elif h["days_held"] >= cfg["max_hold_weeks"] * 7:
            sells.append({"code": code, "name": h["name"], "votes": v,
                          "reason": f"保有{cfg['max_hold_weeks']}週超えで入れ替え"})

    # --- 買い ---
    vetoes = _votes(opinions, "veto", cand)
    slots = cfg["max_positions"] - len(holdings) + len(sells) if regime_ok else 0
    buys, rejected = [], []
    for c in candidates:
        if len(buys) >= max(slots, 0):
            break
        v = vetoes.get(c["code"], [])
        if n_ai and len(v) >= need:
            rejected.append({"code": c["code"], "name": c["name"], "votes": v})
            continue
        buys.append({"code": c["code"], "name": c["name"], "ref_price": c["close"],
                     "atr": c["atr"], "score": c["score"], "earnings": c.get("earnings"),
                     "objections": v})
    if not regime_ok:
        note = "TOPIXが移動平均を下回っているため、今週は新規の買いを見送ります（地合いフィルター）"
    elif n_ai == 0:
        note = "AIの応答がなかったため、ルールのスコア順だけで選びました"
    else:
        note = f"ルールのスコア順に、{n_ai}つのAIのうち{need}つ以上が拒否した銘柄を除いて選びました"
    return {"buy": buys, "sell": sells, "rejected": rejected, "note": note, "veto_votes": need,
            "all_vetoes": dict(vetoes)}


def median_weights(opinions):
    """AIの重み案の中央値（月1回のバックテストに候補として入れる）。"""
    vals = defaultdict(list)
    for op in (opinions or {}).values():
        w = (op.get("param_suggestions") or {}).get("weights")
        if isinstance(w, dict):
            for k in FACTORS:
                if isinstance(w.get(k), (int, float)) and w[k] >= 0:
                    vals[k].append(float(w[k]))
    if len(vals) < len(FACTORS) // 2:
        return None
    return {k: statistics.median(vals[k]) if vals[k] else 0.0 for k in FACTORS}
