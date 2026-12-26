"""수집 실행기: 가짜 수집기·가짜 노션으로 사이트 순회, 판정 기록, 결과 파일을 검증한다 (네트워크 없음)."""

import asyncio
import json
from datetime import date

import pytest

from app.collect_runner import INCRUIT_HTTP_520_ERROR, AlreadyRunning, CollectRunner, NotionNotReady, load_history, load_last
from app.collection.collect_config import CONFIG_PROBLEM, CollectConfig, save_config
from app.collection.fetcher import FetchError
from app.collection.listing import ListingRequest, ListingSource
from app.collection.urls import INCRUIT, JOBKOREA, SARAMIN
from app.service import JobService
from tests.helpers import load
from tests.test_service import FakeStore

SA_URL = "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=55434315"
JK_URL = "https://www.jobkorea.co.kr/Recruit/GI_Read/49874788"
JK_BODY_URL = "https://www.jobkorea.co.kr/Recruit/GI_Read_Comt_Ifrm?Gno=49874788"
SA_LIST, JK_LIST = "https://www.saramin.co.kr/list", "https://www.jobkorea.co.kr/list"
DETAILS = {SA_URL: load("saramin_55434315.html"), JK_URL: load("jobkorea_49874788.html"),
           JK_BODY_URL: load("jobkorea_49874788_body.html")}
SOURCES = (ListingSource(SARAMIN, (ListingRequest(SA_LIST),)), ListingSource(JOBKOREA, (ListingRequest(JK_LIST),)))


def saramin_list(*ids) -> str:
    """사람인 목록 모양의 인라인 HTML."""
    return "".join(f'<a href="/zf_user/jobs/relay/view?rec_idx={i}&x=y">공고</a>' for i in ids)


LISTS = {SA_LIST: saramin_list(55434315), JK_LIST: '<a href="/Recruit/GI_Read/49874788?logpath=1">공고</a>'}


class MapFetcher:
    """URL → 본문(또는 예외)으로 응답하는 가짜 수집기. 없는 URL은 HTTP 404."""

    name = "httpx"

    def __init__(self, mapping, delay=0.0):
        self.mapping, self.delay, self.urls = mapping, delay, []

    async def fetch(self, url, site, **post):
        self.urls.append(url)
        await asyncio.sleep(self.delay)
        body = self.mapping.get(url)
        if body is None:
            raise FetchError("HTTP 404")
        if isinstance(body, Exception):
            raise body
        return body, url


def make(tmp_path, mapping=None, sources=SOURCES, screen=lambda p: (p, None), store=None, delay=0.0, cfg=None):
    """(runner, store, service). cfg가 있으면 설정 파일로 미리 저장해 둔다."""
    store = store or FakeStore()
    service = JobService(None, store, notion_ready=True)
    fetcher = MapFetcher({**DETAILS, **LISTS, **(mapping or {})}, delay)
    config_path = tmp_path / "collect_settings.json"
    if cfg:
        save_config(config_path, cfg)
    runner = CollectRunner(service, fetcher, tmp_path / "data" / "last.json", config_path, sources=sources, screen=screen)
    return runner, store, service


async def run_all(runner, dry_run=False):
    runner.start("screen", dry_run)
    await runner.wait()
    return runner.snapshot()


async def test_run_saves_and_persists(tmp_path):
    runner, _, service = make(tmp_path)
    run = await run_all(runner)
    assert [i["status"] for i in run["items"]] == ["저장 완료", "저장 완료"]
    saved = json.loads((tmp_path / "data" / "last.json").read_text(encoding="utf-8"))
    assert saved["sites"][0]["saved"] == 1 and saved["finished_at"] and saved["items"] == run["items"]
    assert not list((tmp_path / "data").glob("*.tmp")) and not service.jobs


async def test_skip_reason_recorded(tmp_path):
    runner, store, _ = make(tmp_path, screen=lambda p: (p, "근무지 제외: 부산"))
    run = await run_all(runner)
    assert all(i["group"] == "skipped" and i["message"] == "근무지 제외: 부산" for i in run["items"])
    assert store.create_calls == 0


async def test_dry_run_no_writes(tmp_path):
    runner, store, _ = make(tmp_path)
    run = await run_all(runner, dry_run=True)
    assert store.create_calls == 0 and store.company_creates == 0
    assert {i["status"] for i in run["items"]} == {"저장 대상"} and run["dry_run"] is True


