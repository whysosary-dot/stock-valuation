#!/usr/bin/env python3
"""
Chart 탭 데이터 빌더 — 시장 그룹판 + 일봉·주봉 스캔 (드러켄밀러·짐 라이트너식 '아이디어 포착기')

  python3 chart/build_chart.py kr      # 한국: 업종 그룹판(시총가중 지수) + KR 스캔   (평일 16:40 KST)
  python3 chart/build_chart.py us      # 미국: ETF 그룹판 + 매크로판 + US 스캔(S&P 1500) (평일 06:40 KST)

산출물 (chart/data/)
  groups_kr.json / groups_us.json / groups_macro.json : 카드별 주봉 종가(2년)·30주선·뱃지·수익률
  scan_kr.json / scan_us.json      : 오늘 스캔 결과 + 히트 종목 300일 OHLCV (+ 주봉)
  scan/<date>_<mkt>.json           : 이력 (90일 보관)
  meta.json                        : 갱신 시각·유니버스 크기

데이터 출처: 네이버(업종 분류·일봉, 무료) · 야후 파이낸스(미국·매크로, 무료) · 위키피디아(S&P 500/400/600 구성종목)
Claude 토큰 0 — GitHub Actions 에서 실행.
"""
import sys, json, os, re, math, time, datetime, io
from concurrent.futures import ThreadPoolExecutor
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
os.makedirs(os.path.join(DATA, "scan"), exist_ok=True)
H = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
KST = datetime.timezone(datetime.timedelta(hours=9))
TODAY = datetime.datetime.now(KST).strftime("%Y-%m-%d")

# ───────────────────────── 공통 수학 ─────────────────────────
def sma(a, n):
    out = [None] * len(a); s = 0.0
    for i, v in enumerate(a):
        s += v
        if i >= n: s -= a[i - n]
        if i >= n - 1: out[i] = s / n
    return out

def pct(a, b):
    return None if (a is None or b is None or b == 0) else (a / b - 1) * 100

def weekly_bars(dates, o, h, l, c, v):
    """일봉 → 주봉 (ISO 주 기준, 마지막 주는 미완성일 수 있음)"""
    out = []
    cur = None
    for i, d in enumerate(dates):
        y, w, _ = datetime.date.fromisoformat(d).isocalendar()
        key = (y, w)
        if cur is None or cur["k"] != key:
            if cur: out.append(cur)
            cur = {"k": key, "d": d, "o": o[i], "h": h[i], "l": l[i], "c": c[i], "v": v[i]}
        else:
            cur["h"] = max(cur["h"], h[i]); cur["l"] = min(cur["l"], l[i]); cur["c"] = c[i]; cur["v"] += v[i]; cur["d"] = d
    if cur: out.append(cur)
    return out

def monthly_close(dates, c):
    out = []; cur = None
    for d, x in zip(dates, c):
        key = d[:7]
        if cur is None or cur[0] != key:
            if cur: out.append(cur)
            cur = [key, x]
        else: cur[1] = x
    if cur: out.append(cur)
    return out

def rank_pct(values):
    """0~99 백분위 (높을수록 강함). None 은 None"""
    idx = [i for i, v in enumerate(values) if v is not None]
    srt = sorted(idx, key=lambda i: values[i])
    out = [None] * len(values); n = len(srt)
    for r, i in enumerate(srt): out[i] = int(r * 99 / max(1, n - 1))
    return out

def r(x, n=2):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else round(x, n)

# ───────────────────────── 와인스타인 4단계 ─────────────────────────
# 30주선 기울기(4주 전 대비)와 종가 위치의 2×2: 상승·위=2(상승) · 상승·아래=3(천장) · 하락·아래=4(하락) · 하락·위=1(바닥)
STAGE_NAME = {1: "1단계", 2: "2단계", 3: "3단계", 4: "4단계"}
def stage_series(wc, slope_w=4):
    ma = sma(wc, 30); st = [None] * len(wc)
    for i in range(len(wc)):
        if ma[i] is None or i < slope_w or ma[i - slope_w] is None: continue
        up = ma[i] > ma[i - slope_w]; above = wc[i] > ma[i]
        st[i] = 2 if (up and above) else 3 if (up and not above) else 4 if (not up and not above) else 1
    return st, ma

def stage_weeks(st):
    if not st or st[-1] is None: return 0
    k = 0
    for x in reversed(st):
        if x != st[-1]: break
        k += 1
    return k

def stock_stages(series):
    """{tk: (dates,o,h,l,c,v)} → {tk: {week_key: stage}} + 각 종목 현재 단계"""
    out = {}; cur = {}
    for tk, s_ in series.items():
        wk = weekly_bars(s_[0], s_[1], s_[2], s_[3], s_[4], s_[5])
        if len(wk) < 36: continue
        st, _ = stage_series([b["c"] for b in wk])
        out[tk] = {b["k"]: x for b, x in zip(wk, st) if x is not None}
        cur[tk] = st[-1]
    return out, cur

def stage_dist(stmap, axis_dates, weeks=105):
    """종목별 주간 단계 → 최근 weeks 주의 분포(%) 시계열"""
    wk = weekly_bars(axis_dates, [0] * len(axis_dates), [0] * len(axis_dates), [0] * len(axis_dates), [0] * len(axis_dates), [0] * len(axis_dates))[-weeks:]
    rows = []
    for b in wk:
        cnt = [0, 0, 0, 0]; n = 0
        for m in stmap.values():
            x = m.get(b["k"])
            if x: cnt[x - 1] += 1; n += 1
        rows.append([round(c / n * 100, 1) if n else None for c in cnt] + [n])
    return {"weeks": [b["d"] for b in wk], "dist": rows}

def stage_summary(idx_cards, grp_cards, dist, kind="업종", stock_label="종목"):
    """토큰 0 요약문 — 지수 단계·업종 분포·이번 주 전환·종목 2/4단계 비중 변화"""
    L = []
    if idx_cards:
        def eun(w):  # 받침 유무에 따른 은/는
            ch = w[-1]; return "은" if "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 else "는"
        L.append(", ".join(f"{c['name']}{eun(c['name'])} {STAGE_NAME.get(c.get('stage'), '판정 불가')} {c.get('stage_w', 0)}주째(30주선 {c.get('off_ma30', 0):+.0f}%)" for c in idx_cards if c.get("stage")) + "입니다.")
    if grp_cards:
        by = {k: [c["name"] for c in grp_cards if c.get("stage") == k] for k in (1, 2, 3, 4)}
        parts = []
        for k in (1, 2, 3, 4):
            names = by[k]
            if not names: parts.append(f"{k}단계는 없고"); continue
            parts.append(f"{k}단계 {len(names)}개" + (f"({'·'.join(names)})" if len(names) <= 8 else ""))
        flips = [c for c in grp_cards if c.get("stage_flip")]
        s = f"{kind} {len(grp_cards)}개 가운데 " + ", ".join(parts[:-1]) + f", {parts[-1]}이며"
        if flips: s += ", 이번 주 " + " · ".join(f"{c['name']} {c['stage_prev']}→{c['stage']}단계" for c in flips) + "로 바뀌었습니다."
        else: s += ", 이번 주 단계가 바뀐 " + kind + "은 없습니다."
        L.append(s)
    if dist and dist.get("dist") and len(dist["dist"]) >= 5 and dist["dist"][-1][0] is not None and dist["dist"][-5][0] is not None:
        now, ago = dist["dist"][-1], dist["dist"][-5]
        def trend(a, b): return "늘었" if b > a + 0.5 else "줄었" if b < a - 0.5 else "비슷했"
        L.append(f"{stock_label} 중 2단계 비중은 4주 전 {ago[1]:.0f}%에서 {now[1]:.0f}%로 {trend(ago[1], now[1])}고 4단계는 {ago[3]:.0f}%에서 {now[3]:.0f}%로 {trend(ago[3], now[3])}습니다.")
    return " ".join(L)

