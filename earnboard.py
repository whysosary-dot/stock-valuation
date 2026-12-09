#!/usr/bin/env python3
"""
🎯 Earnings 탭(실적 서프라이즈 보드) 데이터 빌더 — 실적 시즌이 끝난 뒤 한 번 돌린다.

  python3 earnboard.py build 2026.3Q            # 한국+미국 목록 생성 → earnboard/data/2026.3Q.json (+index.json) 푸시
  python3 earnboard.py sources 2026.3Q kr|us [N] # '왜 좋았나' 작성용 자료(상위 N개, 기본 40) 출력 — Claude 가 읽고 요약
  python3 earnboard.py why 2026.3Q /path/why.json # {"KR:005930": ["…","…","…"], "US:NVDA": [...]} 병합 후 푸시

기준(한국·미국 공통): 영업이익 흑자 · 영업이익 YoY ≥ +30%(또는 흑자전환) · 영업이익 QoQ 증가 · 매출 YoY 증가 · 시총 하한(한국 2,000억원 / 미국 20억 달러)
  컨센서스 하회 여부로는 거르지 않는다(2026-12-09 사용자 지정) — 한국은 '컨센 대비' 열로 표시만. 미국은 컨센서스 없음(공시 수치만).
출처
  한국: stock-screener earnings/earnings.json (AWAKE 텔레그램 공시 파싱) + data.json·daily/<날짜>.json (네이버 시세)
  미국: SEC EDGAR XBRL frames API (data.sec.gov — 10-Q/10-K 공시 원문 수치, 달력 분기 기준) + submissions API(티커·거래소) + 네이버 해외주식(시총·주가)
  성장률·이익률·발표 후 주가는 전부 계산값(공시 아님).
"""
import sys, json, re, gzip, time, base64, datetime, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
BASE = Path(__file__).resolve().parent
REPO = "whysosary-dot/stock-valuation"
RAW_SCR = "https://raw.githubusercontent.com/whysosary-dot/stock-screener/main/"
SEC_H = {"User-Agent": "leesongberg-dashboard whysosary research (personal use)", "Accept-Encoding": "gzip"}
NV_H = {"User-Agent": "sv-dashboard"}
KR_MC, US_MC, OG_MIN = 2000, 20, 30     # 억원 / 억 달러 / % — 저장 하한. 화면 기본 필터는 한국 2,000억원 · 미국 100억 달러

