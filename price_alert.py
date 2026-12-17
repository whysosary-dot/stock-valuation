#!/usr/bin/env python3
"""
price_alert.py — Diary 탭 「종목 시나리오」의 안전마진가·매도 주가에 현재가가 닿으면 텔레그램으로 알린다.

  읽는 것 : invest-private sv/diary.json (scenario[].safePx / sellPx, 보관·현금 제외)
            invest-private sv/stocks.json (price_native — price-update 가 장중 10분마다 갱신)
  쓰는 것 : invest-private sv/alert_state.json (어떤 종목이 지금 어느 구간에 있는지 — 중복 알림 방지용)
  보내는 곳: 텔레그램 봇 (환경변수 TG_BOT_TOKEN — GitHub Secrets). 받는 대화방은 TG_CHAT_ID 가 있으면 그것,
            없으면 처음 실행 때 봇에게 가장 최근에 1:1 로 말을 건 사람으로 잡아 상태 파일(chat_id)에 고정한다.

알림 규칙
  매수가 도달 : 현재가 <= 안전마진가          매도가 도달 : 현재가 >= 매도 주가
  매수가 근접 : 안전마진가의 +3% 이내          매도가 근접 : 매도 주가의 -3% 이내
  - 구간에 '들어온 순간' 한 번만 보낸다. 구간 안에 머무는 동안은 다시 보내지 않는다.
  - 구간을 벗어났다가(기준가에서 1% 넘게 멀어짐) 다시 들어오면 다시 보낸다. 단 같은 종목·같은 종류는 하루 1번까지.
  - 매도 주가 위에 있던 종목이 다시 매도 주가 아래로(1% 넘게) 내려오면 한 번 알린다(하루 1번).
  - 안전마진가 아래에 있던 종목이 다시 안전마진가 위로(1% 넘게) 올라오면 한 번 알린다(하루 1번).
  - 도달 구간에 머무는 동안 기준가에서 10%·20%·30%… 더 벌어지면 단계마다 한 번씩 추가 알림(구간을 벗어나면 초기화).
  - 매주 월요일 첫 실행(한국장 개장 직후)에 구간 안에 있는 종목 전체를 한 메시지로 요약한다.
  - 급등락: 시나리오 종목(기준가가 없어도, 보관·현금 제외)의 당일 등락률이 ±5%·±10%·±15%… 를 넘을 때마다 한 번씩.
    그 종목의 시장이 열려 있을 때만 본다(한국·일본 09:00~15:50, 미국 22:30~07:20 KST). 거래일 첫 확인 때의 값은 기준으로만 적고
    그 뒤 시세가 바뀐 다음부터 판정한다 — 휴장일·개장 직후에 전날 등락률이 남아 있어도 다시 울리지 않게(개장 갭은 최대 10분 늦게 옴).
  - 52주 신고가·신저가: 전일까지의 52주 최고·최저(stocks.json val.hi52 / lo52, 매일 저녁 갱신)를 장중에 넘는 순간, 방향마다 거래일당 1번.
    다음 날 또 넘으면 다시 알린다(연속 신고가·신저가). 급등락과 같은 장중·시세 변동 확인 조건을 쓴다.
  - 맨 처음 실행(상태 파일 없음)에는 지금 구간 안에 있는 종목을 한 메시지로 묶어 보낸다.
  - 텔레그램 설정이 없거나 전송이 실패하면 상태를 저장하지 않는다(다음 실행에서 다시 시도).

수동 실행
  python3 price_alert.py                       # GitHub 에서 읽고, 보내고, 상태 저장
  python3 price_alert.py --dry DIARY STOCKS [STATE]   # 로컬 파일로 계산만 해서 출력(전송·저장 없음)
"""
import base64
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).parent.resolve()
REPO = "whysosary-dot/invest-private"
BRANCH = "main"
DIARY = "sv/diary.json"
STOCKS = "sv/stocks.json"
STATE = "sv/alert_state.json"
TOKEN_FILE = BASE_DIR / ".github_token"