async def test_listing_failure_isolated(tmp_path):
    runner, _, _ = make(tmp_path, {SA_LIST: FetchError("HTTP 403")})
    run = await run_all(runner)
    assert run["sites"][0]["error"] == "HTTP 403" and run["sites"][1]["saved"] == 1


async def test_second_page_failure_keeps_first_page(tmp_path):
    page2 = "https://www.jobkorea.co.kr/list?Page_No=2"
    runner, _, _ = make(tmp_path, {page2: FetchError("시간 초과")}, sources=(ListingSource(JOBKOREA, (ListingRequest(JK_LIST), ListingRequest(page2))),))
    run = await run_all(runner)
    assert run["sites"][0]["error"] == "시간 초과" and run["sites"][0]["saved"] == 1


async def test_empty_listing_is_site_error(tmp_path):
    runner, _, _ = make(tmp_path, {SA_LIST: "<html>목록 구조가 바뀜</html>"})
    run = await run_all(runner)
    assert run["sites"][0]["error"] == "공고 링크 0건" and run["sites"][0]["candidates"] == 0


async def test_block_stops_site(tmp_path):
    mapping = {SA_LIST: saramin_list(1, 2, 3)}
    for i in (1, 2, 3):
        mapping[f"https://www.saramin.co.kr/zf_user/jobs/view?rec_idx={i}"] = FetchError("봇 확인·차단 화면")
    runner, _, _ = make(tmp_path, mapping, sources=SOURCES[:1])
    run = await run_all(runner)
    assert len(run["items"]) == 1 and run["sites"][0]["error"].startswith("차단·연속 실패로 중단")


async def test_three_consecutive_failures_stop_site(tmp_path):
    ids = range(1, 6)
    mapping = {SA_LIST: saramin_list(*ids)}
    for i in ids:
        mapping[f"https://www.saramin.co.kr/zf_user/jobs/view?rec_idx={i}"] = FetchError("HTTP 500")
    runner, _, _ = make(tmp_path, mapping, sources=SOURCES[:1])
    run = await run_all(runner)
    assert len(run["items"]) == 3 and run["sites"][0]["candidates"] == 5 and run["sites"][0]["failed"] == 3


async def test_incruit_520_stops_site_at_first(tmp_path):
    in_list = "https://job.incruit.com/list"
    mapping = {in_list: '<input type="hidden" name="JobPostNoList" value="1,2,3">'}
    for i in (1, 2, 3):
        mapping[f"https://job.incruit.com/jobdb_info/jobpost.asp?job={i}"] = FetchError("HTTP 520")
    runner, _, _ = make(tmp_path, mapping, sources=(ListingSource(INCRUIT, (ListingRequest(in_list),)),))
    run = await run_all(runner)
    assert len(run["items"]) == 1 and run["sites"][0]["candidates"] == 3
    assert run["sites"][0]["error"] == INCRUIT_HTTP_520_ERROR


async def test_other_site_520_keeps_consecutive_rule(tmp_path):
    ids = range(1, 6)
    mapping = {SA_LIST: saramin_list(*ids)}
    for i in ids:
        mapping[f"https://www.saramin.co.kr/zf_user/jobs/view?rec_idx={i}"] = FetchError("HTTP 520")
    runner, _, _ = make(tmp_path, mapping, sources=SOURCES[:1])
    run = await run_all(runner)
    assert len(run["items"]) == 3 and run["sites"][0]["error"].startswith("차단·연속 실패로 중단")


async def test_cross_site_duplicate_once(tmp_path):
    other = "https://www.saramin.co.kr/list2"
    sources = (ListingSource(SARAMIN, (ListingRequest(SA_LIST),)), ListingSource(SARAMIN, (ListingRequest(other),)))
    runner, _, _ = make(tmp_path, {other: saramin_list(55434315)}, sources=sources)
    run = await run_all(runner)
    assert len(run["items"]) == 1 and run["sites"][1]["candidates"] == 0


async def test_candidate_cap(tmp_path):
    runner, _, _ = make(tmp_path, {SA_LIST: saramin_list(*range(100, 125))}, sources=SOURCES[:1])
    run = await run_all(runner)
    assert run["sites"][0]["candidates"] == 20


async def test_notion_disconnected_mid_run_finishes(tmp_path):
    holder = {}

    def screen(p):
        holder["service"].notion_ready = False  # 첫 공고 처리 중 연결이 해제된 상황
        return p, None

    runner, _, service = make(tmp_path, screen=screen)
    holder["service"] = service
    run = await run_all(runner)
    assert [i["status"] for i in run["items"]] == ["저장 완료", "저장 실패"]
    assert run["finished_at"] and load_last(tmp_path / "data" / "last.json")["items"] == run["items"]


