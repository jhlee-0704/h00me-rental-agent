# h00me-rental-agent

신혼부부 자격 기준 서울 공공임대 공고를 매일 확인해 **자격 판정 + 선호 적합도(0–100)** 를 계산하고,
결과를 **디스코드**로 보내는 개인용 에이전트. 개인 PC(국내 IP)에서 실행하는 것을 기본으로 한다.

```
수집   서울주거포털(SH·LH 목록) · SH 원문(상세·첨부) · LH 공공데이터 API(국내 IP+키) · 청년안심주택(목록·PDF)
분류   사업 유형(제목·정책코드) → 자치구(제목·주소·단지명, 동→구 1,075개)
추출   첨부 PDF/XLSX 표 → 신혼부부 세대(단지·주소·전용면적·보증금/월세 옵션)
판정   config/rules.yaml (2026 기준, 출처 표기) × config/profile.yaml → 적합/경계/미확인/부적합 + 순위·가점 + 유리한 신청 명의
점수   위치·역 도보·면적·방·비용·사업 선호 가중합 → reports/YYYY-MM-DD.md + 디스코드
```

## 1. 설치 (최초 1회)

Python 3.10 이상, git 필요.

```bash
git clone https://github.com/jhlee-0704/h00me-rental-agent.git
cd h00me-rental-agent
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                                  # Windows: copy .env.example .env
cp config/profile.example.yaml config/profile.yaml    # Windows: copy ...
```

### conda를 쓰는 경우 (venv 대신)

Miniconda/Anaconda 설치 후 — 윈도우는 **Anaconda Prompt** 또는 `conda init powershell` 후 새 PowerShell에서:

```bash
conda create -n rental python=3.12 -y
conda activate rental
cd h00me-rental-agent
python -m pip install -r requirements.txt
```
이후 모든 명령은 `conda activate rental` 상태에서 실행. 예약 등록(4절)도 **환경을 켠 상태에서** 실행하면
그 환경의 파이썬 경로가 작업에 기록된다(직접 지정: 윈도우 `-Python <경로>`, 맥 `PYTHON=<경로> bash ...`).

## 2. 설정

### 2-1. 디스코드 (둘 중 하나)

**봇 (권장)**
1. https://discord.com/developers/applications → New Application → 이름 입력
2. 왼쪽 **Bot** → **Reset Token** → 토큰 복사 → `.env`의 `DISCORD_BOT_TOKEN`
3. 왼쪽 **OAuth2 → URL Generator** → Scopes: `bot` → Bot Permissions: `View Channels`, `Send Messages`, `Embed Links`, `Attach Files` → 생성된 URL 열어 내 서버에 초대
4. 디스코드 앱 **설정 → 고급 → 개발자 모드** 켜기
   - 채널로 받기: 채널 우클릭 → **채널 ID 복사** → `DISCORD_CHANNEL_ID`
   - DM으로 받기: 내 프로필 우클릭 → **사용자 ID 복사** → `DISCORD_USER_ID` (봇과 같은 서버에 있어야 함)

**웹훅 (봇 없이)**: 서버 설정 → 연동 → 웹후크 → 새 웹후크 → 채널 선택 → URL 복사 → `DISCORD_WEBHOOK_URL`

토큰·URL은 비밀번호와 같다. 채팅·저장소에 붙여넣지 말 것(`.env`는 git 제외).

### 2-2. LH API 키 (권장, 국내 IP에서만 동작)
1. https://www.data.go.kr 로그인 → "한국토지주택공사_분양임대공고문 조회 서비스" 검색 → **활용신청**
2. 마이페이지 → 개발계정 → **일반 인증키(Decoding)** 복사 → `.env`의 `LH_API_KEY`
   (승인 직후 1~2시간은 'SERVICE KEY IS NOT REGISTERED' 응답이 날 수 있음)

키가 없어도 국내 IP면 LH 청약플러스 웹페이지에서 공고 상세·첨부를 받아 세대를 추출한다(목록은 서울주거포털 미러).
키가 있으면 LH 공식 API로 목록(서울·경기·인천)과 단지·주택형별 공급정보까지 받아, 첨부 PDF 추출이 실패해도 세대 정보가 남는다.

### 2-3. 선택: 카카오 REST API 키
https://developers.kakao.com → 내 애플리케이션 → 앱 추가 → REST API 키 → `KAKAO_REST_API_KEY`.
있으면 단지 주소를 건물 단위로 좌표화해 **역 도보시간**을 계산한다(없으면 청년안심주택만 '역 350m 이내' 규정으로 계산).

### 2-5. 선택: 노션 페이지로 리포트 받기
1. https://www.notion.so/profile/integrations → **새 통합** → 유형 **내부**, 워크스페이스 선택 → 저장 →
   **내부 통합 시크릿** 복사 → `.env`의 `NOTION_TOKEN`
