"""任意：週次提案をDiscordに通知（DISCORD_WEBHOOK_URL を設定したときだけ動く。無料）"""
import os

import requests

from .common import log


def notify_weekly(week):
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not url:
        return
    d = week["decision"]
    lines = [f"**週次提案 {week['date']}**（{'仮想売買' if week['mode'] == 'paper' else '実運用'}）"]
    for b in d["buy"]:
        obj = f"（反対{len(b['objections'])}）" if b.get("objections") else ""
        lines.append(f"🟢 買い {b['name']}（{b['code'][:-2]}）{b['shares']}株 "
                     f"損切り{b['stop_price']:,} / 利確{b['target_price']:,}{obj}")
    for s in d["sell"]:
        lines.append(f"🔴 売り {s['name']}（{s['code'][:-2]}）{s['reason']}")
    for r in d.get("rejected", []):
        lines.append(f"⛔ AIが拒否 {r['name']}（{r['code'][:-2]}）")
    if not week["market"]["ok"]:
        lines.append("⚠️ 地合いフィルター：TOPIXが移動平均の下のため新規買いなし")
    if not d["buy"] and not d["sell"]:
        lines.append("今週は売買なし（様子見）")
    page = os.environ.get("PAGES_URL")
    if page:
        lines.append(page)
    try:
        requests.post(url, json={"content": "\n".join(lines)[:1900]}, timeout=30)
    except requests.RequestException as e:
        log(f"Discord通知に失敗: {e}")
