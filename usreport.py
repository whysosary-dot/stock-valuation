#!/usr/bin/env python3
"""
🎯 Earnings 탭 — 미국 종목 리포트 빌더 (2026-12-10 추가)
  python3 usreport.py build 2026.3Q            # 자동 부분: 종목별(시총 ≥ 100억 달러) 8분기 실적·주가·섹터·국내 피어 비교 + 미국 산업 흐름 → earnboard/data/us/<S>/
  python3 usreport.py digest 2026.3Q [N] [OFF] # 실적발표(8-K EX-99) 요약용 자료 출력 — Claude 가 읽고 notes 작성
  python3 usreport.py notes 2026.3Q notes.json # {"NVDA": {"biz": "...", "call": [...], "ins": [...], "kr": "..."}} 병합 후 푸시
  python3 usreport.py flownotes 2026.3Q f.json # 산업 흐름 해설 {"overall": [...], "sectors": {"반도체": "..."}}
출처: SEC companyfacts·submissions·frames·8-K(EX-99) / 네이버 해외주식(시세·업종) / stock-screener(한국 피어 시세·실적)
계산값: 분기 단독(누계 차감)·성장률·이익률·TTM·PER(직접 계산)·섹터 합산 — 공시 아님
"""
import sys, json, re, time, html, datetime, statistics, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import earnboard as eb
BASE = Path(__file__).resolve().parent
MIN_MC = 100   # 억 달러 = 100억 달러
W_H = {"User-Agent": "StockResearch/1.0 research-contact@example.com"}   # www.sec.gov 문서용(이메일 형식 UA 필요, 개인 메일 아님)
OUTD = lambda S: f"earnboard/data/us/{S}"
GROUP = [  # 네이버 업종(industryGroupKor) → 대분류 (위에서부터 먼저 맞는 것)
 ("금융", ["핀테크", "투자", "보험", "은행", "금융", "증권", "자산", "대출", "블록 체인", "암호화폐"]),
 ("반도체", ["반도체"]), ("소프트웨어·인터넷", ["소프트웨어", "IT 서비스", "온라인 서비스", "광고", "전문 정보", "인터넷", "양방향 미디어"]),
 ("IT 하드웨어·부품", ["컴퓨터 하드웨어", "전자 장비", "통신 및 네트워킹", "전자 부품", "사무용 장비", "사무기기"]),
 ("제약·바이오", ["제약", "생명 공학", "바이오"]), ("헬스케어 장비·서비스", ["의료"]),
 ("방산·항공우주", ["항공우주", "방위"]), ("전력·전기장비", ["전력", "중전기", "전기 부품", "재생 에너지", "독립 발전", "민자 발전"]),
 ("유틸리티(수도·복합)", ["수자원 유틸리티", "복합 유틸리티", "천연가스 유틸리티", "유틸리티"]),
 ("산업재·건설", ["산업용 기계", "중장비", "건설", "환경 서비스", "건설 자재", "산업 복합", "상업 서비스", "경영 지원", "고용 서비스", "비즈니스 지원", "산업용 제품 도매", "소비재 대기업"]),
 ("에너지", ["오일", "가스", "석탄", "에너지"]), ("소재·금속", ["철", "채굴", "금속", "화학", "포장", "종이", "알루미늄", "임업", "목재"]),
 ("자동차", ["자동차"]), ("운송", ["화물", "물류", "항공사", "철도", "해운", "운송"]),
 ("부동산", ["REIT", "부동산"]), ("통신", ["통신 서비스", "무선 통신"]),
 ("미디어·엔터", ["엔터", "방송", "미디어", "출판", "게임", "카지노", "여가 및 오락", "오락용"]),
 ("소비재·유통", ["백화점", "할인점", "의류", "가전", "장난감", "레스토랑", "음료", "식품", "소매", "화장품", "개인", "레저", "호텔", "담배", "주류", "양조", "가정용", "제화", "가구", "어업", "농업", "교육"]),
]
GOLD = {"금"}
OVR = {"AMZN": "소프트웨어·인터넷", "NFLX": "미디어·엔터", "SPCX": "방산·항공우주", "GEV": "전력·전기장비", "CRWV": "소프트웨어·인터넷"}
KRP = {  # 대분류 → 국내 비교 대상
 "반도체": ["005930", "000660", "042700", "058470"], "소프트웨어·인터넷": ["035420", "035720", "018260", "012510"],
 "IT 하드웨어·부품": ["009150", "007660", "353200", "011070"], "제약·바이오": ["207940", "068270", "000100", "196170"],
 "헬스케어 장비·서비스": ["214150", "145720", "228670", "338220"], "방산·항공우주": ["012450", "079550", "047810", "064350"],
 "전력·전기장비": ["267260", "010120", "298040", "034020"], "산업재·건설": ["241560", "042670", "028050", "000720"],
 "에너지": ["096770", "010950", "078930"], "소재·금속": ["010130", "005490", "051910", "004020"], "자동차": ["005380", "000270", "012330"],
 "운송": ["003490", "011200", "086280"], "금융": ["105560", "055550", "006800", "377300"], "부동산": ["330590", "395400"],
 "통신": ["017670", "030200", "032640"], "유틸리티(수도·복합)": ["015760", "036460"], "미디어·엔터": ["352820", "259960", "036570", "035900"],
 "소비재·유통": ["139480", "282330", "097950", "090430"],
}
def group(ig, tk=""):
    if tk in OVR: return OVR[tk]
    if (ig or "") in GOLD: return "소재·금속"
    for g, kws in GROUP:
        if any(k in (ig or "") for k in kws): return g
    return "기타"