# ───────────────────────── 그룹 카드 ─────────────────────────
def group_card(name, sub, dates, closes, bench_closes=None, n_members=None, note=None):
    """2년 일봉 종가 → 카드 데이터. 뱃지: 일=50일선, 주=30주선, 월=10개월선 위/아래"""
    if len(closes) < 60: return None
    last = closes[-1]
    ma50 = sma(closes, 50)[-1]
    wk = weekly_bars(dates, closes, closes, closes, closes, [0] * len(closes))
    wc = [b["c"] for b in wk]; wd = [b["d"] for b in wk]
    ma30w = sma(wc, 30)
    mo = monthly_close(dates, closes); mc = [m[1] for m in mo]
    ma10m = sma(mc, 10)[-1] if len(mc) >= 10 else None
    def idx_ago(days):
        target = (datetime.date.fromisoformat(dates[-1]) - datetime.timedelta(days=days)).isoformat()
        j = max(i for i, d in enumerate(dates) if d <= target) if dates[0] <= target else 0
        return j
    i1m, i3m = idx_ago(30), idx_ago(91)
    ret_1m = pct(last, closes[i1m]); ret_3m = pct(last, closes[i3m])
    rel_3m = None
    if bench_closes and len(bench_closes) == len(closes):
        rel_3m = ret_3m - pct(bench_closes[-1], bench_closes[i3m])
    hi52 = max(closes[idx_ago(365):])
    chg = pct(last, closes[-2])
    tail = wc[-105:]; tail_ma = ma30w[-105:]; tail_d = wd[-105:]
    st, _ = stage_series(wc); tail_st = st[-105:]
    return {
        "stage": st[-1], "stage_w": stage_weeks(st), "w_stage": tail_st, "off_ma30": r(pct(last, ma30w[-1]), 1) if ma30w[-1] else None,
        "name": name, "sub": sub, "n": n_members, "note": note,
        "last": r(last, 4), "chg": r(chg), "ret_1m": r(ret_1m), "ret_3m": r(ret_3m), "rel_3m": r(rel_3m, 1),
        "ret_2y": r(pct(last, closes[idx_ago(730)])),
        "off_hi52": r(pct(last, hi52)),
        "d_above": None if ma50 is None else last > ma50,
        "w_above": None if ma30w[-1] is None else last > ma30w[-1],
        "m_above": None if ma10m is None else last > ma10m,
        "w_dates": [tail_d[0], tail_d[-1]], "w_close": [r(x, 4) for x in tail], "w_ma30": [r(x, 4) if x else None for x in tail_ma],
    }

# ───────────────────────── 스캔 ─────────────────────────

# ── 기업 한 줄 설명 (2026-11-09) ─────────────────────────────────────────────────
# 캐시: chart/data/desc.json {"US:NVDA": "...", "KR:005930": "..."} — data 브랜치에 같이 올라감.
# US: 네이버 세계주식 integration API 의 corporateOverview(한국어 기업개요) 첫 문장(≤90자).
# KR: 공개 API 가 없어 Claude 가 평일 Chart 인사이트 작업에서 chart/desc_kr.json(main) 에 채운다. 여기서는 그 파일도 합쳐 캐시에 반영.
def _desc_trim(t, n=90):
    t = re.sub(r"\s+", " ", str(t or "")).strip()
    if not t: return ""
    m = re.match(r"(.+?다)[\.\s]", t)   # 첫 문장(…다.)
    first = (m.group(1) if m else t).rstrip(". ").strip()
    first = re.sub(r"^(이 회사는|동사는|당사는|회사는)\s*", "", first)
    return first if len(first) <= n else first[:n - 1].rstrip() + "…"

def desc_fill(hits, market):
    path = os.path.join(DATA, "desc.json")
    try: cache = json.load(open(path))
    except Exception: cache = {}
    if market == "KR":
        try:
            kr = requests.get("https://raw.githubusercontent.com/whysosary-dot/stock-valuation/main/chart/desc_kr.json", timeout=30).json()
            for k, v in (kr or {}).items():
                if v: cache["KR:" + str(k).split(":")[-1]] = v
        except Exception as e: print("  desc_kr 읽기 실패:", e)
    new = 0
    for h in hits:
        key = f"{market}:{h['tk']}"
        if not cache.get(key) and market == "US":
            for suf in (".O", "", ".K", ".N"):   # 나스닥 .O · NYSE 는 접미사 없음
                try:
                    j = requests.get(f"https://api.stock.naver.com/stock/{h['tk']}{suf}/integration", headers=H, timeout=15).json()
                    ov = j.get("corporateOverview") or (j.get("summaries") or {}).get("summary") or ""
                    if not ov: continue
                    kn = ""
                    try: kn = (requests.get(f"https://api.stock.naver.com/stock/{h['tk']}{suf}/basic", headers=H, timeout=15).json() or {}).get("stockName") or ""
                    except Exception: pass
                    d = _desc_trim(ov)
                    cache[key] = (kn + " · " + d) if kn and kn.upper() != h["tk"].upper() else d
                    new += 1; break
                except Exception: pass
                time.sleep(0.15)
        if cache.get(key): h["desc"] = cache[key]
    try: json.dump(cache, open(path, "w"), ensure_ascii=False, indent=0)
    except Exception as e: print("  desc.json 저장 실패:", e)
    print(f"  desc {market}: 히트 {len(hits)} 중 설명 {sum(1 for h in hits if h.get('desc'))} (신규 {new})")

def scan_market(univ, series, bench, mkt):
    """univ: {tk: {name, sector, mcap(억 or $M), ...}}, series: {tk: (dates,o,h,l,c,v)} (동일 길이 아님)
       bench: (dates, closes) 지수. 반환 {hits:[...], rs:{tk:rs}}"""
    # RS 점수 = 0.4*3m + 0.2*6m + 0.2*9m + 0.2*12m 수익률의 시장 내 백분위
    tks = [tk for tk in univ if tk in series and len(series[tk][0]) >= 130]
    def ret_n(c, n): return pct(c[-1], c[-1 - n]) if len(c) > n else None
    score = []
    for tk in tks:
        c = series[tk][4]
        r3, r6, r9, r12 = ret_n(c, 63), ret_n(c, 126), ret_n(c, 189), ret_n(c, 252)
        parts = [(0.4, r3), (0.2, r6), (0.2, r9), (0.2, r12)]
        avail = [(w, x) for w, x in parts if x is not None]
        score.append(sum(w * x for w, x in avail) / sum(w for w, _ in avail) if avail else None)
    rs = dict(zip(tks, rank_pct(score)))
    bench_c = dict(zip(bench[0], bench[1]))
    hits = []
    for tk in tks:
        d, o, h, l, c, v = series[tk]
        if len(c) < 60 or c[-1] <= 0 or v[-1] <= 0: continue
        ma50 = sma(c, 50); ma200 = sma(c, 200); vma50 = sma(v, 50)
        prev = c[-2]; chg = pct(c[-1], prev); gap = pct(o[-1], prev)
        vr = (v[-1] / vma50[-1]) if vma50[-1] else None
        rng = (h[-1] - l[-1]); pos = ((c[-1] - l[-1]) / rng) if rng > 0 else 1.0
        hi52 = max(h[-252:]) if len(h) >= 252 else max(h)
        prev_hi52 = max(h[-253:-1]) if len(h) >= 253 else max(h[:-1])
        tags = []
        # ① 거래량 터진 갭 상승
        if gap is not None and gap >= 3 and chg >= 5 and vr and vr >= 3 and pos >= 0.6:
            tags.append("gap_up")
        # ② 200일선 돌파
        if ma200[-1] and ma200[-2] and prev < ma200[-2] and c[-1] > ma200[-1] and chg >= 2 and vr and vr >= 1.5:
            tags.append("ma200_break")
        # ③ 52주 신고가 (거래량 동반)
        if c[-1] >= prev_hi52 and chg > 0 and vr and vr >= 1.2:
            tags.append("new_high")
        # ④ RS 선두주 거래량 급증 (RS≥90, 50일선 위, +3% 이상, 거래량 2배)
        if rs.get(tk) is not None and rs[tk] >= 90 and ma50[-1] and c[-1] > ma50[-1] and chg >= 3 and vr and vr >= 2:
            tags.append("rs_leader")
        # 주봉: 30주선 상향 돌파 (이번 주), 주봉 거래량 급증 상승
        wk = weekly_bars(d, o, h, l, c, v)
        wtags = []
        if len(wk) >= 32:
            wc = [b["c"] for b in wk]; wv = [b["v"] for b in wk]
            m30 = sma(wc, 30); v10 = sma(wv, 10)
            if m30[-1] and m30[-2] and wk[-2]["c"] < m30[-2] and wc[-1] > m30[-1] and v10[-2] and wv[-1] >= 1.5 * v10[-2]:
                wtags.append("w_ma30_break")
            wchg = pct(wc[-1], wc[-2])
            if wchg is not None and wchg >= 8 and v10[-2] and wv[-1] >= 2.5 * v10[-2] and (rs.get(tk) or 0) >= 60 and (wk[-1]["h"] - wk[-1]["l"]) > 0 and (wc[-1] - wk[-1]["l"]) / (wk[-1]["h"] - wk[-1]["l"]) >= 0.6:
                wtags.append("w_vol_surge")
        if not tags and not wtags: continue
        u = univ[tk]
        n = 300
        # RS 라인용 지수 (같은 날짜 정렬)
        bseries = [bench_c.get(x) for x in d[-n:]]
        hits.append({
            "tk": tk, "name": u.get("name"), "sector": u.get("sector"), "industry": u.get("industry"), "mkt": mkt, "mkt_sub": u.get("mkt"),
            "mcap": u.get("mcap"), "tags": tags, "wtags": wtags, "rs": rs.get(tk),
            "price": r(c[-1], 4), "chg": r(chg), "gap": r(gap), "vol_ratio": r(vr, 1), "close_pos": r(pos, 2),
            "off_hi52": r(pct(c[-1], hi52)), "prev_close": r(prev, 4),
            "above_ma200": bool(ma200[-1] and c[-1] > ma200[-1]), "above_ma50": bool(ma50[-1] and c[-1] > ma50[-1]),
            "d": d[-n:], "o": [r(x, 4) for x in o[-n:]], "h": [r(x, 4) for x in h[-n:]], "l": [r(x, 4) for x in l[-n:]],
            "c": [r(x, 4) for x in c[-n:]], "v": [int(x) for x in v[-n:]], "bench": [r(x, 4) if x else None for x in bseries],
        })
    order = {"gap_up": 0, "new_high": 1, "ma200_break": 2, "rs_leader": 3}
    hits.sort(key=lambda x: (min([order[t] for t in x["tags"]] + [9]), -(x["rs"] or 0), -(x["chg"] or 0)))
    return hits, rs

