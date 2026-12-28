"""라우터가 함께 쓰는 템플릿과 요청 검사."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from starlette.datastructures import State

from app.collect_runner import STOPPED_PREFIX, CollectRunner
from app.collection.fetcher import BLOCK_MARKERS
from app.deadline_sweep import DeadlineSweepRunner
from app.service import JobService

def notion_context(request: Request) -> dict:
    """모든 화면이 공통으로 쓰는 Notion 연결 상태. 연결 여부는 service.notion_ready 하나로 판단한다."""
    s = request.app.state
    return {"notion_ready": s.service.notion_ready, "problems": getattr(s, "problems", []),
            "warnings": getattr(getattr(s, "store", None), "warnings", [])}  # 연결 전에는 store가 점검 전 상태일 수 있다


templates = Jinja2Templates(directory=Path(__file__).parent.parent / "templates", context_processors=[notion_context])

# 수집 오류 원문(수집기 이름을 뗀 것) → 화면 문구. 여기 없는 문구는 이미 쉬운 말이라 그대로 보여 준다
_PLAIN_ERRORS = (
    (r"HTTP (403|429)$|봇 확인", "사이트가 요청을 막았어요. 잠시 뒤 다시 시도해 주세요."),
    (r"HTTP (404|410)$", "공고 페이지를 찾을 수 없어요."),
    (r"HTTP 5\d\d$", "사이트 서버에 문제가 있어요. 잠시 뒤 다시 시도해 주세요."),
    (r"HTTP \d+$", "사이트가 요청을 받아 주지 않았어요."),
    (r"연결 실패", "사이트에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요."),
    (r".*목록 형식 오류|.*line \d+ column \d+", "사이트의 공고 목록을 읽지 못했어요."),
    (r"브라우저 로딩 실패|[A-Za-z_]\w*$", "페이지를 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요."),
    (r"Playwright ", "수집용 브라우저를 실행하지 못했어요."),
)


def plain_error(message: str) -> str:
    """수집 오류를 쉬운 말로 바꾼다. HTTP 코드는 괄호에 남기고 예외 이름은 보이지 않는다(로그에 있다). 저장된 원문은 바꾸지 않고 표시할 때만 쓴다."""
    stopped = message.startswith(STOPPED_PREFIX)
    text = message.removeprefix(STOPPED_PREFIX)
    # 수집기를 여러 번 거친 오류("httpx: A / playwright: B")는 차단을 먼저, 아니면 처음 바꿀 수 있는 것을 보여 준다
    parts = [re.sub(r"^(httpx|playwright): ", "", p) for p in text.split(" / ")]
    parts.sort(key=lambda p: not any(m in p for m in BLOCK_MARKERS))
    plain = next((sentence if ": " in p or re.fullmatch(r"[A-Za-z_]\w*", p) else f"{sentence} ({p})"
                  for p in parts for pattern, sentence in _PLAIN_ERRORS if re.match(pattern, p)), text)
    if not stopped:
        return plain
    # 차단이 아닌 연속 실패는 차단이라고 말하지 않는다
    why = "" if any(m in text for m in BLOCK_MARKERS) else "여러 번 잇달아 실패했어요. "
    return f"이 사이트는 수집을 중단했어요. {why}{plain}"


templates.env.filters["plain_error"] = plain_error


def foreign_origin(request: Request) -> JSONResponse | None:
    """사용자가 연 다른 사이트가 보낸 요청으로 연결이 바뀌지 않게 한다."""
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).hostname not in ("localhost", "127.0.0.1"):
        return JSONResponse({"problems": ["다른 사이트에서 온 요청"]}, status_code=403)
    return None


def get_state(request: Request) -> State:
    """앱 상태(app.state)를 돌려준다."""
    return request.app.state


StateDep = Annotated[State, Depends(get_state)]


def get_service(s: StateDep) -> JobService:
    """공고 저장 서비스."""
    return s.service


def get_runner(s: StateDep) -> CollectRunner:
    """자동 담기 실행기."""
    return s.collect


def get_sweeper(s: StateDep) -> DeadlineSweepRunner | None:
    """마감 일괄 확인 실행기. 서비스만 바꿔 끼운 테스트의 앱 상태에는 없을 수 있다."""
    return getattr(s, "deadlines", None)


ServiceDep = Annotated[JobService, Depends(get_service)]
RunnerDep = Annotated[CollectRunner, Depends(get_runner)]
SweeperDep = Annotated[DeadlineSweepRunner | None, Depends(get_sweeper)]
