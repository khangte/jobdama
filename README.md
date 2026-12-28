# jobdama

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)
![httpx](https://img.shields.io/badge/httpx-0.28-1F6FEB)
![Playwright](https://img.shields.io/badge/Playwright-1.64-2EAD33?logo=playwright&logoColor=white)
![Notion API](https://img.shields.io/badge/Notion%20API-notion--client%203.1-000000?logo=notion&logoColor=white)
![Docker](https://img.shields.io/badge/Docker%20Compose-local-2496ED?logo=docker&logoColor=white)

채용공고 링크나 채용 사이트 검색 목록에서 공고를 수집해, 노션 "채용 지원 관리 DB"에 같은 형식의 페이지로 저장하는 로컬 웹입니다.

공고마다 링크를 복사하고, 노션 페이지를 만들고, 기업과 마감일과 경력을 손으로 입력하던 작업을 자동화했습니다.

**개발 기간** 2026.11 ~ 진행 중

## 아키텍처

![아키텍처](docs/architecture/architecture.png)

## 기술 스택

| 항목       | 내용                                     |
| ---------- | ---------------------------------------- |
| 웹         | Python 3.12, FastAPI, Jinja2             |
| 수집, 파싱 | httpx, Playwright (Chromium), selectolax |
| 저장       | Notion API (`notion-client`)             |
| 실행 환경  | Docker Compose, uv                       |

### 기술 선택 이유

- **httpx 먼저, 실패 시 Playwright**: 대부분 서버 렌더링이라 httpx로 충분하고, 브라우저는 JS로 그리는 사이트에만 사용
- **노션 열을 DB 스키마에서 읽어 매핑**: 열 이름을 고정하면 구성이 다른 DB를 연결할 수 없음
- **앱 안 스케줄러 없음**: cron, 작업 스케줄러의 `curl` 호출로 충분

## 기능

### 링크 저장

공고 링크를 붙여넣으면 바로 수집해 노션에 저장합니다. 링크 여러 개를 한 번에 붙여넣으면 하나씩 접수합니다. 왼쪽 패널의 3단계(링크 붙여넣기 → 내용 가져오기 → 노션에서 이어서 관리)가 진행에 맞춰 바뀌고, 실패하면 가져오는 단계가 빨갛게 남습니다. 같은 공고가 이미 있으면 저장하지 않고, 본문을 찾지 못한 공고(이미지형 등)는 확인된 속성만 저장합니다.

저장한 공고 카드에서 원문의 모집 여부와 마감일을 다시 확인하고, 마감일이 바뀌었으면 버튼으로 노션 마감일 열만 고칩니다.

지원 사이트: 사람인, 잡코리아, 원티드, 인크루트, 점핏, 그리팅, 자소설닷컴, 캐치. 그 밖의 기업 채용 사이트는 범용 파서(JSON-LD, 메타, 본문 제목)로 처리합니다.

### 자동 담기

- 기본은 사람인, 잡코리아, 원티드, 인크루트, 점핏, 캐치 검색 목록에서 사이트당 최대 20건을 가져옴. 화면에서 자소설닷컴, 랠릿, 고용24, 리멤버, 링크드인, 피플앤잡, OKKY까지 13곳 중에서 고름
- 마감, 근무지, 경력, 고용 형태, 제목 제외 단어, 검색어 일치, 본문 필수 단어로 걸러 저장
- 검색어 일치(`keyword_match`, 기본 켬): 그 공고를 찾은 검색어의 단어가 공고명·주요 업무·자격 요건에 있어야 함
- 검색어 일치와 본문 필수 단어는 공고명·주요 업무·자격 요건에서만 찾음. 우대 사항만으로는 통과하지 않음
- 본문 제외 단어(`body_exclude_words`, 기본 없음): 주요 업무·자격 요건에 있으면 제외. `exclude_unless_required`(기본 켬)면 필수 단어가 함께 있을 때는 남김
- 병역특례 단어가 제외 목록에 있어도 "병역특례 지원 가능", "전문연구요원 가능"처럼 일반 지원자도 지원할 수 있는 공고는 통과
- 동의어(`synonyms`): 한 줄이 한 묶음. 모든 단어 칸에 적용하고 대소문자·공백·하이픈·가운뎃점은 무시함. 사이트 검색 요청은 늘리지 않음
- 지역 조건이 있을 때 재택·원격만 적힌 공고는 회사 주소가 그 지역일 때만 저장함(주소가 없으면 "근무지 확인 불가"). 근무지역 열에는 회사 주소를, 본문 근무지에는 원문 뒤에 "(재택 근무)"를 넣음. "지역무관·전국"은 그대로 통과
- 파견·채용대행·헤드헌팅 회사의 공고는 공고명 앞에 `[파견/대행]`을 붙이고 근무지는 게시 회사 주소가 아니라 공고에 적힌 근무지를 씀
- 조건은 화면 /collect에서 바꾸고 `data/collect_settings.json`에 저장
- 화면은 태블릿 이상에서 담기 조건을 요약 한 줄로 접어 두고 `조건 편집`으로 펼침. 데스크톱(1100px 이상)에서는 왼쪽에 담기 실행과 최근 실행, 오른쪽에 조건·집계·결과를 둠
- 자주 쓰는 조건은 이름을 붙여 보관하고(`data/collect_presets.json`, 최대 20개) 불러오기. 불러온 조건은 저장해야 실행에 적용
- 보관한 조건은 현재 설정을 바꾸지 않고 바로 실행. 화면의 실행 조건에서 고르거나 cron에서 `preset`으로 지정
- 결과 화면에서 최근 실행 기록과 제외 사유별 공고를 보고, 제외·실패한 공고는 "그래도 담기"로 다시 저장
- 같은 URL이나 같은 기업·공고명 항목의 지원 단계가 "종료"이고 새 공고가 조건을 통과하면, 새로 만들지 않고 그 페이지의 속성과 본문을 갱신하고 지원 단계를 "시작 전"으로 되돌림. 본문에 직접 적은 메모는 지워짐. 하위 페이지·데이터베이스가 있으면 건너뜀. 미리보기에서는 "종료 항목 갱신 대상"으로만 표시
- 실행을 시작할 때 노션의 공고 URL을 한 번 읽어, 이미 저장한 공고를 뺀 뒤 사이트당 최대 건수를 자름. 뺀 공고는 "이미 있음"에 표시
- 조건에 맞지 않아 제외한 공고는 `data/collect_skipped.json`에 30일 동안 기억해 같은 조건의 다음 실행에서 다시 받지 않고, 사이트별 집계에 "이전에 제외 N건"으로 표시. 선별 조건이 바뀌거나 새 검색어로 찾은 공고는 다시 검사함. "확인 불가"로 제외했거나 수집에 실패한 공고는 기억하지 않음. 미리보기는 기억을 읽기만 함
- 차단되거나 연속으로 실패하면 그 사이트를 중단. 인크루트는 접속 인증(HTTP 520)을 요구하면 바로 중단하고 휴대폰 인증 안내 표시

#### 설정 예시

기본 제외 단어는 직무와 무관한 것(시니어·팀장·강사·영업·병특)뿐이고 본문 필수 단어는 비어 있습니다. 직무별 값은 화면에서 넣고 "조건 보관"으로 저장해 씁니다. 아래는 Python 백엔드·데이터 엔지니어 예시입니다.

| 칸 | 값 |
| --- | --- |
| 검색어 | `python, 데이터 엔지니어` |
| 공고명 제외 단어 | `프론트엔드, 웹퍼블리셔, 퍼블리셔, 풀스택, 디자이너, UI, UX, ios, android, 안드로이드, 로봇, robot, 제품 개발, 반도체, CAE, QA, 검증, 검수, 품질, 품질보증, 공정, 기획, 인사담당, 인사팀, 총무, 법무, 사무, 재무, 회계, 펀드, CS, 고객센터, 의학` |
| 본문 필수 신호 | `python, django, fastapi, flask, 데이터 엔지니어, 데이터 엔지니어링, etl, elt, 데이터 파이프라인` |
| 본문 제외 단어 | `spring, kotlin, nestjs` |
| 직무 판별 | `데이터 엔지니어: 데이터 엔지니어, etl, 데이터 파이프라인` / `백엔드 개발 Python: python, fastapi, django` |

현장 지원(FDE) 공고를 빼려면 공고명 제외 단어에 `fde, forward deployed, 포워드 디플로이드, 고객사 상주`를 더합니다.

### 노션 스키마 매핑

시작 시 DB 스키마를 읽어 열 형식과 이름 키워드로 값을 넣을 열을 정합니다. 열 이름이 달라도 연결됩니다.

| 값        | 이름 키워드                                                   |
| --------- | ------------------------------------------------------------- |
| 공고명    | 제목 열                                                       |
| 기업      | `기업, 회사, company` (관계형이면 관심 기업 리스트 DB에 연결) |
| URL       | `url, 링크, link`                                             |
| 마감일    | `마감, deadline, due`                                         |
| 경력      | `경력, career, 연차, experience`                              |
| 지원 단계 | `단계, 상태, stage, status`                                   |
| 직무      | `직무, job, position` (선택·다중 선택·텍스트)                 |
| 직무적합성 | `적합, fit` (선택·텍스트)                                     |

직무와 직무적합성은 자동 담기에서만 채웁니다. 직무 값(`job_labels`)이 DB의 기존 옵션에 없으면 노션이 새 옵션을 만듭니다. 직무적합성은 내 기술 단어(`my_skills`)가 있고 공고에 주요 업무와 자격 요건이 모두 있을 때만 매깁니다.

- 최상: 3개 이상 일치, 최소 경력이 설정 경력 하한 이하
- 상: 2개 이상 일치, 최소 경력이 하한+1년 이하
- 중: 1개 이상 일치(경력이 더 높아 위 등급이 못 되는 경우 포함)
- 하: 일치 없음

일치 개수 기준(3/2/1)은 화면에서 바꿀 수 있습니다.

## 로컬 실행

### 노션 준비 (한 번만)

1. https://app.notion.com/developers/connections 에서 connection 생성(API token)
2. 토큰(`ntn_...`)을 `.env`의 `NOTION_TOKEN=`에 입력
3. 두 DB가 있는 페이지의 `···` → 연결 → 연결 추가하기로 connection 추가
4. 채용 지원 관리 DB 링크를 `.env`의 `JOB_DATA_SOURCE_ID=`에 입력

### 도커 실행

```bash
cp .env.example .env && nano .env      # 처음 한 번
mkdir -p data snapshots                # 처음 한 번
docker compose up -d --build
```

접속 주소는 **<http://localhost:8765>** 입니다.

### uv 실행

```bash
cp .env.example .env && nano .env                 # 처음 한 번
uv sync                                           # 의존성 설치
uv run playwright install --only-shell chromium   # 처음 한 번
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

접속 주소는 도커와 같은 **<http://localhost:8765>** 입니다.

### 자동 담기 예약

```bash
# WSL cron (crontab -e)
CRON_TZ=Asia/Seoul
30 9 * * * curl -fsS -X POST http://localhost:8765/api/v1/collect
# 보관한 조건으로 실행: 현재 설정은 그대로 두고 이번 실행만 그 조건을 쓴다
0 18 * * 1-5 curl -fsS -X POST http://localhost:8765/api/v1/collect -H 'Content-Type: application/json' -d '{"preset":"백엔드 신입"}'
```

## 참고한 공개 자료

자동 담기의 공고 찾기는 아래 공개 자료의 아이디어를 참고해 jobdama 구조에 맞게 새로 썼어요. 코드를 그대로 옮기지 않았어요.

- [Whosekey-Labs/kr-career-skill](https://github.com/Whosekey-Labs/kr-career-skill) (MIT) — 추가 사이트의 목록 요청 방식, 검색어 여러 개로 찾기, 경력 범위(최소~최대 연차)와 세부 지역으로 거르기