# ───────────────────────── 한국 ─────────────────────────
KR_GROUPS = {
    "반도체": ["반도체와반도체장비"],
    "IT하드웨어·전자부품": ["전자장비와기기", "디스플레이장비및부품", "디스플레이패널", "핸드셋", "통신장비", "컴퓨터와주변기기", "전자제품", "사무용전자제품"],
    "2차전지·전기장비": ["전기제품", "전기장비"],
    "자동차": ["자동차", "자동차부품"],
    "조선·해운": ["조선", "해운사"],
    "방산·우주": ["우주항공과국방"],
    "기계·산업재": ["기계", "건축제품", "상업서비스와공급품", "복합기업", "무역회사와판매업체", "에너지장비및서비스"],
    "운송": ["항공사", "항공화물운송과물류", "도로와철도운송", "운송인프라"],
    "건설·건자재": ["건설", "건축자재"],
    "화학·소재": ["화학", "포장재", "종이와목재"],
    "철강·비철금속": ["철강", "비철금속"],
    "에너지·유틸리티": ["석유와가스", "가스유틸리티", "전기유틸리티", "복합유틸리티"],
    "바이오·헬스케어": ["제약", "생물공학", "건강관리장비와용품", "생명과학도구및서비스", "건강관리업체및서비스", "건강관리기술"],
    "인터넷·소프트웨어": ["소프트웨어", "IT서비스", "양방향미디어와서비스"],
    "게임": ["게임엔터테인먼트"],
    "미디어·엔터": ["방송과엔터테인먼트", "광고", "출판"],
    "화장품·의류·생활용품": ["화장품", "섬유,의류,신발,호화품", "가정용품", "가정용기기와용품", "가구", "레저용장비와제품", "문구류"],
    "음식료·유통": ["식품", "음료", "담배", "백화점과일반상점", "판매업체", "식품과기본식료품소매", "인터넷과카탈로그소매", "전문소매"],
    "레저·교육·서비스": ["호텔,레스토랑,레저", "교육서비스", "다각화된소비자서비스"],
    "금융": ["증권", "은행", "손해보험", "생명보험", "기타금융", "카드", "창업투자", "부동산"],
    "통신": ["무선통신서비스", "다각화된통신서비스"],
}
ETF_PAT = re.compile(r"(KODEX|TIGER|KBSTAR|RISE|ACE|SOL|PLUS|HANARO|KOSEF|ARIRANG|TIMEFOLIO|TREX|WOORI|KIWOOM|마이티|히어로즈|스팩|ETN|레버리지|인버스|ETF|BNK|DAISHIN|KCGI|VITA|UNICORN|에셋플러스|파워|KINDEX|KoAct|TRUSTON|RISE|1Q)", re.I)

def naver_json(url):
    for a in range(3):
        try:
            rq = requests.get(url, headers=H, timeout=20)
            if rq.status_code == 200 and rq.text.strip(): return rq.json()
        except Exception: pass
        time.sleep(1.5)
    return None

def kr_universe():
    groups = []
    for p in range(1, 6):
        j = naver_json(f"https://m.stock.naver.com/api/stocks/industry?page={p}&pageSize=40")
        if not j: break
        groups += j["groups"]
        if len(j["groups"]) < 40: break
    univ = {}
    def one(g):
        out = []
        for p in range(1, 30):
            j = naver_json(f"https://m.stock.naver.com/api/stocks/industry/{g['no']}?page={p}&pageSize=100")
            if not j or not j.get("stocks"): break
            for s in j["stocks"]:
                if s.get("stockEndType") != "stock": continue
                nm = s["stockName"]
                if ETF_PAT.search(nm) and g["name"] == "기타": continue
                try: mcap = float(str(s.get("marketValue", "0")).replace(",", "") or 0)
                except Exception: mcap = 0
                out.append((s["itemCode"], {"name": nm, "industry": g["name"], "mkt": "KOSPI" if s.get("sosok") == "0" else "KOSDAQ", "mcap": mcap}))
            if len(j["stocks"]) < 100: break
        return out
    with ThreadPoolExecutor(8) as ex:
        for res in ex.map(one, groups):
            for tk, u in res: univ[tk] = u
    g2sec = {ind: grp for grp, inds in KR_GROUPS.items() for ind in inds}
    for tk, u in univ.items(): u["sector"] = g2sec.get(u["industry"])
    return univ