NEAR = 0.03   # 기준가 3% 이내면 '근접'
HYST = 0.01   # 구간 이탈 판정 여유 1% (기준가 바로 위아래에서 깜빡이는 것 방지)
MOVE = 5.0    # 하루 등락률이 ±5%·±10%·±15%… 를 넘을 때마다 급등락 알림 (방향·단계마다 하루 1번)
STEP = 0.10   # 도달 뒤 기준가에서 10% 더 벌어질 때마다(10%·20%·30%…) 한 번씩 추가 알림
KST = datetime.timezone(datetime.timedelta(hours=9))


def gh_token():
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok.strip()
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text().strip()
    raise SystemExit("GitHub 토큰 없음 (GITHUB_TOKEN 또는 .github_token)")


def gh(path, token, raw=True, method="GET", body=None):
    url = f"https://api.github.com/repos/{REPO}/contents/{path}"
    if method == "GET":
        url += f"?ref={BRANCH}"
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None, headers={
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
        "User-Agent": "stock-valuation-price-alert",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def norm(s):
    return "".join(str(s or "").lower().split())


def num(v):
    try:
        f = float(str(v).replace(",", ""))
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def money(v, cur):
    if cur == "KRW":
        return f"{v:,.0f}원"
    sym = {"USD": "$", "JPY": "¥", "HKD": "HK$", "CNY": "¥", "EUR": "€"}.get(cur, "")
    return f"{sym}{v:,.2f}" if sym else f"{v:,.2f} {cur}"


def pct(a, b):
    return f"{(a / b - 1) * 100:+.1f}%"


def tag(name, chg):
    """알림 제목에 쓰는 이름 — 종목명 옆에 오늘 등락률을 붙인다."""
    return f"{name} {chg:+.1f}%" if chg is not None else str(name)


def gap(px, base):
    """현재가가 기준가보다 얼마나 높고 낮은지 말로: '10.0% 낮음'."""
    d = (px / base - 1) * 100
    return "같음" if abs(d) < 0.05 else f"{abs(d):.1f}% {'높음' if d > 0 else '낮음'}"


def under(px, safe, cur):
    return f"안전마진가 {money(safe, cur)}보다 {gap(px, safe)}"


def room(px, sell, cur):
    """매도 주가까지 남은 폭 (이미 넘었으면 얼마나 넘었는지)."""
    return f"매도 주가 {money(sell, cur)}까지 {pct(sell, px)} 남음" if sell > px else f"매도 주가 {money(sell, cur)}보다 {gap(px, sell)}"


def zone(px, safe, sell, prev):
    """현재 구간. prev 가 같은 쪽 구간이면 1% 여유를 둬서 쉽게 벗어나지 않게 한다."""
    if safe:
        if px <= safe or (prev == "buy" and px <= safe * (1 + HYST)):
            return "buy"
    if sell:
        if px >= sell or (prev == "sell" and px >= sell * (1 - HYST)):
            return "sell"
    if safe and px <= safe * (1 + NEAR + (HYST if prev == "nearbuy" else 0)):
        return "nearbuy"
    if sell and px >= sell * (1 - NEAR - (HYST if prev == "nearsell" else 0)):
        return "nearsell"
    return ""


LABEL = {"buy": "🟢 매수가 도달", "sell": "🔴 매도가 도달", "nearbuy": "🟡 매수가 근접", "nearsell": "🟠 매도가 근접"}


def line(z, name, px, safe, sell, cur):
    head = f"<b>{LABEL[z]} · {name}</b>\n현재 {money(px, cur)}"
    if z in ("buy", "nearbuy"):
        return f"{head} · {under(px, safe, cur)}" + (f"\n{room(px, sell, cur)}" if sell else "")
    return f"{head} · {room(px, sell, cur)}" + (f"\n{under(px, safe, cur)}" if safe else "")


def depth(z, px, safe, sell):
    """도달 구간에서 기준가로부터 얼마나 더 벌어졌는지 (0.12 = 12%). 도달 구간이 아니면 0."""
    if z == "buy":
        return max(0.0, 1 - px / safe)
    if z == "sell":
        return max(0.0, px / sell - 1)
    return 0.0


def step_line(z, name, px, safe, sell, cur, k):
    if z == "buy":
        return (f"<b>⏬ 안전마진가보다 {k * 10}% 넘게 하락 · {name}</b>\n현재 {money(px, cur)} · {under(px, safe, cur)}"
                + (f"\n{room(px, sell, cur)}" if sell else ""))
    return f"<b>⏫ 매도 주가보다 {k * 10}% 넘게 상승 · {name}</b>\n현재 {money(px, cur)} · {room(px, sell, cur)}"


def weekly(rows, total):
    """구간 안에 있는 종목 전체 요약 (월요일 아침)."""
    out = ["📅 <b>주간 요약 — 지금 기준가 구간에 있는 종목</b>"]
    groups = [("buy", "🟢 안전마진가 이하", lambda r: r["px"] / r["safe"]), ("nearbuy", "🟡 안전마진가 3% 이내", lambda r: r["px"] / r["safe"]),
              ("sell", "🔴 매도 주가 이상", lambda r: -r["px"] / r["sell"]), ("nearsell", "🟠 매도 주가 3% 이내", lambda r: -r["px"] / r["sell"])]
    n = 0
    for z, title, key in groups:
        g = sorted([r for r in rows if r["z"] == z], key=key)
        if not g:
            continue
        n += len(g)
        base = "safe" if "buy" in z else "sell"
        out.append(f"<b>{title} {len(g)}</b>\n" + "\n".join(f"· {r['name']} · {money(r['px'], r['cur'])} ({'안전마진가' if base == 'safe' else '매도 주가'}보다 {gap(r['px'], r[base])})" for r in g))
    if not n:
        out.append("기준가에 닿았거나 3% 이내인 종목이 없습니다.")
    out.append(f"대상 {total}종목 중 {n}종목 · 종목명 옆은 오늘 등락률")
    return "\n\n".join(out)


def in_session(cur, now):
    """그 통화의 시장이 지금 열려 있나 (KST). 급등락 알림은 장중에만 본다."""
    wd, m = now.weekday(), now.hour * 60 + now.minute
    if cur == "USD":   # 미국장 22:30~익일 07:20 KST (월 밤 ~ 토 새벽)
        return (m >= 22 * 60 + 30 and wd <= 4) or (m <= 7 * 60 + 20 and 1 <= wd <= 5)
    return wd <= 4 and 9 * 60 <= m <= 15 * 60 + 50


def move_line(name, px, cur, chg, k, safe, sell):
    up = chg > 0
    s = f"<b>{'🚀 급등' if up else '📉 급락'} {'+' if up else '-'}{k * MOVE:.0f}% 넘음 · {tag(name, chg)}</b>\n현재 {money(px, cur)}"
    tail = []
    if safe:
        tail.append(under(px, safe, cur))
    if sell:
        tail.append(room(px, sell, cur))
    return s + ("\n" + "\n".join(tail) if tail else "")


def evaluate(diary, stocks, state, today, now=None):
    """(보낼 메시지 목록, 새 상태, 첫 실행 여부, 시세 없는 종목, 요약용 행) 을 돌려준다."""
    now = now or datetime.datetime.now(KST)
    sess = (now - datetime.timedelta(hours=8)).strftime("%Y-%m-%d")   # 미국장이 자정을 넘겨도 같은 거래일로 묶는다
    by_name = {norm(s.get("name")): s for s in stocks.get("stocks", [])}
    first = not state.get("items")
    old = state.get("items", {})
    new, out, skipped, rows = {}, [], [], []
    for sc in diary.get("scenario", []):
        if sc.get("archived") or norm(sc.get("name")) == "현금":
            continue
        safe, sell = num(sc.get("safePx")), num(sc.get("sellPx"))
        stk = by_name.get(norm(sc.get("name")))
        px = num(stk.get("price_native")) if stk else None
        sid = sc.get("id") or norm(sc.get("name"))
        prev = old.get(sid, {})
        if not px:
            skipped.append(sc.get("name"))
            if prev:
                new[sid] = prev
            continue
        cur = stk.get("currency") or "KRW"
        # 급등락 (당일 등락률 5% 단계) — 장중에만, 방향·단계마다 거래일당 1번
        # 거래일의 첫 확인 때 (가격, 등락률)을 기준으로 적어 두고, 그 뒤 값이 바뀐 뒤에만 판정한다
        # → 휴장일이나 개장 직후에 전날 등락률이 그대로 남아 있어도 다시 울리지 않는다.
        mv = dict(prev.get("mv") or {})
        try:
            chg = float(stk.get("price_change_pct"))
        except (TypeError, ValueError):
            chg = None
        if chg is not None and in_session(cur, now):
            if mv.get("d") != sess:
                mv = {"d": sess, "up": 0, "dn": 0, "b": [px, chg]}
            elif mv.get("b") != [px, chg]:
                k = int(abs(chg) / MOVE + 1e-9)
                side = "up" if chg > 0 else "dn"
                if k > mv.get(side, 0):
                    out.append(move_line(sc.get("name"), px, cur, chg, k, safe, sell))
                    mv[side] = k
                # 52주 신고가·신저가 — 전일까지의 52주 최고·최저(val.hi52 / lo52)를 넘는 순간, 방향마다 거래일당 1번
                val = stk.get("val") or {}
                hi, lo = num(val.get("hi52")), num(val.get("lo52"))
                if hi and px > hi and not mv.get("hi"):
                    out.append(f"<b>🔺 52주 신고가 · {tag(sc.get('name'), chg)}</b>\n현재 {money(px, cur)} · 종전 52주 최고 {money(hi, cur)}"
                               + (f"\n{room(px, sell, cur)}" if sell else ""))
                    mv["hi"] = 1
                if lo and px < lo and not mv.get("lo"):
                    out.append(f"<b>🔻 52주 신저가 · {tag(sc.get('name'), chg)}</b>\n현재 {money(px, cur)} · 종전 52주 최저 {money(lo, cur)}"
                               + (f"\n{under(px, safe, cur)}" if safe else ""))
                    mv["lo"] = 1
        if not safe and not sell:
            new[sid] = {"name": sc.get("name"), "z": "", "sent": dict(prev.get("sent", {})), "mv": mv}
            continue
        z = zone(px, safe, sell, prev.get("z", ""))
        sent = dict(prev.get("sent", {}))
        # 근접→도달은 새 알림, 도달→근접(되돌아옴)은 알리지 않는다
        entered = z and z != prev.get("z", "") and not (prev.get("z") in ("buy", "sell") and z.startswith("near"))
        k = int(depth(z, px, safe, sell) / STEP + 1e-9)          # 지금 몇 단계(10% 단위)까지 벌어졌나
        same = z in ("buy", "sell") and z == prev.get("z", "")
        done = prev.get("step") if same else None                  # 이미 알린 단계 (없으면 조용히 현재 단계로 맞춤)
        if prev.get("z") == "sell" and z != "sell" and sent.get("sellout") != today:
            # 매도 주가 위에 있다가 다시 아래로 내려옴 (1% 여유를 지나야 '내려옴'으로 본다)
            out.append(f"<b>🔽 매도가 아래로 내려옴 · {tag(sc.get('name'), chg)}</b>\n현재 {money(px, cur)} · {room(px, sell, cur)}"
                       + (f"\n{under(px, safe, cur)}" if safe else ""))
            sent["sellout"] = today
        if prev.get("z") == "buy" and z != "buy" and sent.get("buyout") != today:
            # 안전마진가 아래에 있다가 다시 위로 올라옴 (1% 여유를 지나야 '올라옴'으로 본다)
            out.append(f"<b>🔼 안전마진가 위로 올라옴 · {tag(sc.get('name'), chg)}</b>\n현재 {money(px, cur)} · {under(px, safe, cur)}"
                       + (f"\n{room(px, sell, cur)}" if sell else ""))
            sent["buyout"] = today
        if entered and sent.get(z) != today:
            out.append(line(z, tag(sc.get("name"), chg), px, safe, sell, cur))
            sent[z] = today
        elif same and done is not None and k > done:
            out.append(step_line(z, tag(sc.get("name"), chg), px, safe, sell, cur, k))
        item = {"name": sc.get("name"), "z": z, "sent": sent, "mv": mv}
        if z in ("buy", "sell"):
            item["step"] = max(k, done or 0) if same else k
        new[sid] = item
        rows.append({"name": tag(sc.get("name"), chg), "z": z, "px": px, "safe": safe, "sell": sell, "cur": cur})
    return out, {"v": 1, "updated": datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "items": new}, first, skipped, rows


def samples(diary, stocks, rows):
    """형식 확인용 예시 메시지 — 실제 종목·현재가에 알림 종류별 문구를 입힌 것(실제 신호 아님)."""
    by_name = {norm(x.get("name")): x for x in stocks.get("stocks", [])}
    pick = None
    for sc in diary.get("scenario", []):
        stk = by_name.get(norm(sc.get("name")))
        safe, sell = num(sc.get("safePx")), num(sc.get("sellPx"))
        if sc.get("archived") or not stk or not safe or not sell or not num(stk.get("price_native")):
            continue
        pick = (sc.get("name"), num(stk.get("price_native")), safe, sell, stk.get("currency") or "KRW", stk)
        break
    if not pick:
        return ["예시로 쓸 종목이 없습니다."]
    name, px, safe, sell, cur, stk = pick
    try:
        chg = float(stk.get("price_change_pct"))
    except (TypeError, ValueError):
        chg = 0.0
    t = tag(name, chg)
    hi = num((stk.get("val") or {}).get("hi52")) or px
    return [line("buy", t, px, safe, sell, cur), line("nearsell", t, px, safe, sell, cur), step_line("buy", t, px, safe, sell, cur, 1),
            move_line(name, px, cur, chg, 1, safe, sell),
            f"<b>🔺 52주 신고가 · {t}</b>\n현재 {money(px, cur)} · 종전 52주 최고 {money(hi, cur)}\n{room(px, sell, cur)}",
            weekly(rows, len(rows))]


def tg_find_chat():
    """TG_CHAT_ID 를 따로 넣지 않았을 때: 봇에게 가장 최근에 1:1 로 말을 건 사람의 대화방 번호를 찾는다.
    처음 한 번만 쓰고, 찾은 번호는 비공개 저장소의 상태 파일에 적어 이후에는 그 번호로만 보낸다. 번호는 로그에 찍지 않는다."""
    tok = os.environ.get("TG_BOT_TOKEN", "").strip()
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/getUpdates?limit=100&allowed_updates=%5B%22message%22%5D", timeout=30) as r:
            ups = json.loads(r.read()).get("result", [])
    except urllib.error.HTTPError as e:
        print(f"텔레그램 대화방 찾기 실패: HTTP {e.code} {e.read().decode(errors='replace')[:160]}")
        return None
    except Exception as e:  # noqa: BLE001
        print(f"텔레그램 대화방 찾기 실패: {type(e).__name__}")
        return None
    for u in reversed(ups):
        ch = (u.get("message") or {}).get("chat") or {}
        if ch.get("type") == "private" and ch.get("id"):
            return str(ch["id"])
    return None


def tg_send(text, chat=None):
    tok = os.environ.get("TG_BOT_TOKEN", "").strip()
    chat = (chat or os.environ.get("TG_CHAT_ID", "")).strip()
    if not tok or not chat:
        return None
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=data), timeout=30) as r:
            return json.loads(r.read()).get("ok") is True
    except urllib.error.HTTPError as e:
        # 토큰이 URL 에 들어 있으므로 URL 은 절대 출력하지 않는다
        print(f"텔레그램 전송 실패: HTTP {e.code} {e.read().decode(errors='replace')[:200]}")
        return False
    except Exception as e:  # noqa: BLE001
        print(f"텔레그램 전송 실패: {type(e).__name__}")
        return False


