# 투자 대시보드 작업 인수인계 (새 세션용)

새 세션에서 이 파일을 먼저 읽으면 지금까지의 작업 방식을 그대로 이어갈 수 있다.
사용자: 리송. 대시보드: https://whysosary-dot.github.io/stock-valuation/ (탭마다 별도 GitHub Pages 저장소를 iframe 으로 묶은 구조).

## 작업 방식 (가장 중요)
- 모든 수정은 `Desktop/Claude/stock-valuation/` 의 로컬 파일을 고친 뒤 **GitHub Contents API** 로 푸시한다
  (GET sha → PUT base64). 토큰은 `stock-valuation/.github_token`. **로컬 git(commit/push)은 쓰지 않는다** — 맥 저장소가 원격과 수백 커밋 어긋나 있다.
- 푸시 전에 inline `<script>` 를 추출해 `node -c` 로 문법 검사. 푸시 후 60~75초 뒤 `curl …?cb=$(date +%s)` 로 배포 확인.
- 다른 저장소(stock-screener 등)도 같은 토큰으로 Contents API 푸시. 로컬 사본은 `Desktop/Claude/<repo>/` 에 있는 것도 있고 없는 것도 있다(없으면 raw.githubusercontent 에서 받아 고친 뒤 푸시).
- 검증은 Claude 의 내장 브라우저(`mcp__Claude_Browser__*`)로 실제 페이지를 열어 확인한다. 대시보드는 PAT 가 있는 기기에서만 개인 데이터(stocks/diary)가 보인다.
- 사용자 자격(GitHub 토큰, DART 키 `.dart_api_key`, 텔레그램 `.tg_api`)은 공개 저장소에 절대 넣지 않는다. 사용자 이메일을 외부 서비스 헤더에 쓰지 않는다.
- 보고는 짧게. 사용자는 한국어, 반말 섞인 짧은 지시를 준다. 디자인 변경은 "이상하면 원복" 전제로 과감히 해도 된다.

## 저장소 지도 (whysosary-dot/…)
| 탭 | 저장소 / 경로 | 데이터·갱신 |
|---|---|---|
| Stock Valuation·Diary·Folder (대시보드 본체) | `stock-valuation/index.html`, `sheet.html` | 데이터는 비공개 `invest-private` `sv/stocks.json`, `sv/diary.json`, `sv/sheets/*` |
| Report (증권사 리포트) | `stock-valuation/report/` + `report_collect.py` | WiseReport 수집, 평일·토 07:20 스케줄 `report-daily-collect` |
| Telegram (채널 언급 종목) | `stock-valuation/telegram/` + `tg_collect.py`, `tg_build.py` | Telethon 세션(`AWAKE 전자 공시/awake_session.session`), 매일 23:50 `telegram-daily-mentions` (Claude 가 한 줄 요약 작성) |
| US/KR Market·Awake·Interest | 뷰어 `stock-valuation/view/index.html?src=us|kr|awake|interest` | 각 저장소(`us-market-briefing`, `kr-market-briefing`, `awake-disclosure`, `watchlist-briefing`)의 날짜별 리포트를 ◀선택▶ 로 열고 `skin.css` 주입 |
| KR Screener | `stock-screener/daily.html`, `scripts/daily_screen.py`, `swing_scan.py` | 평일 16:30 `stock-screener-daily` (스크리닝 → 1개월 추세·신고가 스캔). 탭은 전체·1개월 추세·신고가(52주/10일/5일)·즐겨찾기 |
| Dart | `dart-monitoring` | `dart_collect.py` 평일 3회 수집(KR·US·JP), Vercel 프록시는 미배포 |
| ETF Monitor / Index / Calendar / Research | `etf-monitor`, `invest-index`(대시보드 내 네이티브), `investment-calendar`, `investment-notes` | 각자 스케줄 |

## 공통 디자인
- `stock-valuation/theme.css` (토큰·글꼴·배율 1.08·헤더·날짜선택·숫자카드) — 모든 탭 페이지가 링크. 기준 디자인은 Telegram·Report 탭.
- `stock-valuation/skin.css` — 대시보드(`svInjectSkin`)와 뷰어가 같은 출처 iframe 문서에 주입. `html[data-skin=etf|dart|calendar|screener|research|us|kr|awake|interest]` 로 가족별 규칙. 원복은 주입 코드 제거 또는 `localStorage.sv_skin_off='1'`.
- 날짜 선택은 어디서나 `◀ [select] ▶`. 이모지 없는 제목 16~17px/800 + 회색 설명 12px.
- 밸류에이션 8칸(주가·시총·PER/추정·PBR·EPS·배당·외인·52주 위치)은 Telegram·Report·KR Screener·Awake·Stock Valuation 에 공통. 출처는 네이버 증권 비공식 API(`m.stock.naver.com/api/stock/<code>/integration`, 해외 `api.stock.naver.com/stock/<reuters>/basic`). 52주 위치 = (현재가−52주저)/(52주고−52주저).
- Stock Valuation 열: 현재시총 · 현재주가 · 등락률 · 52주 위치 · PER/추정 · PBR · EPS · 배당 · 외인 · 상방 · 하방 · 차트 … (`val_update.py` 가 `stocks[].val` 채움, 06:00/17:00 스케줄 끝에 실행).