def naver_daily(code, count=760):
    for a in range(3):
        try:
            rq = requests.get(f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={count}&requestType=0", headers=H, timeout=20)
            items = re.findall(r'<item data="([^"]+)"', rq.text)
            if items:
                d, o, h, l, c, v = [], [], [], [], [], []
                for it in items:
                    p = it.split("|")
                    if len(p) < 6 or not p[4] or float(p[4]) <= 0: continue
                    d.append(f"{p[0][:4]}-{p[0][4:6]}-{p[0][6:]}"); o.append(float(p[1])); h.append(float(p[2])); l.append(float(p[3])); c.append(float(p[4])); v.append(float(p[5]))
                return (d, o, h, l, c, v)
        except Exception: pass
        time.sleep(1)
    return None

def build_kr():
    print("KR universe …"); univ = kr_universe(); print(f"  {len(univ)} stocks")
    # 다운로드 대상: 시총 300억 이상 (업종 지수용) — 스캔은 1,000억 이상 + 거래대금 조건
    dl = [tk for tk, u in univ.items() if u["mcap"] >= 300]
    print(f"  download {len(dl)} daily series …")
    series = {}
    with ThreadPoolExecutor(12) as ex:
        for tk, s in zip(dl, ex.map(naver_daily, dl)):
            if s and len(s[0]) >= 60: series[tk] = s
    kospi = naver_daily("KOSPI", 760); kosdaq = naver_daily("KOSDAQ", 760)
    print(f"  got {len(series)} series; KOSPI last {kospi[0][-1]}")
    # 마지막 거래일 기준 정렬: 지수 날짜축에 맞춤
    axis = kospi[0]; aset = set(axis)
    if series and TODAY not in axis and max(s[0][-1] for s in series.values()) != axis[-1]:
        print("  ⚠ 지수와 종목 마지막 날짜 불일치")
    # 종목별 와인스타인 단계 (시총 300억↑ 전체) → 분포 시계열
    stk_map, stk_cur = stock_stages(series)
    kr_dist = stage_dist(stk_map, kospi[0]); kr_dist["n"] = kr_dist["dist"][-1][4] if kr_dist["dist"] else 0
    print(f"  stages: {len(stk_cur)} stocks judged")
    # 업종 지수 (시총가중, 지수 날짜축 위에서 가격상대 합성)
    cards = []
    bench_c = kospi[4]
    for grp in KR_GROUPS:
        members = [tk for tk, u in univ.items() if u["sector"] == grp and tk in series]
        if len(members) < 3: continue
        tot = sum(univ[tk]["mcap"] for tk in members)
        idx = [0.0] * len(axis); cover = [0.0] * len(axis)
        for tk in members:
            d, o, h, l, c, v = series[tk]; m = dict(zip(d, c)); base = None
            w = univ[tk]["mcap"] / tot
            lastp = None
            for i, day in enumerate(axis):
                p = m.get(day, lastp)
                if p is None: continue
                lastp = p
                if base is None: base = p
                idx[i] += w * (p / base); cover[i] += w
        closes = [idx[i] / cover[i] * 100 if cover[i] > 0.5 else None for i in range(len(axis))]
        # 앞쪽 None 제거
        k = next((i for i, x in enumerate(closes) if x is not None), 0)
        cd, cc, bc = axis[k:], closes[k:], bench_c[k:]
        card = group_card(grp, f"{len(members)}종목 · 시총가중", cd, cc, bc, n_members=len(members))
        if card:
            # 구성종목 명세 (카드 제목 클릭 → 목록): 시총 내림차순, 비중·등락·1/3개월 수익률
            mem = []
            for tk in members:
                c = series[tk][4]; u = univ[tk]
                mem.append({"code": tk, "name": u["name"], "ind": u.get("industry"), "mkt": u.get("mkt"), "stage": stk_cur.get(tk),
                            "mcap": round(u["mcap"]), "w": round(u["mcap"] / tot * 100, 2),
                            "chg": round(pct(c[-1], c[-2]), 2) if len(c) > 1 else None,
                            "r1m": round(pct(c[-1], c[-22]), 1) if len(c) > 22 else None,
                            "r3m": round(pct(c[-1], c[-64]), 1) if len(c) > 64 else None})
            mem.sort(key=lambda x: -x["mcap"])
            card["members"] = mem
            js = [m["stage"] for m in mem if m.get("stage")]
            card["mem_stage"] = {f"s{k}": round(sum(1 for x in js if x == k) / len(js) * 100) for k in (1, 2, 3, 4)} if js else None
            inds = {}
            for m in mem: inds[m["ind"]] = inds.get(m["ind"], 0) + 1
            card["industries"] = sorted(inds.items(), key=lambda x: -x[1])
            cards.append(card)
    cards.sort(key=lambda x: -(x["rel_3m"] if x["rel_3m"] is not None else -999))
    for nm, s in (("코스피", kospi), ("코스닥", kosdaq)):
        card = group_card(nm, "지수", s[0], s[4], None)
        if card: cards.insert(0 if nm == "코스닥" else 0, card)
    cards = [c for c in cards if c["name"] == "코스피"] + [c for c in cards if c["name"] == "코스닥"] + [c for c in cards if c["name"] not in ("코스피", "코스닥")]
    for c in cards: c["_date"] = kospi[0][-1]
    mark_flips(os.path.join(DATA, "groups_kr.json"), cards)
    for c in cards: c.pop("_date", None)
    kr_sum = stage_summary([c for c in cards if c["name"] in ("코스피", "코스닥")], [c for c in cards if c["name"] not in ("코스피", "코스닥")], kr_dist, "업종", "종목(시총 300억↑)")
    json.dump({"date": kospi[0][-1], "generated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"), "bench": "코스피", "cards": cards,
               "stage_dist": kr_dist, "stage_summary": kr_sum},
              open(os.path.join(DATA, "groups_kr.json"), "w"), ensure_ascii=False)
    try:  # 대시보드 머리줄용 작은 파일 (지수 종가·등락률)
        q = {"date": kospi[0][-1]}
        for key, nm in (("kospi", "코스피"), ("kosdaq", "코스닥")):
            c_ = next((c for c in cards if c["name"] == nm), None)
            if c_: q[key] = {"last": c_.get("last"), "chg": c_.get("chg")}
        json.dump(q, open(os.path.join(DATA, "quotes_kr.json"), "w"))
    except Exception as e: print("  quotes_kr 실패:", e)
    print(f"  groups_kr: {len(cards)} cards")
    # 스캔: 시총 1,000억 이상 & 당일 거래대금 10억 이상
    scan_univ = {tk: u for tk, u in univ.items() if u["mcap"] >= 1000 and tk in series and series[tk][4][-1] * series[tk][5][-1] >= 1e9}
    hits, rs = scan_market(scan_univ, series, (kospi[0], kospi[4]), "KR")
    desc_fill(hits, "KR")
    out = {"date": kospi[0][-1], "generated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"), "market": "KR",
           "universe": len(scan_univ), "bench": "코스피", "hits": hits}
    json.dump(out, open(os.path.join(DATA, "scan_kr.json"), "w"), ensure_ascii=False)
    json.dump(out, open(os.path.join(DATA, "scan", f"{kospi[0][-1]}_kr.json"), "w"), ensure_ascii=False)
    print(f"  scan_kr: universe {len(scan_univ)} → hits {len(hits)}")
    return {"kr_date": kospi[0][-1], "kr_universe": len(scan_univ), "kr_hits": len(hits)}

# ───────────────────────── 미국 ─────────────────────────
US_ETFS = [  # (이름, 티커, 그룹)
    ("S&P 500", "SPY", "지수"), ("나스닥100", "QQQ", "지수"), ("러셀2000", "IWM", "지수"), ("S&P 500 동일가중", "RSP", "지수"),
    ("소프트웨어", "IGV", "섹터"), ("혁신성장(ARKK)", "ARKK", "섹터"), ("에너지", "XLE", "섹터"), ("석유·가스 개발", "XOP", "섹터"),
    ("헬스케어", "XLV", "섹터"), ("금광", "GDX", "섹터"), ("기술", "XLK", "섹터"), ("반도체", "SMH", "섹터"),
    ("바이오", "XBI", "섹터"), ("경기소비재", "XLY", "섹터"), ("필수소비재", "XLP", "섹터"), ("소재", "XLB", "섹터"),
    ("금융", "XLF", "섹터"), ("커뮤니케이션", "XLC", "섹터"), ("소매", "XRT", "섹터"), ("운송", "IYT", "섹터"),
    ("산업재", "XLI", "섹터"), ("유틸리티", "XLU", "섹터"), ("리츠", "XLRE", "섹터"), ("주택건설", "ITB", "섹터"),
    ("지역은행", "KRE", "섹터"), ("사이버보안", "BUG", "섹터"), ("우라늄", "URA", "섹터"), ("클린에너지", "ICLN", "섹터"),
    ("방산", "ITA", "섹터"), ("중국 인터넷", "KWEB", "해외"), ("일본", "EWJ", "해외"), ("한국", "EWY", "해외"),
    ("신흥국", "EEM", "해외"), ("유럽", "VGK", "해외"), ("인도", "INDA", "해외"), ("대만", "EWT", "해외"),
]
MACRO = [  # (이름, 심볼, 설명)
    ("WTI 원유", "CL=F", "달러/배럴"), ("브렌트유", "BZ=F", "달러/배럴"), ("천연가스", "NG=F", "달러/MMBtu"), ("금", "GC=F", "달러/온스"),
    ("은", "SI=F", "달러/온스"), ("구리", "HG=F", "달러/파운드"), ("알루미늄", "ALI=F", "달러/톤"), ("옥수수", "ZC=F", "센트/부셸"),
    ("달러 인덱스", "DX-Y.NYB", "DXY"), ("원/달러", "KRW=X", "원"), ("엔/달러", "JPY=X", "엔"), ("유로/달러", "EURUSD=X", "달러"),
    ("위안/달러", "CNY=X", "위안"), ("미 10년물 금리", "^TNX", "%"), ("미 2년물 금리", "2YY=F", "%"), ("미 30년물 금리", "^TYX", "%"),
    ("장기국채 ETF", "TLT", "달러"), ("하이일드", "HYG", "달러"), ("투자등급 회사채", "LQD", "달러"), ("VIX", "^VIX", "pt"),
    ("비트코인", "BTC-USD", "달러"), ("이더리움", "ETH-USD", "달러"), ("상품지수", "DBC", "달러"), ("신흥국 채권", "EMB", "달러"),
]