async def test_start_twice_raises(tmp_path):
    runner, _, service = make(tmp_path, delay=0.05)
    runner.start("screen", False)
    with pytest.raises(AlreadyRunning):
        runner.start("screen", False)
    await runner.aclose()
    service.notion_ready = False
    with pytest.raises(NotionNotReady):
        runner.start("screen", False)


def test_load_last_missing_or_corrupt(tmp_path):
    assert load_last(tmp_path / "none.json") is None
    for name, text in (("bad.json", "{"), ("list.json", "[]"), ("items.json", '{"items": []}'),
                       ("nostart.json", '{"items": [], "sites": []}'),
                       ("nosites.json", '{"items": [], "started_at": "x"}')):
        (tmp_path / name).write_text(text)
        assert load_last(tmp_path / name) is None


async def test_restart_reads_last(tmp_path):
    runner, _, service = make(tmp_path)
    run = await run_all(runner)
    again = CollectRunner(service, MapFetcher({}), tmp_path / "data" / "last.json", tmp_path / "c.json", sources=())
    assert again.snapshot()["items"] == run["items"]


async def test_cancel_keeps_previous_file(tmp_path):
    runner, _, _ = make(tmp_path, delay=0.05)
    path = tmp_path / "data" / "last.json"
    path.parent.mkdir()
    path.write_text('{"previous": true}')
    runner.start("screen", False)
    await asyncio.sleep(0.02)
    await runner.aclose()
    assert path.read_text() == '{"previous": true}' and not runner.running


async def test_stop_finishes_current_and_writes_partial(tmp_path):
    runner, _, _ = make(tmp_path, delay=0.05)
    assert not runner.stop()
    runner.start("screen", False)
    await asyncio.sleep(0.02)  # 사람인 목록을 받는 중
    assert runner.stop() and runner.stopping
    await runner.wait()
    run = json.loads((tmp_path / "data" / "last.json").read_text())
    assert run["stopped"] and [s["key"] for s in run["sites"]] == ["saramin"] and run["items"] == []
    assert not runner.running and not runner.stopping


async def test_runner_uses_saved_config(tmp_path):
    runner, _, _ = make(tmp_path, sources=None, cfg=CollectConfig(sites=["jumpit"]))
    await run_all(runner)
    assert runner._fetcher.urls and all(u.startswith("https://jumpit-api.saramin.co.kr/") for u in runner._fetcher.urls)


async def test_max_per_site_from_config(tmp_path):
    mapping = {SA_LIST: saramin_list(*range(100, 105))}
    runner, _, _ = make(tmp_path, mapping, sources=SOURCES[:1], cfg=CollectConfig(max_per_site=2))
    run = await run_all(runner)
    assert run["sites"][0]["candidates"] == 2 and len(run["items"]) == 2


async def test_update_during_run_applies_next(tmp_path):
    runner, _, _ = make(tmp_path, sources=None, delay=0.01, cfg=CollectConfig(sites=["saramin"]))
    runner.start("screen", True)
    runner.update_config(CollectConfig(sites=["incruit"]))
    await runner.wait()
    assert runner._fetcher.urls and all("saramin.co.kr" in u for u in runner._fetcher.urls)
    runner._fetcher.urls.clear()
    await run_all(runner, True)
    assert runner._fetcher.urls and all("incruit.com" in u for u in runner._fetcher.urls)


def test_update_config_write_failure_keeps_old(tmp_path, monkeypatch):
    runner, _, _ = make(tmp_path)
    old = runner.config

    def boom(path, cfg):
        raise OSError("disk full")

    monkeypatch.setattr("app.collect_runner.save_config", boom)
    with pytest.raises(OSError):
        runner.update_config(CollectConfig(max_per_site=5))
    assert runner.config is old


def test_corrupt_config_problem(tmp_path):
    (tmp_path / "collect_settings.json").write_text("{broken", encoding="utf-8")
    runner, _, _ = make(tmp_path)
    assert runner.config_problem == CONFIG_PROBLEM and runner.config == CollectConfig()
    runner.update_config(CollectConfig())
    assert runner.config_problem is None
    assert json.loads((tmp_path / "collect_settings.json").read_text(encoding="utf-8"))["keywords"] == ["python"]