2. 노션에 리포트를 모을 페이지(예: "공공임대 리포트")를 만들고, 오른쪽 위 **··· → 연결 → 방금 만든 통합** 추가
3. 그 페이지의 **링크 복사** → `.env`의 `NOTION_PARENT_PAGE_ID` (링크 그대로 넣어도 됨)
4. `python -m rental_agent doctor`에서 `노션` 줄이 OK인지 확인

`run --notify` 때마다 그 페이지 아래에 **공공임대 브리핑 YYYY-MM-DD** 하위 페이지가 생기고, 디스코드 요약에 링크가 붙는다.
같은 날 다시 실행하면 그날 페이지를 새로 만든다(이전 것은 노션 휴지통). 노션이 실패해도 디스코드 전송은 계속된다.

### 2-4. 프로필·선호
- `config/profile.yaml`: 묶음 형식 — 세대 공통 `household`(혼인·자녀·거주구), `income`(부부합산 세전·실수령·맞벌이),
  `assets`(현금·총자산·차), `housing`(무주택·처분일), `extras` + 개인별 `me`/`spouse`
  (`name`, `birth_date`, `seoul_since`, `district_since`, `subscription: {opened, payments}` — 통장 없으면 `null`).
  총자산(비우면 현금), 무주택 기산일, 청약 가입기간(가입일 없으면 납입회차)은 자동 계산. `applicant:`(예전 이름)와 평면 형식도 읽힌다.
- `config/preferences.yaml`: 제외 자치구, 역 도보 분, 최소 전용면적, 방 수, **예산**, 가중치, 경기 인접 시 포함 여부.

## 3. 점검 → 테스트 → 실행

```bash
python -m rental_agent doctor        # 패키지·출구 IP·각 사이트·LH/카카오 키·디스코드 점검
python -m rental_agent notify-test   # 디스코드 테스트 메시지
python -m rental_agent run --print   # 리포트 출력(디스코드 전송 없음)
python -m rental_agent run --notify  # 리포트 + 디스코드 전송
```

## 4. 매일 자동 실행

| OS | 등록 |
|---|---|
| Windows | `powershell -ExecutionPolicy Bypass -File ops\windows\register_task.ps1 -Time 18:40` |
| macOS | `bash ops/macos/install_launchd.sh 18 40` |
| Linux | `ops/linux/crontab.example` 참고해 `crontab -e` |

- 예정 시각에 PC가 꺼져 있으면: Windows는 켜진 뒤 실행(StartWhenAvailable), macOS는 깨어난 뒤 1회 실행.
- 로그: `logs/agent.log`. 실행이 예외로 실패하면 디스코드로 실패 알림을 보낸다.
- `NOTIFY_POLICY=changes`로 두면 신규·변경·마감 3일 이내 공고가 있을 때만 전송.

## 5. 업데이트

```bash
git pull
pip install -r requirements.txt
```
`config/profile.yaml`, `.env`, `data/state.json`(본 공고 기록)은 git이 건드리지 않는다.

## 6. 예산·월 부담 계산

- 개인 금액은 `config/profile.yaml`(커밋 안 됨): `assets.cash`(현금), `income.net_monthly`(부부 월 실수령).
  - 자기자금 = assets.cash − 비상금(2,000만) − 이사·입주비(500만)
  - 권장/상한 총 주거비 = 월 실수령 × 20% / 25% (`preferences.yaml`의 비율로 조정)
  - 버팀목 금리 구간 = `income.gross_monthly` × 12
- 대출 = max(0, 보증금 − 자기자금). **신혼부부 전용 버팀목** 우선: 보증금 ≤ 4억, 대출 ≤ min(2.5억, 보증금×80%),
  금리는 부부 연소득(세전)×보증금 구간표(1.9~3.3%). 불가 시 시중은행(4.0% 가정, 한도 4억)으로 표시.
- **월 부담금액 = 월세 + 대출 납입금** (관리비 별도 표시). 두 기준을 함께 보여준다:
  이자만(버팀목 만기일시) / 원리금균등(기본 10년). 점수는 `score_basis`(기본 이자만)로 계산.
- **월세 최소화**: 월세→보증금 전환이 가능한 공고는 전환 한도·이율(공고문에서 자동 인식, 없으면 사업별 기본값)로
  자기자금+대출 한도 안에서 보증금을 최대한 늘린 옵션을 만든다. 전환이율(6~6.7%) > 버팀목 금리(≈3%)이므로 보통 월 부담도 줄어든다.
  LH 공고문의 `(+)최대전환` 행은 그대로 사용.

## 7. 판정·점수 정의

- 소득 한도 = 기준소득(가구원 수) × (기준% + 2인 가구 가산%p + 출생가산%p) / 100. 맞벌이는 사업별 상향%.
  기준소득: 2025년도 도시근로자 가구원수별 월평균소득(2026 공고), 통합공공임대만 2026 기준 중위소득.
