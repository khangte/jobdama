from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.collect_runner import CollectRunner
from app.collection.collect_config import SITE_KEYS
from app.collection.collector import Collector
from app.collection.fetcher import BrowserFetcher, HttpFetcher, Pacer
from app.collection.urls import CATCH, INCRUIT, LINKEDIN
from app.config import get_settings
from app.deadline_sweep import DeadlineSweepRunner
from app.notion.store import NotionStore
from app.routes import collect, jobs, notion
from app.routes.notion import closing
from app.service import JobService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("jobdama")

BASE = Path(__file__).parent
# 인크루트는 몰린 요청에 IP를 막는다. 공고마다 상세+본문(jobpostcont.asp) 2회 요청이라 공고 하나에 6~10초가 걸린다.
INCRUIT_GAPS = dict.fromkeys(INCRUIT.hosts, (3.0, 5.0))
# 캐치는 1~1.5초 간격이면 상세 6건째에 429를 준다(3~5초 간격으로 30건 연속 성공 확인, 2026-12-28)
CATCH_GAPS = dict.fromkeys(CATCH.hosts, (3.0, 5.0))
# 링크드인은 로그인 없는 목록·상세에 429를 잘 준다
HOST_GAPS = {**INCRUIT_GAPS, **CATCH_GAPS, **dict.fromkeys(LINKEDIN.hosts, (4.0, 6.0))}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """서버 시작 시 노션 점검과 서비스 조립, 종료 시 정리를 맡는다."""
    settings = get_settings()
    http_client = httpx.AsyncClient(timeout=settings.http_timeout_sec)
    store = NotionStore(settings)
    problems = await store.check_schema()
    for p in problems + store.warnings:
        log.warning("노션 점검: %s", p)
    # 붙여넣은 링크, 자동 담기, 마감 일괄 확인이 함께 써서, 동시에 돌아도 같은 호스트 간격을 지킨다
    pacer = Pacer(1.0, 1.5, host_gaps=HOST_GAPS)
    browser = BrowserFetcher(pacer=pacer) if settings.use_playwright else None
    service = JobService(
        Collector(HttpFetcher(http_client, pacer=pacer), browser),
        store,
        notion_ready=not problems,
    )
    app.state.settings = settings
    app.state.store = store
    app.state.service = service
    paced = HttpFetcher(http_client, concurrency=len(SITE_KEYS), pacer=pacer)
    app.state.collect = CollectRunner(
        service, paced, Path(settings.collect_result_path), Path(settings.collect_config_path), browser=browser)
    app.state.deadlines = DeadlineSweepRunner(service, paced, browser)
    app.state.problems = problems
    try:
        yield
    finally:
        await app.state.collect.aclose()  # 실행 중인 수집을 먼저 취소해야 service가 한가해진다
        await app.state.deadlines.aclose()
        await service.wait_idle()
        await asyncio.gather(*closing)
        if browser is not None:
            await browser.close()
        await http_client.aclose()
        await app.state.store.aclose()  # 설정 입력으로 교체됐을 수 있다


app = FastAPI(title="채용공고 노션 저장", lifespan=lifespan)
# DNS rebinding 방어: 다른 사이트 도메인으로 들어온 요청은 거절한다
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


class RevalidatedStaticFiles(StaticFiles):
    """브라우저가 예전 JS·CSS를 묻지 않고 재사용하지 않게 매번 ETag로 확인시킨다(바뀌지 않았으면 304)."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/static", RevalidatedStaticFiles(directory=BASE / "static"), name="static")

api = APIRouter(prefix="/api/v1")  # API 경로에 버전을 붙인다. 화면(/, /jobs)과 /health는 제외
api.include_router(jobs.api)
api.include_router(notion.api)
api.include_router(collect.api)
# 라우트를 모두 등록한 뒤 붙여야 한다
app.include_router(api)
app.include_router(jobs.pages)
app.include_router(collect.pages)
