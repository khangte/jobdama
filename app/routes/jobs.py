"""공고 등록·목록 화면과 API, 상태 확인."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from app.collection.collect_config import SITE_NAMES
from app.notion.errors import describe_error
from app.routes.career_site_directory import RECOMMENDED_SITES
from app.routes.deps import ServiceDep, StateDep, foreign_origin, templates
from app.service import DeadlineMismatch

pages = APIRouter()  # 화면(/, /jobs)과 /health. API 접두사는 main에서 붙인다
api = APIRouter()

CAREER_SITE_URLS = {
    "saramin": "https://www.saramin.co.kr/",
    "jobkorea": "https://www.jobkorea.co.kr/",
    "wanted": "https://www.wanted.co.kr/",
    "incruit": "https://job.incruit.com/",
    "jumpit": "https://jumpit.saramin.co.kr/",
    "catch": "https://www.catch.co.kr/",
}
CAREER_SITE_ICON_TYPES = {"saramin": "ico", "jumpit": "ico"}


@pages.get("/sites", response_class=HTMLResponse)
async def career_sites(request: Request, service: ServiceDep):
    """채용 사이트 바로가기 화면을 표시한다."""
    sites = [
        (name, CAREER_SITE_URLS[key], f"{key}.{CAREER_SITE_ICON_TYPES.get(key, 'png')}")
        for key, name in SITE_NAMES.items() if key in CAREER_SITE_URLS  # 새 사이트는 아래 목록에 따로 있다
    ]
    sites.append(("자소설닷컴", "https://jasoseol.com/", "jasoseol.jpg"))
    sites.append(("LinkedIn", "https://www.linkedin.com/jobs/", "linkedin.ico"))
    sites.extend(RECOMMENDED_SITES)
    return templates.TemplateResponse(request, "sites.html", {"sites": sites, "notion_ready": service.notion_ready})


class SubmitIn(BaseModel):
    """공고 URL 등록 요청 본문."""

    url: str


@pages.get("/", response_class=HTMLResponse)
async def index(request: Request, s: StateDep):
    """메인 화면."""
    return templates.TemplateResponse(request, "index.html", {
        "problems": s.problems,
        "warnings": getattr(s.store, "warnings", []),  # 연결 전에는 store가 점검 전 상태일 수 있다
        "jobs": s.service.recent(s.settings.max_jobs_shown),
    })


@api.post("/jobs", status_code=202)
async def submit(body: SubmitIn, service: ServiceDep):
    """공고 URL을 받아 백그라운드 저장을 시작한다."""
    job = service.submit(body.url)
    return job.to_dict()


@api.get("/jobs")
async def list_jobs(s: StateDep):
    """최근 공고 처리 목록."""
    return [j.to_dict() for j in s.service.recent(s.settings.max_jobs_shown)]


class DeadlineIn(BaseModel):
    """노션 마감일 고치기 요청 본문. 마지막 확인에서 나온 마감일과 같아야 쓴다."""

    deadline: date


def _saved_job(service, job_id: str):
    """마감 확인 대상 작업, 아니면 오류 응답."""
    job = service.jobs.get(job_id)
    if not job:
        return None, JSONResponse({"problems": ["공고를 찾지 못함: 서버를 다시 시작하면 목록이 비워짐"]}, status_code=404)
    if not (job.page_id and job.normalized_url):
        return None, JSONResponse({"problems": ["Notion에 저장한 공고만 확인할 수 있음"]}, status_code=409)
    if not service.notion_ready:
        return None, JSONResponse({"problems": ["노션 미연결: 먼저 노션을 연결"]}, status_code=503)
    return job, None


@api.post("/jobs/{job_id}/deadline-check")
async def check_deadline(request: Request, job_id: str, service: ServiceDep):
    """저장한 공고 원문을 다시 받아 마감 상태를 확인한다. 노션에는 쓰지 않는다."""
    if denied := foreign_origin(request):
        return denied
    job, error = _saved_job(service, job_id)
    return error or await service.check_deadline(job)


@api.post("/jobs/{job_id}/deadline")
async def update_deadline(request: Request, job_id: str, body: DeadlineIn, service: ServiceDep):
    """마지막 확인에서 바뀐 마감일을 노션 마감일 열에만 쓴다."""
    if denied := foreign_origin(request):
        return denied
    job, error = _saved_job(service, job_id)
    if error:
        return error
    try:
        return await service.update_deadline(job, body.deadline.isoformat())
    except DeadlineMismatch as e:
        return JSONResponse({"problems": [str(e)]}, status_code=409)
    except Exception as e:
        return JSONResponse({"problems": [f"Notion 마감일을 고치지 못함 ({describe_error(e)})"]}, status_code=502)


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