def us_universe():
    import pandas as pd
    univ = {}
    for u, src in [("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", "S&P500"),
                   ("https://en.wikipedia.org/wiki/List_of_S%26P_400_companies", "S&P400"),
                   ("https://en.wikipedia.org/wiki/List_of_S%26P_600_companies", "S&P600")]:
        try:
            rq = requests.get(u, headers=H, timeout=30)
            tables = pd.read_html(io.StringIO(rq.text))
            df = [t for t in tables if "Symbol" in t.columns][0]
            for _, row in df.iterrows():
                tk = str(row["Symbol"]).strip().replace(".", "-")
                if not tk or tk == "nan": continue
                univ[tk] = {"name": str(row.get("Security", "")), "sector": str(row.get("GICS Sector", "")), "industry": str(row.get("GICS Sub-Industry", "")), "mkt": src}
        except Exception as e:
            print(f"  ⚠ {src} 목록 실패: {e}")
    return univ

def yf_download(tickers, period="3y"):
    import yfinance as yf
    out = {}
    for i in range(0, len(tickers), 150):
        chunk = tickers[i:i + 150]
        for a in range(2):
            try:
                df = yf.download(chunk, period=period, interval="1d", group_by="ticker", threads=True, progress=False, auto_adjust=False)
                break
            except Exception as e:
                print(f"  ⚠ yf chunk {i} 재시도: {e}"); time.sleep(5); df = None
        if df is None or df.empty: continue
        for tk in chunk:
            try:
                sub = df[tk] if len(chunk) > 1 else df
                sub = sub.dropna(subset=["Close"])
                if sub.empty: continue
                d = [x.strftime("%Y-%m-%d") for x in sub.index]
                out[tk] = (d, sub["Open"].tolist(), sub["High"].tolist(), sub["Low"].tolist(), sub["Close"].tolist(), sub["Volume"].fillna(0).tolist())
            except Exception: pass
    # 누락 종목 재시도(야후 간헐적 빈 응답 보정) — 작은 청크로 2회
    missing = [t for t in tickers if t not in out]
    for attempt in range(2):
        if len(missing) < 5: break
        print(f"  ↻ 누락 {len(missing)}개 재시도 {attempt+1}"); time.sleep(8)
        for i in range(0, len(missing), 40):
            chunk = missing[i:i + 40]
            try:
                df = yf.download(chunk, period=period, interval="1d", group_by="ticker", threads=True, progress=False, auto_adjust=False)
            except Exception: continue
            if df is None or df.empty: continue
            for tk in chunk:
                try:
                    sub = df[tk] if len(chunk) > 1 else df
                    sub = sub.dropna(subset=["Close"])
                    if sub.empty: continue
                    d = [x.strftime("%Y-%m-%d") for x in sub.index]
                    out[tk] = (d, sub["Open"].tolist(), sub["High"].tolist(), sub["Low"].tolist(), sub["Close"].tolist(), sub["Volume"].fillna(0).tolist())
                except Exception: pass
        missing = [t for t in tickers if t not in out]
    return out

def build_us():
    print("US universe …"); univ = us_universe(); print(f"  {len(univ)} stocks")
    syms = sorted(set(list(univ.keys()) + [t for _, t, _ in US_ETFS] + [s for _, s, _ in MACRO] + ["^IXIC", "^GSPC"]))
    print(f"  download {len(syms)} …"); series = yf_download(syms); print(f"  got {len(series)}")
    # 시총: 스캔 히트 종목만 info 조회(느림) 대신 S&P 편입 자체로 규모 담보 — mcap 은 비움
    spy = series.get("SPY")
    cards = []
    for nm, tk, grp in US_ETFS:
        if tk not in series: continue
        d, o, h, l, c, v = series[tk]
        bench = None
        if spy and grp != "지수":
            m = dict(zip(spy[0], spy[4])); bench = [m.get(x) for x in d]
            if any(x is None for x in bench): bench = None
        card = group_card(nm, f"{tk} · {grp}", d, c, bench, note=tk)
        if card: card["grp"] = grp; cards.append(card)
    idx_cards = [c for c in cards if c["grp"] == "지수"]
    rest = sorted([c for c in cards if c["grp"] != "지수"], key=lambda x: -(x["rel_3m"] if x["rel_3m"] is not None else -999))
    for c in cards: c["_date"] = spy[0][-1] if spy else TODAY
    mark_flips(os.path.join(DATA, "groups_us.json"), idx_cards + rest)
    for c in cards: c.pop("_date", None)
    stk_map, stk_cur = stock_stages({tk: s_ for tk, s_ in series.items() if tk in univ})
    us_dist = stage_dist(stk_map, spy[0]) if spy else None
    if us_dist: us_dist["n"] = us_dist["dist"][-1][4] if us_dist["dist"] else 0
    print(f"  stages: {len(stk_cur)} stocks judged")
    us_sum = stage_summary(idx_cards, rest, us_dist, "섹터 ETF", "종목(S&P 1500)")
    json.dump({"date": spy[0][-1] if spy else TODAY, "generated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"), "bench": "SPY", "cards": idx_cards + rest,
               "stage_dist": us_dist, "stage_summary": us_sum},
              open(os.path.join(DATA, "groups_us.json"), "w"), ensure_ascii=False)
    mcards = []
    for nm, sym, unit in MACRO:
        if sym not in series: continue
        d, o, h, l, c, v = series[sym]
        card = group_card(nm, f"{sym} · {unit}", d, c, None, note=sym)
        if card: mcards.append(card)
    for c in mcards: c["_date"] = spy[0][-1] if spy else TODAY
    mark_flips(os.path.join(DATA, "groups_macro.json"), mcards)
    for c in mcards: c.pop("_date", None)
    json.dump({"date": spy[0][-1] if spy else TODAY, "generated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"), "cards": mcards},
              open(os.path.join(DATA, "groups_macro.json"), "w"), ensure_ascii=False)
    try:  # 대시보드 머리줄용 작은 파일 (나스닥·S&P500 지수, 원/달러)
        q = {"date": spy[0][-1] if spy else TODAY}
        for key, sym in (("nasdaq", "^IXIC"), ("sp500", "^GSPC"), ("usdkrw", "KRW=X")):
            if sym in series and len(series[sym][4]) > 1:
                cc = series[sym][4]; q[key] = {"last": round(cc[-1], 2), "chg": round((cc[-1] / cc[-2] - 1) * 100, 2)}
        json.dump(q, open(os.path.join(DATA, "quotes_us.json"), "w"))
    except Exception as e: print("  quotes_us 실패:", e)
    print(f"  groups_us {len(cards)} · macro {len(mcards)}")
    scan_univ = {tk: u for tk, u in univ.items() if tk in series and series[tk][4][-1] * series[tk][5][-1] >= 5e6}  # 거래대금 $5M+
    hits, rs = scan_market(scan_univ, series, (spy[0], spy[4]), "US")
    # 히트 종목 보강: 실적일·뉴스 (yfinance, 히트만)
    try:
        import yfinance as yf
        for hdl in hits[:60]:
            try:
                t = yf.Ticker(hdl["tk"])
                cal = t.calendar or {}
                ed = cal.get("Earnings Date")
                if ed:
                    ed = ed[0] if isinstance(ed, (list, tuple)) else ed
                    hdl["earnings"] = str(ed)[:10]
                news = t.news or []
                if news:
                    n0 = news[0].get("content", news[0]); hdl["news"] = {"title": n0.get("title"), "url": (n0.get("canonicalUrl") or {}).get("url") or n0.get("link"), "date": str(n0.get("pubDate") or n0.get("providerPublishTime"))[:10]}
                fi = t.fast_info
                mc = fi.get("marketCap") if hasattr(fi, "get") else None
                if mc: hdl["mcap"] = round(mc / 1e6)
            except Exception: pass
    except Exception as e:
        print("  ⚠ 보강 실패:", e)
    desc_fill(hits, "US")
    out = {"date": spy[0][-1] if spy else TODAY, "generated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"), "market": "US",
           "universe": len(scan_univ), "bench": "SPY", "hits": hits}
    json.dump(out, open(os.path.join(DATA, "scan_us.json"), "w"), ensure_ascii=False)
    json.dump(out, open(os.path.join(DATA, "scan", f"{out['date']}_us.json"), "w"), ensure_ascii=False)
    print(f"  scan_us: universe {len(scan_univ)} → hits {len(hits)}")
    return {"us_date": out["date"], "us_universe": len(scan_univ), "us_hits": len(hits)}