def tok(): return (BASE / ".github_token").read_text().strip()
def gh(method, path, body=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/contents/{path}" + ("?ref=main" if method == "GET" else ""), method=method,
        data=json.dumps(body).encode() if body else None, headers={"Authorization": "token " + tok(), "Accept": "application/vnd.github+json", "User-Agent": "sv", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise
def gh_get(path):
    j = gh("GET", path); return (json.loads(base64.b64decode(j["content"]).decode()), j["sha"]) if j else (None, None)
def gh_put(path, obj, msg):
    _, sha = gh_get(path); body = {"message": msg, "branch": "main", "content": base64.b64encode((json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode()).decode()}
    if sha: body["sha"] = sha
    return gh("PUT", path, body)["commit"]["sha"][:7]
def getj(url, h=NV_H, tries=3):
    for i in range(tries):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=40); b = r.read()
            if r.headers.get("Content-Encoding") == "gzip": b = gzip.decompress(b)
            return json.loads(b)
        except Exception:
            if i == tries - 1: return None
            time.sleep(1.2 * (i + 1))
def num(x):
    try: return float(str(x).replace(",", ""))
    except Exception: return None
def gro(a, b):
    if a is None or b is None: return None
    if b > 0: return round((a / b - 1) * 100, 1)
    if a > 0: return "흑전"
    return None
def gpos(v): return v == "흑전" or (isinstance(v, (int, float)) and v > 0)

# ───────── 한국 ─────────
def qi(p): return int(p[:4]) * 4 + int(p[5]) - 1
def ql(i): return f"{i // 4}.{i % 4 + 1}Q"
def season_of(d):
    y, mo = int(d[:4]), int(d[5:7]); q = (mo - 1) // 3
    return f"{y - 1}.4Q" if q == 0 else f"{y}.{q}Q"
def build_kr(S):
    E = getj(RAW_SCR + "earnings/earnings.json"); D = getj(RAW_SCR + "data.json"); IDX = getj(RAW_SCR + "daily/index.json")
    mk = {s["ticker"]: s for s in D["stocks"]}; C = E["companies"]; dates = sorted(x["date"] for x in IDX["dates"])
    latest, first, cons = {}, {}, {}
    for e in E["events"]:
        if season_of(e["d"]) != S: continue
        if e["c"] not in latest or latest[e["c"]]["d"] < e["d"]: latest[e["c"]] = e
        k = e["c"] + "|" + e["p"]
        if k not in first or first[k]["d"] > e["d"]: first[k] = e
        if e.get("c_op") is not None and (k not in cons or cons[k]["d"] > e["d"]): cons[k] = e
    rows = []
    for code, e in latest.items():
        c = C.get(code); x = c and c["q"].get(e["p"])
        if not x or x.get("o") is None or x.get("r") is None: continue
        py = c["q"].get(ql(qi(e["p"]) - 4)) or {}; pq = c["q"].get(ql(qi(e["p"]) - 1)) or {}
        m = mk.get(code) or {}; mc = m.get("market_cap") or 0
        og, oq, rg, rq = gro(x["o"], py.get("o")), gro(x["o"], pq.get("o")), gro(x["r"], py.get("r")), gro(x["r"], pq.get("r"))
        if not (x["o"] > 0 and (og == "흑전" or (isinstance(og, float) and og >= OG_MIN)) and gpos(oq) and gpos(rg) and mc >= KR_MC): continue
        k = code + "|" + e["p"]; ce = cons.get(k); cop = ce and ce.get("c_op"); sur = None
        if cop: sur = round((x["o"] / cop - 1) * 100 * (-1 if cop < 0 else 1), 1)
        f0 = first.get(k, e); day, tm = f0["d"][:10], f0["d"][11:16] or "00:00"
        bd = next((d for d in reversed(dates) if (d <= day if tm >= "15:30" else d < day)), None)
        rows.append({"code": code, "name": c["n"], "mkt": m.get("market", ""), "p": e["p"], "d": f0["d"], "src": x.get("s"), "rcp": x.get("rcp") or f0.get("rcp"),
                     "rev": x["r"], "op": x["o"], "ni": x.get("n"), "opm": round(x["o"] / x["r"] * 100, 1) if x["r"] > 0 else None,
                     "rg": rg, "rq": rq, "og": og, "oq": oq, "ng": gro(x.get("n"), py.get("n")), "cop": cop, "sur": sur,
                     "mc": mc, "px": m.get("price"), "per": m.get("per"), "pbr": m.get("pbr"), "bd": bd})
    # 발표 후 주가: 기준 종가(장중 공시=전 거래일, 장 마감 후 공시=당일) 대비 최신 스크리너 종가
    need = sorted({r["bd"] for r in rows if r["bd"]})
    def px_of(d):
        j = getj(RAW_SCR + f"daily/{d}.json"); return d, ({s["ticker"]: s.get("price") for s in j["stocks"]} if j else {})
    with ThreadPoolExecutor(6) as ex: PX = dict(ex.map(px_of, need))
    for r in rows:
        p0 = PX.get(r["bd"], {}).get(r["code"])
        r["rx"] = round((r["px"] / p0 - 1) * 100, 1) if p0 and r["px"] else None
    rows.sort(key=lambda r: -r["mc"])
    return rows, {"asof_px": D.get("date"), "earn_updated": E.get("updated"), "n_season": len(latest)}

# ───────── 미국 (SEC XBRL frames) ─────────
def frame(concept, per):
    j = getj(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{concept}/USD/{per}.json", SEC_H)
    return {d["cik"]: d for d in (j or {}).get("data", [])}
def us_per(S, k=0):
    i = qi(S) - k; return f"CY{i // 4}Q{i % 4 + 1}"
def build_us(S):
    def rev(per):
        a = frame("Revenues", per); b = frame("RevenueFromContractWithCustomerExcludingAssessedTax", per)
        out = dict(a); out.update({k: v for k, v in b.items() if k not in a or v["val"] > a[k]["val"]}); return out
    R0, R4 = rev(us_per(S)), rev(us_per(S, 4)); time.sleep(0.3)
    O0, O1, O4 = frame("OperatingIncomeLoss", us_per(S)), frame("OperatingIncomeLoss", us_per(S, 1)), frame("OperatingIncomeLoss", us_per(S, 4))
    N0, N4 = frame("NetIncomeLoss", us_per(S)), frame("NetIncomeLoss", us_per(S, 4))
    cand = []
    for cik, o in O0.items():
        r0, r4, o4, o1 = R0.get(cik), R4.get(cik), O4.get(cik), O1.get(cik)
        if not (r0 and r4 and o4 and o1): continue
        v = lambda d: d["val"] / 1e6
        og, oq, rg = gro(v(o), v(o4)), gro(v(o), v(o1)), gro(v(r0), v(r4))
        if not (o["val"] > 0 and (og == "흑전" or (isinstance(og, float) and og >= OG_MIN)) and gpos(oq) and gpos(rg)): continue
        if v(r0) < 50: continue                         # 분기 매출 5천만 달러 미만은 제외(시총 조회 전 1차 컷)
        n0, n4 = N0.get(cik), N4.get(cik)
        cand.append({"cik": cik, "name": o["entityName"], "end": o["end"], "accn": o["accn"], "rev": round(v(r0), 1), "op": round(v(o), 1), "ni": round(v(n0), 1) if n0 else None,
                     "opm": round(o["val"] / r0["val"] * 100, 1) if r0["val"] > 0 else None, "rg": rg, "og": og, "oq": oq, "ng": gro(v(n0), v(n4)) if n0 and n4 else None})
    def meta(c):
        j = getj(f"https://data.sec.gov/submissions/CIK{c['cik']:010d}.json", SEC_H); time.sleep(0.12)
        if not j or not j.get("tickers"): return None
        ex = [(t, e) for t, e in zip(j["tickers"], j.get("exchanges") or []) if e in ("NYSE", "Nasdaq")]
        if not ex: return None
        c["tk"], c["exch"], c["ind"] = ex[0][0], ex[0][1], j.get("sicDescription") or ""
        f = j["filings"]["recent"]
        for form, dt, acc in zip(f["form"], f["filingDate"], f["accessionNumber"]):
            if acc == c["accn"]: c["filed"], c["form"] = dt, form; break
        return c
    with ThreadPoolExecutor(4) as ex: cand = [c for c in ex.map(meta, cand) if c]
    def quote(c):
        for s in (c["tk"] + (".O" if c["exch"] == "Nasdaq" else ""), c["tk"], c["tk"] + ".K", c["tk"] + ".N", c["tk"] + ".O"):
            b = getj(f"https://api.stock.naver.com/stock/{s.replace('-', '.')}/basic", tries=1)
            if b and b.get("closePrice"):
                info = {x.get("code"): x.get("value") for x in b.get("stockItemTotalInfos", [])}; mv = str(info.get("marketValue") or "")
                m = re.match(r"(?:([\d,\.]+)조\s*)?(?:([\d,\.]+)억)?\s*USD", mv)
                c["mc"] = (num(m.group(1)) or 0) * 10000 + (num(m.group(2)) or 0) if m else None
                c["px"], c["nv"], c["kname"], c["per"] = num(b["closePrice"]), s.replace('-', '.'), b.get("stockName"), num(info.get("per")); return c
        return c
    with ThreadPoolExecutor(8) as ex: cand = list(ex.map(quote, cand))
    rows = [c for c in cand if (c.get("mc") or 0) >= US_MC]
    rows.sort(key=lambda r: -r["mc"])
    return rows, {"n_frames": len(O0), "n_cand": len(cand), "per": us_per(S)}

def today_kst(): return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).date()
def auto_seasons():
    # 방금 끝난 분기 시즌 + 직전 시즌(분기말 뒤 100일까지: 회계연도가 어긋난 미국 회사의 늦은 공시)
    t = today_kst(); i = t.year * 4 + (t.month - 1) // 3 - 1; out = [ql(i)]
    y, q = (i - 1) // 4, (i - 1) % 4 + 1; end = datetime.date(y, q * 3, 1) + datetime.timedelta(days=31); end = end.replace(day=1) - datetime.timedelta(days=1)
    if (t - end).days <= 100: out.append(ql(i - 1))
    return out
def main():
    cmd = sys.argv[1]
    if cmd == "auto":
        for S in auto_seasons():
            print(f"── {S}"); sys.argv[1:3] = ["build", S]; main()
        return
    S = sys.argv[2]
    path = f"earnboard/data/{S}.json"
    if cmd == "build":
        kr, mk = build_kr(S); print(f"한국 {S}: 시즌 발표 {mk['n_season']}개사 → 통과 {len(kr)}")
        us, mu = build_us(S); print(f"미국 {mu['per']}: 영업이익 공시 {mu['n_frames']}개사 → 재무 기준 통과·상장 확인 {mu['n_cand']} → 시총 기준 통과 {len(us)}")
        old, _ = gh_get(path)
        out = {"season": S, "generated": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).isoformat(timespec="minutes"),
               "criteria": {"kr_mc": KR_MC, "us_mc": US_MC, "og_min": OG_MIN}, "meta": {"kr": mk, "us": mu}, "kr": kr, "us": us, "why": (old or {}).get("why", {})}
        # seen: 종목이 목록에 처음 들어온 날(KST). 화면의 NEW 표시와 `sources --since` 가 이 값을 쓴다
        keys = ["KR:" + r["code"] for r in kr] + ["US:" + r["tk"] for r in us]; td = str(today_kst())
        seen = (old or {}).get("seen"); first_run = seen is None; seen = seen or {}
        new = [k for k in keys if k not in seen]
        for k in new: seen[k] = "" if (first_run and old) else td
        out["seen"] = {k: seen[k] for k in keys}; fresh = [k for k in new if out["seen"][k] == td]
        print(f"새로 들어온 종목 {len(fresh)}개" + (": " + ", ".join(fresh[:40]) if fresh else ""))
        if "--dry" in sys.argv: json.dump(out, open(f"/tmp/earnboard_{S}.json", "w"), ensure_ascii=False); print("dry →", f"/tmp/earnboard_{S}.json"); return
        print("✓", path, gh_put(path, out, f"earnboard: {S} 목록 (한국 {len(kr)} · 미국 {len(us)})"))
        idx, _ = gh_get("earnboard/data/index.json"); idx = idx or {"seasons": []}
        if S not in idx["seasons"]: idx["seasons"] = sorted(set(idx["seasons"] + [S]), reverse=True); print("✓ index", gh_put("earnboard/data/index.json", idx, f"earnboard: index {S}"))
    elif cmd == "sources":
        d, _ = gh_get(path); which = sys.argv[3]; N = int(sys.argv[4]) if len(sys.argv) > 4 else 40; off = int(sys.argv[5]) if len(sys.argv) > 5 else 0
        rows = d[which][off:off + N]; TXT = 430
        if "--since" in sys.argv:
            since = sys.argv[sys.argv.index("--since") + 1]; sn = d.get("seen", {})
            rows = [r for r in d[which] if (sn.get(("KR:" + r["code"]) if which == "kr" else ("US:" + r["tk"])) or "") >= since][off:off + N]
        if which == "kr":
            for r in rows:
                key = "KR:" + r["code"]
                if key in d["why"] and "--all" not in sys.argv: continue
                integ = getj(f"https://m.stock.naver.com/api/stock/{r['code']}/integration") or {}
                allr = sorted(integ.get("researches") or [], key=lambda x: x.get("wdt") or "")
                day = r["d"][:10].replace("-", ""); aft = [x for x in allr if (x.get("wdt") or "") >= day]
                lst = aft[:2] or allr[-1:]          # 첫 공시 이후 가장 이른 리포트 2건(실적 리뷰), 없으면 최신 1건
                print(f"\n=== {key} {r['name']} | {r['p']} 첫 공시 {r['d']} | 매출 {r['rev']:,.0f}억(YoY {r['rg']}) 영업익 {r['op']:,.0f}억(YoY {r['og']}, QoQ {r['oq']}) 이익률 {r['opm']}% 컨센대비 {r['sur']} | 발표 후 {r['rx']}%")
                if not lst: print("(증권사 리포트 없음)")
                for x in lst:
                    det = getj(f"https://m.stock.naver.com/api/research/company/{x.get('id')}") or {}
                    txt = re.sub(r"<[^>]+>|&nbsp;", " ", str((det.get("researchContent") or det).get("content") or "")); txt = re.sub(r"\s+", " ", txt)[:TXT]
                    print(f"- [{x.get('bnm')} {x.get('wdt')}] {x.get('tit')} :: {txt}")
        else:
            for r in rows:
                key = "US:" + r["tk"]
                if key in d["why"] and "--all" not in sys.argv: continue
                print(f"{key} | {r['name']} ({r.get('kname')}) | {r['ind']} | 분기말 {r['end']} 공시 {r.get('filed')} | 매출 ${r['rev']:,.0f}M(YoY {r['rg']}) 영업익 ${r['op']:,.0f}M(YoY {r['og']}, QoQ {r['oq']}) 이익률 {r['opm']}% | 시총 {r['mc']:,.0f}억 USD")
    elif cmd == "why":
        d, _ = gh_get(path); add = json.load(open(sys.argv[3], encoding="utf-8")); keys = {"KR:" + r["code"] for r in d["kr"]} | {"US:" + r["tk"] for r in d["us"]}
        bad = [k for k in add if k not in keys]; assert not bad, f"목록에 없는 키: {bad[:5]}"
        for k, v in add.items(): assert isinstance(v, list) and 1 <= len(v) <= 4 and all(isinstance(x, str) and 5 < len(x) <= 160 for x in v), f"형식 오류: {k}"
        d["why"].update(add); print("✓", path, gh_put(path, d, f"earnboard: {S} 왜 좋았나 +{len(add)} (누적 {len(d['why'])})"))
if __name__ == "__main__": main()
