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

- **httpx 먼저, 실패 시 Playwright(차단은 제외)**: 대부분 서버 렌더링이라 httpx로 충분하고, 브라우저는 JS로 그리는 사이트에만 사용
- **노션 열을 DB 스키마에서 읽어 매핑**: 열 이름을 고정하면 구성이 다른 DB를 연결할 수 없음
- **앱 안 스케줄러 없음**: cron, 작업 스케줄러의 `curl` 호출로 충분

## 기능

### 링크 저장

- 공고 링크를 붙여넣으면 수집해 노션에 저장, 여러 개도 한 번에 접수
- 이미 있는 공고는 저장하지 않음
- 사람인, 잡코리아, 원티드 포함 13곳은 전용 파서, 그 밖의 채용 사이트는 범용 파서

### 자동 담기

- 최대 13개 사이트의 검색 목록에서 공고 수집
- 근무지, 경력, 고용 형태, 제외 단어, 필수 단어 등으로 선별
- 조건 보관, 미리보기, 제외 사유 확인, "그래도 담기" 지원
<!-- - cron 등에서 API 호출로 예약 실행 -->

### 마감 확인

- 저장한 공고의 원문을 다시 확인해 마감, 마감일 변경, 원문 없음 표시
- 마감 확인 화면(`/deadlines`, 태블릿과 데스크톱)에서 진행 중 공고 전체를 한 번에 확인("종료", "불합격" 제외). 확인 중에 중지 가능
- 마감 공고는 종료 처리하거나 노션에서 삭제

### 노션 스키마 매핑

- DB 스키마를 읽어 열 이름이 달라도 연결
- 내 기술 단어와 비교해 직무적합성(최상, 상, 중, 하) 판정

자세한 설명은 [기능 설명](docs/features.md) 참고

## 로컬 실행

### 노션 준비 (한 번만)

1. https://app.notion.com/developers/connections 에서 connection 생성(API token)
2. 토큰(`ntn_...`)을 `.env`의 `NOTION_TOKEN=`에 입력
3. 두 DB가 있는 페이지의 `•••` → 연결 → 연결 추가하기로 connection 추가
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

<!-- ### 자동 담기 예약

```bash
# WSL cron (crontab -e)
CRON_TZ=Asia/Seoul
30 9 * * * curl -fsS -X POST http://localhost:8765/api/v1/collect
# 보관한 조건으로 실행: 현재 설정은 그대로 두고 이번 실행만 그 조건을 쓴다
0 18 * * 1-5 curl -fsS -X POST http://localhost:8765/api/v1/collect -H 'Content-Type: application/json' -d '{"preset":"백엔드 신입"}'
``` -->

## 참고한 공개 자료

자동 담기의 공고 찾기는 아래 공개 자료의 아이디어를 참고해 jobdama 구조에 맞게 새로 썼어요. 코드를 그대로 옮기지 않았어요.

- [Whosekey-Labs/kr-career-skill](https://github.com/Whosekey-Labs/kr-career-skill) (MIT) — 추가 사이트의 목록 요청 방식, 검색어 여러 개로 찾기, 경력 범위(최소~최대 연차)와 세부 지역으로 거르기
