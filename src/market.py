"""株価・決算日・適時開示・ニュースの取得（すべて無料・APIキー不要）"""
import datetime as dt
import os
import zlib

import numpy as np
import pandas as pd

from .common import log, today

MOCK = os.environ.get("STOCKPDCA_MOCK") == "1"


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"]).copy()
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Tokyo").tz_localize(None)
    df.index = idx
    return df.astype(float)


def fetch_prices(codes, period: str = "1y") -> dict:
    """{銘柄コード: 日足DataFrame} を返す。"""
    codes = list(dict.fromkeys(codes))
    if MOCK:
        return {c: _mock_series(c) for c in codes}

    import yfinance as yf

    raw = yf.download(codes, period=period, interval="1d", auto_adjust=True,
                      group_by="ticker", progress=False, threads=True)
    out = {}
    for c in codes:
        try:
            if isinstance(raw.columns, pd.MultiIndex):
                if c not in raw.columns.get_level_values(0):
                    log(f"取得失敗: {c}")
                    continue
                df = raw[c]
            else:
                df = raw
            df = _clean(df)
            if len(df) < 30:
                log(f"データ不足: {c} ({len(df)}本)")
                continue
            out[c] = df
        except Exception as e:  # 1銘柄の失敗で全体を止めない
            log(f"取得エラー: {c} {e}")
    log(f"株価取得: {len(out)}/{len(codes)} 銘柄")
    return out


def fetch_news(code: str, n: int = 3) -> list:
    """直近ニュースの見出し（取れない銘柄も多いので失敗しても空で返す）。"""
    if MOCK:
        return []
    try:
        import yfinance as yf
        items = yf.Ticker(code).news or []
        titles = []
        for it in items:
            t = it.get("title") or (it.get("content") or {}).get("title")
            if t:
                titles.append(t)
            if len(titles) >= n:
                break
        return titles
    except Exception:
        return []


def next_earnings(code: str):
    """次の決算発表日（分からなければ None）。"""
    if MOCK:
        # テスト用：銘柄ごとにずらして四半期ごとに決算が来ることにする
        seed = zlib.crc32(code.encode()) % 90
        d = dt.date(2026, 1, 1) + dt.timedelta(days=seed)
        while d < today():
            d += dt.timedelta(days=91)
        return d
    try:
        import yfinance as yf
        cal = yf.Ticker(code).calendar
        dates = []
        if isinstance(cal, dict):
            dates = cal.get("Earnings Date") or []
        elif cal is not None and hasattr(cal, "loc") and "Earnings Date" in cal.index:
            dates = list(cal.loc["Earnings Date"].values)
        if not isinstance(dates, (list, tuple)):
            dates = [dates]
        ds = sorted(pd.Timestamp(x).date() for x in dates if x is not None)
        future = [x for x in ds if x >= today() - dt.timedelta(days=1)]
        return future[0] if future else None
    except Exception:
        return None


def fundamentals(code: str) -> dict:
    """PBR・PER・配当利回り（取れたものだけ）。"""
    if MOCK:
        return {}
    try:
        import yfinance as yf
        info = yf.Ticker(code).info or {}
        out = {"pbr": info.get("priceToBook"), "per": info.get("trailingPE"),
               "forward_per": info.get("forwardPE"), "dividend_yield": info.get("dividendYield")}
        return {k: round(float(v), 2) for k, v in out.items() if isinstance(v, (int, float))}
    except Exception:
        return {}


def fetch_disclosures(code: str, days: int = 30, n: int = 6) -> list:
    """TDnet（適時開示）の直近の見出し。
    無料の非公式API（webapi.yanoshin.jp）を使うため、止まっていたら空で返す。"""
    if MOCK:
        return []
    try:
        import requests
        code4 = code.replace(".T", "")
        r = requests.get(f"https://webapi.yanoshin.jp/webapi/tdnet/list/{code4}.json",
                         params={"limit": 20}, timeout=20)
        r.raise_for_status()
        since = today() - dt.timedelta(days=days)
        out = []
        for it in r.json().get("items", []):
            t = it.get("Tdnet", it)
            pub = str(t.get("pubdate", ""))[:10]
            if pub and pub >= str(since) and t.get("title"):
                out.append(f"{pub} {t['title']}")
            if len(out) >= n:
                break
        return out
    except Exception:
        return []


def _mock_series(code: str) -> pd.DataFrame:
    """テスト用の疑似株価（銘柄ごとに再現性のあるランダムウォーク）。"""
    end = today()
    days = pd.bdate_range("2016-01-04", end)
    seed = zlib.crc32(code.encode())
    n = len(days)
    base = np.random.default_rng(seed)
    drift, start = base.normal(0.0004, 0.0006), 1000 * (1 + base.random() * 4)
    # 系列ごとに別の乱数源を使い、日付が進んでも過去の値が変わらないようにする
    rets = np.random.default_rng(seed + 1).normal(drift, 0.018, n)
    close = start * np.exp(np.cumsum(rets))
    open_ = close * (1 + np.random.default_rng(seed + 2).normal(0, 0.004, n))
    high = np.maximum(open_, close) * (1 + np.abs(np.random.default_rng(seed + 3).normal(0, 0.008, n)))
    low = np.minimum(open_, close) * (1 - np.abs(np.random.default_rng(seed + 4).normal(0, 0.008, n)))
    vol = np.random.default_rng(seed + 5).integers(1_000_000, 5_000_000, n).astype(float)
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol},
                        index=days)