def mark_flips(path, cards):
    """이전 산출물과 비교해 일·주·월 뱃지가 바뀐 카드에 *_flip 표시 (같은 날짜 재실행이면 이전의 flip 유지)"""
    try: prev = json.load(open(path))
    except Exception: return cards
    pm = {c["name"]: c for c in prev.get("cards", [])}
    same_day = prev.get("date") == (cards and cards[0].get("_date"))
    for c in cards:
        ws = c.get("w_stage") or []
        c["stage_prev"] = ws[-2] if len(ws) >= 2 else None
        c["stage_flip"] = bool(c.get("stage") and c["stage_prev"] and c["stage_prev"] != c["stage"])
        p = pm.get(c["name"])
        for k in ("d", "w", "m"):
            if same_day: c[k + "_flip"] = bool(p and p.get(k + "_flip"))
            else: c[k + "_flip"] = bool(p and p.get(k + "_above") is not None and p.get(k + "_above") != c.get(k + "_above"))
    return cards

def prune_history(days=90):
    cut = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    sd = os.path.join(DATA, "scan")
    for f in os.listdir(sd):
        if f[:10] < cut: os.remove(os.path.join(sd, f))
    files = sorted(os.listdir(sd))
    json.dump({"files": files}, open(os.path.join(sd, "index.json"), "w"))

TAG_KO = {"gap_up": "거래량 갭상승", "new_high": "52주 신고가", "ma200_break": "200일선 돌파", "rs_leader": "RS 선두주",
          "w_ma30_break": "30주선 돌파", "w_vol_surge": "주봉 거래량 급증"}

def _load(p):
    try: return json.load(open(os.path.join(DATA, p)))
    except Exception: return None

def _group_lines(d, bench_name, kind):
    """업종/섹터 카드 → 사실 기반 문장 (토큰 0). 추세 폭·상대수익률 상하위·오늘 바뀐 뱃지"""
    if not d or not d.get("cards"): return []
    cards = [c for c in d["cards"] if c.get("rel_3m") is not None]
    idx = [c for c in d["cards"] if c.get("rel_3m") is None]
    L = []
    for c in idx:
        L.append(f"{c['name']} {c['chg']:+.1f}% · 1개월 {c['ret_1m']:+.0f}% · 52주 고점 대비 {c['off_hi52']:+.0f}% · "
                 f"{'50일선 위' if c.get('d_above') else '50일선 아래'}/{'30주선 위' if c.get('w_above') else '30주선 아래'}/{'10개월선 위' if c.get('m_above') else '10개월선 아래'}")
    if d.get("stage_summary"): L.append("와인스타인 4단계: " + d["stage_summary"])
    n = len(cards)
    if n:
        w = sum(1 for c in cards if c.get("w_above")); dd = sum(1 for c in cards if c.get("d_above")); m = sum(1 for c in cards if c.get("m_above"))
        L.append(f"추세 폭: {n}개 {kind} 중 30주선 위 {w}개({w/n*100:.0f}%) · 50일선 위 {dd}개 · 10개월선 위 {m}개"
                 + (" — 장기 추세는 살아 있는데 중기가 꺾인 조정 국면" if m > n * 0.6 and w < n * 0.4 else
                    " — 전 구간 약세, 반등은 30주선 회복 업종부터 확인" if w < n * 0.3 and m < n * 0.5 else
                    " — 중·장기 모두 우위, 상승 추세 폭이 넓음" if w > n * 0.6 and m > n * 0.6 else ""))
        top = cards[:3]; bot = cards[-3:]
        L.append(f"3개월 상대수익({bench_name} 대비) 상위: " + " · ".join(f"{c['name']} {c['rel_3m']:+.0f}%p" for c in top)
                 + " / 하위: " + " · ".join(f"{c['name']} {c['rel_3m']:+.0f}%p" for c in bot))
        flips = [c for c in cards if c.get("d_flip") or c.get("w_flip") or c.get("m_flip")]
        if flips:
            L.append("오늘 뱃지가 바뀐 " + kind + ": " + " · ".join(
                f"{c['name']}(" + ",".join(f"{k}{'▲' if c.get(a) else '▼'}" for k, a, f in (("일", "d_above", "d_flip"), ("주", "w_above", "w_flip"), ("월", "m_above", "m_flip")) if c.get(f)) + ")" for c in flips))
        hot = [c for c in cards if c.get("w_above") and c.get("m_above") and c["rel_3m"] > 0]
        if hot: L.append("주·월 추세 위 + 상대강세(주도 후보): " + " · ".join(c["name"] for c in hot[:6]))
        turn = [c for c in cards if c.get("d_above") and not c.get("w_above")]
        if turn: L.append("50일선은 회복했지만 30주선 아래(반등 초기 — 30주선 돌파 확인 필요): " + " · ".join(c["name"] for c in turn[:6]))
    return L

def _macro_lines(d):
    if not d or not d.get("cards"): return []
    by = {c.get("note"): c for c in d["cards"]}
    L = []
    mv = sorted(d["cards"], key=lambda c: -abs(c.get("chg") or 0))[:4]
    L.append("당일 변동 큰 순: " + " · ".join(f"{c['name']} {c['chg']:+.1f}%" for c in mv))
    mv1 = sorted(d["cards"], key=lambda c: -(c.get("ret_1m") or 0))
    L.append("1개월 상위: " + " · ".join(f"{c['name']} {c['ret_1m']:+.0f}%" for c in mv1[:3]) + " / 하위: " + " · ".join(f"{c['name']} {c['ret_1m']:+.0f}%" for c in mv1[-3:]))
    def st(k): c = by.get(k); return None if not c else f"{c['name']} {'▲' if c.get('w_above') else '▼'}30주선"
    reg = [x for x in (st("DX-Y.NYB"), st("^TNX"), st("CL=F"), st("HG=F"), st("GC=F"), st("^VIX"), st("KRW=X")) if x]
    if reg: L.append("추세 위치: " + " · ".join(reg))
    dx, tnx, hg, gc = by.get("DX-Y.NYB"), by.get("^TNX"), by.get("HG=F"), by.get("GC=F")
    hints = []
    if dx and hg and dx.get("ret_1m") is not None and hg.get("ret_1m") is not None:
        if dx["ret_1m"] < 0 and hg["ret_1m"] > 0: hints.append("달러 약세 + 구리 강세 조합은 경기민감·신흥국 위험선호에 유리한 국면")
        if dx["ret_1m"] > 0 and hg["ret_1m"] < 0: hints.append("달러 강세 + 구리 약세 조합은 경기 둔화·위험회피 신호")
    if gc and tnx and gc.get("ret_1m") is not None and tnx.get("ret_1m") is not None and gc["ret_1m"] > 0 and tnx["ret_1m"] < 0:
        hints.append("금 상승 + 금리 하락은 실질금리 하락 베팅 — 성장주·귀금속에 우호적")
    L += hints
    return L

