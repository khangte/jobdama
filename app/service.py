"""작업 접수와 처리 흐름.

URL 검증·정규화 → (같은 URL 잠금) → 같은 URL 조회 → 수집·필드 추출(app.collection.collector) → 기업 조회·생성 → 공고 페이지 생성

작업 상태는 단일 서버 프로세스의 메모리에만 보관한다(서버를 재시작하면 목록이 비워진다).
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal, Protocol

from app.collection.collector import Collector
from app.collection.fetcher import FetchError, PostingGone
from app.collection.urls import NormalizedURL, UnsupportedURL, normalize, with_scheme
from app.models import KST, Job, JobStatus, Posting
from app.notion.errors import describe_error, is_uncertain_write_error
from app.notion.pages import page_title, page_url
from app.parsers.common import today_kst

log = logging.getLogger(__name__)

MAX_JOBS_KEPT = 200
NOTION_NOT_READY = "노션 설정 문제로 저장할 수 없음 (화면 상단 안내 확인)"


class Store(Protocol):
    async def find_by_url(self, target: NormalizedURL) -> dict | None: ...
    def is_ended(self, page: dict) -> bool: ...
    async def stored_urls(self) -> dict[str, tuple[str | None, str]]: ...
    async def active_postings(self) -> list[tuple[str, str, str | None, str]]: ...
    async def update_posting(self, page_id: str, p: Posting, company_page_id: str | None) -> str | None: ...
    async def find_or_create_company(self, name: str) -> str | None: ...
    async def create_posting(self, p: Posting, company_page_id: str | None) -> dict: ...
    async def append_rest(self, page_id: str, p: Posting) -> bool: ...
    async def find_company(self, name: str) -> str | None: ...
    async def find_by_title(self, p: Posting, company_page_id: str | None) -> dict | None: ...
    async def read_deadline(self, page_id: str) -> tuple[str, str | None] | None: ...
    async def update_deadline(self, page_id: str, deadline: str) -> None: ...
    async def end_posting(self, page_id: str, deadline: str | None) -> None: ...
    async def trash_posting(self, page_id: str) -> None: ...


def deadline_state(p: Posting, today: date) -> str:
    """원문에서 확인한 신호로만 정한다. 마감 표시·지난 마감일이면 closed, 오늘 이후 마감일이면 open, 신호가 없으면 unknown."""
    if p.expired or (p.deadline and p.deadline < today):
        return "closed"
    return "open" if p.deadline else "unknown"


class DeadlineMismatch(Exception):
    """확인한 뒤 상황이 달라져 마감일을 고치지 않는다(다른 값, 연결 바뀜, 노션 값 바뀜). 메시지가 사유다."""


@dataclass(frozen=True)
class Screening:
    """자동 담기 경로에서만 쓰는 처리 설정: 선별 함수, 전용 수집기, 미리보기 여부."""

    screen: Callable[[Posting], tuple[Posting, str | None]]
    collector: Collector
    dry_run: bool = False


class JobService:
    def __init__(self, collector: Collector, store: Store, notion_ready: bool = True):
        self.collector = collector
        self.store = store
        self.notion_ready = notion_ready
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self._url_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()  # 쓰는 작업이 없으면 저절로 지워진다
        self._tasks: set[asyncio.Task] = set()
        self._screen_lock = asyncio.Lock()  # 자동 담기의 선별·중복 판정·저장을 한 번에 하나씩
        self._deadline_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()  # 한 공고의 확인·고치기를 하나씩

    # ------------------------------------------------------------ 접수
    def submit(self, raw_url: str) -> Job:
        job = Job(input_url=raw_url.strip())
        self.jobs[job.id] = job
        while len(self.jobs) > MAX_JOBS_KEPT:
            self.jobs.popitem(last=False)
        try:
            target = normalize(with_scheme(raw_url))
        except UnsupportedURL as e:
            self._finish(job, JobStatus.INVALID, str(e))
            return job
        job.normalized_url = target.url
        job.site = target.site.name
        task = asyncio.create_task(self._run(job, target))
        self.track(task)
        return job

    async def run_one(self, raw_url: str, screening: Screening) -> Job:
        """자동 담기용 한 건 처리. 결과를 작업 목록(self.jobs)에 넣지 않고 끝난 Job을 돌려준다."""
        job = Job(input_url=raw_url.strip())
        try:
            target = normalize(raw_url)
        except UnsupportedURL as e:
            self._finish(job, JobStatus.INVALID, str(e))
            return job
        job.normalized_url = target.url
        job.site = target.site.name
        task = asyncio.create_task(self._run(job, target, screening))
        self.track(task)
        await task
        return job

    def track(self, task: asyncio.Task) -> None:
        """연결을 바꾸거나 서버를 끌 때 wait_idle이 이 작업도 기다리게 한다."""
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def check_deadline(self, job: Job, collector: Collector | None = None) -> dict:
        """저장한 공고 원문을 다시 받아 마감 상태를 확인하고 노션 마감일과 비교한다. 노션에는 쓰지 않는다.

        collector를 주면 기본 수집기 대신 쓴다. 원문을 받지 못했으면 결과의 fetch_error가 그 사유고,
        그중 원문이 없어진 공고는 gone이 True다(마감됐다는 근거는 아니라 state는 unknown).
        """
        async with self._deadline_locks.setdefault(job.id, asyncio.Lock()):
            return await self._check_deadline(job, self.store, collector or self.collector)

    async def _check_deadline(self, job: Job, store: Store, collector: Collector) -> dict:
        """check_deadline의 본체. 확인에 쓴 연결(store)을 결과와 함께 남긴다."""
        job.deadline_store = store
        check = {"state": "unknown", "checked_at": datetime.now(KST).isoformat(timespec="seconds"), "deadline": None,
                 "deadline_raw": None, "prop": None, "notion_deadline": None, "changed": False, "note": "", "fetch_error": None, "gone": False}
        try:
            posting = await collector.collect(normalize(job.normalized_url))
        except Exception as e:  # 수집 실패는 확인 불가로 남긴다
            log.warning("마감 확인 수집 실패 %s: %s %s", job.normalized_url, type(e).__name__, e)
            check["fetch_error"] = str(e) if isinstance(e, FetchError) else type(e).__name__
            check["gone"] = isinstance(e, PostingGone)
            check["note"] = f"원문을 가져오지 못함: {check['fetch_error']}"
            job.deadline_check = check
            return check
        check["state"] = deadline_state(posting, today_kst())
        check["deadline"] = posting.deadline.isoformat() if posting.deadline else None
        check["deadline_raw"] = posting.deadline_raw
        notes = ["원문에 마감 표시나 마감일이 없어 모집 여부를 정하지 않음"] if check["state"] == "unknown" else []
        try:
            found = await store.read_deadline(job.page_id)
        except Exception as e:
            notes.append(f"Notion 마감일을 읽지 못함: {describe_error(e)}")
        else:
            if found is None:
                notes.append("Notion 마감일 열을 정하지 못해 비교·수정 불가")
            else:
                check["prop"], check["notion_deadline"] = found
                check["changed"] = bool(check["deadline"]) and found[1] != check["deadline"]
        check["note"] = ", ".join(notes)
        job.deadline_check = check
        return check

    async def update_deadline(self, job: Job, deadline: str) -> dict:
        """마지막 확인에서 바뀐 것으로 나온 마감일만 노션 마감일 열에 쓴다.

        확인 뒤 연결이 바뀌었거나 노션의 지금 값·열이 비교할 때와 다르면 쓰지 않고 DeadlineMismatch.
        """
        async with self._deadline_locks.setdefault(job.id, asyncio.Lock()):
            check = job.deadline_check
            if not check or not check["changed"] or check["deadline"] != deadline:
                raise DeadlineMismatch("마지막 확인 결과와 다른 마감일: 먼저 다시 확인")
            store = self.store
            if store is not job.deadline_store:
                raise DeadlineMismatch("확인한 뒤 Notion 연결이 바뀜: 다시 확인")
            if await store.read_deadline(job.page_id) != (check["prop"], check["notion_deadline"]):
                raise DeadlineMismatch("확인한 뒤 Notion 마감일이 바뀜: 다시 확인")
            await store.update_deadline(job.page_id, deadline)
            job.deadline_check = {**check, "notion_deadline": deadline, "changed": False, "note": "Notion 마감일을 고침"}
        return job.deadline_check

    async def close_posting(self, job: Job, action: Literal["end", "trash"]) -> dict:
        """마감으로 확인한 공고를 종료 처리(end)하거나 노션 휴지통으로 보낸다(trash). 원문이 없는 공고는 trash만 된다.

        확인 뒤 연결이 바뀌었거나 노션 마감일·열이 비교할 때와 다르면 쓰지 않고 DeadlineMismatch.
        """
        async with self._deadline_locks.setdefault(job.id, asyncio.Lock()):
            check = job.deadline_check
            gone = bool(check) and check["gone"] and action == "trash"
            if not check or check.get("done") or not (check["state"] == "closed" or gone):
                raise DeadlineMismatch("마감으로 확인한 공고가 아님: 먼저 다시 확인")
            store = self.store
            if store is not job.deadline_store:
                raise DeadlineMismatch("확인한 뒤 Notion 연결이 바뀜: 다시 확인")
            # 원문이 없는 공고는 확인 때 노션 마감일을 읽지 않아 비교할 값이 없다
            if not gone and await store.read_deadline(job.page_id) != ((check["prop"], check["notion_deadline"]) if check["prop"] else None):
                raise DeadlineMismatch("확인한 뒤 Notion 마감일이 바뀜: 다시 확인")
            if action == "trash":
                await store.trash_posting(job.page_id)
                job.notion_url = None
                job.deadline_check = {**check, "changed": False, "note": "", "done": "Notion에서 삭제함 (휴지통에서 30일 안에 복구 가능)"}
            else:
                deadline = check["deadline"] if check["changed"] else None
                await store.end_posting(job.page_id, deadline)
                job.deadline_check = {**check, "notion_deadline": deadline or check["notion_deadline"], "changed": False,
                                      "note": "", "done": "지원 단계를 종료로 바꿈"}
        return job.deadline_check

    def recent(self, limit: int) -> list[Job]:
        return list(reversed(self.jobs.values()))[:limit]

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ------------------------------------------------------------ 처리
    async def _run(self, job: Job, target: NormalizedURL, screening: Screening | None = None) -> None:
        try:
            if not self.notion_ready:
                self._finish(job, JobStatus.SAVE_FAILED, NOTION_NOT_READY)
                return
            lock = self._url_locks.setdefault(target.url, asyncio.Lock())
            async with lock:  # 같은 URL은 조회부터 생성까지 한 번에 하나씩
                await self._process(job, target, screening)
        except Exception:  # 예상 못 한 오류도 화면에 남긴다
            log.exception("작업 처리 오류")
            self._finish(job, JobStatus.SAVE_FAILED, "처리 중 알 수 없는 오류가 났어요.")

    async def _process(self, job: Job, target: NormalizedURL, screening: Screening | None = None) -> None:
        store = self.store  # 연결이 바뀌어도 한 작업은 처음 잡은 store만 쓴다
        try:
            existing = await store.find_by_url(target)
        except Exception as e:
            self._finish(job, JobStatus.SAVE_FAILED, f"노션 조회 실패: {describe_error(e)}")
            return
        ended = None  # 자동 담기에서 갱신할 '종료' 항목
        if existing:
            job.notion_url, job.page_id = page_url(existing), existing.get("id")
            if screening and store.is_ended(existing):
                ended = existing
            else:
                job.title = job.title or page_title(existing)  # 공고를 받지 않으므로 노션에 저장된 공고명을 보여 준다
                self._finish(job, JobStatus.EXISTS, "같은 공고 URL의 항목이 이미 있음")
                return

        try:
            posting = await (screening.collector if screening else self.collector).collect(target)
        except FetchError as e:
            self._finish(job, JobStatus.FETCH_FAILED, str(e))
            return
        today = today_kst()
        if posting.deadline and posting.deadline < today and not posting.expired:
            posting = replace(posting, expired=True)
        job.title = posting.title
        job.company = posting.company

        if not screening:
            await self._save(job, store, target, posting)
            return
        async with self._screen_lock:  # 여러 사이트에 올라온 같은 공고가 동시에 중복 판정을 통과하지 않게 한다
            if not self.notion_ready:  # 차례를 기다리는 동안 연결이 해제됐을 수 있다
                self._finish(job, JobStatus.SAVE_FAILED, NOTION_NOT_READY)
                return
            await self._save(job, store, target, posting, screening, ended)

    async def _save(self, job: Job, store: Store, target: NormalizedURL, posting: Posting,
                    screening: Screening | None = None, ended: dict | None = None) -> None:
        """수집한 공고를 선별·중복 판정(자동 담기만)한 뒤 저장한다. ended는 갱신할 '종료' 항목이다."""
        if screening:
            posting, reason = screening.screen(posting)
            if reason:
                self._finish(job, JobStatus.SKIPPED, reason)
                return

        try:
            if screening and screening.dry_run:  # 미리보기는 기업을 만들지 않는다
                company_id = await store.find_company(posting.company) if posting.company else None
            else:
                company_id = await store.find_or_create_company(posting.company) if posting.company else None
        except Exception as e:
            self._finish(job, JobStatus.SAVE_FAILED, f"기업 조회/생성 실패: {describe_error(e)}")
            return

        if screening:
            if not ended:
                try:
                    same_title = await store.find_by_title(posting, company_id)
                except Exception as e:
                    self._finish(job, JobStatus.SAVE_FAILED, f"공고명 중복 조회 실패: {describe_error(e)}")
                    return
                if same_title:
                    job.notion_url = page_url(same_title)  # 공고명만 같은 다른·예전 공고일 수 있어 page_id(마감 고치기 대상)는 남기지 않는다
                    if not store.is_ended(same_title):
                        self._finish(job, JobStatus.EXISTS, "같은 기업·공고명 항목이 이미 있음")
                        return
                    ended = same_title
            if screening.dry_run:
                self._finish(job, JobStatus.PREVIEW, "종료 항목 갱신 대상" if ended else "미리보기: 저장하지 않음")
                return
            if ended:
                await self._update_ended(job, store, ended, posting, company_id)
                return

        try:
            page = await self._create_with_recheck(store, posting, company_id, target)
        except Exception as e:
            self._finish(job, JobStatus.SAVE_FAILED, f"공고 페이지 생성 실패: {describe_error(e)}")
            return

        job.notion_url, job.page_id = page_url(page), page.get("id")
        notes = []
        if not posting.company:
            notes.append("기업명 미확인으로 기업 연결 생략")
        if posting.expired:
            notes.append("마감된 공고")
        status = JobStatus.SAVED
        if not await store.append_rest(page["id"], posting):
            status = JobStatus.PARTIAL
            notes.insert(0, "본문 뒷부분을 저장하지 못함. 원문 확인 필요")
        if not posting.body_found:
            status = JobStatus.PARTIAL
            notes.insert(0, "본문 구간을 찾지 못해 확인된 속성만 저장")
        self._finish(job, status, ", ".join(notes))

    async def _create_with_recheck(self, store: Store, posting: Posting, company_id: str | None, target: NormalizedURL) -> dict:
        """생성 응답이 끊기면(시간 초과, 연결 끊김, 5xx) 다시 조회한 뒤 없을 때만 1회 재시도."""
        try:
            return await store.create_posting(posting, company_id)
        except Exception as e:
            if not is_uncertain_write_error(e):
                raise
            log.warning("생성 응답 불확실, 재조회: %s", e)
        existing = await store.find_by_url(target)
        if existing:
            return existing
        return await store.create_posting(posting, company_id)

    async def _update_ended(self, job: Job, store: Store, page: dict, posting: Posting, company_id: str | None) -> None:
        """'종료' 항목을 새 공고로 갱신한다."""
        job.notion_url = page_url(page)
        try:
            skipped = await store.update_posting(page["id"], posting, company_id)
        except Exception as e:
            self._finish(job, JobStatus.SAVE_FAILED, f"종료 항목 갱신 실패: {describe_error(e)}")
            return
        if skipped:
            self._finish(job, JobStatus.EXISTS, f"종료 항목 갱신 건너뜀: {skipped}")
            return
        job.page_id = page["id"]
        status = JobStatus.SAVED if posting.body_found else JobStatus.PARTIAL
        self._finish(job, status, "종료 항목 갱신")

    @staticmethod
    def _finish(job: Job, status: JobStatus, message: str = "") -> None:
        job.status = status
        job.message = message
