#!/usr/bin/env python3
"""
🎯 Earnings 탭 — 한국 종목 리포트 빌더 (2026-12-17 추가)
  python3 -I krreport.py build 2026.3Q [--only 005930,000660] [--nopush]   # 보드의 한국 종목 전부(또는 일부) 생성 → earnboard/data/kr/<S>/
  python3 -I krreport.py auto                                              # 매일: 리포트가 없는 종목만 생성 → 푸시
  python3 -I krreport.py notes 2026.3Q notes.json [--push]                 # {"005930": {"biz": "...", "ins": ["..."]}} 병합
출처: stock-screener earnings.json(AWAKE 공시 파싱, 억원) · 네이버 증권(시세·PER·PBR·52주·동일업종·증권사 리포트 목록·목표주가 평균)
계산값: 성장률·이익률·TTM 합산·TTM PER(시총 ÷ 최근 4분기 순이익) — 공시 아님
"""
import sys, json, re, datetime, subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import earnboard as eb
BASE = Path(__file__).resolve().parent
OUTD = lambda S: f"earnboard/data/kr/{S}"
LOC = lambda S: BASE / "tmp_xfer" / "krrep" / S
def pn(v):
    m = re.search(r"-?[\d,]+\.?\d*", str(v or "")); return eb.num(m.group(0)) if m else None
def mc_eok(v):   # "865조 1,221억" → 억원
    m = re.match(r"(?:([\d,]+)조\s*)?(?:([\d,]+)억)?", str(v or "")); return ((eb.num(m.group(1)) or 0) * 10000 + (eb.num(m.group(2)) or 0)) if m and (m.group(1) or m.group(2)) else None
def weekly(code):
    t = eb.today_kst(); st = (t - datetime.timedelta(days=730)).strftime("%Y%m%d")
    j = eb.getj(f"https://api.stock.naver.com/chart/domestic/item/{code}/week?startDateTime={st}0000&endDateTime={t:%Y%m%d}2359") or []
    return [[x["localDate"], x["closePrice"]] for x in j]
def kr_table(E, D):
    mk = {s["ticker"]: s for s in D.get("stocks", [])}; out = {}
    for code, c in (E.get("companies") or {}).items():
        ps = sorted(p for p, x in c["q"].items() if x.get("o") is not None and x.get("r") is not None)
        if len(ps) < 4: continue
        last = ps[-4:]; prev = [eb.ql(eb.qi(p) - 4) for p in last]
        to = sum(c["q"][p]["o"] for p in last); tr = sum(c["q"][p]["r"] for p in last)
        po = sum(c["q"][p]["o"] for p in prev) if all(p in c["q"] and c["q"][p].get("o") is not None for p in prev) else None
        m = mk.get(code) or {}
        out[code] = {"per": m.get("per"), "pbr": m.get("pbr"), "opm": round(to / tr * 100, 1) if tr > 0 else None, "og": eb.gro(to, po), "q": ps[-1]}
    return out
def build(S, only=None):
    d, _ = eb.gh_get(f"earnboard/data/{S}.json"); rows = d["kr"]
    if only: rows = [r for r in rows if r["code"] in only]
    E = eb.getj(eb.RAW_SCR + "earnings/earnings.json") or {}; D = eb.getj(eb.RAW_SCR + "data.json") or {}
    KT = kr_table(E, D); C = E.get("companies") or {}; od = LOC(S); od.mkdir(parents=True, exist_ok=True)
    old = {}
    for f in od.glob("*.json"):
        try: old[f.stem] = json.load(open(f))
        except Exception: pass
    def one(r):
        code = r["code"]; I = eb.getj(f"https://m.stock.naver.com/api/stock/{code}/integration") or {}
        T = {x.get("code"): x.get("value") for x in I.get("totalInfos") or []}
        c = C.get(code) or {"q": {}}; ps = sorted(c["q"])[-9:]
        q = [{"p": p, "rev": c["q"][p].get("r"), "op": c["q"][p].get("o"), "ni": c["q"][p].get("n"), "s": c["q"][p].get("s")} for p in ps]
        l4 = q[-4:]; tn = sum(x["ni"] for x in l4) if len(l4) == 4 and all(x["ni"] is not None for x in l4) else None
        mc = mc_eok(T.get("marketValue")) or r.get("mc")
        peers = []
        for x in I.get("industryCompareInfo") or []:
            pc = x.get("itemCode"); k = KT.get(pc) or {}; mv = eb.num(x.get("marketValue"))
            peers.append({"code": pc, "name": x.get("stockName"), "mc": round(mv / 100) if mv else None, "per": k.get("per"), "pbr": k.get("pbr"), "opm": k.get("opm"), "og": k.get("og")})
        res = sorted(I.get("researches") or [], key=lambda x: x.get("wdt") or "", reverse=True)[:6]
        cs = I.get("consensusInfo") or {}
        rep = {"code": code, "name": r["name"], "mkt": r.get("mkt"), "season": S, "p": r["p"], "px": r.get("px"), "mc": mc,
               "per": pn(T.get("per")), "cper": pn(T.get("cnsPer")), "pbr": pn(T.get("pbr")), "dy": pn(T.get("dividendYieldRatio")), "frate": pn(T.get("foreignRate")),
               "hi": pn(T.get("highPriceOf52Weeks")), "lo": pn(T.get("lowPriceOf52Weeks")), "q": q, "tn": tn,
               "tper": round(mc / tn, 1) if tn and tn > 0 and mc else None, "wk": weekly(code),
               "row": {k: r.get(k) for k in ("d", "src", "rcp", "sur", "cop", "rx", "bd")},
               "peers": peers, "me": KT.get(code) or {}, "res": [{"id": x.get("id"), "b": x.get("bnm"), "t": x.get("tit"), "d": x.get("wdt")} for x in res],
               "tp": pn(cs.get("priceTargetMean")), "rec": pn(cs.get("recommMean")), "px_asof": D.get("date")}
        if rep["wk"]: rep["px"] = rep["wk"][-1][1]
        o = old.get(code) or {}
        if o.get("notes"): rep["notes"] = o["notes"]
        json.dump(rep, open(od / f"{code}.json", "w"), ensure_ascii=False, separators=(",", ":")); return rep
    with ThreadPoolExecutor(6) as ex: reps = list(ex.map(one, rows))
    oi = old.get("index") or {}; have = set(oi.get("list") or []) | {r["code"] for r in reps}
    idx = {"season": S, "generated": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).isoformat(timespec="minutes"),
           "earn_updated": E.get("updated"), "px_asof": D.get("date"), "list": [r["code"] for r in d["kr"] if r["code"] in have]}
    json.dump(idx, open(od / "index.json", "w"), ensure_ascii=False, separators=(",", ":"))
    bad = [r["code"] for r in reps if len(r["q"]) < 5 or not r["wk"]]
    print(f"한국 리포트 생성 {len(reps)} · 누적 {len(idx['list'])} · 자료 부족(분기 5개 미만 또는 주가 없음) {len(bad)}: {','.join(bad[:20])}")