- 상태: 적합(PASS) / 경계(WARN: 여유 5% 미만·후순위) / 미확인(입력 누락·규칙 미검증) / 부적합(FAIL). 전체 = 최악값.
- 점수 = 100·Σwᵢsᵢ/Σwᵢ (자격 .25, 위치 .15, 역 .15, 면적 .10, 방 .10, 비용 .15, 사업 .10).
- 역 도보 = 직선거리 × 1.3 ÷ 75 m/분 (15분 ⇔ 직선 865 m). 역 좌표: Wikidata(499개 역).
- 하드 제외: 자격 부적합(나·배우자 어느 명의로도), 제외 자치구, 신혼부부 대상 아님/분양, 관심 지역 외.
- **신청 명의(나 vs 배우자)**: 공고마다 나·배우자를 각각 신청자로 판정해 키
  (자격 상태, 순위, −가점, 부적합·미확인·경계 항목 수, 동점 처리 값)가 작은 쪽을 추천. 같으면 '무관'.
  - 신청자 본인 값: 연령(청년안심 19~39세 "신청자만 해당"), 청약통장(본인 명의만 인정), 서울·자치구 거주기간, 무주택 기산일(신청자 만30세).
  - 예외: 행복주택 청약통장 요건은 본인·배우자 중 1인, 미리내집 청약 가점은 부부 납입회차 합산. 소득·자산·무주택 여부는 세대 기준.
  - LH 행복주택은 1순위 내 추첨(배점 없음) → 명의 무관. 자치구 맞춤형은 강북구 공고 배점(구 거주·연령·수급·자녀·장애, 동점 시 전입일→연령) 적용.

## 8. 규칙 커버리지 (`config/rules.yaml`, 2026-11-07 기준)

| 사업 | 소득(2인 가산 전) | 자산 | 근거 |
|---|---|---|---|
| 장기전세Ⅱ 미리내집 | 60㎡↓ 120%(맞벌이 180%), 우선배정 100%(150%), 60㎡↑ 150%(200%) | 6.62억 / 차 4,542만 | SH 안내 요약 + 서울시 규칙 |
| 장기전세Ⅰ | 60㎡↓ 105%(140%), 60~85㎡ 150%(200%) | 6.62억 | 서울시 규칙 |
| 행복주택·신혼희망타운 행복 | 100%(120%), 2인 +10%p, 출생 +10/20%p | 3.45억 / 4,542만 | 시행규칙 별표5 + LH 공고 |
| 국민임대 신혼 우선 | 면적별 50→70 / 70 / 100%, 맞벌이 상향 없음 | 3.45억 | 시행규칙 별표4 |
| 통합공공임대 | 중위소득 150%(180%), 우선 100% | 3.45억 | 별표5의2 + LH 공고 |
| 매입Ⅰ·전세Ⅰ·청년안심 공공Ⅰ | 70%(90%), 2인 +10%p | 3.45억 / 4,542만 | 공고 원문 + 매입 지침 |
| 매입Ⅱ·전세Ⅱ·일반주택형 미리내집·청년안심 공공Ⅱ | 130%(200%), 2인 +10%p | 3.62억(차 합산) | 공고 원문 + 지침 |
| 신혼부부 수요자맞춤형(SH) | 50%↓(자산 2.45억) / 100% | 구간별 | 강북구 공고 원문(2026-10-26) |
| 청년안심 민간 특별공급 | 100/110/120% 순위, 일반공급 소득 무관 | 3.45억(특공) | 공고 원문 |

출생가산: 2023-03-28 이후 출생(태아 포함) 자녀 1명 → 자산 3.79억/차 4,996만, 2명+ → 4.13억/5,451만(국민임대형).
검증: `python -m unittest discover -s tests` — 엔진 산출 한도 10개가 공고·법령 공표 금액과 원 단위 일치.

## 9. 알려진 한계

- LH: 청약플러스 상세·첨부는 HTML로 수집(키 불필요, 2026-11-22 확인). 접속 환경에 따라 263바이트 임시페이지가 오면 목록만 판정.
  공공데이터포털 API(`LH_API_KEY`)는 선택 사항이며 국내 IP에서만 응답.
- SH는 사이트가 `curl` 요청을 막지만 이 에이전트의 요청(정직한 User-Agent)은 허용됨. 첨부는 SH 페이지의 자체 다운로드 경로 사용.
- PDF 표 추출은 레이아웃 휴리스틱. 신청 전 공고문 원문 확인 필수. 자치구는 하드 필터이므로 위치 추정이 불확실하면 '미상'으로 둔다.
- 투룸 여부는 신혼·신생아 매입임대(지침상 방 2개 이상)만 확정, 나머지는 면적으로 추정.