def _scan_lines(cur, mkt):
    if not cur or not cur.get("hits"): return ["오늘 조건에 걸린 종목이 없습니다"]
    hits = cur["hits"]; L = []
    cnt = {}
    for h in hits:
        for t in (h.get("tags") or []) + (h.get("wtags") or []): cnt[t] = cnt.get(t, 0) + 1
    L.append(f"포착 {len(hits)}건 (유니버스 {cur.get('universe')}): " + " · ".join(f"{TAG_KO.get(k, k)} {v}" for k, v in sorted(cnt.items(), key=lambda x: -x[1])))
    sec = {}
    for h in hits: sec[h.get("sector") or "기타"] = sec.get(h.get("sector") or "기타", 0) + 1
    top = sorted(sec.items(), key=lambda x: -x[1])[:4]
    if top and top[0][1] >= 2: L.append("섹터 쏠림: " + " · ".join(f"{k} {v}건" for k, v in top) + (" — 한 섹터에 포착이 몰리면 개별 재료가 아니라 섹터 수급일 가능성" if top[0][1] >= 3 else ""))
    multi = [h for h in hits if len(h.get("tags") or []) + len(h.get("wtags") or []) >= 3]
    if multi: L.append("복수 조건 동시 충족(강한 신호): " + " · ".join(f"{h['name']}({len((h.get('tags') or [])) + len((h.get('wtags') or []))}개, RS {h.get('rs')})" for h in multi[:6]))
    # 최근 5회 스캔 반복 등장
    idx = _load("scan/index.json") or {}
    files = sorted([f for f in idx.get("files", []) if f.endswith(f"_{mkt}.json")])[-6:-1]
    seen = {}
    for f in files:
        d = _load("scan/" + f)
        for h in (d or {}).get("hits", []): seen[h["name"]] = seen.get(h["name"], 0) + 1
    rep = [(h["name"], seen[h["name"]]) for h in hits if seen.get(h["name"], 0) >= 1]
    if rep: L.append("최근 5회 스캔에도 등장(지속 신호): " + " · ".join(f"{n}({c + 1}회)" for n, c in sorted(rep, key=lambda x: -x[1])[:8]))
    lead = sorted([h for h in hits if (h.get("rs") or 0) >= 90 and h.get("above_ma200")], key=lambda h: -(h.get("rs") or 0))[:6]
    if lead: L.append("RS 90↑ + 200일선 위(주도주 후보): " + " · ".join(f"{h['name']} RS{h['rs']}" for h in lead))
    far = [h for h in hits if (h.get("off_hi52") or 0) <= -30]
    if far: L.append("52주 고점 대비 −30% 이하에서 포착(바닥 반등형, 추세 확인 필요): " + " · ".join(h["name"] for h in far[:5]))
    return L

def build_etf():
    """ETF 카드(Chart 탭 ETF 하위 탭)용 일일 가격 — ETF Monitor 의 종목 목록(etfs.json)을 그대로 쓰되 가격·이력만 매일 갱신.
       etfs.json 자체(주간 인사이트·스냅샷·자금흐름)는 etf-monitor 의 토요일 작업이 그대로 담당."""
    import requests
    src = requests.get("https://raw.githubusercontent.com/whysosary-dot/etf-monitor/main/etfs.json", timeout=60).json()
    etfs = src.get("etfs") or []
    syms = [e["ticker"] for e in etfs if e.get("ticker")]
    print(f"ETF daily: {len(syms)} tickers …")
    series = yf_download(syms, period="3y")
    out = []
    for e in etfs:
        tk = e.get("ticker"); s_ = series.get(tk)
        if not s_ or len(s_[0]) < 40:
            # 야후 누락 시 ETF Monitor 주간값 유지
            out.append({k: e.get(k) for k in ("name", "ticker", "category", "sector", "naver_code", "naver_path", "price_native", "price_change_pct", "price_history_3y", "price_history_3m", "priced_at")}); continue
        d, o, h, l, c, v = s_
        # 주봉 종가(ISO 주 마지막 거래일) — etfs.json 의 price_history_3y 와 같은 규약(주 1개, 최근 ~157개)
        wk = {}
        for day, px in zip(d, c):
            y, w, _ = datetime.date.fromisoformat(day).isocalendar(); wk[(y, w)] = px
        w_close = [round(x, 4) for x in list(wk.values())[-157:]]
        out.append({"name": e.get("name"), "ticker": tk, "category": e.get("category"), "sector": e.get("sector"), "naver_code": e.get("naver_code"), "naver_path": e.get("naver_path"),
                    "price_native": round(c[-1], 4), "price_change_pct": round(pct(c[-1], c[-2]), 2) if len(c) > 1 else None,
                    "price_history_3y": w_close, "price_history_3m": [round(x, 4) for x in c[-65:]], "priced_at": d[-1]})
    got = sum(1 for e in out if e.get("priced_at"))
    json.dump({"updated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"), "source": "etf-monitor/etfs.json 목록 + yfinance 일일 갱신", "n": len(out), "etfs": out},
              open(os.path.join(DATA, "etf_daily.json"), "w"), ensure_ascii=False)
    print(f"  etf_daily: {len(out)} etfs ({len(series)} fresh)")

def _etf_lines(d):
    """ETF 일일 데이터 → 일간·주간·월간·3개월 흐름 요약 (토큰 0)"""
    if not d or not d.get("etfs"): return []
    rows = []
    for e in d["etfs"]:
        c = e.get("price_history_3m") or []
        if len(c) < 23: continue
        last = c[-1]
        rows.append({"name": e.get("name"), "tk": e.get("ticker"), "sec": e.get("sector") or "기타", "cat": e.get("category") or "",
                     "d": e.get("price_change_pct"), "w": pct(last, c[-6]), "m": pct(last, c[-23]), "q": pct(last, c[0])})
    if not rows: return []
    L = []
    def breadth(k): v = [r[k] for r in rows if r[k] is not None]; return (sum(1 for x in v if x > 0) / len(v) * 100, sum(v) / len(v)) if v else (None, None)
    bd, bw, bm, bq = breadth("d"), breadth("w"), breadth("m"), breadth("q")
    L.append(f"흐름(상승 비중·평균): 일간 {bd[0]:.0f}%·{bd[1]:+.1f}% / 주간 {bw[0]:.0f}%·{bw[1]:+.1f}% / 월간 {bm[0]:.0f}%·{bm[1]:+.1f}% / 3개월 {bq[0]:.0f}%·{bq[1]:+.1f}%"
             + (" — 월간 약세 속 주간 반등 폭이 넓어짐(바닥 확인 시도)" if bm[0] < 40 and bw[0] > 55 else " — 일·주·월 모두 상승 우위(추세 장)" if min(bd[0], bw[0], bm[0]) > 55 else " — 전 기간 하락 우위(위험회피)" if max(bd[0], bw[0], bm[0]) < 45 else ""))
    for cat in ("한국 ETF", "섹터/테마", "국가/지역"):
        rs = [r for r in rows if r["cat"] == cat]
        if len(rs) >= 3:
            a = lambda k: sum(r[k] for r in rs if r[k] is not None) / max(1, sum(1 for r in rs if r[k] is not None))
            L.append(f"{cat} 평균: 일 {a('d'):+.1f}% · 주 {a('w'):+.1f}% · 월 {a('m'):+.1f}% · 3개월 {a('q'):+.1f}%")
    sec = {}
    for r in rows:
        if r["cat"] in ("크로스에셋", "심리 지표"): continue
        sec.setdefault(r["sec"], []).append(r)
    avg = {k: {kk: sum(r[kk] for r in v if r[kk] is not None) / max(1, sum(1 for r in v if r[kk] is not None)) for kk in ("d", "w", "m", "q")} for k, v in sec.items() if len(v) >= 1}
    for kk, lab in (("w", "주간"), ("m", "월간")):
        o = sorted(avg.items(), key=lambda x: -x[1][kk])
        L.append(f"{lab} 섹터 상위: " + " · ".join(f"{k} {v[kk]:+.1f}%" for k, v in o[:4]) + " / 하위: " + " · ".join(f"{k} {v[kk]:+.1f}%" for k, v in o[-3:]))
    cons = [k for k, v in avg.items() if v["w"] > 0 and v["m"] > 0 and v["q"] > 0]
    if cons: L.append("주·월·3개월 모두 상승(구조적 강세 섹터): " + " · ".join(cons[:8]))
    turn = [k for k, v in avg.items() if v["w"] > 2 and v["m"] < -5]
    if turn: L.append("월간 -5% 이하인데 주간 +2% 이상(반등 시도 섹터 — 추세 전환인지 확인 필요): " + " · ".join(turn[:8]))
    fade = [k for k, v in avg.items() if v["w"] < -2 and v["m"] > 5]
    if fade: L.append("월간 +5% 이상인데 주간 -2% 이하(꺾임 신호 섹터): " + " · ".join(fade[:8]))
    cx = {r["tk"]: r for r in rows if r["cat"] in ("크로스에셋", "심리 지표")}
    if cx: L.append("크로스에셋·심리: " + " · ".join(f"{r['name'][:18]} 일 {r['d']:+.1f}%/주 {r['w']:+.1f}%/월 {r['m']:+.1f}%" for r in list(cx.values())[:8]))
    top = sorted(rows, key=lambda r: -(r["w"] or -99))[:5]; bot = sorted(rows, key=lambda r: (r["w"] or 99))[:5]
    L.append("주간 개별 상위: " + " · ".join(f"{r['name'][:16]} {r['w']:+.1f}%" for r in top) + " / 하위: " + " · ".join(f"{r['name'][:16]} {r['w']:+.1f}%" for r in bot))
    return L

