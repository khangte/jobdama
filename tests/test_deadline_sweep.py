"""진행 중 공고 마감 일괄 확인: 가짜 수집기와 가짜 노션으로 집계, 호스트별 중단, 시작과 종료를 검증한다 (네트워크 없음)."""

import asyncio
from datetime import timedelta
from urllib.parse import urlsplit

import pytest

from app.collection.fetcher import FetchError, PostingGone
from app.deadline_sweep import DeadlineSweepRunner
from app.parsers.common import today_kst
from app.service import JobService
from tests.test_service import DeadlineStore, _posting

LATER = today_kst() + timedelta(days=30)
PAST = today_kst() - timedelta(days=1)


def sa(n):
    return f"https://www.saramin.co.kr/zf_user/jobs/view?rec_idx={n}"


def jk(n):
    return f"https://www.jobkorea.co.kr/Recruit/GI_Read/{n}"


def incruit(n):
    return f"https://job.incruit.com/jobdb_info/jobpost.asp?job={n}"


class SweepStore(DeadlineStore):
    """진행 중 공고 목록을 주는 가짜 노션. 노션 마감일은 모두 LATER다."""

    def __init__(self, urls, listing_error=None):
        super().__init__(current=LATER.isoformat())
        self.urls, self.listing_error = urls, listing_error

    async def active_postings(self):
        if self.listing_error:
            raise self.listing_error
        return [(f"page-{i}", url, f"공고 {i}", f"https://notion.so/{i}") for i, url in enumerate(self.urls)]


class UrlCollector:
    """URL별로 Posting이나 예외를 주고(없으면 모집 중), 호스트별 동시 요청 수를 잰다."""

    def __init__(self, results=None, on_call=None):
        self.results, self.on_call = results or {}, on_call
        self.urls, self.active, self.peak, self.peak_total = [], {}, {}, 0

    async def collect(self, target):
        host = urlsplit(target.url).hostname
        self.urls.append(target.url)
        if self.on_call:
            self.on_call()
        self.active[host] = self.active.get(host, 0) + 1
        self.peak[host] = max(self.peak.get(host, 0), self.active[host])
        self.peak_total = max(self.peak_total, sum(self.active.values()))
        await asyncio.sleep(0.005)
        self.active[host] -= 1
        result = self.results.get(target.url, _posting(LATER))
        if isinstance(result, Exception):
            raise result
        return result


def make(urls, results=None, **kw):
    """(runner, store, service, collector)."""
    store = SweepStore(urls, **kw)
    service = JobService(None, store, notion_ready=True)
    runner = DeadlineSweepRunner(service, None)
    runner.collector = collector = UrlCollector(results)
    return runner, store, service, collector


async def sweep_all(runner):
    runner.start()
    await runner.wait()
    return runner.sweep


async def test_counts_do_not_overlap_and_nothing_is_written():
    """마감(마감일도 바뀜), 마감일 바뀜, 모집 중, 확인 불가, 원문 없음을 한 번씩만 세고 노션에 쓰지 않는다."""
    urls = [sa(1), sa(2), sa(3), sa(4), sa(5), "https://www.jobkorea.co.kr/Search/?stext=python"]
    results = {sa(1): _posting(PAST), sa(2): _posting(LATER + timedelta(days=1)), sa(4): _posting(),
               sa(5): PostingGone("httpx: HTTP 404")}
    runner, store, _, _ = make(urls, results)
    sweep = await sweep_all(runner)
    assert sweep.counts() == {"closed": 1, "changed": 1, "open": 1, "gone": 1, "unknown": 1}
    assert (sweep.total, sweep.checked, sweep.skipped, sweep.error, sweep.stopped) == (5, 5, 1, None, [])
    assert [j.normalized_url for j in sweep.listed] == [sa(1), sa(2), sa(5)] and sweep.finished_at
    assert sweep.jobs[0].deadline_check["changed"] and store.writes == [] and store.create_calls == 0 and not store.updates


async def test_malformed_url_is_skipped_not_fatal():
    """노션에 잘못 적힌 주소가 하나 있어도 나머지 공고는 확인한다."""
    runner, *_ = make(["https://[채용]", "http://a.com:99999/x", sa(1)])
    sweep = await sweep_all(runner)
    assert (sweep.total, sweep.checked, sweep.skipped, sweep.error) == (1, 1, 2, None)


