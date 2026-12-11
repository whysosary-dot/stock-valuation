#!/usr/bin/env python3
"""대시보드 머리줄 지수 — KOSPI·KOSDAQ·NASDAQ·원/달러 4개만 받아 data 브랜치 quotes.json 에 올린다 (몇 초).
price-update 릴레이가 장중 10분마다 실행. 토큰: 환경변수 GITHUB_TOKEN 또는 .github_token"""
import os, sys, json, base64, datetime, urllib.request, urllib.error
from pathlib import Path
import yfinance as yf
REPO = "whysosary-dot/stock-valuation"; BRANCH = "data"; PATH_ = "quotes.json"
SYMS = (("kospi", "^KS11"), ("kosdaq", "^KQ11"), ("nasdaq", "^IXIC"), ("usdkrw", "KRW=X"))
KST = datetime.timezone(datetime.timedelta(hours=9))

def token():
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if t: return t.strip()
    return (Path(__file__).resolve().parent / ".github_token").read_text().strip()

def main():
    out = {"updated_at": datetime.datetime.now(KST).isoformat(timespec="minutes")}
    for key, sym in SYMS:
        try:
            h = yf.Ticker(sym).history(period="7d", interval="1d")["Close"].dropna()
            if len(h) < 2: continue
            last, prev = float(h.iloc[-1]), float(h.iloc[-2])
            out[key] = {"last": round(last, 2), "chg": round((last / prev - 1) * 100, 2), "date": h.index[-1].strftime("%Y-%m-%d")}
        except Exception as e:
            print(f"  {sym} 실패: {e}")
    if len(out) < 3: print("quotes: 받은 값이 부족해 올리지 않음"); return 0
    H = {"Authorization": "token " + token(), "Accept": "application/vnd.github+json", "User-Agent": "sv-quotes", "Content-Type": "application/json"}
    api = f"https://api.github.com/repos/{REPO}/contents/{PATH_}"
    sha = None
    try: sha = json.loads(urllib.request.urlopen(urllib.request.Request(api + "?ref=" + BRANCH, headers=H), timeout=30).read())["sha"]
    except urllib.error.HTTPError as e:
        if e.code != 404: raise
    body = {"message": "quotes", "content": base64.b64encode((json.dumps(out) + "\n").encode()).decode(), "branch": BRANCH}
    if sha: body["sha"] = sha
    urllib.request.urlopen(urllib.request.Request(api, method="PUT", data=json.dumps(body).encode(), headers=H), timeout=30)
    print("quotes ✓", {k: v["last"] for k, v in out.items() if isinstance(v, dict)})
    return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e: print("quotes 실패:", e); sys.exit(0)