def build_sv_ohlc():
    """Stock Valuation 커버리지 종목의 일봉 OHLCV(최근 250봉) + 벤치마크 → invest-private sv/ohlc.json (비공개, SV 탭 일봉 캔들용).
       토큰은 환경변수 SV_PAT (GitHub Actions secret). 없으면 건너뜀."""
    import base64
    tok = os.environ.get("SV_PAT", "").strip()
    if not tok: print("  sv_ohlc: SV_PAT 없음 — 건너뜀"); return
    HH = {"Authorization": "token " + tok, "Accept": "application/vnd.github.raw", "User-Agent": "chart-build"}
    api = "https://api.github.com/repos/whysosary-dot/invest-private/contents/"
    st = requests.get(api + "sv/stocks.json?ref=main", headers=HH, timeout=60).json()
    stocks = [x for x in st.get("stocks", []) if x.get("ticker")]
    kr = [x["ticker"] for x in stocks if x["ticker"].endswith((".KS", ".KQ"))]
    other = [x["ticker"] for x in stocks if not x["ticker"].endswith((".KS", ".KQ"))]
    print(f"  sv_ohlc: KR {len(kr)} · 기타 {len(other)}")
    N = 250
    out = {}
    with ThreadPoolExecutor(8) as ex:
        for tk, s_ in zip(kr, ex.map(lambda t: naver_daily(t.split(".")[0], N + 10), kr)):
            if s_ and len(s_[0]) >= 30: out[tk] = s_
    if other:
        yd = yf_download(other, period="1y")
        for tk, s_ in yd.items():
            if s_ and len(s_[0]) >= 30: out[tk] = s_
    bench = {}
    k = naver_daily("KOSPI", N + 10); bench["KR"] = {"d": k[0][-N:], "c": [round(x, 2) for x in k[4][-N:]]} if k else None
    spy = yf_download(["SPY"], period="1y").get("SPY"); bench["US"] = {"d": spy[0][-N:], "c": [round(x, 2) for x in spy[4][-N:]]} if spy else None
    data = {"updated_at": datetime.datetime.now(KST).isoformat(timespec="seconds"), "bars": N, "bench": bench,
            "stocks": {tk: {"d": s_[0][-N:], "o": [round(x, 4) for x in s_[1][-N:]], "h": [round(x, 4) for x in s_[2][-N:]], "l": [round(x, 4) for x in s_[3][-N:]],
                            "c": [round(x, 4) for x in s_[4][-N:]], "v": [int(x) for x in s_[5][-N:]]} for tk, s_ in out.items()}}
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # 이력 없는 orphan 브랜치 `ohlc` 에 단일 커밋으로 강제 덮어쓰기 (매일 1.8MB 가 main 이력에 쌓이지 않게). 대시보드는 ref=ohlc 로 읽음
    import subprocess, tempfile
    d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "sv"))
    open(os.path.join(d, "sv", "ohlc.json"), "w").write(body)
    def g(*a): return subprocess.run(["git", *a], cwd=d, capture_output=True, text=True)
    g("init", "-q"); g("checkout", "-q", "--orphan", "ohlc"); g("config", "user.email", "whysosary@naver.com"); g("config", "user.name", "리송")
    g("add", "-A"); g("commit", "-q", "-m", f"sv ohlc {data['updated_at'][:10]} ({len(out)} stocks, orphan)")
    rr = None
    for i in range(3):
        rr = g("push", "-f", "-q", f"https://x-access-token:{tok}@github.com/whysosary-dot/invest-private.git", "ohlc:ohlc")
        if rr.returncode == 0: break
        time.sleep(5 * (i + 1))
    print(f"  sv_ohlc: {len(out)} stocks · {len(body)//1024}KB · push {'ok' if rr.returncode == 0 else 'FAIL ' + rr.stderr.replace(tok, '***')[:200]}")

def auto_insights(which):
    """토큰 0 데이터 요약 → data/insights_auto.json (섹션별). AI 인사이트(insights/chart.json)와 별개로 항상 생성"""
    p = os.path.join(DATA, "insights_auto.json")
    out = _load("insights_auto.json") or {}
    now = datetime.datetime.now(KST).isoformat(timespec="seconds")
    if which == "kr":
        gk = _load("groups_kr.json"); sk = _load("scan_kr.json")
        out["kr"] = {"date": (gk or {}).get("date"), "lines": _group_lines(gk, "코스피", "업종"), "at": now}
        out["scan_kr"] = {"date": (sk or {}).get("date"), "lines": _scan_lines(sk, "kr"), "at": now}
    else:
        gu = _load("groups_us.json"); gm = _load("groups_macro.json"); su = _load("scan_us.json")
        out["us"] = {"date": (gu or {}).get("date"), "lines": _group_lines(gu, "SPY", "섹터"), "at": now}
        out["macro"] = {"date": (gm or {}).get("date"), "lines": _macro_lines(gm), "at": now}
        out["scan_us"] = {"date": (su or {}).get("date"), "lines": _scan_lines(su, "us"), "at": now}
    ed = _load("etf_daily.json")
    if ed:
        pa = sorted(x.get("priced_at") or "" for x in ed.get("etfs", [])); out["etf"] = {"date": pa[len(pa) // 2] if pa else None, "lines": _etf_lines(ed), "at": now}
    json.dump(out, open(p, "w"), ensure_ascii=False, indent=1)
    print("  insights_auto:", {k: len(v.get("lines", [])) for k, v in out.items()})

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "kr"
    meta_p = os.path.join(DATA, "meta.json")
    meta = json.load(open(meta_p)) if os.path.exists(meta_p) else {}
    if which == "auto":
        auto_insights("kr"); auto_insights("us"); sys.exit()
    meta.update(build_kr() if which == "kr" else build_us())
    try: build_etf(); meta["etf_date"] = datetime.datetime.now(KST).strftime("%Y-%m-%d")
    except Exception as e: print("  ⚠ build_etf 실패:", e)
    try: build_sv_ohlc()
    except Exception as e: print("  ⚠ build_sv_ohlc 실패:", e)
    meta["updated_at"] = datetime.datetime.now(KST).isoformat(timespec="seconds")
    json.dump(meta, open(meta_p, "w"), ensure_ascii=False, indent=1)
    prune_history()
    try: auto_insights(which)
    except Exception as e: print("  ⚠ auto_insights 실패:", e)
    print("done", meta)