async def test_items_carry_company(tmp_path):
    """결과 항목이 확정 회사명을 싣는다(화면 마크용)."""
    runner, _, _service = make(tmp_path)
    run = await run_all(runner)
    assert all("company" in i for i in run["items"]) and any(i["company"] for i in run["items"])


async def test_run_history_keeps_recent_summaries(tmp_path):
    """실행마다 공고 목록 없는 요약을 최신 먼저 남기고, 새 실행기도 파일에서 읽으며, 최대 개수를 넘으면 오래된 것부터 버린다."""
    import app.collect_runner as runner_mod
    runner, _, _ = make(tmp_path, sources=())
    assert runner.history == []
    await run_all(runner, dry_run=True)
    await run_all(runner)
    assert [h["dry_run"] for h in runner.history] == [False, True]
    assert "items" not in runner.history[0] and runner.history[0]["finished_at"]
    again, _, _ = make(tmp_path, sources=())
    assert again.history == runner.history
    runner_mod.HISTORY_KEPT, kept = 2, runner_mod.HISTORY_KEPT
    try:
        await run_all(again)
    finally:
        runner_mod.HISTORY_KEPT = kept
    assert len(again.history) == 2 and again.history[1] == runner.history[0]


def test_run_history_seeds_from_last_result(tmp_path):
    """기록 파일이 없으면 마지막 결과를 첫 기록으로 쓰고, 깨진 기록 파일은 빈 목록으로 본다."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "last.json").write_text(json.dumps({"started_at": "2026-12-09T09:30:00+09:00", "finished_at": None, "trigger": "schedule",
                                                "dry_run": False, "error": None, "stopped": False, "sites": [], "items": [{"x": 1}]}), encoding="utf-8")
    runner, _, _ = make(tmp_path, sources=())
    assert [h["started_at"] for h in runner.history] == ["2026-12-09T09:30:00+09:00"] and "items" not in runner.history[0]
    (data / "collect_history.json").write_text("{깨짐", encoding="utf-8")
    assert load_history(data / "collect_history.json") == []


async def test_duplicate_across_keywords_processed_once(tmp_path):
    """검색어 2개가 같은 공고를 돌려줘도 한 번만 처리한다."""
    other = "https://www.saramin.co.kr/list_b"
    sources = (ListingSource(SARAMIN, (ListingRequest(SA_LIST, keyword="a"), ListingRequest(other, keyword="b"))),)
    runner, _, _ = make(tmp_path, {other: saramin_list(55434315)}, sources=sources)
    run = await run_all(runner)
    assert len(run["items"]) == 1 and run["sites"][0]["candidates"] == 1


async def test_max_per_site_is_site_total(tmp_path):
    """max_per_site는 검색어를 합친 사이트 합계 상한이다."""
    other = "https://www.saramin.co.kr/list_b"
    sources = (ListingSource(SARAMIN, (ListingRequest(SA_LIST, keyword="a"), ListingRequest(other, keyword="b"))),)
    mapping = {SA_LIST: saramin_list(*range(100, 103)), other: saramin_list(*range(200, 203))}
    runner, _, _ = make(tmp_path, mapping, sources=sources, cfg=CollectConfig(max_per_site=4))
    run = await run_all(runner)
    assert run["sites"][0]["candidates"] == 4  # 상세는 404라 연속 실패로 멈춘다
    assert any("rec_idx=200" in i["url"] for i in run["items"])  # 첫 검색어가 상한을 독점하지 않는다


async def test_failed_keyword_page_keeps_other_keywords(tmp_path):
    """첫 검색어 목록이 실패해도 다음 검색어 목록은 처리하고 오류는 남긴다."""
    other = "https://www.saramin.co.kr/list_b"
    sources = (ListingSource(SARAMIN, (ListingRequest(SA_LIST, keyword="a"), ListingRequest(other, keyword="b"))),)
    runner, _, _ = make(tmp_path, {SA_LIST: FetchError("HTTP 500"), other: saramin_list(55434315)}, sources=sources)
    run = await run_all(runner)
    assert run["sites"][0]["error"] == "HTTP 500" and run["sites"][0]["candidates"] == 1 and len(run["items"]) == 1


async def test_blocked_listing_moves_to_next_site(tmp_path):
    """첫 사이트 목록이 429면 그 사이트만 오류로 남기고 다음 사이트를 처리한다."""
    runner, _, _ = make(tmp_path, {SA_LIST: FetchError("HTTP 429")})
    run = await run_all(runner)
    assert run["sites"][0]["error"] == "HTTP 429" and run["sites"][1]["saved"] == 1


async def test_post_listing_passes_body(tmp_path):
    """body가 있는 목록 요청은 POST 인자를 fetcher에 넘긴다."""
    got = {}

    class PostFetcher(MapFetcher):
        async def fetch(self, url, site, **post):
            got.update(post)
            return '{"data": []}', url

    runner, _, _ = make(tmp_path, sources=(ListingSource(SARAMIN, (ListingRequest("https://x/api", b"{}", "application/json"),)),))
    runner._fetcher = PostFetcher({})
    await run_all(runner)
    assert got == {"body": b"{}", "content_type": "application/json"}


async def test_screen_gets_keywords_of_each_candidate(tmp_path, monkeypatch):
    """후보를 찾은 검색어가 선별까지 간다. 두 검색어가 같은 공고를 찾으면 둘 다 넘긴다."""
    for module in ("app.service", "app.collect_runner"):  # 고정 HTML의 마감일이 지나지 않은 날
        monkeypatch.setattr(f"{module}.today_kst", lambda: date(2026, 11, 8))
    other = "https://www.saramin.co.kr/list_b"
    sources = (ListingSource(SARAMIN, (ListingRequest(SA_LIST, keyword="디자이너"), ListingRequest(other, keyword="회계"))),)
    runner, store, _ = make(tmp_path, {other: saramin_list(55434315)}, sources=sources, screen=None,
                            cfg=CollectConfig(region="any", career_max=None, career_min=None, title_exclude_words=[],
                                              body_signal_words=[]))
    run = await run_all(runner, dry_run=True)
    assert [i["message"] for i in run["items"]] == ["검색어 불일치: 디자이너, 회계"] and store.create_calls == 0


async def test_stored_urls_do_not_take_candidate_slots(tmp_path):
    """이미 저장한 공고는 상한을 자르기 전에 빼고 '이미 있음'으로 남긴다. 종료 항목은 후보에 남는다."""
    store = FakeStore()
    base = "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx="
    store.pages += [{"id": "a", "url": "https://notion.so/a", "url_prop": base + "100", "title": "저장한 공고"},
                    {"id": "b", "url": "https://notion.so/b", "url_prop": base + "101",
                     "properties": {"지원 단계": {"type": "status", "status": {"name": "⏹️ 종료"}}}}]
    runner, _, _ = make(tmp_path, {SA_LIST: saramin_list(100, 101, 102, 103)}, sources=SOURCES[:1], store=store,
                        cfg=CollectConfig(max_per_site=2))
    run = await run_all(runner)
    assert [i["url"][len(base):] for i in run["items"]] == ["100", "101", "102"]
    assert run["items"][0]["status"] == "이미 있음" and run["items"][0]["title"] == "저장한 공고"
    assert run["sites"][0]["exists"] == 1 and run["sites"][0]["candidates"] == 3


async def test_sites_overlap_but_saves_do_not(tmp_path):
    """상세 요청은 사이트끼리 겹치고, 선별·저장은 겹치지 않는다. 결과는 사이트 순서로 모은다."""
    active, peak = {"fetch": 0, "save": 0}, {"fetch": 0, "save": 0}

    async def enter(kind):
        active[kind] += 1
        peak[kind] = max(peak[kind], active[kind])
        await asyncio.sleep(0.02)
        active[kind] -= 1

    class CountingFetcher(MapFetcher):
        async def fetch(self, url, site, **post):
            await enter("fetch")
            return await super().fetch(url, site, **post)

    class CountingStore(FakeStore):
        async def find_or_create_company(self, name):
            await enter("save")
            return await super().find_or_create_company(name)

        async def create_posting(self, posting, company_id):
            await enter("save")
            return await super().create_posting(posting, company_id)

    ids = (55434315, 55434316)
    details = {f"https://www.saramin.co.kr/zf_user/jobs/view?rec_idx={i}": DETAILS[SA_URL] for i in ids}
    runner, _, _ = make(tmp_path, store=CountingStore())
    runner._fetcher = runner._collector.http = CountingFetcher({**DETAILS, **LISTS, **details, SA_LIST: saramin_list(*ids)})
    run = await run_all(runner)
    assert peak == {"fetch": 2, "save": 1}
    assert [i["site"] for i in run["items"]] == ["saramin", "saramin", "jobkorea"]
