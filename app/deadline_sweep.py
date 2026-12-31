"""진행 중 공고 마감 일괄 확인 실행기.

노션 DB에서 종료나 불합격이 아닌 공고를 읽어 JobService.check_deadline으로 한 건씩 확인한다. 노션에는 쓰지 않는다.
같은 호스트 안에서는 한 건씩, 호스트끼리는 동시에 처리한다. 결과는 메모리에만 둔다(서버를 재시작하면 비워진다).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from app.collect_runner import MAX_CONSECUTIVE_FETCH_FAILURES, AlreadyRunning, NotionNotReady
from app.collection.collector import Fetcher, batch_collector
from app.collection.fetcher import BLOCK_MARKERS
from app.collection.urls import INCRUIT, UnsupportedURL, normalize
from app.models import KST, Job, JobStatus
from app.notion.errors import describe_error
from app.service import JobService, Store

log = logging.getLogger(__name__)


def _now() -> str:
    """KST 현재 시각 ISO 문자열."""
    return datetime.now(KST).isoformat(timespec="seconds")


@dataclass
class Sweep:
    """일괄 확인 한 번의 상태와 결과."""

    started_at: str = field(default_factory=_now)
    finished_at: str | None = None
    total: int | None = None  # 확인할 공고 수. 노션 목록을 읽기 전에는 None
    checked: int = 0
    skipped: int = 0  # 지원하지 않는 링크라 확인하지 않은 공고 수
    error: str | None = None
    cancelled: bool = False  # 사용자가 중지해 남은 공고를 확인하지 않았는지
    stopped: list[dict] = field(default_factory=list)  # 중단한 호스트: site, reason, unchecked(남은 공고 수)
    jobs: list[Job] = field(default_factory=list)
    listed: list[Job] = field(default_factory=list)  # 끝났을 때 마감됐거나 마감일이 바뀌었거나 원문이 없는 공고. 고친 뒤에도 결과를 보여 주려고 고정한다

    def counts(self) -> dict[str, int]:
        """확인한 공고 수를 closed, changed, open, gone, unknown으로 나눈다. 마감되고 마감일도 바뀐 공고는 closed로만 센다."""
        out = dict.fromkeys(("closed", "changed", "open", "gone", "unknown"), 0)
        for check in (job.deadline_check for job in self.jobs):
            if check:
                if check["gone"]:
                    out["gone"] += 1
                else:
                    out["changed" if check["changed"] and check["state"] != "closed" else check["state"]] += 1
        return out


class DeadlineSweepRunner:
    """한 번에 하나의 일괄 확인을 관리한다."""

    def __init__(self, service: JobService, fetcher: Fetcher, browser: Fetcher | None = None):
        """fetcher와 browser는 자동 담기와 함께 쓰는, 호스트 간격을 두는 수집기다."""
        self._service = service
        self.collector = batch_collector(fetcher, browser)
        self.sweep: Sweep | None = None  # 실행 중이거나 마지막으로 끝난 확인
        self._task: asyncio.Task | None = None
        self._stop = False

    @property
    def running(self) -> bool:
        """확인이 실행 중인지."""
        return self._task is not None and not self._task.done()

    @property
    def stopping(self) -> bool:
        """중지를 요청했고 아직 끝나지 않았는지."""
        return self.running and self._stop

    def stop(self) -> bool:
        """지금 확인 중인 공고까지만 끝내고 멈추도록 요청한다. 실행 중이 아니면 False."""
        if not self.running:
            return False
        self._stop = True
        return True

    def find(self, job_id: str) -> Job | None:
        """마지막 확인에 들어 있는 공고."""
        return next((job for job in self.sweep.jobs if job.id == job_id), None) if self.sweep else None

    def start(self) -> None:
        """백그라운드 확인을 시작한다. 실행 중이면 AlreadyRunning, 노션 미연결이면 NotionNotReady."""
        if self.running:
            raise AlreadyRunning
        if not self._service.notion_ready:
            raise NotionNotReady
        self.sweep = Sweep()
        self._stop = False
        self._task = asyncio.create_task(self._run(self.sweep, self._service.store))
        self._service.track(self._task)  # 연결이 바뀌어도 이 확인이 끝난 뒤에 이전 store를 닫게 한다

    async def wait(self) -> None:
        """현재 확인이 끝날 때까지 기다린다."""
        if self._task:
            await asyncio.wait([self._task])

    async def aclose(self) -> None:
        """실행 중이면 취소하고 기다린다."""
        if self.running:
            self._task.cancel()
            await asyncio.wait([self._task])

    # ------------------------------------------------------------ 실행
    async def _run(self, sweep: Sweep, store: Store) -> None:
        """진행 중 공고를 읽어 호스트별로 확인한다. 예상 못 한 오류는 실행 오류로 남기고 끝낸다."""
        try:
            hosts = self._group(sweep, await store.active_postings())
        except Exception as e:
            log.exception("진행 중 공고 목록 읽기 실패")
            sweep.error = f"Notion에서 진행 중 공고를 읽지 못했어요 ({describe_error(e)})."
        else:
            try:
                async with asyncio.TaskGroup() as group:
                    for host, jobs in hosts.items():
                        group.create_task(self._check_host(sweep, store, host, jobs))
            except Exception:
                log.exception("마감 일괄 확인 오류")
                sweep.error = "확인 중 오류가 나서 중단했어요. 서버 로그를 확인해 주세요."
        sweep.listed = [job for job in sweep.jobs if (c := job.deadline_check) and (c["state"] == "closed" or c["changed"] or c["gone"])]
        sweep.finished_at = _now()

    @staticmethod
    def _group(sweep: Sweep, postings: list[tuple[str, str, str | None, str]]) -> dict[str, list[Job]]:
        """노션 공고를 Job으로 바꿔 sweep에 담고 호스트별로 묶는다. 지원하지 않는 링크는 세기만 한다."""
        hosts: dict[str, list[Job]] = {}
        for page_id, url, title, notion_url in postings:
            try:
                target = normalize(url)
            except UnsupportedURL:
                sweep.skipped += 1
                continue
            job = Job(input_url=url, normalized_url=target.url, site=target.site.name, status=JobStatus.EXISTS,
                      title=title, notion_url=notion_url, page_id=page_id)
            sweep.jobs.append(job)
            hosts.setdefault(urlsplit(target.url).hostname or "", []).append(job)
        sweep.total = len(sweep.jobs)
        return hosts

    async def _check_host(self, sweep: Sweep, store: Store, host: str, jobs: list[Job]) -> None:
        """한 호스트의 공고를 한 건씩 확인한다. 차단되거나 연속으로 실패하면 남은 공고를 확인하지 않는다."""
        failures = 0
        for done, job in enumerate(jobs, 1):
            if self._stop:
                sweep.cancelled = True
                return
            if self._service.store is not store or not self._service.notion_ready:
                sweep.error = "확인하는 동안 Notion 연결이 바뀌거나 끊겨 중단했어요. 연결을 확인한 뒤 다시 실행해 주세요."
                return
            check = await self._service.check_deadline(job, self.collector)
            error = check["fetch_error"]
            sweep.checked += 1
            failures = failures + 1 if error and not check["gone"] else 0  # 원문이 없는 것은 사이트가 정상으로 답한 것이다
            if error and (any(m in error for m in BLOCK_MARKERS) or failures >= MAX_CONSECUTIVE_FETCH_FAILURES
                          or (job.site == INCRUIT.name and "HTTP 520" in error)):
                sweep.stopped.append({"site": f"{job.site} ({host})", "reason": error, "unchecked": len(jobs) - done})
                return
