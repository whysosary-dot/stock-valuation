#!/usr/bin/env python3
"""
Stock Valuation 밸류에이션 갱신 — invest-private sv/stocks.json 의 각 종목에
val = {per, cns_per, pbr, eps, div, foreign, hi52, lo52, asof} 를 채운다 (네이버 증권).
  한국(.KS/.KQ/6자리): m.stock.naver.com/api/stock/<code>/integration
  미국(그 외 영문 티커): api.stock.naver.com/stock/<TICKER>.O|.K|/basic
  일본 등 기타: 건너뜀 (val 유지)
주가·시총·등락률은 기존 업데이트 스크립트가 담당하므로 건드리지 않는다.
사용: python3 val_update.py [--dry-run]
"""
import sys, re, json, base64, time, datetime, urllib.request, urllib.error
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

BASE = Path(__file__).parent.resolve()
REPO, BRANCH, PATH = "whysosary-dot/invest-private", "main", "sv/stocks.json"
DRY = "--dry-run" in sys.argv
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/124 Safari/537.36"}


def tok():
    import os
    t = os.environ.get("GH_PAT") or os.environ.get("GITHUB_TOKEN")
    if t:
        return t.strip()
    return (BASE / ".github_token").read_text().strip()


def gj(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def num(s):
    if s is None:
        return None
    s = re.sub(r"[^\d.\-]", "", str(s).replace(",", ""))
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


KEYS = (("per", "per"), ("cns_per", "cnsPer"), ("pbr", "pbr"), ("eps", "eps"), ("cns_eps", "cnsEps"),
        ("div", "dividendYieldRatio"), ("foreign", "foreignRate"), ("hi52", "highPriceOf52Weeks"), ("lo52", "lowPriceOf52Weeks"))


def val_kr(code):
    d = gj(f"https://m.stock.naver.com/api/stock/{code}/integration")
    if not d:
        return None
    info = {x.get("code"): x.get("value") for x in d.get("totalInfos", [])}
    return {k: num(info.get(src)) for k, src in KEYS if num(info.get(src)) is not None}


def val_us(tk):
    for suf in (".O", ".K", "", ".A"):
        b = gj(f"https://api.stock.naver.com/stock/{tk}{suf}/basic")
        if b and b.get("closePrice"):
            info = {x.get("code"): x.get("value") for x in b.get("stockItemTotalInfos", [])}
            return {k: num(info.get(src)) for k, src in KEYS if num(info.get(src)) is not None}
    return None


def val_world(code):
    """일본(.T)·홍콩(.HK) 등 — 네이버 해외주식은 로이터 코드를 그대로 받는다"""
    b = gj(f"https://api.stock.naver.com/stock/{code}/basic")
    if b and b.get("closePrice"):
        info = {x.get("code"): x.get("value") for x in b.get("stockItemTotalInfos", [])}
        return {k: num(info.get(src)) for k, src in KEYS if num(info.get(src)) is not None}
    return None


def fin_kr(code):
    """국내 종목 분기 매출·영업이익(억원) — 네이버 증권 분기 실적표. 가장 최근 실적이 있는 연도의 1~4분기.
    반환 {"y": 2026, "q": [{"rev":..,"op":..,"e":True(컨센서스)} | None × 4]}"""
    d = gj(f"https://m.stock.naver.com/api/stock/{code}/finance/quarter")
    fi = (d or {}).get("financeInfo") or {}
    titles = fi.get("trTitleList") or []
    rows = {r.get("title"): (r.get("columns") or {}) for r in (fi.get("rowList") or [])}
    rev, op = rows.get("매출액"), rows.get("영업이익")
    if not titles or rev is None or op is None:
        return None
    act = [t["key"] for t in titles if t.get("isConsensus") != "Y" and (num((rev.get(t["key"]) or {}).get("value")) is not None or num((op.get(t["key"]) or {}).get("value")) is not None)]
    if not act:
        return None
    y = max(act)[:4]
    cons = {t["key"]: t.get("isConsensus") == "Y" for t in titles}
    q = []
    for mm in ("03", "06", "09", "12"):
        k = y + mm
        r_, o_ = num((rev.get(k) or {}).get("value")), num((op.get(k) or {}).get("value"))
        if k not in cons or (r_ is None and o_ is None):
            q.append(None)
        else:
            x = {"rev": r_, "op": o_}
            if cons[k]:
                x["e"] = True
            q.append(x)
    return {"y": int(y), "q": q}


def flow_kr(code):
    """국내 종목 투자자별 순매수(네이버 증권 '투자자별 매매동향', 주 단위) — 최근 60거래일에서 연속일수·누적을 계산(계산값).
    반환 {"asof": "YYYYMMDD", "i_stk": 기관 연속(+순매수/−순매도 일수), "f_stk": 외국인 연속, "i5","i20","f5","f20": 누적 금액(억원, 순매수량×그날 종가 근사), "i": [최근 20일 기관 순매수량, 옛→최근], "f": [...]}"""
    d = gj(f"https://m.stock.naver.com/api/stock/{code}/trend?pageSize=60")
    if not isinstance(d, list) or not d: return None
    rows = sorted(d, key=lambda x: x.get("bizdate") or "", reverse=True)
    q = lambda r, k: num(r.get(k)) or 0
    def streak(k):
        n = 0; sg = 0
        for r in rows:
            v = q(r, k)
            if v == 0: break
            if sg == 0: sg = 1 if v > 0 else -1
            if (v > 0) != (sg > 0): break
            n += 1
        return n * sg
    amt = lambda k, n: round(sum(q(r, k) * (num(r.get("closePrice")) or 0) for r in rows[:n]) / 1e8, 1)
    return {"asof": rows[0].get("bizdate"), "i_stk": streak("organPureBuyQuant"), "f_stk": streak("foreignerPureBuyQuant"),
            "i5": amt("organPureBuyQuant", 5), "i20": amt("organPureBuyQuant", 20), "f5": amt("foreignerPureBuyQuant", 5), "f20": amt("foreignerPureBuyQuant", 20),
            "i": [int(q(r, "organPureBuyQuant")) for r in rows[:20]][::-1], "f": [int(q(r, "foreignerPureBuyQuant")) for r in rows[:20]][::-1]}


def fetch_flow(s):
    t = str(s.get("ticker") or ""); code = t.split(".")[0]
    if re.fullmatch(r"\d{6}", code) and (t.endswith((".KS", ".KQ")) or "." not in t):
        try: return flow_kr(code)
        except Exception: return None
    return None


def fetch_fin(s):
    t = str(s.get("ticker") or "")
    code = t.split(".")[0]
    if re.fullmatch(r"\d{6}", code) and (t.endswith((".KS", ".KQ")) or "." not in t):
        return fin_kr(code)
    return None


def fetch(s):
    t = str(s.get("ticker") or "")
    code = t.split(".")[0]
    if re.fullmatch(r"\d{6}", code) or t.endswith((".KS", ".KQ")):
        return val_kr(code)
    if "." in t:                       # 7974.T, 9992.HK, 2408.TW, HY9H.F ...
        return val_world(t)
    if re.fullmatch(r"[A-Z][A-Z0-9\-]{0,6}", t):   # 미국
        return val_us(t)
    return None


def main():
    H = {"Authorization": f"token {tok()}", "Accept": "application/vnd.github+json", "User-Agent": "sv", "Content-Type": "application/json"}
    m = json.loads(urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/repos/{REPO}/contents/{PATH}?ref={BRANCH}&t={time.time()}", headers=H), timeout=30).read())
    data = json.loads(base64.b64decode(m["content"]).decode())
    stocks = data.get("stocks", [])
    asof = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    with ThreadPoolExecutor(6) as ex:
        vals = list(ex.map(fetch, stocks))
        fins = list(ex.map(fetch_fin, stocks))
        flows = list(ex.map(fetch_flow, stocks))
    nfin = 0
    for s, f in zip(stocks, fins):
        if f:                      # 조회 실패 시 기존 값 유지
            f["asof"] = asof
            s["fin"] = f
            nfin += 1
    print(f"분기 매출·영업이익 {nfin}/{len(stocks)} 갱신 (국내 종목만)")
    nfl = 0
    for s, fl in zip(stocks, flows):
        if fl: s["flow"] = fl; nfl += 1      # 조회 실패 시 기존 값 유지
    print(f"투자자별 순매수 {nfl}/{len(stocks)} 갱신 (국내 종목만)")
    ok = fb = 0
    for s, v in zip(stocks, vals):
        v = dict(v or {})
        # 네이버에 52주 고저가 없는 해외 종목(대만·싱가포르·유럽 등) → 1년 주봉 종가의 최고·최저로 대체.
        # 장중 고저가가 아니라 '주간 종가' 기준이라 실제 52주 고저와 다를 수 있음 → hi52_src 로 표시 (2026-10-12)
        if not v.get("hi52") or not v.get("lo52"):
            ph = [x for x in (s.get("price_history") or []) if isinstance(x, (int, float)) and x > 0]
            if len(ph) >= 26:
                v["hi52"], v["lo52"], v["hi52_src"] = round(max(ph), 4), round(min(ph), 4), "1y주봉종가"
                fb += 1
        if v:
            v["asof"] = asof
            s["val"] = v
            ok += 1
    # 신호 지도 기준가: 추가일 기록이 없는 새 종목에 오늘(KST) 날짜와 현재가를 한 번만 찍는다 (2026-12-21)
    _td = (datetime.datetime.utcnow() + datetime.timedelta(hours=9)).strftime("%Y-%m-%d")
    for s in stocks:
        if not s.get("added") and s.get("price_native"):
            s["added"], s["added_px"] = _td, s["price_native"]; print("  · 추가일 기록:", s.get("name"), _td, s["price_native"])
    if fb: print(f"  · 52주 고저 대체(1년 주봉 종가) {fb}종목")
    print(f"밸류에이션 {ok}/{len(stocks)} 갱신 ({asof})")
    for s, v in list(zip(stocks, vals))[:5]:
        print(" ", s.get("name"), v)
    if DRY:
        return 0
    body = {"message": f"val: 밸류에이션 갱신 {ok}/{len(stocks)} ({asof})", "branch": BRANCH, "sha": m["sha"],
            "content": base64.b64encode((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()).decode()}
    r = json.loads(urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/repos/{REPO}/contents/{PATH}", method="PUT", data=json.dumps(body).encode(), headers=H), timeout=60).read())
    print("  ✓ 커밋", r["commit"]["sha"][:7])
    return 0


if __name__ == "__main__":
    sys.exit(main())