## 자주 쓰는 규칙·주의
- 네이버 일별시세 페이지 스크레이핑은 2026-09 부터 안 됨 → `api.finance.naver.com/siseJson.naver` 사용.
- DART OpenAPI 는 병렬 호출 금지(0.3초 간격) — IP 차단 이력.
- bash 한 번 실행 상한 ≈178초, 백그라운드 프로세스는 호출 간 살아남지 않는다. 긴 작업은 스크립트에 체크포인트.
- 스케줄 작업 프롬프트는 자체 완결형(세션 기억 없음). 스크립트 경로는 `/sessions/*/mnt/Claude/...`.
- Stone 탭은 삭제·스케줄 정지(`rock-daily-screening`), 데이터 `rock/` 은 보존. Npay 탭 삭제.
- Awake 채널(`AWAKE - 실시간 주식 공시`)은 텔레그램 수집에서 제외(타 채널 전달분은 포함).

## 미결
- Vercel DART 프록시(사용자가 배포해야 Dart 탭 국내 실시간).
- GitHub 토큰 교체 권장(과거 다른 세션에 평문 노출). `.github_token` 만 바꾸면 모든 스크립트가 따라간다.
- 텔레그램 API ID/해시가 초기 커밋 이력에 남음(세션 파일 없으면 무해). 원하면 my.telegram.org 에서 재발급 후 `.tg_api` 교체.

## 폴더탭(Folder)에 카드 추가 — 다른 세션용 절차 (2026-10-22)
- 스크립트: `stock-valuation/add_folder_card.py` (설명은 파일 상단 docstring)
- 전제: Mac 의 `Claude` 폴더가 세션에 연결되어 있을 것 (토큰 `.github_token` 이 거기 있음). 토큰 값은 절대 출력·복사 금지.
- 폴더 확인: `python3 add_folder_card.py --list`
- 추가: `python3 add_folder_card.py --folder <폴더명> --html <파일.html> [--name "카드 제목"]`
- 폴더가 없으면 `--create` 를 붙이면 주식/관심종목 아래에 생성.
- 결과는 비공개 리포 whysosary-dot/invest-private 의 sv/sheets/ 에 들어가며, 대시보드 새로고침 후 보임.
- 카드 읽기: `python3 add_folder_card.py --get <id>` (sheet.html?open=<id> 링크의 id) / 폴더 안 카드 목록: `--cards <폴더명>`
  (폴더탭 페이지는 브라우저 localStorage 의 토큰으로 비공개 리포를 읽으므로, 다른 세션의 브라우저로 링크를 열면 빈 화면이 정상. 이 스크립트로 읽을 것)

## 리서치 노트 — 옛 🔬 Research 탭(investment-notes) 대체, 폴더탭에서 구동 (2026-11-03)
- Research 탭은 대시보드에서 제거됨. 리서치 카드(요약 불릿 + Chart.js 차트 + 태그)는 📁 폴더탭의 **주식/관심종목/<기업>** 또는 **주식/산업/<산업>** 폴더에 **자료 1건 = 웹문서 카드 1개**(이름 「🔬 자료 제목」, 최신이 위)로 들어간다 (2026-11-03 분리).
- 스크립트: `stock-valuation/research_note.py` (docstring 참고). 사용자가 자료(이미지·리포트·공시)를 주며 "정리해줘/리서치 노트에 추가"라고 하면:
  1. 기업인지 산업인지 판단 → 카드 JSON 작성 (investment-notes 의 CLAUDE.md 규칙 그대로: title·date(원본 날짜)·summary 3~5불릿·tags 풍성하게·수치는 반드시 chart/charts, 주제가 여럿이면 카드 분할)
  2. `python3 research_note.py add --name <기업명> --card card.json [--ticker 005930 --sector 반도체]` / 산업은 `--industry`. 폴더 없으면 자동 생성.
  3. 읽기: `python3 research_note.py show --name <기업명>` · 목록: `list`
