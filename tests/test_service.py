"""가짜 수집기·가짜 노션으로 처리 흐름 검증 (네트워크 없음)."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app.collection.fetcher import BlockedTarget, FetchError, PostingGone
from dataclasses import replace

from app.models import JobStatus
from app.notion.pages import normalize_title, page_url
from app.notion.store import NotionStore
from app.collection.collector import Collector, batch_collector
from app.collection.urls import normalize
from app.service import JobService, Screening
from tests.helpers import load

LIVE = load("saramin_55434315.html")
URL = "https://www.saramin.co.kr/zf_user/jobs/relay/view?isMypage=no&rec_idx=55434315&recommend_ids=abc"
CANON = "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=55434315"


class FakeFetcher:
    def __init__(self, html=None, error=None, final_url=None, delay=0.0, name="httpx"):
        self.html, self.error, self.final_url, self.delay, self.name = html, error, final_url, delay, name
        self.calls = 0
        self.urls: list[str] = []

    async def fetch(self, url, site):
        self.urls.append(url)
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.error:
            raise FetchError(self.error)
        return self.html, self.final_url or url


class FakeStore:
    def __init__(self, fail_create_once=False, create_lands_anyway=False):
        self.pages: list[dict] = []
        self.companies: dict[str, str] = {}
        self.fail_create_once = fail_create_once
        self.create_lands_anyway = create_lands_anyway
        self.create_calls = 0
        self.rest_saved = True
        self.company_creates = 0
        self.updates: list[tuple] = []
        self.update_skips: str | None = None

    def is_ended(self, page):
        return NotionStore.is_ended(SimpleNamespace(job_props={"stage": ("지원 단계", {})}), page)

    async def stored_urls(self):
        return {p["url_prop"]: (p.get("title"), p.get("url")) for p in self.pages if not self.is_ended(p)}

    async def update_posting(self, page_id, posting, company_id):
        if not self.update_skips:
            self.updates.append((page_id, posting.url))
        return self.update_skips

    async def find_by_url(self, target):
        await asyncio.sleep(0.01)
        for p in reversed(self.pages):
            if p["url_prop"] == target.url:
                return p
        return None

    async def find_or_create_company(self, name):
        if name not in self.companies:
            self.company_creates += 1
        return self.companies.setdefault(name, f"company-{len(self.companies) + 1}")

    async def find_company(self, name):
        return self.companies.get(name)

    async def find_by_title(self, p, company_page_id):
        if company_page_id is None:
            return None
        for page in self.pages:
            if page["company"] == company_page_id and normalize_title(page["title"], p.company) == normalize_title(p.title, p.company):
                return page
        return None

    async def create_posting(self, posting, company_id):
        self.create_calls += 1
        await asyncio.sleep(0.01)
        page = {"id": f"page-{len(self.pages) + 1}", "url": f"https://notion.so/p{len(self.pages) + 1}",
                "url_prop": posting.url, "title": posting.title, "company": company_id,
                "career": posting.career_select}
        if self.fail_create_once:
            self.fail_create_once = False
            if self.create_lands_anyway:
                self.pages.append(page)
            raise httpx.ReadTimeout("cut")
        self.pages.append(page)
        return page

    async def append_rest(self, page_id, posting):
        return self.rest_saved


def make(http, store, browser=None):
    return JobService(Collector(http, browser), store)


@pytest.mark.parametrize("cut", [False, True])
async def test_body_rest_failure_is_partial(cut):
    """본문 뒷부분을 못 붙이면 저장 완료로 표시하지 않는다. 생성 응답이 끊겨 다시 찾은 페이지도 같다."""
    store = FakeStore(fail_create_once=cut, create_lands_anyway=cut)
    store.rest_saved = False
    svc = make(FakeFetcher(LIVE), store)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.PARTIAL and "본문 뒷부분" in job.message
    assert job.page_id == "page-1" and store.create_calls == 1


async def test_saved():
    store = FakeStore()
    svc = make(FakeFetcher(LIVE), store)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.SAVED
    assert job.normalized_url == CANON
    assert store.pages[0]["url_prop"] == CANON
    assert store.pages[0]["company"] == "company-1"
    assert job.notion_url == "https://notion.so/p1"
    assert job.company and job.to_dict()["company"] == job.company
    assert job.page_id == "page-1"


async def test_same_url_pasted_three_times_creates_one():
    store = FakeStore()
    svc = make(FakeFetcher(LIVE, delay=0.05), store)
    jobs = [svc.submit(URL) for _ in range(3)]
    await svc.wait_idle()
    statuses = sorted(j.status.value for j in jobs)
    assert statuses == sorted([JobStatus.SAVED.value, JobStatus.EXISTS.value, JobStatus.EXISTS.value])
    assert len(store.pages) == 1
    assert all(j.notion_url for j in jobs)


async def test_existing_url_skips_fetch():
    store = FakeStore()
    store.pages.append({"id": "old", "url": "https://notion.so/old", "url_prop": CANON,
                        "properties": {"공고명": {"type": "title", "title": [{"plain_text": "백엔드 "}, {"plain_text": "개발자"}]}}})
    http = FakeFetcher(LIVE)
    svc = make(http, store)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.EXISTS and job.notion_url == "https://notion.so/old"
    assert job.title == "백엔드 개발자"
    assert http.calls == 0


async def test_fetch_failed_both():
    svc = make(FakeFetcher(error="HTTP 500"), FakeStore(), FakeFetcher(error="브라우저 로딩 실패", name="playwright"))
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.FETCH_FAILED
    assert "httpx: HTTP 500" in job.message and "playwright" in job.message


async def test_block_page_is_fetch_failed():
    svc = make(FakeFetcher("<html><body>차단</body></html>"), FakeStore())
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.FETCH_FAILED


async def test_redirect_to_other_posting_is_fetch_failed():
    other = "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=43403012"
    svc = make(FakeFetcher(LIVE, final_url=other), FakeStore())
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.FETCH_FAILED and "다른 공고" in job.message


async def test_partial_when_body_missing_and_browser_fallback_used():
    html = LIVE
    start = html.index('<div class="user_content')
    end = html.index("</div>", start)
    image_only = html[:start] + '<div class="user_content jobsViewDetail_55434315"><img src="x">' + html[end:]
    browser = FakeFetcher(image_only, name="playwright")
    store = FakeStore()
    svc = make(FakeFetcher(image_only), store, browser)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert browser.calls == 0  # 서버가 HTML을 다 주는 사이트라 브라우저로 다시 열지 않음
    assert job.status is JobStatus.PARTIAL
    assert len(store.pages) == 1


async def test_browser_used_when_http_failed():
    browser = FakeFetcher(LIVE, name="playwright")
    svc = make(FakeFetcher(error="응답 시간 초과"), FakeStore(), browser)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert browser.calls == 1 and job.status is JobStatus.SAVED


@pytest.mark.parametrize("error", ["HTTP 403", "HTTP 429", "봇 확인 화면"])
async def test_browser_not_used_when_http_blocked(error):
    """사이트가 막은 요청을 브라우저로 다시 보내 우회하지 않는다."""
    browser = FakeFetcher(LIVE, name="playwright")
    svc = make(FakeFetcher(error=error), FakeStore(), browser)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert browser.calls == 0 and job.status is JobStatus.FETCH_FAILED and error in job.message


async def test_blocked_target_not_retried_in_browser():
    class Blocked(FakeFetcher):
        async def fetch(self, url, site):
            self.calls += 1
            raise BlockedTarget("내부망 주소로 연결되는 링크라 요청하지 않음")

    browser = FakeFetcher(LIVE, name="playwright")
    svc = make(Blocked(), FakeStore(), browser)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert browser.calls == 0
    assert job.status is JobStatus.FETCH_FAILED and "내부망" in job.message


async def test_unexpected_browser_error_keeps_http_partial():
    class Crashing(FakeFetcher):
        async def fetch(self, url, site):
            self.calls += 1
            raise RuntimeError("page is navigating")

    url = "https://careers.example.com/jobs/1"
    shell = "<html><head><title>백엔드 개발자</title></head><body></body></html>"
    store = FakeStore()
    svc = make(FakeFetcher(shell), store, Crashing(name="playwright"))
    job = svc.submit(url)
    await svc.wait_idle()
    assert job.status is JobStatus.PARTIAL and len(store.pages) == 1


async def test_unexpected_error_on_last_fetcher_is_fetch_failed():
    class Crashing(FakeFetcher):
        async def fetch(self, url, site):
            raise RuntimeError("Target closed")

    svc = make(FakeFetcher(error="HTTP 500"), FakeStore(), Crashing(name="playwright"))
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.FETCH_FAILED and "playwright: RuntimeError" in job.message


async def test_create_timeout_but_page_landed_is_not_duplicated():
    store = FakeStore(fail_create_once=True, create_lands_anyway=True)
    svc = make(FakeFetcher(LIVE), store)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.SAVED
    assert len(store.pages) == 1 and store.create_calls == 1


async def test_create_timeout_not_landed_retries_once():
    store = FakeStore(fail_create_once=True, create_lands_anyway=False)
    svc = make(FakeFetcher(LIVE), store)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.SAVED
    assert len(store.pages) == 1 and store.create_calls == 2


async def test_invalid_input():
    svc = make(FakeFetcher(LIVE), FakeStore())
    job = svc.submit("https://www.jobkorea.co.kr/Search/?stext=python")
    assert job.status is JobStatus.INVALID
    job2 = svc.submit("http://127.0.0.1:8000/")
    assert job2.status is JobStatus.INVALID
    assert svc.submit("https://[채용] 백엔드").status is JobStatus.INVALID  # urlsplit이 ValueError를 내는 입력


async def test_notion_not_ready():
    store = FakeStore()
    svc = make(FakeFetcher(LIVE), store)
    svc.notion_ready = False
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.SAVE_FAILED and not store.pages


def test_page_url_fallback():
    assert page_url({"id": "ab-cd"}) == "https://www.notion.so/abcd"


# ---------------------------------------------------------------- 사이트별 수집 순서

JK_MAIN = load("jobkorea_49874788.html")
JK_BODY = load("jobkorea_49874788_body.html")


class UrlFetcher(FakeFetcher):
    def __init__(self, mapping, name="httpx"):
        super().__init__(name=name)
        self.mapping = mapping

    async def fetch(self, url, site):
        self.calls += 1
        self.urls.append(url)
        for key, html in self.mapping.items():
            if key in url:
                if isinstance(html, Exception):
                    raise html
                return html, url
        raise FetchError("HTTP 404")


async def test_jobkorea_fetches_body_page():
    http = UrlFetcher({"GI_Read_Comt_Ifrm": JK_BODY, "GI_Read/49874788": JK_MAIN})
    store = FakeStore()
    svc = make(http, store)
    job = svc.submit("https://www.jobkorea.co.kr/Recruit/GI_Read/49874788?rPageCode=SL")
    await svc.wait_idle()
    assert job.status is JobStatus.SAVED and job.site == "잡코리아"
    assert any("GI_Read_Comt_Ifrm?Gno=49874788" in u for u in http.urls)


async def test_jobkorea_body_page_failure_is_partial():
    http = UrlFetcher({"GI_Read_Comt_Ifrm": FetchError("HTTP 500"), "GI_Read/49874788": JK_MAIN})
    svc = make(http, FakeStore())
    job = svc.submit("https://www.jobkorea.co.kr/Recruit/GI_Read/49874788")
    await svc.wait_idle()
    assert job.status is JobStatus.PARTIAL


async def test_jobkorea_body_page_unexpected_error_is_partial():
    http = UrlFetcher({"GI_Read_Comt_Ifrm": RuntimeError("page is navigating"), "GI_Read/49874788": JK_MAIN})
    svc = make(http, FakeStore())
    job = svc.submit("https://www.jobkorea.co.kr/Recruit/GI_Read/49874788")
    await svc.wait_idle()
    assert job.status is JobStatus.PARTIAL


SPA_SHELL = "<html><head><title>Careers</title></head><body><div id='__next'></div></body></html>"
SPA_RENDERED = """<html><head><title>Careers</title></head><body><main><h1>데이터 엔지니어 신입</h1>
<dl><dt>경력</dt><dd>신입</dd></dl><h3>주요업무</h3><ul><li>ETL 개발</li></ul></main></body></html>"""


async def test_js_site_uses_browser_after_empty_shell():
    browser = UrlFetcher({"careers.example-corp.com": SPA_RENDERED}, name="playwright")
    svc = make(UrlFetcher({"careers.example-corp.com": SPA_SHELL}), FakeStore(), browser)
    job = svc.submit("https://careers.example-corp.com/jobs/91234")
    await svc.wait_idle()
    assert browser.calls == 1  # 자체 채용 사이트는 JS로 그릴 수 있어 브라우저로 다시 연다
    assert job.status is JobStatus.SAVED and job.title == "데이터 엔지니어 신입"


async def test_jasoseol_and_catch_not_reopened_in_browser():
    jss = load("jasoseol_107042.html")
    catch = load("catch_578555.html")
    browser = UrlFetcher({}, name="playwright")
    catch_body = load("catch_578555_body.html")
    svc = make(UrlFetcher({"jasoseol.com": jss, "RecruitInfoDetails": catch, "recruitDetail": catch_body}),
               FakeStore(), browser)
    j1 = svc.submit("https://jasoseol.com/recruit/107042")
    j2 = svc.submit("https://www.catch.co.kr/NCS/RecruitInfoDetails/578555")
    await svc.wait_idle()
    assert browser.calls == 0  # 추천 공고가 섞이는 렌더링 페이지를 쓰지 않음
    assert j1.status is JobStatus.PARTIAL and "미검증" not in j1.message
    assert j2.status is JobStatus.PARTIAL and "미검증" not in j2.message  # 둘 다 본문이 이미지인 공고


async def test_js_site_without_browser_fails_cleanly():
    svc = make(UrlFetcher({"careers.example-corp.com": SPA_SHELL}), FakeStore(), None)
    job = svc.submit("https://careers.example-corp.com/jobs/91234")
    await svc.wait_idle()
    assert job.status is JobStatus.FETCH_FAILED


async def test_past_deadline_marked_expired():
    store = FakeStore()
    expired = load("saramin_54220010_expired.html")
    svc = make(FakeFetcher(expired), store)
    job = svc.submit("https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=54220010")
    await svc.wait_idle()
    assert job.status is JobStatus.SAVED and "마감된 공고" in job.message


async def test_store_swapped_mid_job_keeps_using_original_store():
    old, new = FakeStore(), FakeStore()
    svc = make(FakeFetcher(LIVE, delay=0.05), old)
    job = svc.submit(URL)
    await asyncio.sleep(0.02)  # 수집 중에 노션 연결 교체
    svc.store = new
    await svc.wait_idle()
    assert job.status is JobStatus.SAVED
    assert len(old.pages) == 1 and not new.pages and not new.companies


# ---------------------------------------------------------------- 자동 담기 경로 (run_one)

CLOSED = {"properties": {"지원 단계": {"type": "status", "status": {"name": "⏹️ 종료"}}}}


def auto(store, screen=lambda p: (p, None), dry_run=False, fetcher=None):
    """가짜 수집기를 쓰는 Screening을 만든다."""
    return Screening(screen, Collector(fetcher or FakeFetcher(LIVE), None), dry_run)


async def test_run_one_skipped_not_saved():
    store = FakeStore()
    svc = make(FakeFetcher(LIVE), store)
    job = await svc.run_one(URL, auto(store, screen=lambda p: (p, "근무지 제외: 부산")))
    assert job.status is JobStatus.SKIPPED and job.message == "근무지 제외: 부산"
    assert store.create_calls == 0 and not svc.jobs


async def test_run_one_saves_with_adjusted_posting():
    store = FakeStore()
    svc = make(FakeFetcher(LIVE), store)
    job = await svc.run_one(URL, auto(store, screen=lambda p: (replace(p, career_select="2년 이상"), None)))
    assert job.status is JobStatus.SAVED
    assert store.pages[0]["career"] == "2년 이상"


async def test_run_one_title_duplicate_is_exists():
    store = FakeStore()
    svc = make(FakeFetcher(LIVE), store)
    first = await svc.run_one(URL, auto(store))
    store.pages[0]["url_prop"] = "https://other.example/1"  # 같은 공고가 다른 URL로 올라와 있는 상황
    job = await svc.run_one(URL, auto(store))
    assert first.status is JobStatus.SAVED
    assert job.status is JobStatus.EXISTS and job.message == "같은 기업·공고명 항목이 이미 있음"
    assert store.create_calls == 1 and job.notion_url == "https://notion.so/p1"
    assert first.page_id == "page-1" and job.page_id is None  # 공고명만 맞은 페이지는 마감 고치기 대상이 아니다


async def test_run_one_dry_run_writes_nothing():
    store = FakeStore()
    svc = make(FakeFetcher(LIVE), store)
    job = await svc.run_one(URL, auto(store, dry_run=True))
    assert job.status is JobStatus.PREVIEW and job.message == "미리보기: 저장하지 않음"
    assert store.create_calls == 0 and store.company_creates == 0


def ended_store(url_prop=CANON, **kw):
    store = FakeStore()
    company = kw.pop("company", None)
    store.pages.append({"id": "old", "url": "https://notion.so/old", "url_prop": url_prop, "company": company,
                        "title": kw.pop("title", ""), **CLOSED})
    return store


async def test_run_one_updates_ended_page_with_same_url():
    store = ended_store()
    job = await make(FakeFetcher(LIVE), store).run_one(URL, auto(store))
    assert (job.status, job.message, job.notion_url) == (JobStatus.SAVED, "종료 항목 갱신", "https://notion.so/old")
    assert store.updates == [("old", CANON)] and store.create_calls == 0


async def test_run_one_updates_ended_page_with_same_title():
    store = FakeStore()
    svc = make(FakeFetcher(LIVE), store)
    await svc.run_one(URL, auto(store))
    store.pages[0].update(url_prop="https://other.example/1", **CLOSED)
    job = await svc.run_one(URL, auto(store))
    assert job.message == "종료 항목 갱신" and store.updates == [("page-1", CANON)] and store.create_calls == 1


async def test_run_one_ended_page_needs_screening_to_pass():
    store = ended_store()
    job = await make(FakeFetcher(LIVE), store).run_one(URL, auto(store, screen=lambda p: (p, "마감됨")))
    assert job.status is JobStatus.SKIPPED and store.updates == []


async def test_run_one_ended_page_dry_run_only_marks():
    store = ended_store()
    job = await make(FakeFetcher(LIVE), store).run_one(URL, auto(store, dry_run=True))
    assert (job.status, job.message) == (JobStatus.PREVIEW, "종료 항목 갱신 대상") and store.updates == []


async def test_run_one_ended_update_skip_reason():
    store = ended_store()
    store.update_skips = "하위 페이지·데이터베이스가 있음"
    job = await make(FakeFetcher(LIVE), store).run_one(URL, auto(store))
    assert job.status is JobStatus.EXISTS and job.message == "종료 항목 갱신 건너뜀: 하위 페이지·데이터베이스가 있음"


async def test_pasted_link_leaves_ended_page():
    store = ended_store()
    svc = make(FakeFetcher(LIVE), store)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.EXISTS and store.updates == []


async def test_run_one_uses_screening_collector():
    store = FakeStore()
    default = FakeFetcher(error="x")
    svc = make(default, store)
    job = await svc.run_one(URL, auto(store))
    assert job.status is JobStatus.SAVED and default.calls == 0


async def test_run_one_invalid_url():
    svc = make(FakeFetcher(LIVE), FakeStore())
    job = await svc.run_one("http://127.0.0.1:8000/", auto(FakeStore()))
    assert job.status is JobStatus.INVALID and not svc.jobs


async def test_submit_unchanged_by_screening_rules():
    class Harsh(Collector):
        """선별 기준에 걸릴 공고(부산, 3년 이상)를 돌려주는 수집기."""

        async def collect(self, target):
            return replace(await super().collect(target), location="부산 해운대구", career_select="3년 이상")

    store = FakeStore()
    svc = JobService(Harsh(FakeFetcher(LIVE), None), store)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.SAVED and store.pages[0]["career"] == "3년 이상"  # 수동 경로는 선별하지 않는다
    assert list(svc.jobs.values()) == [job]


def test_status_group():
    S = JobStatus
    assert {s: s.group for s in S} == {
        S.SAVED: "saved", S.PARTIAL: "saved", S.PREVIEW: "saved", S.EXISTS: "exists", S.SKIPPED: "skipped",
        S.FETCH_FAILED: "failed", S.SAVE_FAILED: "failed", S.INVALID: "failed", S.PROCESSING: "processing"}
    assert S.SKIPPED.css == "skipped" and S.PREVIEW.css == "preview"


async def test_collector_skips_catch_body_only_when_configured():
    """자동 담기용 Collector(skip_body_sites)는 캐치 /controls 본문을 요청하지 않고, 기본 Collector는 요청한다."""
    target = normalize("https://www.catch.co.kr/NCS/RecruitInfoDetails/578555")
    page = load("catch_578555.html")
    auto, manual = FakeFetcher(page), FakeFetcher(page)
    await Collector(auto, None, skip_body_sites=("catch",)).collect(target)
    await Collector(manual, None).collect(target)
    assert auto.urls == [target.url]
    assert manual.urls == [target.url, "https://www.catch.co.kr/controls/recruitDetail/578555"]


OKKY_URL = "https://jobs.okky.kr/recruits/1568902"
OKKY_SHELL = "<html><head><title>OKKY Jobs - 농협 금융 시스템 운영</title></head><body><div id='app'></div></body></html>"


async def test_batch_collector_renders_registered_js_site():
    """OKKY는 httpx 응답에 제목뿐이라 자동 담기와 마감 일괄 확인도 브라우저로 본문을 받는다."""
    browser = FakeFetcher(load("okky_1568902_rendered.html"), name="playwright")
    p = await batch_collector(FakeFetcher(OKKY_SHELL), browser).collect(normalize(OKKY_URL))
    assert browser.calls == 1 and p.body_found and p.location == "경기 의왕시"


@pytest.mark.parametrize("url,http", [
    (CANON, FakeFetcher(error="응답 시간 초과")),
    ("https://careers.example-corp.com/jobs/1", FakeFetcher(error="응답 시간 초과")),  # 자체 채용 사이트도 JS 사이트지만 제외
    (OKKY_URL, FakeFetcher(error="HTTP 429")),
])
async def test_batch_collector_keeps_browser_closed(url, http):
    browser = FakeFetcher(LIVE, name="playwright")
    with pytest.raises(FetchError):
        await batch_collector(http, browser).collect(normalize(url))
    assert browser.calls == 0


async def test_batch_collector_reports_browser_block():
    """브라우저가 막혔는데 제목만 있는 결과를 돌려주면 그 사이트를 중단하지 못하고 계속 요청한다."""
    browser = FakeFetcher(error="HTTP 403", name="playwright")
    with pytest.raises(FetchError, match="HTTP 403"):
        await batch_collector(FakeFetcher(OKKY_SHELL), browser).collect(normalize(OKKY_URL))
    assert (await Collector(FakeFetcher(OKKY_SHELL), browser).collect(normalize(OKKY_URL))).title  # 붙여넣은 링크는 제목이라도 저장


# ------------------------------------------------------------ 마감 확인
from datetime import date, timedelta


from app.models import Job, Posting
from app.parsers.common import today_kst
from app.service import DeadlineMismatch, deadline_state


def _posting(deadline=None, expired=False, raw=None):
    return Posting(source="saramin", url=CANON, title="[회사] 백엔드", raw_title="백엔드", company="회사",
                   deadline=deadline, deadline_raw=raw, expired=expired)


class PostingCollector:
    """정해 둔 Posting을 돌려주거나 FetchError를 낸다."""

    def __init__(self, posting=None, error=None):
        self.posting, self.error, self.calls = posting, error, 0

    async def collect(self, target):
        self.calls += 1
        if self.error:
            raise FetchError(self.error)
        return self.posting


class DeadlineStore(FakeStore):
    """마감일 열 하나만 가진 가짜 노션. mapped=False면 마감일 열을 정하지 못한 상태."""

    def __init__(self, current=None, mapped=True):
        super().__init__()
        self.current, self.mapped, self.reads, self.writes = current, mapped, 0, []

    async def read_deadline(self, page_id):
        self.reads += 1
        return ("마감일", self.current) if self.mapped else None

    async def update_deadline(self, page_id, deadline):
        await asyncio.sleep(0.01)
        self.writes.append((page_id, deadline))
        self.current = deadline


    async def end_posting(self, page_id, deadline):
        self.writes.append(("end", page_id, deadline))

    async def trash_posting(self, page_id):
        self.writes.append(("trash", page_id))


def saved_job():
    job = Job(input_url=CANON, normalized_url=CANON, status=JobStatus.SAVED, page_id="page-1")
    return job


def test_deadline_state_needs_concrete_signal():
    today = date(2026, 12, 10)
    assert deadline_state(_posting(expired=True), today) == "closed"
    assert deadline_state(_posting(date(2026, 12, 9)), today) == "closed"
    assert deadline_state(_posting(date(2026, 12, 10)), today) == "open"
    assert deadline_state(_posting(raw="상시채용"), today) == "unknown"  # 마감 신호가 없으면 모집 중으로 보지 않는다
    assert deadline_state(_posting(), today) == "unknown"


async def test_check_deadline_reports_change_without_writing():
    later = (today_kst() + timedelta(days=30)).isoformat()
    store = DeadlineStore(current="2026-12-01")
    svc = JobService(PostingCollector(_posting(date.fromisoformat(later))), store)
    job = saved_job()
    check = await svc.check_deadline(job)
    assert check["state"] == "open" and check["deadline"] == later and check["checked_at"]
    assert check["changed"] and check["prop"] == "마감일" and check["notion_deadline"] == "2026-12-01"
    assert store.writes == [] and job.to_dict()["deadline_check"] == check


async def test_check_deadline_fetch_failure_and_missing_mapping():
    store = DeadlineStore(current="2026-12-01")
    svc = JobService(PostingCollector(error="HTTP 503"), store)
    failed = await svc.check_deadline(saved_job())
    assert failed["state"] == "unknown" and "HTTP 503" in failed["note"] and not failed["changed"] and store.reads == 0
    unmapped = DeadlineStore(mapped=False)
    svc = JobService(PostingCollector(_posting(today_kst() + timedelta(days=3))), unmapped)
    job = saved_job()
    check = await svc.check_deadline(job)
    assert check["state"] == "open" and not check["changed"] and "열을 정하지 못해" in check["note"]
    with pytest.raises(DeadlineMismatch):
        await svc.update_deadline(job, check["deadline"])
    assert unmapped.writes == []


async def test_update_deadline_writes_only_checked_value():
    later = (today_kst() + timedelta(days=30)).isoformat()
    store = DeadlineStore(current="2026-12-01")
    svc = JobService(PostingCollector(_posting(date.fromisoformat(later))), store)
    job = saved_job()
    with pytest.raises(DeadlineMismatch):  # 확인 전에는 쓰지 않는다
        await svc.update_deadline(job, later)
    await svc.check_deadline(job)
    with pytest.raises(DeadlineMismatch):  # 확인한 값과 다른 날짜
        await svc.update_deadline(job, "2030-01-01")
    results = await asyncio.gather(svc.update_deadline(job, later), svc.update_deadline(job, later), return_exceptions=True)
    assert store.writes == [("page-1", later)]  # 동시에 눌러도 한 번만 쓴다
    assert isinstance(results[1], DeadlineMismatch) and results[0]["notion_deadline"] == later and not results[0]["changed"]


async def test_update_deadline_rejects_stale_connection_or_value():
    later = (today_kst() + timedelta(days=30)).isoformat()
    store = DeadlineStore(current="2026-12-01")
    svc = JobService(PostingCollector(_posting(date.fromisoformat(later))), store)
    job = saved_job()
    await svc.check_deadline(job)
    store.current = "2026-12-24"  # 확인 뒤 누군가 Notion에서 고침
    with pytest.raises(DeadlineMismatch, match="마감일이 바뀜"):
        await svc.update_deadline(job, later)
    await svc.check_deadline(job)
    svc.store = DeadlineStore(current="2026-12-24")  # 확인 뒤 다른 연결로 바꿈
    with pytest.raises(DeadlineMismatch, match="연결이 바뀜"):
        await svc.update_deadline(job, later)
    assert store.writes == [] and svc.store.writes == []


@pytest.mark.parametrize("action,write", [("end", ("end", "page-1", "2026-12-09")), ("trash", ("trash", "page-1"))])
async def test_close_posting_writes_only_closed_and_once(action, write):
    store = DeadlineStore(current="2026-12-31")
    svc = JobService(PostingCollector(_posting(date(2026, 12, 9))), store)
    job = saved_job()
    with pytest.raises(DeadlineMismatch):  # 확인 전에는 쓰지 않는다
        await svc.close_posting(job, action)
    await svc.check_deadline(job)
    store.current = "2026-12-30"  # 확인 뒤 Notion에서 고침
    with pytest.raises(DeadlineMismatch, match="마감일이 바뀜"):
        await svc.close_posting(job, action)
    await svc.check_deadline(job)
    assert (await svc.close_posting(job, action))["done"]
    with pytest.raises(DeadlineMismatch):  # 두 번 처리하지 않는다
        await svc.close_posting(job, action)
    assert store.writes == [write]


async def test_close_posting_gone_allows_only_trash():
    store = DeadlineStore(current="2026-12-31")
    svc = JobService(Collector(FakeFetcher(error="HTTP 404"), None), store)
    job = saved_job()
    assert (await svc.check_deadline(job))["gone"]
    with pytest.raises(DeadlineMismatch):
        await svc.close_posting(job, "end")
    await svc.close_posting(job, "trash")
    assert store.writes == [("trash", "page-1")]


@pytest.mark.parametrize("http,browser", [
    (FakeFetcher(error="HTTP 404"), None),
    (FakeFetcher(error="HTTP 404"), FakeFetcher(error="HTTP 410", name="playwright")),
    (FakeFetcher(LIVE, final_url="https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=43403012"), None),
])
async def test_collector_reports_gone_posting(http, browser):
    """모든 수집기가 원문이 없다고 답하면 PostingGone이고 메시지는 그대로다."""
    with pytest.raises(PostingGone) as caught:
        await Collector(http, browser).collect(normalize(CANON))
    reason = "요청한 공고와 다른 공고로 이동됨" if http.final_url else http.error
    assert str(caught.value) == " / ".join([f"httpx: {reason}"] + ([f"playwright: {browser.error}"] if browser else []))


@pytest.mark.parametrize("first,second", [("HTTP 404", "HTTP 403"), ("HTTP 404", "시간 초과"), ("HTTP 500", None)])
async def test_collector_mixed_failure_is_not_gone(first, second):
    browser = FakeFetcher(error=second, name="playwright") if second else None
    with pytest.raises(FetchError) as caught:
        await Collector(FakeFetcher(error=first), browser).collect(normalize(CANON))
    assert type(caught.value) is FetchError


async def test_submit_accepts_schemeless_link_and_keeps_input():
    """프로토콜 없는 링크도 접수하고 입력 원문은 그대로 둔다."""
    service = JobService(FakeStore(), Collector(FakeFetcher(error=FetchError("HTTP 500")), None))
    job = service.submit(CANON.removeprefix("https://www."))
    await service.wait_idle()
    assert job.normalized_url == CANON and job.input_url == CANON.removeprefix("https://www.")


@pytest.mark.parametrize("error, shown", [
    (httpx.ConnectTimeout("boom"), "노션 조회 실패: Notion 응답 없음"),
    (KeyError("boom"), "노션 조회 실패: 알 수 없는 오류"),
])
async def test_save_failure_hides_exception_name_but_logs_it(error, shown, caplog):
    store = FakeStore()

    async def fail(target):
        raise error

    store.find_by_url = fail
    svc = make(FakeFetcher(LIVE), store)
    job = svc.submit(URL)
    await svc.wait_idle()
    assert job.status is JobStatus.SAVE_FAILED and job.message == shown
    assert type(error).__name__ in caplog.text