def chunks(lines, head):
    """텔레그램 한 메시지 4096자 제한 — 넉넉히 3500자 단위로 나눈다."""
    buf, size = [head] if head else [], len(head)
    for ln in lines:
        if size + len(ln) > 3500 and buf:
            yield "\n\n".join(buf)
            buf, size = [], 0
        buf.append(ln)
        size += len(ln) + 2
    if buf:
        yield "\n\n".join(buf)


def main():
    now = datetime.datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    if len(sys.argv) >= 4 and sys.argv[1] == "--dry":
        diary = json.loads(Path(sys.argv[2]).read_text())
        stocks = json.loads(Path(sys.argv[3]).read_text())
        state = json.loads(Path(sys.argv[4]).read_text()) if len(sys.argv) > 4 and Path(sys.argv[4]).exists() else {}
        if "--now" in sys.argv:
            now = datetime.datetime.strptime(sys.argv[sys.argv.index("--now") + 1], "%Y-%m-%d %H:%M").replace(tzinfo=KST)
            today = now.strftime("%Y-%m-%d")
        out, new, first, skipped, rows = evaluate(diary, stocks, state, today, now)
        print(f"[dry] 첫 실행={first} 알림 {len(out)}건 시세 없음 {skipped}")
        if "--weekly" in sys.argv:
            print("-----\n" + weekly(rows, len(rows)))
        for m in chunks(out, "📋 <b>다이어리 가격 알림 시작</b> — 지금 기준가 구간에 있는 종목" if first and out else ""):
            print("-----\n" + m)
        if len(sys.argv) > 4:
            Path(sys.argv[4]).write_text(json.dumps(new, ensure_ascii=False, indent=1))
        return
    token = gh_token()
    diary = json.loads(gh(DIARY, token))
    stocks = json.loads(gh(STOCKS, token))
    sha, state = None, {}
    try:
        meta = json.loads(gh(STATE, token, raw=False))
        sha = meta.get("sha")
        state = json.loads(base64.b64decode(meta.get("content", "")).decode() or "{}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    if os.environ.get("ALERT_RESEND", "").strip().lower() == "true":
        # 다시 보내기: 구간 기록을 비우고 평가 → 지금 기준가 구간에 있는 종목(실제 신호)을 한 번에 다시 보낸다. 받는 대화방은 유지.
        state = {"chat_id": state.get("chat_id"), "weekly": state.get("weekly", "")}
    out, new, first, skipped, rows = evaluate(diary, stocks, state, today, now)
    if not os.environ.get("TG_BOT_TOKEN", "").strip():
        print(f"price_alert: 텔레그램 설정(TG_BOT_TOKEN) 없음 — 보낼 알림 {len(out)}건, 전송·저장 건너뜀")
        return
    chat = os.environ.get("TG_CHAT_ID", "").strip() or str(state.get("chat_id") or "")
    if not chat:
        chat = tg_find_chat() or ""
        if not chat:
            print("price_alert: 받을 대화방을 못 찾음 — 텔레그램에서 봇에게 아무 말이나 보낸 뒤 다시 실행")
            return
        first = True   # 대화방을 처음 잡은 실행은 연결 확인 메시지를 반드시 보낸다
    new["chat_id"] = chat
    if os.environ.get("ALERT_SAMPLE", "").strip().lower() == "true":
        # 시험 발송: 종류별 예시를 보내기만 하고 상태는 건드리지 않는다
        for m in chunks(samples(diary, stocks, rows), "🧪 <b>시험 발송</b> — 아래는 알림 종류별 형식 예시입니다. 실제 신호가 아닙니다."):
            if not tg_send(m, chat):
                print("price_alert: 시험 발송 실패")
                return
        print("price_alert: 시험 발송 완료")
        return
    head = f"📋 <b>지금 기준가 구간에 있는 종목</b> — {now.strftime('%m/%d %H:%M')} 시세 기준" if first and out else ""
    if first and not out:
        out, head = ["📋 <b>다이어리 가격 알림 연결됨</b>\n지금 기준가에 닿은 종목은 없습니다. 닿으면 여기로 알려드립니다."], ""
    # 주간 요약: 월요일(KST) 08시 이후 첫 실행에 한 번. 첫 실행 날은 시작 메시지가 같은 내용이라 건너뛴다.
    new["weekly"] = state.get("weekly", "")
    wk = now.weekday() == 0 and now.hour >= 8 and state.get("weekly") != today
    if wk:
        if not first:
            out = [weekly(rows, len(rows))] + out
        new["weekly"] = today
    for m in chunks(out, head):
        if not tg_send(m, chat):
            print("price_alert: 전송 실패 — 상태 저장 안 함")
            return
    sig = lambda d: {k: (v.get("z"), v.get("sent"), v.get("step"), v.get("mv")) for k, v in d.get("items", {}).items()}  # noqa: E731
    changed = sig(new) != sig(state) or wk
    if changed or first or state.get("chat_id") != chat:
        body = {"message": f"가격 알림 상태 {today}", "branch": BRANCH,
                "content": base64.b64encode(json.dumps(new, ensure_ascii=False, indent=1).encode()).decode()}
        if sha:
            body["sha"] = sha
        gh(STATE, token, raw=False, method="PUT", body=body)
    print(f"price_alert: 알림 {len(out)}건 전송{' (첫 실행)' if first else ''}{' · 시세 없음 ' + ','.join(map(str, skipped)) if skipped else ''}")


if __name__ == "__main__":
    main()