- 원본 데이터는 invest-private `sv/research/<folder_id>.json`, 렌더본은 `sv/sheets/data/<sheet_id>.json`(webdoc). 둘 다 스크립트가 갱신하므로 손으로 고치지 말 것.
- 옛 저장소 whysosary-dot/investment-notes 는 보관용(이관 완료, 더 이상 추가하지 않음).


## 매일 생성되는 데이터는 이력 없는 orphan 브랜치에 (2026-11-03, 저장소 크기 고정)
- Chart 탭 데이터(옛 chart/data/*): stock-valuation 브랜치 `data` (루트 = 옛 chart/data). 읽기: https://raw.githubusercontent.com/whysosary-dot/stock-valuation/data/<파일>. main 에는 없음. chart-daily.yml 이 매일 단일 커밋으로 강제 push.
- KR 스크리너 일봉 차트(전 종목, 종목코드 앞 2자리 조각): stock-screener 브랜치 `charts` (index.json·bench.json·<xx>.json). daily-screen.yml 의 마지막 단계.
- SV 일봉(ohlc): invest-private 브랜치 `ohlc` (sv/ohlc.json). build_chart.py build_sv_ohlc 가 SV_PAT 으로 git push -f. 대시보드는 ref=ohlc 로 읽음.
- 규칙: 새로 매일 덮어쓰는 큰 파일을 만들 때는 main 에 커밋하지 말고 이 방식(orphan 브랜치 + push -f)으로.


## 날짜별 파일 1년 보관 (2026-11-03)
- `retention.py` + `.github/workflows/retention.yml`(매주 일 04:17 KST, SV_PAT): Market(us/kr)·Awake·Interest·Report·Telegram 의 날짜 파일 중 365일 지난 것을 삭제하고 manifest/index.json 항목도 제거. KR Screener 는 daily_screen.py 가 같은 규칙으로. Chart 스캔은 data 브랜치에서 90일.
- 뷰어(view/index.html)는 1년 넘은 날짜를 목록에서 숨김.
- 주의: main 에서 지워도 git 이력에는 남는다. 저장소 이력까지 줄이려면 이력 압축(main 단일 커밋으로 재작성)이 필요 — 사용자 승인 후에만.

---
## 세션 소스에 없는 레포에 push 하기 (403 해결) — gh_push.py
클라우드 세션의 git 프록시에 레포가 등록돼 있지 않으면 `git push` 가 403 이다. 이 경우 Mac 에 연결된 상태에서
`~/Desktop/Claude/stock-valuation/gh_push.py` 를 device_bash 로 실행하면 Mac 의 `.github_token` 으로 어떤 whysosary-dot 레포에든 커밋할 수 있다.
토큰은 스크립트가 파일에서만 읽는다. 절대 cat 하거나 출력하지 말 것.

```
cd $HOME/mnt/Claude/stock-valuation
python3 -I gh_push.py --repo whysosary-dot/us-market-briefing -m "US market briefing 2026-10-31" \
    --file $HOME/mnt/Claude/<임시폴더>/2026-10-31.md=briefings/2026-10-31.md \
    --file $HOME/mnt/Claude/<임시폴더>/index.html=index.html
python3 -I gh_push.py --repo <owner/name> --get index.html > /tmp/x.html   # 원격 파일 읽기(수정 전 최신본 확보)
python3 -I gh_push.py --repo <owner/name> --ls briefings                  # 원격 목록
```
- 여러 `--file` 은 커밋 하나로 묶인다. `--dir LOCAL=REMOTE_PREFIX` 로 폴더 통째도 가능.
- 클라우드 클론에서 만든 파일은 먼저 Mac 연결 폴더(`~/Desktop/Claude/...`)로 옮긴 뒤(SendUserFile → device_commit_files) 실행.
- 다른 커밋이 먼저 들어오면 ref 갱신 실패 → 그냥 다시 실행.

---
## Mac VM 디스크 가득 참 → 작업 폴더는 `/tmp/<이름>_$(id -un)` 에 (2026-10-30)
device_bash 의 `$HOME`(`/sessions/<세션>/`)이 있는 디스크는 세션 홈 수천 개가 쌓여 100% 찰 수 있다(`mkdir: No space left on device`). 다른 세션 소유라 우리가 지울 수 없다.
반면 `/tmp` 는 다른 디스크라 여유가 있다. 그래서 **스크립트 작업 폴더는 `$HOME` 아래가 아니라 `/tmp/<작업명>_$(id -un)` 로 잡는다.**
- 사용자 이름을 붙이는 이유: `/tmp/tg` 같은 공유 이름은 먼저 만든 다른 세션 사용자 소유라 `unable to open database file` 로 실패한다.
- 텔레그램 예약 작업은 `TG_WORK=/tmp/tgwork_$(id -un)` 으로 이미 변경(2026-10-30). `tg_collect.py` 는 TG_WORK 쓰기 실패 시 `/tmp/tg_<pid>` 로 자동 우회하니, 그 메시지가 나오면 이후 단계도 그 폴더를 쓸 것.
- 다른 예약 작업(`scrwork`, `inv`, `s1029` 등)도 `$HOME` 아래에 쓰고 있다면 같은 식으로 옮길 것. `pip --target` 도 `/tmp/pylibs` 로.
- `/tmp` 역시 세션이 끝나면 지워질 수 있으니, 남겨야 하는 결과물은 `$HOME/mnt/Claude/...`(연결 폴더) 에 두거나 레포에 push.

---
## Mac 작업 VM 디스크 가득 참 → 중간 파일은 `/tmp/<작업>_$(id -u)/` (2026-10-31)
- device_bash 의 `$HOME` 이 있는 `/sessions` 디스크(9.8G)가 100%. 옛 Cowork 세션 홈 2,694개(`nobody` 소유)가 차지해 세션에서는 읽기·삭제 불가 — 앱 쪽에서 정리돼야 함. 루트(`/`, `/tmp`)는 ~4G 여유.
- 증상: `$HOME/...` 에 쓰면 `OSError: [Errno 28] No space left on device`.
- 대응: 중간 파일은 전부 `/tmp/<작업>_$(id -u)/` 에. 공유 `/tmp` 바로 아래 고정 이름(`/tmp/tg` 등)은 다른 uid 소유 파일과 충돌하니 uid 전용 폴더를 쓸 것. 결과물은 여전히 `$HOME/mnt/...` 연결 폴더에.
- 아직 `$HOME` 을 쓰는 예약 작업(고쳐야 함): **Daily watchlist news brief** — `CAND_PATH=$HOME/brief_candidates.json`, `$HOME/picks.json` → `/tmp/wlb_$(id -u)/…` 로. 스크리너의 `WORK=$HOME/scrwork`, 클락슨의 `$HOME/scratch` 도 같은 위험.
  예약 실행 세션(자동승인) 안에서는 `update_trigger` 프롬프트 변경이 승인 불가로 거부되므로, **일반 대화에서** 바꿀 것.
- `watchlist-briefing/` 클론 `git pull` 이 "untracked working tree files would be overwritten" 으로 막혔던 건 2026-10-31 복구함: 원격과 동일한 미추적 `briefings/*.html` + 잔여 `.git/index.lock`·`ORIG_HEAD.lock` 을 삭제 권한(`device_request_delete_permission`) 받아 지우고 pull. 재발 시 `git cat-file -p origin/main:<f> | cmp -s - <f>` 로 동일 확인 후 같은 절차. 클론 안에 미추적 파일을 만들지 말 것(빌드 스크립트는 GitHub API 로 올리므로 로컬에 html 을 쓰지 않는다).

---
## 🧭 조언 (Diary 하위 탭) — advice_gen.py
일기·시나리오·포트 이력을 읽고 Claude 가 주간/월간/연간 코칭(투자 과정·잘한 것·실수·비판·개선·조언·과제·규칙·점수)을 쓴다. 데이터는 invest-private `sv/advice.json`, 페이지는 `advice/index.html`.
```
python3 -I advice_gen.py data weekly [2026-W44]   # 자료 출력 → Claude 가 읽고 JSON 작성 (형식은 파일 상단 docstring)
python3 -I advice_gen.py write weekly /tmp/x.json  # 검증 후 push (같은 기간은 교체, 이력 유지)
```

## 관세청 품목별 수출입실적(GW) API 키 (2026-11-03)
- `stock-valuation/.customs_key` 에 저장(data.go.kr 서비스 키). 스크립트는 이 파일에서 읽고, 값은 절대 출력·공개 저장소 커밋 금지. 관세청 수출입 통계 요청 시 사용.

## Interest ← Diary 시나리오 자동 동기화 (2026-11-07)
- `interest_sync.py`(stock-valuation 루트, 맥에서 실행): Diary 「종목 시나리오」(보관·현금 제외) 종목을 invest-private `interest/watchlist.json` 에 넣고 뺀다. 자동 추가분은 `"auto":"diary"` 표시, 손으로 넣은 종목은 건드리지 않음. 섹터는 SV `sector` → SECTOR_MAP, 없으면 `scenario`(📝 시나리오 종목) 섹터.
- 매일 06:00 「Daily watchlist news brief」 Step 0 에서 실행 → 그날 브리핑부터 반영. 수동: `python3 -I interest_sync.py [--dry-run]`.

## 🗓 Schedule 탭 (2026-11-08)
- `schedule/index.html`(same-origin iframe). 오늘(타임라인+체크)·주간·월간 달력·루틴 관리. 데이터 로컬 `sv_schedule_v1`, 변경 시 `sv_schedule_dirty=1`.
- 저장: 대시보드 「☁️ 커밋 & 푸시」 5단계가 invest-private `sv/schedule.json` 에 PUT. 페이지 로드 시 GitHub 쪽 updatedAt 이 더 새것이고 로컬 dirty 가 아니면 받아온다.
- 항목: {id,title,icon,kind:daily|weekly|monthly|once,days[0=일..6],doms[1..31|'last'],date,start,end,color,note}. 완료 기록 done[YYYY-MM-DD][id]. 처음엔 예시 루틴 8개가 들어 있음(수정·삭제 자유).
- KR 스크리너 즐겨찾기·메모·읽음(`screener_*` localStorage) 도 같은 버튼 4단계에서 `screener/screener_favs.json` 으로 올린다 (자동 저장 없음, 2026-11-08).

## 🔔 다이어리 가격 알림 — price_alert.py (2026-12-17)
- Diary 「종목 시나리오」의 안전마진가(safePx)·매도 주가(sellPx)에 현재가(`sv/stocks.json` price_native)가 닿으면 텔레그램 봇으로 알림. 보관·현금 제외. Claude 토큰 0.
- 실행: `price-update` 릴레이가 장중 10분마다 시세 갱신 직후 호출. 바로 확인하려면 Actions → `price-alert` → Run workflow.
- Secrets(stock-valuation 저장소): `TG_BOT_TOKEN`(BotFather 가 준 봇 토큰) 하나면 된다. 받는 대화방은 첫 실행 때 봇에게 가장 최근에 1:1 로 말 건 사람으로 잡아 `sv/alert_state.json` 의 chat_id 에 고정(`TG_CHAT_ID` Secret 을 넣으면 그쪽이 우선). 값은 코드·로그에 넣지 않는다.
- 규칙: 도달(<=안전 / >=매도)·근접(3% 이내) 구간에 '들어온 순간' 1회. 벗어났다(1% 여유) 다시 들어오면 재알림, 같은 종목·종류는 하루 1번. 상태는 invest-private `sv/alert_state.json`(지우면 첫 실행처럼 현재 구간 종목을 한 번에 다시 보냄).
- 추가 알림(2026-12-17): 도달 구간에 머무는 동안 기준가에서 10%·20%·30%… 더 벌어질 때마다 단계별 1회(구간 이탈 시 초기화, 상태의 step). 매주 월요일 KST 08시 이후 첫 실행에 구간 안 종목 전체 요약 1회(상태의 weekly).
- 급등락(2026-12-17): 시나리오 종목(기준가 없어도)의 당일 등락률(`price_change_pct`)이 ±5%·±10%·±15%… 를 넘을 때마다 방향·단계별 거래일당 1회. 그 종목 시장이 열린 시간에만 판정(KR 09:00~15:50, US 22:30~07:20 KST). 상태의 mv.
- 52주 신고가·신저가(2026-12-17): 현재가가 `val.hi52`/`lo52`(전일까지, 매일 저녁 갱신)를 장중에 넘으면 방향별 거래일당 1회. 급등락과 같은 조건(장중 + 그날 첫 확인 뒤 시세 변동)에서만 판정. 상태의 mv.hi / mv.lo.
- 시험 발송: Actions → price-alert → Run workflow 에서 「시험 발송」 체크 → 종류별 예시 메시지만 보내고 상태는 그대로(ALERT_SAMPLE=true).
- 실제 신호 다시 보내기: Run workflow 에서 「실제 신호 다시 보내기」 체크 → 구간 기록을 비우고 지금 구간 안 종목 전체를 한 번 더 전송(ALERT_RESEND=true, 받는 대화방 유지).
- 매도가 이탈(2026-12-17): 매도 주가 이상이던 종목이 매도 주가의 -1% 아래로 내려오면 「매도가 아래로 내려옴」 1회(하루 1번, sent.sellout).
- 매수가 이탈(2026-12-17): 안전마진가 이하이던 종목이 안전마진가의 +1% 위로 올라오면 「안전마진가 위로 올라옴」 1회(하루 1번, sent.buyout).
- 시험: `python3 price_alert.py --dry diary.json stocks.json [state.json]` (전송·저장 없음). 주간 요약 미리보기는 끝에 `--weekly`.
