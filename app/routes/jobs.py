"""공고 등록·목록 화면과 API, 상태 확인."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from app.collect_runner import AlreadyRunning, NotionNotReady
from app.notion.errors import NotionError, describe_error
from app.routes.career_site_directory import CAREER_SITES
from app.routes.deps import ServiceDep, StateDep, SweeperDep, foreign_origin, templates, plain_error
from app.service import DeadlineMismatch

pages = APIRouter()  # 화면(/, /jobs, /deadlines)과 /health. API 접두사는 main에서 붙인다
api = APIRouter()

@pages.get("/sites", response_class=HTMLResponse)
async def career_sites(request: Request):
    """채용 사이트 바로가기 화면을 표시한다."""
    return templates.TemplateResponse(request, "sites.html", {"sites": CAREER_SITES})


class SubmitIn(BaseModel):
    """공고 URL 등록 요청 본문."""

    url: str


@pages.get("/", response_class=HTMLResponse)
async def index(request: Request, s: StateDep):
    """메인 화면."""
    return templates.TemplateResponse(request, "index.html", {"jobs": s.service.recent(s.settings.max_jobs_shown)})


@api.post("/jobs", status_code=202)
async def submit(body: SubmitIn, service: ServiceDep):
    """공고 URL을 받아 백그라운드 저장을 시작한다."""
    job = service.submit(body.url)
    return job.to_dict()


@api.get("/jobs")
async def list_jobs(s: StateDep):
    """최근 공고 처리 목록."""
    # display_message는 화면용(자동 담기의 다시 시도 결과). message는 원문 그대로 둔다
    return [{**j.to_dict(), "display_message": plain_error(j.message)} for j in s.service.recent(s.settings.max_jobs_shown)]


class DeadlineIn(BaseModel):
    """노션 마감일 고치기 요청 본문. 마지막 확인에서 나온 마감일과 같아야 쓴다."""

    deadline: date


class CloseIn(BaseModel):
    """마감한 공고 처리 요청 본문."""

    action: Literal["end", "trash"]


def _saved_job(service, sweeper, job_id: str):
    """마감 확인 대상 작업(접수한 공고나 일괄 확인한 공고), 아니면 오류 응답."""
    job = service.jobs.get(job_id) or (sweeper and sweeper.find(job_id))
    if not job:
        return None, JSONResponse({"problems": ["공고를 찾지 못함: 서버를 다시 시작하면 목록이 비워짐"]}, status_code=404)
    if not (job.page_id and job.normalized_url):
        return None, JSONResponse({"problems": ["Notion에 저장한 공고만 확인할 수 있음"]}, status_code=409)
    if not service.notion_ready:
        return None, JSONResponse({"problems": ["노션 미연결: 먼저 노션을 연결"]}, status_code=503)
    return job, None


@api.post("/jobs/{job_id}/deadline-check")
async def check_deadline(request: Request, job_id: str, service: ServiceDep, sweeper: SweeperDep):
    """저장한 공고 원문을 다시 받아 마감 상태를 확인한다. 노션에는 쓰지 않는다."""
    if denied := foreign_origin(request):
        return denied
    job, error = _saved_job(service, sweeper, job_id)
    # 일괄 확인한 공고는 다시 확인할 때도 같은 호스트 간격을 지킨다
    return error or await service.check_deadline(job, None if job_id in service.jobs else sweeper.collector)


@api.post("/jobs/{job_id}/deadline")
async def update_deadline(request: Request, job_id: str, body: DeadlineIn, service: ServiceDep, sweeper: SweeperDep):
    """마지막 확인에서 바뀐 마감일을 노션 마감일 열에만 쓴다."""
    if denied := foreign_origin(request):
        return denied
    job, error = _saved_job(service, sweeper, job_id)
    if error:
        return error
    try:
        return await service.update_deadline(job, body.deadline.isoformat())
    except DeadlineMismatch as e:
        return JSONResponse({"problems": [str(e)]}, status_code=409)
    except Exception as e:
        return JSONResponse({"problems": [f"Notion 마감일을 고치지 못함 ({describe_error(e)})"]}, status_code=502)


@api.post("/jobs/{job_id}/close")
async def close_posting(request: Request, job_id: str, body: CloseIn, service: ServiceDep, sweeper: SweeperDep):
    """마감으로 확인한 공고를 종료 처리하거나 노션 휴지통으로 보낸다."""
    if denied := foreign_origin(request):
        return denied
    job, error = _saved_job(service, sweeper, job_id)
    if error:
        return error
    try:
        return await service.close_posting(job, body.action)
    except DeadlineMismatch as e:
        return JSONResponse({"problems": [str(e)]}, status_code=409)
    except NotionError as e:
        return JSONResponse({"problems": [str(e)]}, status_code=502)
    except Exception as e:
        return JSONResponse({"problems": [f"Notion 공고를 처리하지 못함 ({describe_error(e)})"]}, status_code=502)


@api.post("/deadlines/check", status_code=202)
async def start_deadline_sweep(request: Request, sweeper: SweeperDep):
    """Notion에 저장한 진행 중 공고 전체의 마감 확인을 백그라운드로 시작한다. 노션에는 쓰지 않는다."""
    if denied := foreign_origin(request):
        return denied
    try:
        sweeper.start()
    except AlreadyRunning:
        return JSONResponse({"problems": ["이미 마감 확인이 실행 중"]}, status_code=409)
    except NotionNotReady:
        return JSONResponse({"problems": ["노션 미연결: 먼저 노션을 연결"]}, status_code=503)
    return {"running": True}


@api.post("/deadlines/stop", status_code=202)
async def stop_deadline_sweep(request: Request, sweeper: SweeperDep):
    """실행 중인 마감 확인을 지금 확인 중인 공고까지만 하고 멈추게 한다."""
    if denied := foreign_origin(request):
        return denied
    if not sweeper.stop():
        return JSONResponse({"problems": ["실행 중인 마감 확인 없음"]}, status_code=409)
    return {"stopping": True}


@pages.get("/deadlines", response_class=HTMLResponse)
async def deadlines_page(request: Request, sweeper: SweeperDep):
    """진행 중 공고 마감 확인 화면."""
    return templates.TemplateResponse(request, "deadlines.html", {"sweeper": sweeper})


@pages.get("/deadlines/results", response_class=HTMLResponse)
async def deadlines_partial(request: Request, sweeper: SweeperDep):
    """진행 중 공고 마감 확인 화면 조각."""
    return templates.TemplateResponse(request, "_deadlines.html", {"sweeper": sweeper})


@pages.get("/jobs", response_class=HTMLResponse)
async def jobs_partial(request: Request, s: StateDep):
    """공고 목록 화면 조각."""
    return templates.TemplateResponse(request, "_jobs.html", {"jobs": s.service.recent(s.settings.max_jobs_shown)})


@pages.get("/health")
async def health(service: ServiceDep):
    """서버 상태와 노션 연결 여부."""
    return JSONResponse({"ok": True, "notion_ready": service.notion_ready})


@pages.get("/.well-known/appspecific/com.chrome.devtools.json", include_in_schema=False)
async def chrome_devtools_probe():
    """크롬 개발자 도구가 자동으로 요청하는 주소. 404 로그를 막으려고 빈 JSON을 돌려준다."""
    return {}