def ql_end(end):
    d = datetime.date.fromisoformat(end) - datetime.timedelta(days=20); return f"{(d.month - 1) // 3 + 1}Q{str(d.year)[2:]}"
# ── SEC companyfacts → 분기 단독 시계열 ──
def facts(cik): return eb.getj(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", eb.SEC_H) or {}
def qseries(F, tags):
    g = (F.get("facts") or {}).get("us-gaap", {}); vals = {}
    for t in tags:
        for u, arr in (g.get(t, {}).get("units") or {}).items():
            if u != "USD": continue
            for x in arr:
                if "start" not in x: continue
                fm = x.get("form") or ""
                if not (fm.startswith("10-") or fm in ("20-F", "40-F", "6-K", "20-F/A", "40-F/A")): continue   # 위임장(DEF 14A) 등 단위 오류가 섞인 서류 제외
                k = (x["start"], x["end"])
                if k not in vals or (x.get("filed") or "") > vals[k][1]: vals[k] = (x["val"], x.get("filed") or "")
    D = lambda a, b: (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days
    q = {}
    for (s, e), (v, _) in vals.items():
        if 80 <= D(s, e) <= 100: q[e] = (v, False)
    for (s, e), (v, _) in vals.items():            # 4분기 = 연간 − 9개월 누계(같은 시작일)
        if 350 <= D(s, e) <= 380 and e not in q:
            nine = [vv for (s2, e2), (vv, _) in vals.items() if s2 == s and 260 <= D(s2, e2) <= 285]
            if nine: q[e] = (v - nine[0], True)
    return q
def quarters(F):
    R = qseries(F, ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "RevenuesNetOfInterestExpense"])
    O = qseries(F, ["OperatingIncomeLoss"]); N = qseries(F, ["NetIncomeLoss", "ProfitLoss"])
    O2 = qseries(F, ["OperatingCashFlow", "NetCashProvidedByUsedInOperatingActivities"])
    ends = sorted(R)[-9:]
    out = []
    for e in ends:
        r, o, n = R.get(e), O.get(e), N.get(e)
        out.append({"p": ql_end(e), "end": e, "rev": round(r[0] / 1e6, 1) if r else None, "op": round(o[0] / 1e6, 1) if o else None,
                    "ni": round(n[0] / 1e6, 1) if n else None, "d": int(bool((r and r[1]) or (o and o[1]) or (n and n[1])))})
    return out
# ── 8-K 실적발표 ──
def earnings_8k(cik, after):
    j = eb.getj(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", eb.SEC_H) or {}; f = (j.get("filings") or {}).get("recent") or {}
    for form, dt, acc, it in zip(f.get("form", []), f.get("filingDate", []), f.get("accessionNumber", []), f.get("items", [])):
        if form == "8-K" and "2.02" in (it or "") and dt >= after:
            a = acc.replace("-", ""); idx = eb.getj(f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/index.json", W_H) or {}
            items = [x["name"] for x in (idx.get("directory") or {}).get("item", []) if x["name"].lower().endswith((".htm", ".html")) and not x["name"].lower().startswith("r")]
            names = [n for n in items if re.search(r"ex[-_]?99|exhibit99|ex99|earnings|press|release|shareholder", n.lower())]
            if not names: names = [n for n in items if not re.match(r"^[a-z0-9]+-\d{8}\.htm", n.lower()) and "index" not in n.lower()]
            return {"filed": dt, "acc": acc, "ex": [f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/{n}" for n in names],
                    "idx": f"https://www.sec.gov/Archives/edgar/data/{cik}/{a}/"}
    return None
def txt(url):
    try:
        b = urllib.request.urlopen(urllib.request.Request(url, headers=W_H), timeout=60).read().decode("utf-8", "ignore")
    except Exception: return ""
    b = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", b); b = re.sub(r"<[^>]+>", " ", b); b = html.unescape(b)
    return re.sub(r"\s+", " ", b)
# ── 네이버 ──
def nv(s):
    b = eb.getj(f"https://api.stock.naver.com/stock/{s}/basic", tries=2) or {}
    if not b.get("closePrice"): return None
    I = {x.get("code"): x.get("value") for x in b.get("stockItemTotalInfos", [])}
    mv = str(I.get("marketValue") or ""); m = re.match(r"(?:([\d,\.]+)조\s*)?(?:([\d,\.]+)억)?\s*USD", mv)
    pn = lambda k: eb.num(str(I.get(k) or "").replace("배", "").replace("%", ""))
    return {"px": eb.num(b["closePrice"]), "mc": ((eb.num(m.group(1)) or 0) * 10000 + (eb.num(m.group(2)) or 0)) if m else None,
            "ig": (b.get("industryCodeType") or {}).get("industryGroupKor"), "per": pn("per"), "pbr": pn("pbr"), "dy": pn("dividendYieldRatio"),
            "hi": pn("highPriceOf52Weeks"), "lo": pn("lowPriceOf52Weeks"), "kname": b.get("stockName")}
def weekly(s):
    t = eb.today_kst(); st = (t - datetime.timedelta(days=730)).strftime("%Y%m%d")
    j = eb.getj(f"https://api.stock.naver.com/chart/foreign/item/{s}/week?startDateTime={st}0000&endDateTime={t:%Y%m%d}2359") or []
    return [[x["localDate"], x["closePrice"]] for x in j]
def fx():
    j = eb.getj("https://api.stock.naver.com/marketindex/exchange/FX_USDKRW") or {}
    return eb.num(((j.get("exchangeInfo") or {}).get("closePrice")))
# ── 한국 피어 ──
def kr_table():
    D = eb.getj(eb.RAW_SCR + "data.json") or {}; E = eb.getj(eb.RAW_SCR + "earnings/earnings.json") or {}
    mk = {s["ticker"]: s for s in D.get("stocks", [])}; out = {}
    for code, c in (E.get("companies") or {}).items():
        ps = sorted(p for p, x in c["q"].items() if x.get("o") is not None and x.get("r") is not None)
        if len(ps) < 4: continue
        last = ps[-4:]; prev = [eb.ql(eb.qi(p) - 4) for p in last]
        to = sum(c["q"][p]["o"] for p in last); tr = sum(c["q"][p]["r"] for p in last)
        po = sum(c["q"][p]["o"] for p in prev) if all(p in c["q"] and c["q"][p].get("o") is not None for p in prev) else None
        m = mk.get(code) or {}
        out[code] = {"code": code, "name": c.get("n"), "mc": m.get("market_cap"), "per": m.get("per"), "pbr": m.get("pbr"),
                     "to": round(to), "opm": round(to / tr * 100, 1) if tr > 0 else None, "og": eb.gro(to, po), "q": ps[-1]}
    return out, D.get("date")
# ── 산업 흐름 (넓은 유니버스) ──
def flow(S):
    per, per4 = eb.us_per(S), eb.us_per(S, 4)
    def rev(p):
        a = eb.frame("Revenues", p); b = eb.frame("RevenueFromContractWithCustomerExcludingAssessedTax", p)
        o = dict(a); o.update({k: v for k, v in b.items() if k not in a or v["val"] > a[k]["val"]}); return o
    R0, R4 = rev(per), rev(per4); O0, O4 = eb.frame("OperatingIncomeLoss", per), eb.frame("OperatingIncomeLoss", per4)
    N0, N4 = eb.frame("NetIncomeLoss", per), eb.frame("NetIncomeLoss", per4)
    tk = eb.getj("https://www.sec.gov/files/company_tickers_exchange.json", W_H) or {}
    cmap = {}
    for row in tk.get("data", []):
        cik, name, t, ex = row
        if ex in ("NYSE", "Nasdaq") and cik not in cmap: cmap[cik] = (t, ex)
    U = [c for c, r in R0.items() if r["val"] >= 3e8 and c in R4 and c in cmap]
    cf = BASE / "tmp_xfer" / "usrep" / f"nvcache_{S}.json"; C = json.load(open(cf)) if cf.exists() else {}
    def q(c):
        t, ex = cmap[c]
        for s in ((t + ".O") if ex == "Nasdaq" else t, t, t + ".K", t + ".N"):
            x = nv(s.replace("-", "."))
            if x: x.update(tk=t, cik=c); return x
        return {"cik": c, "tk": t, "mc": None}
    todo = [c for c in U if str(c) not in C]; t0 = time.time()
    for i in range(0, len(todo), 80):              # 시간 제한(약 140초) 안에서 나눠 수집 — 다 모일 때까지 여러 번 실행
        with ThreadPoolExecutor(8) as e:
            for m in e.map(q, todo[i:i + 80]): C[str(m["cik"])] = m
        json.dump(C, open(cf, "w"))
        if time.time() - t0 > 140: break
    left = len([c for c in U if str(c) not in C])
    if left: print(f"산업 흐름 시세 수집 중: 남은 {left}/{len(U)} — 다시 실행하세요"); return None
    M = [C[str(c)] for c in U if (C[str(c)].get("mc") or 0) >= 50]
    agg = {}
    for m in M:
        c = m["cik"]; g = group(m["ig"], m["tk"]); a = agg.setdefault(g, {"n": 0, "r0": 0, "r4": 0, "o0": 0, "o4": 0, "on": 0, "n0": 0, "n4": 0, "nn": 0, "up": 0, "mc": 0, "tk": []})
        a["n"] += 1; a["mc"] += m["mc"]; a["r0"] += R0[c]["val"]; a["r4"] += R4[c]["val"]; a["tk"].append((m["mc"], m["tk"]))
        if c in O0 and c in O4: a["o0"] += O0[c]["val"]; a["o4"] += O4[c]["val"]; a["on"] += 1; a["up"] += O0[c]["val"] > O4[c]["val"]
        if c in N0 and c in N4: a["n0"] += N0[c]["val"]; a["n4"] += N4[c]["val"]; a["nn"] += 1
    out = []
    for g, a in agg.items():
        out.append({"g": g, "n": a["n"], "mc": round(a["mc"]), "rev": round(a["r0"] / 1e6), "rg": eb.gro(a["r0"], a["r4"]),
                    "op": round(a["o0"] / 1e6) if a["on"] else None, "og": eb.gro(a["o0"], a["o4"]) if a["on"] else None, "opm": round(a["o0"] / a["r0"] * 100, 1) if a["on"] and a["r0"] else None,
                    "ng": eb.gro(a["n0"], a["n4"]) if a["nn"] else None, "up": round(a["up"] / a["on"] * 100) if a["on"] else None, "on": a["on"],
                    "top": [t for _, t in sorted(a["tk"], reverse=True)[:6]]})
    out.sort(key=lambda x: -x["mc"])
    return {"per": per, "n": len(M), "n_u": len(U), "sectors": out}
def build(S):
    path, _ = f"earnboard/data/{S}.json", None
    d, _ = eb.gh_get(path); rows = [r for r in d["us"] if (r.get("mc") or 0) >= MIN_MC]
    if "--only" in sys.argv: only = set(sys.argv[sys.argv.index("--only") + 1].split(",")); rows = [r for r in rows if r["tk"] in only]
    if "--part" in sys.argv: a_, b_ = map(int, sys.argv[sys.argv.index("--part") + 1].split(":")); rows = rows[a_:b_]
    KR, kr_asof = kr_table(); FX = fx(); print(f"미국 리포트 대상 {len(rows)}개 · 한국 피어 표 {len(KR)}개(시세 {kr_asof}) · 환율 {FX}")
    od = BASE / "tmp_xfer" / "usrep" / S; od.mkdir(parents=True, exist_ok=True)
    old = {}
    for f in od.glob("*.json"):
        try: old[f.stem] = json.load(open(f))
        except Exception: pass
    def one(r):
        F = facts(r["cik"]); time.sleep(0.15); n = nv(r["nv"]) or {}
        g = group(n.get("ig"), r["tk"]); er = earnings_8k(r["cik"], r["end"]); time.sleep(0.15)
        q = quarters(F); tq = [x for x in q[-4:] if x["ni"] is not None]
        tn = sum(x["ni"] for x in q[-4:]) if len(tq) == 4 else None
        rep = {"tk": r["tk"], "name": r["name"], "kname": n.get("kname") or r.get("kname"), "cik": r["cik"], "exch": r.get("exch"), "nv": r["nv"],
               "ig": n.get("ig"), "g": g, "ind": r.get("ind"), "px": n.get("px"), "mc": n.get("mc") or r.get("mc"), "per_nv": n.get("per"), "pbr": n.get("pbr"),
               "dy": n.get("dy"), "hi": n.get("hi"), "lo": n.get("lo"), "q": q, "tn": round(tn, 1) if tn is not None else None,
               "tper": round((n.get("mc") or r["mc"]) * 100 / tn, 1) if tn and tn > 0 else None, "wk": weekly(r["nv"]), "er": er,
               "kr": [KR[c] for c in KRP.get(g, []) if c in KR], "why": d.get("why", {}).get("US:" + r["tk"]),
               "season": S, "fx": FX}
        o = old.get(r["tk"]) or {}
        if o.get("notes"): rep["notes"] = o["notes"]
        json.dump(rep, open(od / f"{r['tk']}.json", "w"), ensure_ascii=False, separators=(",", ":")); return rep
    with ThreadPoolExecutor(4) as ex: reps = list(ex.map(one, rows))
    print("종목 리포트 생성", len(reps)); oi = old.get("index") or {}
    if "--noflow" in sys.argv: F = oi.get("flow")
    else:
        F = flow(S)
        if F: print(f"산업 흐름: 유니버스 {F['n_u']} → 시총 50억 달러 이상 {F['n']}개사")
        else: F = oi.get("flow")
    if "--part" in sys.argv or "--only" in sys.argv:   # 부분 실행: 기존 목록과 합침
        keep = {x["tk"]: x for x in (oi.get("list") or [])}; keep.update({r["tk"]: {"tk": r["tk"], "g": r["g"], "n": bool(r.get("notes"))} for r in reps})
        order = [r["tk"] for r in d["us"] if r["tk"] in keep]; LST = [keep[t] for t in order]
    else: LST = [{"tk": r["tk"], "g": r["g"], "n": bool(r.get("notes"))} for r in reps]
    idx = {"season": S, "generated": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).isoformat(timespec="minutes"), "fx": FX, "kr_asof": kr_asof,
           "list": LST, "flow": F, "flownotes": oi.get("flownotes"),
           "krg": {g: [KR[c] for c in cs if c in KR] for g, cs in KRP.items()}}
    json.dump(idx, open(od / "index.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print("로컬 저장", od)
def push(S, msg):
    import krreport   # 커밋 1개로 한 번에 올림(파일별 업로드는 120개에 2분 넘게 걸려 시간 초과)
    krreport.push(S, msg, BASE / "tmp_xfer" / "usrep" / S, OUTD(S))
def auto():
    """매일 자동: 이번 시즌(들) 어닝 보드의 미국 시총 100억$↑ 중 리포트가 없는 종목만 생성(최대 25개) → 푸시.
    마지막 줄에 「요약 필요: TK,…」(notes 없는 종목)를 출력 — Claude가 digest → notes 로 채운다."""
    for S in eb.auto_seasons():
        d, _ = eb.gh_get(f"earnboard/data/{S}.json")
        if not d: print(f"── {S}: 보드 데이터 없음"); continue
        od = BASE / "tmp_xfer" / "usrep" / S; od.mkdir(parents=True, exist_ok=True)
        big = [r["tk"] for r in d["us"] if (r.get("mc") or 0) >= MIN_MC]
        new = [t for t in big if not (od / f"{t}.json").exists()][:25]
        print(f"── {S}: 대상 {len(big)} · 신규 {len(new)}")
        if new:
            sys.argv[:] = [sys.argv[0], "build", S, "--only", ",".join(new), "--noflow"]; build(S); push(S, f"earnboard: 미국 리포트 {S} 신규 {len(new)}")
        try: L = json.load(open(od / "index.json"))["list"]
        except Exception: L = []
        todo = [x["tk"] for x in L if not x.get("n")]
        print(f"요약 필요 {S}: {','.join(todo) if todo else '없음'}")
def main():
    if sys.argv[1] == "auto": return auto()
    cmd, S = sys.argv[1], sys.argv[2]; od = BASE / "tmp_xfer" / "usrep" / S
    if cmd == "build":
        build(S)
        if "--nopush" not in sys.argv: push(S, f"earnboard: 미국 리포트 {S} (자동 부분)")
    elif cmd == "push": push(S, f"earnboard: 미국 리포트 {S}")
    elif cmd == "flow":                       # 산업 흐름만 갱신(여러 번 실행해 시세 캐시를 채움)
        F = flow(S)
        if F:
            idx = json.load(open(od / "index.json")); idx["flow"] = F; json.dump(idx, open(od / "index.json", "w"), ensure_ascii=False, separators=(",", ":"))
            print(f"산업 흐름 저장: {F['n_u']} → {F['n']}개사, 업종 {len(F['sectors'])}")
    elif cmd == "digest":
        N = int(sys.argv[3]) if len(sys.argv) > 3 else 10; off = int(sys.argv[4]) if len(sys.argv) > 4 else 0
        idx = json.load(open(od / "index.json")); tks = [x["tk"] for x in idx["list"] if not ("--todo" in sys.argv and x.get("n"))][off:off + N]
        KW = re.compile(r"(outlook|guidance|expect|anticipat|full[- ]year|fiscal 20\d\d|next quarter|fourth quarter|first quarter|record|backlog|demand|AI|data center|margin)", re.I)
        for t in tks:
            r = json.load(open(od / f"{t}.json")); q = r["q"][-1]; er = r.get("er") or {}
            print(f"\n=== {t} | {r['kname']} ({r['name']}) | {r['ig']} → {r['g']} | 시총 {r['mc']:,.0f}억$ | {q['p']} 매출 {q['rev']} 영업익 {q['op']} 순익 {q['ni']} ($M) | why={r.get('why')}")
            T = " ".join(txt(u) for u in (er.get("ex") or [])[:2])
            if not T: print("(8-K EX-99 없음)"); continue
            sents = re.split(r"(?<=[.!?])\s+", T); head = " ".join(sents[:6])[:700]
            hits = [s for s in sents[6:] if KW.search(s) and 40 < len(s) < 400][:8]
            print("HEAD:", head); print("KEY:", " | ".join(hits)[:1400])
    elif cmd == "notes":
        add = json.load(open(sys.argv[3], encoding="utf-8")); idx = json.load(open(od / "index.json"))
        for t, v in add.items():
            f = od / f"{t}.json"; assert f.exists(), t
            for k in ("biz", "call", "ins", "kr"): assert k in v, (t, k)
            r = json.load(open(f)); r["notes"] = v; json.dump(r, open(f, "w"), ensure_ascii=False, separators=(",", ":"))
        for x in idx["list"]: x["n"] = bool(json.load(open(od / f"{x['tk']}.json")).get("notes"))
        json.dump(idx, open(od / "index.json", "w"), ensure_ascii=False, separators=(",", ":")); print("notes 병합", len(add), "· 누적", sum(x["n"] for x in idx["list"]))
        if "--push" in sys.argv: push(S, f"earnboard: 미국 리포트 {S} 요약 +{len(add)}")
    elif cmd == "flownotes":
        idx = json.load(open(od / "index.json")); idx["flownotes"] = json.load(open(sys.argv[3], encoding="utf-8"))
        json.dump(idx, open(od / "index.json", "w"), ensure_ascii=False, separators=(",", ":")); print("flownotes 저장")
        if "--push" in sys.argv: push(S, f"earnboard: 미국 산업 흐름 해설 {S}")
if __name__ == "__main__": main()
