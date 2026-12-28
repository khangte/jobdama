"""자동 담기 화면과 API."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, field_validator
from starlette.datastructures import State

from app.collect_runner import AlreadyRunning, NotionNotReady
from app.collection.collect_config import CAREER_OPTIONS, CHOICES, MAX_PRESET_NAME, MAX_PRESETS, SITE_NAMES, CollectConfig, _error
from app.routes.deps import RunnerDep, StateDep, foreign_origin, templates

log = logging.getLogger("jobdama")
pages = APIRouter()
api = APIRouter()


class CollectIn(BaseModel):
    """수집 실행 요청 본문."""

    dry_run: bool = False  # True면 노션에서 읽기만 하고 쓰지 않는다
    trigger: Literal["schedule", "screen"] = "schedule"
    preset: str | None = None  # 보관한 조건 이름. 주면 이번 실행만 그 조건으로 돌고 현재 설정은 바꾸지 않는다
    recheck_skipped: bool = False  # True면 이번 실행만 이전에 제외한 공고도 다시 검사한다


@api.post("/collect", status_code=202)
async def start_collect(request: Request, runner: RunnerDep, body: CollectIn | None = None):
    """자동 담기를 백그라운드로 시작한다. 본문 없는 호출은 스케줄 실행으로 본다."""
    if denied := foreign_origin(request):
        return denied
    body = body or CollectIn()
    if body.preset is not None and body.preset not in runner.presets:
        return JSONResponse({"problems": [f"보관한 조건 없음: {body.preset}"]}, status_code=404)
    try:
        runner.start(body.trigger, body.dry_run, body.preset, body.recheck_skipped)
    except NotionNotReady:
        return JSONResponse({"problems": ["노션 미연결: 먼저 노션을 연결"]}, status_code=503)
    except AlreadyRunning:
        return JSONResponse({"problems": ["이미 담기 실행 중"]}, status_code=409)
    return {"started": True, "dry_run": body.dry_run, "trigger": body.trigger, "preset": body.preset}


@api.post("/collect/stop", status_code=202)
async def stop_collect(request: Request, runner: RunnerDep):
    """실행 중인 담기를 지금 처리 중인 공고까지만 하고 멈추게 한다."""
    if denied := foreign_origin(request):
        return denied
    if not runner.stop():
        return JSONResponse({"problems": ["실행 중인 담기 없음"]}, status_code=409)
    return {"stopping": True}


@api.get("/collect/last")
async def last_collect(runner: RunnerDep):
    """실행 중이면 지금까지의 상태, 아니면 마지막 실행 결과(없으면 null)."""
    return {"running": runner.running, "run": runner.snapshot()}


HISTORY_SHOWN = 10  # 화면에 보여 줄 최근 실행 수
FILTERS = (("all", "전체"), ("saved", "저장"), ("partial", "부분 저장"),
           ("exists", "이미 있음"), ("skipped", "제외"), ("failed", "실패"))


@api.get("/collect/settings")
async def get_collect_settings(runner: RunnerDep):
    """저장된 수집 조건과 기본값, 설정 파일 문제 문구(없으면 null)."""
    return {"settings": runner.config.model_dump(), "defaults": CollectConfig().model_dump(), "problem": runner.config_problem}


@api.put("/collect/settings")
async def put_collect_settings(request: Request, body: CollectConfig, runner: RunnerDep):
    """수집 조건을 검증해 저장한다. 실행 중인 수집은 옛 조건으로 끝나고 다음 실행부터 적용된다."""
    if denied := foreign_origin(request):
        return denied
    try:
        runner.update_config(body)
    except OSError:
        log.exception("수집 조건 저장 실패")
        return JSONResponse({"problems": ["설정을 저장하지 못했어요."]}, status_code=500)
    return {"settings": body.model_dump()}


class PresetIn(BaseModel):
    """조건 저장 요청 본문: 이름과 조건."""

    name: str
    settings: CollectConfig

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        """앞뒤 공백을 지우고 1~20자만 받는다."""
        v = v.strip()
        if not 1 <= len(v) <= MAX_PRESET_NAME:
            raise _error("preset_name", "이름은 1~20자로 입력하세요.")
        return v


def _presets(runner) -> dict:
    """저장한 조건 목록 응답."""
    return {"presets": {name: cfg.model_dump() for name, cfg in runner.presets.items()}}


@api.get("/collect/presets")
async def get_presets(runner: RunnerDep):
    """저장한 조건 목록(이름 → 조건)."""
    return _presets(runner)


@api.put("/collect/presets")
async def put_preset(request: Request, body: PresetIn, runner: RunnerDep):
    """조건을 이름으로 저장한다. 같은 이름은 덮어쓴다. 지금 실행 조건은 바꾸지 않는다."""
    if denied := foreign_origin(request):
        return denied
    if body.name not in runner.presets and len(runner.presets) >= MAX_PRESETS:
        return JSONResponse({"problems": [f"조건은 {MAX_PRESETS}개까지 저장할 수 있어요."]}, status_code=409)
    try:
        runner.put_preset(body.name, body.settings)
    except OSError:
        log.exception("조건 저장 실패")
        return JSONResponse({"problems": ["조건을 저장하지 못했어요."]}, status_code=500)
    return _presets(runner)


@api.delete("/collect/presets/{name:path}")
async def delete_preset(request: Request, name: str, runner: RunnerDep):
    """저장한 조건을 지운다."""
    if denied := foreign_origin(request):
        return denied
    if name not in runner.presets:
        return JSONResponse({"problems": ["저장한 조건이 없어요."]}, status_code=404)
    try:
        runner.delete_preset(name)
    except OSError:
        log.exception("조건 삭제 실패")
        return JSONResponse({"problems": ["조건을 지우지 못했어요."]}, status_code=500)
    return _presets(runner)


def _when(iso: str) -> str:
    """실행 기록의 시각 표시: "12월 9일 (수) 21:09". 읽지 못하면 원문 그대로."""
    try:
        d = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return str(iso)
    return f"{d.month}월 {d.day}일 ({'월화수목금토일'[d.weekday()]}) {d:%H:%M}"


def _skip_reason(item: dict) -> str | None:
    """제외 공고의 사유 묶음 이름. 값마다 갈라지지 않게 ":" 앞만 쓰고, 공고명 제외 단어는 단어와 무관하게 하나로 묶는다."""
    m = item.get("message")
    if item["group"] != "skipped" or not m:
        return None
    reason = m.split(":")[0]
    return "공고명 제외 단어 포함" if reason == "공고명 제외 단어" else reason


def _collect_context(s: State, status: str, reason: str = "") -> dict:
    """수집 화면 템플릿 컨텍스트. 필터 값이 잘못되면 전체로, 없는 제외 사유는 무시한다."""
    run = s.collect.snapshot()
    status = status if status in dict(FILTERS) else "all"
    all_items = run["items"] if run else []
    # 부분 저장은 기존 기록에서도 집계상 saved이고 표시 상태는 partial이다.
    result_groups = ["partial" if i.get("css") == "partial" else i["group"] for i in all_items]
    counts = dict.fromkeys(dict(FILTERS), 0)
    counts.update(Counter(result_groups))
    counts["all"] = len(all_items)
    skip_reasons = Counter(r for i in all_items if (r := _skip_reason(i))).most_common()
    reason = reason if reason in dict(skip_reasons) else ""
    if reason:
        status = "skipped"  # 사유는 제외 공고 안에서만 고른다
    items = [i for i, group in zip(all_items, result_groups)
             if (status == "all" or group == status) and (not reason or _skip_reason(i) == reason)]
    # 새 결과는 실행 기록 끝에 추가되므로 화면에는 최근 결과부터 표시한다.
    items.reverse()
    return {"run": run, "running": s.collect.running, "stopping": s.collect.stopping, "notion_ready": s.service.notion_ready, "status": status,
            "reason": reason, "items": items, "presets": list(s.collect.presets), "history": [{**h, "when": _when(h["started_at"])} for h in s.collect.history[:HISTORY_SHOWN]],
            "counts": counts, "skip_reasons": skip_reasons, "filters": FILTERS, "site_names": {x["key"]: x["name"] for x in run["sites"]} if run else {}}


@pages.get("/collect", response_class=HTMLResponse)
async def collect_page(request: Request, s: StateDep, status: str = "all", reason: str = ""):
    """자동 담기 화면 전체."""
    config = s.collect.config.model_dump()
    config.update(title_words=s.collect.config.title_words, body_words=s.collect.config.body_words,
                  body_exclude=s.collect.config.body_exclude)
    form = {"config": config, "defaults": CollectConfig().model_dump(), "problem": s.collect.config_problem,
            "presets": _presets(s.collect)["presets"], "choices": {**CHOICES, "career_min": CAREER_OPTIONS, "career_max": CAREER_OPTIONS, "sites": list(SITE_NAMES.items())}}
    return templates.TemplateResponse(request, "collect.html", {**_collect_context(s, status, reason), **form})


@pages.get("/collect/settings", include_in_schema=False)
async def collect_settings_page():
    """옛 설정 화면 주소. 조건 폼이 있는 수집 화면으로 보낸다."""
    return RedirectResponse("/collect#settings-form", status_code=307)


@pages.get("/collect/results", response_class=HTMLResponse)
async def collect_partial(request: Request, s: StateDep, status: str = "all", reason: str = ""):
    """자동 담기 화면의 갱신 조각(실행 중 폴링·필터 전환용)."""
    return templates.TemplateResponse(request, "_collect.html", _collect_context(s, status, reason))