async def test_block_stops_only_that_host():
    error = "httpx: HTTP 403"
    urls = [sa(1), sa(2), sa(3), jk(1), jk(2)]
    runner, _, _, collector = make(urls, {sa(1): FetchError(error)})
    sweep = await sweep_all(runner)
    assert sweep.stopped == [{"site": "사람인 (www.saramin.co.kr)", "reason": error, "unchecked": 2}]
    assert sorted(collector.urls) == sorted([sa(1), jk(1), jk(2)]) and sweep.checked == 3 and sweep.total == 5


async def test_incruit_520_stops_at_first():
    runner, _, _, collector = make([incruit(1), incruit(2), incruit(3)], {incruit(1): FetchError("httpx: HTTP 520")})
    sweep = await sweep_all(runner)
    assert collector.urls == [incruit(1)] and sweep.stopped[0]["unchecked"] == 2


async def test_three_consecutive_failures_stop_host():
    urls = [sa(n) for n in range(1, 6)]
    runner, _, _, _ = make(urls, {u: FetchError("httpx: HTTP 520") for u in urls})  # 사람인의 520은 바로 멈추지 않는다
    sweep = await sweep_all(runner)
    assert sweep.checked == 3 and sweep.stopped[0]["unchecked"] == 2


@pytest.mark.parametrize("middle", [_posting(LATER), PostingGone("httpx: HTTP 404")])
async def test_success_or_gone_resets_failure_count(middle):
    urls = [sa(n) for n in range(1, 6)]
    results = {u: FetchError("httpx: HTTP 500") for u in urls}
    results[sa(3)] = middle
    runner, _, _, _ = make(urls, results)
    sweep = await sweep_all(runner)
    assert sweep.checked == 5 and sweep.stopped == []


async def test_host_sequential_and_hosts_concurrent():
    runner, _, _, collector = make([sa(1), sa(2), sa(3), jk(1), jk(2), jk(3)])
    await sweep_all(runner)
    assert set(collector.peak.values()) == {1} and collector.peak_total == 2


async def test_listing_failure_finishes_with_error():
    runner, _, _, collector = make([sa(1)], listing_error=RuntimeError("boom"))
    sweep = await sweep_all(runner)
    assert "알 수 없는 오류" in sweep.error and "RuntimeError" not in sweep.error and sweep.finished_at and sweep.total is None and not runner.running
    assert collector.urls == [] and sweep.listed == []


@pytest.mark.parametrize("cut", ["replaced", "disconnected"])
async def test_connection_change_stops_sweep(cut):
    runner, store, service, collector = make([sa(1), sa(2), sa(3)])

    def change():
        if cut == "replaced":
            service.store = SweepStore([])
        else:
            service.notion_ready = False

    collector.on_call = change
    sweep = await sweep_all(runner)
    assert collector.urls == [sa(1)] and sweep.checked == 1 and "연결" in sweep.error and sweep.finished_at
    assert store.writes == []


async def test_wait_idle_waits_for_sweep():
    runner, _, service, _ = make([sa(1), sa(2)])
    runner.start()
    await service.wait_idle()
    assert not runner.running and runner.sweep.checked == 2


async def test_aclose_cancels_sweep():
    started = asyncio.Event()
    runner, _, _, collector = make([sa(1), sa(2)])
    collector.on_call = started.set
    runner.start()
    await asyncio.wait_for(started.wait(), 2)
    await runner.aclose()
    assert not runner.running and collector.urls == [sa(1)] and runner.sweep.finished_at is None


async def test_stop_finishes_current_posting_only():
    runner, *_ = make([sa(1), sa(2), sa(3)])
    runner.collector = UrlCollector(on_call=lambda: runner.stop())
    await sweep_all(runner)
    assert runner.sweep.cancelled and runner.sweep.checked == 1 and not runner.stopping
    runner.collector = UrlCollector()
    await sweep_all(runner)
    assert not runner.sweep.cancelled and runner.sweep.checked == 3