def push(S, msg, loc=None, outd=None):
    """폴더 전체를 커밋 1개로 올린다(트리 API에 내용을 직접 실어 요청 4번 — 파일마다 올리면 150개에 2분 넘게 걸림)."""
    import urllib.request
    def api(m, p, body=None):
        rq = urllib.request.Request(f"https://api.github.com/repos/{eb.REPO}/git/{p}", method=m, data=json.dumps(body).encode() if body else None,
            headers={"Authorization": "token " + eb.tok(), "Accept": "application/vnd.github+json", "User-Agent": "sv", "Content-Type": "application/json"})
        with urllib.request.urlopen(rq, timeout=120) as r: return json.loads(r.read())
    try:
        head = api("GET", "ref/heads/main")["object"]["sha"]; base = api("GET", f"commits/{head}")["tree"]["sha"]
        loc = loc or LOC(S); outd = outd or OUTD(S)
        tree = [{"path": f"{outd}/{f.name}", "mode": "100644", "type": "blob", "content": f.read_text(encoding="utf-8")} for f in sorted(loc.glob("*.json"))]
        t = api("POST", "trees", {"base_tree": base, "tree": tree})["sha"]
        if t == base: print("변동 없음"); return
        c = api("POST", "commits", {"message": msg, "tree": t, "parents": [head]})["sha"]
        api("PATCH", "refs/heads/main", {"sha": c, "force": False}); print("PUSHED", c[:7], len(tree), "files")
    except Exception as e: print("푸시 실패:", str(e).replace(eb.tok(), "[REDACTED]")[:200])
def main():
    cmd = sys.argv[1]
    if cmd == "auto":
        for S in eb.auto_seasons():
            d, _ = eb.gh_get(f"earnboard/data/{S}.json")
            if not d: print(f"── {S}: 보드 데이터 없음"); continue
            LOC(S).mkdir(parents=True, exist_ok=True)
            new = [r["code"] for r in d["kr"] if not (LOC(S) / f"{r['code']}.json").exists()]
            print(f"── {S}: 한국 대상 {len(d['kr'])} · 신규 {len(new)}")
            if new: build(S, set(new)); push(S, f"earnboard: 한국 리포트 {S} 신규 {len(new)}")
            todo = [f.stem for f in sorted(LOC(S).glob("[0-9]*.json")) if not json.load(open(f)).get("notes")]
            print(f"메모 필요 {S}: {','.join(todo) if todo else '없음'}")
        return
    S = sys.argv[2]
    if cmd == "build":
        only = set(sys.argv[sys.argv.index("--only") + 1].split(",")) if "--only" in sys.argv else None
        build(S, only)
        if "--nopush" not in sys.argv: push(S, f"earnboard: 한국 리포트 {S}")
    elif cmd == "push": push(S, f"earnboard: 한국 리포트 {S}")
    elif cmd == "notes":
        add = json.load(open(sys.argv[3], encoding="utf-8"))
        for t, v in add.items():
            f = LOC(S) / f"{t}.json"; assert f.exists(), t
            r = json.load(open(f)); r["notes"] = v; json.dump(r, open(f, "w"), ensure_ascii=False, separators=(",", ":"))
        print("notes 병합", len(add))
        if "--push" in sys.argv: push(S, f"earnboard: 한국 리포트 {S} 메모 +{len(add)}")
if __name__ == "__main__": main()
