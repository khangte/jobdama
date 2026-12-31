"""Host 헤더 확인 (DNS rebinding 방어)과 노션 연결·해제 엔드포인트."""

import asyncio
import json
import re

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient

import app.main as main_mod
import app.routes.notion as notion_routes
from app.config import Settings, get_settings
from app.main import app
from app.notion.store import NotionStore
from app.service import JobService
from app.collection.collect_config import CollectConfig
from tests.test_collect_runner import make as make_runner


def test_foreign_host_rejected():
    client = TestClient(app, base_url="http://evil.example.com")
    assert client.post("/api/v1/jobs", json={"url": "https://example.com/jobs/1"}).status_code == 400
    assert client.get("/api/v1/jobs").status_code == 400


def test_local_hosts_allowed():
    for host in ("localhost:8765", "127.0.0.1:8000"):
        client = TestClient(app, base_url=f"http://{host}")
        assert client.get("/static/common.js").status_code == 200


def test_static_files_revalidate():
    # 예전 JS가 캐시에서 쓰이면 폼이 JS 없이 제출돼 JSON 화면으로 넘어간다
    res = TestClient(app, base_url="http://localhost").get("/static/common.js")
    assert res.headers["cache-control"] == "no-cache"


def test_chrome_devtools_probe_is_empty_and_hidden():
    """크롬 개발자 도구 자동 요청은 200 빈 JSON이고 OpenAPI에는 나오지 않는다."""
    path = "/.well-known/appspecific/com.chrome.devtools.json"
    res = TestClient(app, base_url="http://localhost").get(path)
    assert res.status_code == 200 and res.json() == {}
    assert path not in app.openapi()["paths"]


# ------------------------------------------------------------ 노션 설정 입력

JOB_ID = "1" * 32
COMPANY_DS_ID = "3" * 32
ORPHAN_JOB_ID = "c" * 32  # 기업명 relation이 공유 안 된 DB를 가리키는 채용 DB
NO_CAREER_JOB_ID = "d" * 32  # 경력 열이 없는 채용 DB
JOB_PROPS = {"공고명": {"type": "title"}, "기업명": {"type": "relation", "relation": {"data_source_id": COMPANY_DS_ID}},
             "마감일": {"type": "date"}, "경력": {"type": "select"}, "근무지역": {"type": "select"},
             "URL": {"type": "url"}, "지원 단계": {"type": "status"},
             "직무": {"type": "select"}, "직무적합성": {"type": "select"}}
COMPANY_PROPS = {"기업명": {"type": "title"}, "상태": {"type": "select"}}


MULTI_DB_ID = "5" * 32
ENV_TEXT = "NOTION_TOKEN=from-env\nUSE_PLAYWRIGHT=true\n"
VALID = {"notion_token": "ntn_abc", "job_db": JOB_ID}


def notion_handler(req: httpx.Request):
    assert req.headers["authorization"] == "Bearer ntn_abc"
    path = req.url.path
    if path.endswith(f"data_sources/{'6' * 32}"):
        return httpx.Response(401, json={"object": "error", "status": 401, "code": "unauthorized", "message": "x"})
    if path.endswith(f"data_sources/{'7' * 32}"):
        return httpx.Response(502, json={"object": "error", "status": 502, "code": "bad_gateway", "message": "x"})
    if path.endswith(f"databases/{MULTI_DB_ID}"):
        return httpx.Response(200, json={"object": "database", "data_sources": [{"id": "a" * 32}, {"id": "b" * 32}]})
    if path.endswith(f"data_sources/{JOB_ID}"):
        return httpx.Response(200, json={"object": "data_source", "properties": JOB_PROPS})
    if path.endswith(f"data_sources/{ORPHAN_JOB_ID}"):
        props = {**JOB_PROPS, "기업명": {"type": "relation", "relation": {"data_source_id": "8" * 32}}}
        return httpx.Response(200, json={"object": "data_source", "properties": props})
    if path.endswith(f"data_sources/{NO_CAREER_JOB_ID}"):
        props = {k: v for k, v in JOB_PROPS.items() if k != "경력"}
        return httpx.Response(200, json={"object": "data_source", "properties": props})
    if path.endswith(f"data_sources/{COMPANY_DS_ID}"):
        return httpx.Response(200, json={"object": "data_source", "properties": COMPANY_PROPS})
    return httpx.Response(404, json={"object": "error", "status": 404, "code": "object_not_found", "message": "nf"})


class OldStore:
    closed = False

    async def aclose(self):
        self.closed = True


@pytest.fixture
def setup_client(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text(ENV_TEXT)
    monkeypatch.chdir(tmp_path)  # 앱이 ./.env를 건드리는지 확인하려고 임시 폴더에서 돌린다
    for key in notion_routes.ENV_KEYS:
        monkeypatch.delenv(key.upper(), raising=False)
    created = []

    def make_store(s):
        # 실제 NotionStore 생성 경로를 타고, 전송만 가짜로 바꾼다
        http = httpx.AsyncClient(transport=httpx.MockTransport(notion_handler))
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: http)
        try:
            store = real_store(s)
        finally:
            monkeypatch.setattr(httpx, "AsyncClient", real_httpx)
        created.append(http)
        return store

    real_store, real_httpx = NotionStore, httpx.AsyncClient
    monkeypatch.setattr(notion_routes, "NotionStore", make_store)
    old = OldStore()
    st = main_mod.app.state
    # raising=False: 테스트가 끝나면 app.state를 원래대로 되돌린다
    monkeypatch.setattr(st, "settings", Settings(_env_file=None), raising=False)
    monkeypatch.setattr(st, "store", old, raising=False)
    monkeypatch.setattr(st, "problems", ["NOTION_TOKEN이 설정되지 않음 (.env 확인)"], raising=False)
    monkeypatch.setattr(st, "service", JobService(None, old, notion_ready=False), raising=False)
    return TestClient(main_mod.app, base_url="http://localhost"), env, old, created


async def test_notion_connect_without_touching_env(setup_client):
    client, env, old, created = setup_client
    # 같은 이벤트 루프에서 호출해야 이전 store를 닫는 백그라운드 작업까지 기다릴 수 있다
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main_mod.app), base_url="http://localhost") as ac:
        res = await ac.post("/api/v1/notion/connect", json={
            "notion_token": "ntn_abc",
            "job_db": f"https://www.notion.so/ws/Jobs-{JOB_ID}?v={'9' * 32}",
        })
        await asyncio.gather(*notion_routes.closing)
    assert res.status_code == 200, res.text
    assert res.json() == {"notion_ready": True, "job_data_source_id": JOB_ID, "company_data_source_id": COMPANY_DS_ID}
    assert env.read_text() == ENV_TEXT
    st = main_mod.app.state
    assert st.settings.notion_token == "ntn_abc"
    assert st.service.notion_ready and st.service.store is st.store and old.closed and st.problems == []
    assert not any(h.is_closed for h in created)
    assert client.post("/api/v1/notion/connect", json={"notion_token": "a", "job_db": "b"}).status_code == 409


async def test_disconnect_then_reconnect_from_web(setup_client):
    _, env, _, created = setup_client
    st = main_mod.app.state
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main_mod.app), base_url="http://localhost") as ac:
        assert (await ac.post("/api/v1/notion/connect", json=VALID)).status_code == 200
        connected = st.store
        res = await ac.post("/api/v1/notion/disconnect")
        await asyncio.gather(*notion_routes.closing)
        assert res.status_code == 200 and res.json() == {"notion_ready": False}
        assert not st.service.notion_ready and st.problems and st.service.store is st.store is not connected
        assert st.settings.notion_token == st.settings.job_data_source_id == st.store.company_source_id == ""
        assert created[0].is_closed  # 연결했던 store는 작업이 끝난 뒤 닫힌다
        # 해제한 상태에서는 다시 주입할 수 있고, 다시 해제해도 그대로 200
        assert (await ac.post("/api/v1/notion/connect", json=VALID)).status_code == 200
        assert st.service.notion_ready
        assert (await ac.post("/api/v1/notion/disconnect")).status_code == 200
        assert (await ac.post("/api/v1/notion/disconnect")).status_code == 200
        await asyncio.gather(*notion_routes.closing)
    assert env.read_text() == ENV_TEXT


async def test_notion_page_follows_connection_state(setup_client):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main_mod.app), base_url="http://localhost") as ac:
        page = await ac.get("/")
        for name in ("notion_token", "job_db"):
            assert f'name="{name}"' in page.text
        assert 'name="company_db"' not in page.text  # 기업 DB는 채용 DB의 relation에서 찾는다
        assert 'type="password"' in page.text
        assert 'data-notion-action="disconnect"' not in page.text
        assert 'disabled' in page.text

        assert (await ac.post("/api/v1/notion/connect", json=VALID)).status_code == 200
        page = await ac.get("/")
        assert 'data-notion-action="disconnect"' in page.text
        assert 'data-notion-action="connect"' not in page.text
        assert 'disabled' not in page.text
        assert VALID["notion_token"] not in page.text

        assert (await ac.post("/api/v1/notion/disconnect")).status_code == 200
        page = await ac.get("/")
        assert 'data-notion-action="connect"' in page.text
        assert 'data-notion-action="disconnect"' not in page.text
        assert 'disabled' in page.text
        assert VALID["notion_token"] not in page.text
        await asyncio.gather(*notion_routes.closing)


async def test_notion_popups_are_same_on_every_page(setup_client, monkeypatch, tmp_path):
    """상태 버튼, 연결 정보, 연결/해제 창은 모든 화면이 같은 마크업을 낸다."""
    monkeypatch.setattr(main_mod.app.state, "collect", make_runner(tmp_path)[0], raising=False)

    async def popups(ac, dialog):
        pages = []
        for path in ("/", "/collect", "/deadlines", "/sites"):
            html = (await ac.get(path)).text
            status = re.search(r'<div class="status-wrap">.*?</header>', html, re.DOTALL).group()
            assert html.count(f'id="{dialog}"') == 1
            pages.append(status + re.search(rf'<dialog id="{dialog}".*?</dialog>', html, re.DOTALL).group())
        assert len(set(pages)) == 1
        return pages[0]

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main_mod.app), base_url="http://localhost") as ac:
        off = await popups(ac, "connect-dialog")
        assert "Notion 미연결" in off and "NOTION_TOKEN이 설정되지 않음" in off
        collect = (await ac.get("/collect")).text
        assert "data-open-connect" in collect and "메인에서" not in collect

        res = await ac.post("/api/v1/notion/connect", json={**VALID, "job_db": NO_CAREER_JOB_ID})
        assert res.status_code == 200
        on = await popups(ac, "disconnect-dialog")
        assert 'id="connection-popover"' in on and "비워 두는 열 1개" in on and 'id="disconnect-open"' in on
        assert (await ac.post("/api/v1/notion/disconnect")).status_code == 200
        await asyncio.gather(*notion_routes.closing)


async def test_connected_page_lists_blank_columns(setup_client):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main_mod.app), base_url="http://localhost") as ac:
        res = await ac.post("/api/v1/notion/connect", json={**VALID, "job_db": NO_CAREER_JOB_ID})
        assert res.status_code == 200  # 선택 열이 없어도 연결된다
        page = await ac.get("/")
        assert "비워 두는 열 1개" in page.text and "경력 열을 정하지 못해 비워 둠" in page.text
        assert 'id="recheck"' in page.text
        assert (await ac.post("/api/v1/notion/disconnect")).status_code == 200
        await asyncio.gather(*notion_routes.closing)


def test_disconnect_rejects_foreign_origin(setup_client):
    client, _, old, _ = setup_client
    st = main_mod.app.state
    st.service.notion_ready = True
    res = client.post("/api/v1/notion/disconnect", headers={"Origin": "https://evil.example.com"})
    assert res.status_code == 403 and st.service.notion_ready and st.store is old


def test_notion_connect_rejects_bad_link_without_saving(setup_client):
    client, env, _, created = setup_client
    res = client.post("/api/v1/notion/connect", json={"notion_token": "ntn_abc", "job_db": "4" * 32})
    problem = res.json()["problems"][0]
    assert res.status_code == 400 and "채용 지원 관리 DB" in problem and "HTTP 404 object_not_found" in problem
    assert env.read_text() == ENV_TEXT
    assert not main_mod.app.state.service.notion_ready
    assert created and all(h.is_closed for h in created)


@pytest.mark.parametrize("job_db, expected", [
    ("https://www.notion.so/no-id", "ID를 찾지 못함"),
    (MULTI_DB_ID, "여러 개"),
    (ORPHAN_JOB_ID, "관심 기업 리스트 DB 접근 실패 (HTTP 404"),
])
def test_notion_connect_rejects_unusable_job_db(setup_client, job_db, expected):
    client, env, _, created = setup_client
    res = client.post("/api/v1/notion/connect", json={"notion_token": "ntn_abc", "job_db": job_db})
    assert res.status_code == 400 and expected in res.json()["problems"][0]
    assert env.read_text() == ENV_TEXT
    assert all(h.is_closed for h in created)


def test_notion_connect_rejects_foreign_origin(setup_client):
    client, env, _, created = setup_client
    res = client.post("/api/v1/notion/connect", headers={"Origin": "https://evil.example.com"},
                      json={"notion_token": "ntn_abc", "job_db": JOB_ID})
    assert res.status_code == 403 and not created
    assert env.read_text() == ENV_TEXT


def test_notion_connect_rejects_newline_in_token(setup_client):
    client, _, _, _ = setup_client
    assert client.post("/api/v1/notion/connect", json={
        "notion_token": "a\nJOB_DATA_SOURCE_ID=x", "job_db": JOB_ID}).status_code == 422


@pytest.mark.parametrize("job_db, status, text", [
    ("6" * 32, 400, "HTTP 401 unauthorized: 토큰 확인"),
    ("7" * 32, 502, "HTTP 502"),
])
def test_notion_connect_reports_http_status(setup_client, job_db, status, text):
    client, _, _, _ = setup_client
    res = client.post("/api/v1/notion/connect", json={"notion_token": "ntn_abc", "job_db": job_db})
    assert res.status_code == status and text in res.json()["problems"][0]


async def test_recheck_ignores_result_from_replaced_store(monkeypatch):
    st = main_mod.app.state
    new_store = OldStore()

    class SlowStore(OldStore):
        async def check_schema(self):
            st.store = new_store  # 점검하는 사이 설정 입력이 store를 교체한 상황
            return ["옛 결과"]

    service = JobService(None, new_store, notion_ready=True)
    monkeypatch.setattr(st, "store", SlowStore(), raising=False)
    monkeypatch.setattr(st, "problems", [], raising=False)
    monkeypatch.setattr(st, "service", service, raising=False)
    await notion_routes.recheck(Request({"type": "http", "headers": []}), st)
    assert service.notion_ready and st.problems == []


@pytest.mark.parametrize("headers, status, checked", [
    ({"Origin": "https://evil.example.com"}, 403, False),
    ({}, 303, True),
    ({"Origin": "http://localhost:8000"}, 303, True),
])
def test_recheck_origin_check(setup_client, monkeypatch, headers, status, checked):
    client, _, old, _ = setup_client
    calls = []

    async def check_schema():
        calls.append(1)
        return []

    monkeypatch.setattr(old, "check_schema", check_schema, raising=False)
    res = client.post("/api/v1/recheck", headers=headers, follow_redirects=False)
    assert res.status_code == status and bool(calls) is checked


def test_manual_api_not_screened(setup_client, monkeypatch):
    client, _, _, _ = setup_client
    svc = main_mod.app.state.service

    def boom(*a, **k):
        raise AssertionError("수동 경로는 자동 담기 처리(run_one)를 타면 안 됨")

    monkeypatch.setattr(svc, "run_one", boom, raising=False)
    res = client.post("/api/v1/jobs", json={"url": "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=5"})
    assert res.status_code == 202


# ------------------------------------------------------------ 자동 담기 API

@pytest.fixture
def collect_client(monkeypatch, tmp_path):
    """수집 실행기를 가짜로 바꾼 ASGI 클라이언트 만들기 함수. (client, runner, service)를 돌려준다."""
    st = main_mod.app.state

    def build(**kw):
        runner, _, service = make_runner(tmp_path, **kw)
        monkeypatch.setattr(st, "collect", runner, raising=False)
        monkeypatch.setattr(st, "service", service, raising=False)
        monkeypatch.setattr(st, "settings", Settings(_env_file=None), raising=False)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main_mod.app), base_url="http://localhost")
        return client, runner, service

    return build


async def test_collect_without_body_accepted(collect_client):
    client, runner, _ = collect_client(sources=())
    async with client:
        res = await client.post("/api/v1/collect")
        await runner.wait()
    assert res.status_code == 202 and res.json() == {"started": True, "dry_run": False, "trigger": "schedule", "preset": None}
    assert runner.snapshot()["preset"] is None and runner.history[0]["preset"] is None


async def test_collect_dry_run(collect_client):
    client, runner, _ = collect_client(sources=())
    async with client:
        assert (await client.post("/api/v1/collect", json={"dry_run": True})).status_code == 202
        await runner.wait()
        last = (await client.get("/api/v1/collect/last")).json()
    assert last["running"] is False and last["run"]["dry_run"] is True


@pytest.mark.parametrize("body,expected", [(None, False), ({"recheck_skipped": False}, False), ({"recheck_skipped": True}, True)])
async def test_collect_recheck_skipped(collect_client, body, expected):
    client, runner, _ = collect_client(sources=())
    async with client:
        assert (await client.post("/api/v1/collect", json=body)).status_code == 202
        await runner.wait()
    assert runner.snapshot()["recheck_skipped"] is expected


async def test_collect_conflict(collect_client):
    client, runner, _ = collect_client(delay=0.05)
    async with client:
        assert (await client.post("/api/v1/collect")).status_code == 202
        second = await client.post("/api/v1/collect")
        await runner.aclose()
    assert second.status_code == 409


async def test_collect_foreign_origin(collect_client):
    client, runner, _ = collect_client(sources=())
    async with client:
        res = await client.post("/api/v1/collect", headers={"origin": "https://evil.example"})
    assert res.status_code == 403 and not runner.running


async def test_collect_notion_not_ready(collect_client):
    client, _, service = collect_client(sources=())
    service.notion_ready = False
    async with client:
        res = await client.post("/api/v1/collect")
    assert res.status_code == 503 and "노션 미연결" in res.json()["problems"][0]


async def test_collect_last_empty(collect_client):
    client, _, _ = collect_client(sources=())
    async with client:
        res = await client.get("/api/v1/collect/last")
    assert res.json() == {"running": False, "run": None}


async def test_collect_results_not_in_jobs(collect_client):
    client, runner, _ = collect_client()
    async with client:
        assert (await client.post("/api/v1/collect")).status_code == 202
        await runner.wait()
        last = (await client.get("/api/v1/collect/last")).json()
        jobs = (await client.get("/api/v1/jobs")).json()
    assert last["run"]["items"] and jobs == []


# ------------------------------------------------------------ 수집 화면

def _run(items=(), sites=(), **kw):
    """화면 테스트용 결과 dict."""
    return {"started_at": "2026-11-08T09:30:00+09:00", "finished_at": "2026-11-08T09:34:00+09:00", "trigger": "screen",
            "dry_run": False, "error": None, "sites": list(sites), "items": list(items), **kw}


def _item(group, title, message="", status=None, css=None):
    """화면 테스트용 결과 item."""
    return {"site": "saramin", "title": title, "status": status or group, "css": css or group, "group": group,
            "message": message, "notion_url": None, "url": "https://example.com/" + title}


async def test_collect_page_shows_reason_and_site_error(collect_client):
    client, runner, _ = collect_client(sources=())
    site = {"key": "incruit", "name": "인크루트", "candidates": 0, "saved": 0, "exists": 0, "skipped": 0, "failed": 0,
            "error": "HTTP 403"}
    runner._last = _run([_item("skipped", "백엔드", "근무지 제외: 부산")], [site], dry_run=True)
    async with client:
        res = await client.get("/collect")
    assert "근무지 제외: 부산" in res.text and "HTTP 403" in res.text and "미리보기" in res.text


async def test_collect_page_hides_run_exception_name(collect_client):
    client, runner, _ = collect_client(sources=())
    runner._last = _run(error="KeyError")
    runner.history = [{**_run(error="KeyError"), "preset": None, "stopped": False, "when": "11-08 09:30"}]
    async with client:
        text = (await client.get("/collect")).text
    assert "실행 중 오류가 났어요." in text and "실행 오류" in text and "KeyError" not in text


@pytest.mark.parametrize("path", ["/collect", "/collect/results?status=failed"])
async def test_collect_renders_skip_reason_counts(collect_client, path):
    """제외 사유는 필터와 무관하게 집계하며 공고명 제외 단어는 하나로 합친다."""
    client, runner, _ = collect_client(sources=())
    site = {"key": "saramin", "name": "사람인", "candidates": 8, "saved": 0,
            "exists": 0, "skipped": 7, "failed": 1}
    runner._last = _run([
        _item("skipped", "공고 A", "근무지 제외: 부산"),
        _item("skipped", "공고 B", "근무지 제외: 서울"),
        _item("skipped", "공고 C", "공고명 제외 단어: 인턴"),
        _item("skipped", "공고 D", "공고명 제외 단어: 인턴"),
        _item("skipped", "공고 E", "공고명 제외 단어: 계약직"),
        _item("skipped", "공고 F", "경력 제외"),
        _item("skipped", "공고 G"),
        _item("failed", "공고 H", "근무지 제외: 제주"),
    ], [site])
    async with client:
        res = await client.get(path)

    assert res.status_code == 200
    assert 'class="sieve"' in res.text
    sieve = res.text.split('class="sieve"', 1)[1].split('<table', 1)[0]
    assert 'class="skip-reasons"' in sieve
    reasons = sieve.split('class="skip-reasons"', 1)[1].split('</ul>', 1)[0]
    assert re.findall(r"<li><a [^>]*>(.*?) <strong>(\d+)</strong></a></li>", reasons) == [
        ("공고명 제외 단어 포함", "3"),
        ("근무지 제외", "2"),
        ("경력 제외", "1"),
    ]


@pytest.mark.parametrize("path", ["/collect", "/collect/results"])
async def test_collect_retry_button_only_on_skipped_and_failed_items(collect_client, path):
    """공고 URL이 있는 제외·실패 항목에만 다시 담기 버튼이 표시된다."""
    client, runner, _ = collect_client(sources=())
    groups = ("saved", "exists", "skipped", "failed")
    runner._last = _run([
        *(_item(group, group) for group in groups),
        _item("saved", "preview", status="preview", css="preview"),
        {**_item("failed", "missing-url"), "url": ""},
    ])
    async with client:
        res = await client.get(path)

    assert res.status_code == 200
    assert re.findall(r'<button[^>]* class="retry-link" data-retry-url="([^"]*)"', res.text) == [
        "https://example.com/failed",
        "https://example.com/skipped",
    ]
    assert '<h3 class="job-title"><a href="https://example.com/failed"' in res.text
    assert '<h3 class="job-title">missing-url</h3>' in res.text
    assert '>원문 <span' not in res.text


async def test_collect_button_disabled_while_running(collect_client):
    client, runner, _ = collect_client(delay=0.05)
    async with client:
        await client.post("/api/v1/collect")
        running = (await client.get("/collect/results")).text
        await runner.aclose()
        done = (await client.get("/collect/results")).text
    assert "disabled" in running and "every 2s" in running and "담는 중이에요" in running
    assert 'id="collect-stop"' in running and "공고 정보를 가져오고 있어요" in running and "loading-dots" in running
    assert "disabled" not in done and "every 2s" not in done and 'id="collect-stop"' not in done


async def test_collect_stop(collect_client):
    client, runner, _ = collect_client(delay=0.05)
    async with client:
        assert (await client.post("/api/v1/collect/stop")).status_code == 409
        await client.post("/api/v1/collect")
        assert (await client.post("/api/v1/collect/stop", headers={"origin": "https://evil.example"})).status_code == 403
        assert (await client.post("/api/v1/collect/stop")).status_code == 202
        stopping = (await client.get("/collect/results")).text
        await runner.wait()
        done = (await client.get("/collect/results")).text
    assert "중지하는 중" in stopping and "중지했어요" in done


async def test_collect_button_disabled_when_notion_missing(collect_client):
    client, _, service = collect_client(sources=())
    service.notion_ready = False
    async with client:
        res = await client.get("/collect")
    assert "disabled" in res.text and 'href="/"' in res.text and "Notion을 연결해야 담을 수 있어요." in res.text


async def test_collect_filter(collect_client):
    client, runner, _ = collect_client(sources=())
    runner._last = _run([_item("saved", "저장공고"), _item("skipped", "제외공고", "경력 제외")])
    async with client:
        only = (await client.get("/collect/results?status=skipped")).text
        bogus = (await client.get("/collect/results?status=bogus")).text
    assert "제외공고" in only and "저장공고" not in only
    assert "제외공고" in bogus and "저장공고" in bogus


async def test_collect_partial_save_filter_reads_previous_runs(collect_client):
    """기존 기록의 부분 저장을 전체와 부분 저장에서만 표시한다."""
    client, runner, _ = collect_client(sources=())
    runner._last = _run([_item("saved", "완료공고"), _item("saved", "부분공고", status="부분 저장", css="partial")])
    async with client:
        all_results = (await client.get("/collect")).text
        saved = (await client.get("/collect/results?status=saved")).text
        partial = (await client.get("/collect/results?status=partial")).text
    assert "완료공고" in all_results and "부분공고" in all_results
    assert "완료공고" in saved and "부분공고" not in saved
    assert "부분공고" in partial and "완료공고" not in partial
    assert "저장 1</a>" in all_results and "부분 저장 1</a>" in all_results


# ------------------------------------------------------------ 수집 조건 API

async def test_settings_get_defaults(collect_client):
    client, _, _ = collect_client(sources=())
    async with client:
        body = (await client.get("/api/v1/collect/settings")).json()
    assert body["settings"] == body["defaults"] and body["problem"] is None
    assert body["defaults"]["keywords"] == ["python"] and body["defaults"]["region"] == "seoul_gyeonggi"


async def test_settings_put_roundtrip_and_persist(collect_client, tmp_path):
    client, runner, _ = collect_client(sources=())
    async with client:
        body = {**(await client.get("/api/v1/collect/settings")).json()["settings"], "keywords": [" 데이터 엔지니어 "], "region": "busan"}
        res = await client.put("/api/v1/collect/settings", json=body)
        got = (await client.get("/api/v1/collect/settings")).json()
    assert res.status_code == 200 and res.json()["settings"]["keywords"] == ["데이터 엔지니어"]
    assert runner.config.region == "busan" and (tmp_path / "collect_settings.json").exists()
    assert got["settings"] == res.json()["settings"] and got["settings"] != got["defaults"]


async def test_settings_put_invalid_422(collect_client):
    client, runner, _ = collect_client(sources=())
    async with client:
        res = await client.put("/api/v1/collect/settings", json={"sites": []})
    detail = res.json()["detail"][0]
    assert res.status_code == 422 and detail["type"] == "sites" and detail["msg"] == "사이트를 하나 이상 고르세요."
    assert runner.config.sites == CollectConfig().sites


async def test_settings_put_foreign_origin_403(collect_client, tmp_path):
    client, runner, _ = collect_client(sources=())
    async with client:
        res = await client.put("/api/v1/collect/settings", json={"keyword": "x"}, headers={"origin": "https://evil.example"})
    assert res.status_code == 403 and runner.config.keywords == ["python"] and not (tmp_path / "collect_settings.json").exists()


async def test_settings_put_write_error_500(collect_client, monkeypatch):
    client, runner, _ = collect_client(sources=())

    def boom(path, cfg):
        raise OSError("disk full")

    monkeypatch.setattr("app.collect_runner.save_config", boom)
    async with client:
        res = await client.put("/api/v1/collect/settings", json={"keyword": "x"})
    assert res.status_code == 500 and res.json() == {"problems": ["설정을 저장하지 못했어요."]} and runner.config.keywords == ["python"]


# ------------------------------------------------------------ 수집 조건 화면

def _select(html: str, name: str) -> list[tuple[str, str, bool]]:
    """화면에서 select 하나의 (값, 문구, 선택 여부) 목록을 읽는다."""
    body = re.search(rf'<select[^>]*name="{name}"[^>]*>(.*?)</select>', html, re.DOTALL).group(1)
    return [(v, t.strip(), "selected" in attrs) for v, attrs, t in re.findall(r'<option value="([^"]*)"([^>]*)>(.*?)</option>', body, re.DOTALL)]


async def test_collect_form_shows_saved_values(collect_client):
    client, runner, _ = collect_client(sources=())
    runner.update_config(CollectConfig(keyword="데이터 엔지니어", region="busan", job="backend"))
    async with client:
        html = (await client.get("/collect")).text
    assert 'value="데이터 엔지니어"' in html
    region = {v: sel for v, _, sel in _select(html, "region")}
    job = {v: sel for v, _, sel in _select(html, "job")}
    assert region["busan"] and not region["seoul_gyeonggi"] and job["backend"] and not job["any"]
    assert 'aria-current="page"' in html and 'id="settings-form"' in html


async def test_collect_form_every_select_has_any(collect_client):
    client, _, _ = collect_client(sources=())
    async with client:
        html = (await client.get("/collect")).text
    for name in ("job", "region", "education", "employment", "salary", "sort"):
        assert _select(html, name)[0][:2] == ("any", "무관"), name
    for name in ("career_min", "career_max"):
        assert _select(html, name)[0][:2] == ("", "무관"), name


async def test_collect_form_problem_banner(collect_client, tmp_path):
    (tmp_path / "collect_settings.json").write_text("{broken", encoding="utf-8")
    client, runner, _ = collect_client(sources=())
    async with client:
        broken = (await client.get("/collect")).text
        runner.update_config(CollectConfig())  # 저장하면 정상 파일로 덮인다
        ok = (await client.get("/collect")).text
    assert "설정 파일을 읽지 못해 기본값을 쓰고 있어요." in broken
    assert "설정 파일을 읽지 못해" not in ok


async def test_collect_form_has_defaults_json(collect_client):
    client, runner, _ = collect_client(sources=())
    runner.update_config(CollectConfig(keyword="x"))
    async with client:
        html = (await client.get("/collect")).text
    raw = re.search(r'<script type="application/json" id="settings-defaults">(.*?)</script>', html, re.DOTALL).group(1)
    assert json.loads(raw) == CollectConfig().model_dump()


async def test_collect_form_outside_poll_fragment(collect_client):
    client, _, _ = collect_client(sources=())
    async with client:
        page = (await client.get("/collect")).text
        part = (await client.get("/collect/results")).text
    assert page.index('id="settings-form"') < page.index('id="collect"')
    assert 'id="settings-form"' not in part and "선별 조건" not in page and 'href="/collect/settings"' not in page


async def test_collect_form_words(collect_client):
    client, runner, _ = collect_client(sources=())
    runner.update_config(CollectConfig(title_exclude_words=["xyz"], body_signal_words=[], salary="4000"))
    async with client:
        html = (await client.get("/collect")).text
    assert "xyz" in html and "본문 신호 검사 안 함" in html
    assert {v: sel for v, _, sel in _select(html, "salary")}["4000"]


async def test_collect_settings_redirects(collect_client):
    """예전 /collect/settings 주소는 /collect의 설정 폼으로 307 이동한다."""
    client, _, _ = collect_client(sources=())
    async with client:
        res = await client.get("/collect/settings", follow_redirects=False)
    assert res.status_code == 307 and res.headers["location"] == "/collect#settings-form"


async def test_collect_page_shows_empty_boxes_before_first_run(collect_client):
    """실행 전에는 공고별 결과 빈 상자 하나만 보이고, 실행 중에는 집계 준비 상자가, 실행 뒤에는 빈 상자가 사라진다."""
    client, runner, _ = collect_client()
    results_empty = "담기 실행을 누르면 결과를 여기에 보여 드려요.</span></p></div>"
    async with client:
        before = (await client.get("/collect")).text
        runner.start("screen", True)
        await runner.wait()
        after = (await client.get("/collect")).text
    assert results_empty in before and "최근 실행이 없어요." not in before and "사이트별 집계가 없어요." not in before
    assert not any(text in after for text in (results_empty, "최근 실행이 없어요.", "사이트별 집계가 없어요."))


EXPECTED_ROUTES = {
    ("GET", "/", 200), ("GET", "/jobs", 200), ("GET", "/health", 200),
    ("GET", "/collect", 200), ("GET", "/collect/results", 200), ("GET", "/sites", 200),
    ("POST", "/api/v1/jobs", 202), ("GET", "/api/v1/jobs", 200), ("POST", "/api/v1/recheck", 200),
    ("POST", "/api/v1/notion/connect", 200), ("POST", "/api/v1/notion/disconnect", 200),
    ("POST", "/api/v1/collect", 202), ("POST", "/api/v1/collect/stop", 202), ("GET", "/api/v1/collect/last", 200),
    ("GET", "/api/v1/collect/settings", 200), ("PUT", "/api/v1/collect/settings", 200),
    ("POST", "/api/v1/jobs/{job_id}/deadline-check", 200), ("POST", "/api/v1/jobs/{job_id}/deadline", 200),
    ("POST", "/api/v1/jobs/{job_id}/close", 200),
    ("GET", "/api/v1/collect/presets", 200), ("PUT", "/api/v1/collect/presets", 200), ("DELETE", "/api/v1/collect/presets/{name}", 200),
    ("POST", "/api/v1/deadlines/check", 202), ("POST", "/api/v1/deadlines/stop", 202), ("GET", "/deadlines", 200), ("GET", "/deadlines/results", 200),
}


def test_route_table_unchanged():
    """라우터를 나눠도 경로·메서드·상태코드가 그대로인지 고정한다."""
    paths = app.openapi()["paths"]
    assert {(m.upper(), p, min(map(int, op["responses"]))) for p, ops in paths.items() for m, op in ops.items()} == EXPECTED_ROUTES


def test_lifespan_starts_and_stops_without_notion(monkeypatch, tmp_path):
    """토큰 없이 서버가 뜨고 화면을 그린 뒤 정상 종료되는지 확인한다."""
    monkeypatch.chdir(tmp_path)  # 프로젝트 .env를 읽지 않게 한다
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    monkeypatch.delenv("JOB_DATA_SOURCE_ID", raising=False)
    monkeypatch.setenv("USE_PLAYWRIGHT", "true")  # 처음 필요할 때 띄우므로 여기서는 실행되지 않는다
    get_settings.cache_clear()
    try:
        with TestClient(app, base_url="http://localhost") as client:
            assert client.get("/health").json() == {"ok": True, "notion_ready": False}
            assert client.get("/").status_code == 200
            # 붙여넣은 링크와 자동 담기가 같은 사이트에 겹쳐도 요청 간격을 함께 지킨다
            pacer = app.state.service.collector.http._pacer
            assert pacer is not None and pacer is app.state.collect._fetcher._pacer
            browser = app.state.service.collector.browser
            assert browser._pacer is pacer
            assert browser is app.state.collect._collector.browser is app.state.deadlines.collector.browser
    finally:
        get_settings.cache_clear()


def test_connect_validates_body_before_origin_check(setup_client):
    """잘못된 본문은 출처 검사보다 먼저 422로 거절된다."""
    client, _, _, created = setup_client
    res = client.post("/api/v1/notion/connect", headers={"Origin": "https://evil.example.com"},
                      json={"notion_token": "a\nb", "job_db": JOB_ID})
    assert res.status_code == 422 and not created


async def test_collect_presets_save_load_delete(collect_client, tmp_path):
    """조건 저장은 실행 조건을 바꾸지 않고, 파일에 남아 새 실행기에서도 읽히며, 지우면 사라진다."""
    client, runner, _ = collect_client(sources=())
    before = runner.config.model_dump()
    cfg = {**before, "keywords": ["django"], "region": "busan"}
    async with client:
        res = await client.put("/api/v1/collect/presets", json={"name": " 부산 ", "settings": cfg})
        assert res.status_code == 200 and res.json()["presets"]["부산"]["keywords"] == ["django"]
        assert runner.config.model_dump() == before
        page = await client.get("/collect")
        assert '<option value="부산">부산</option>' in page.text
        reloaded, _, _ = make_runner(tmp_path)
        assert reloaded.presets["부산"].region == "busan"
        assert (await client.delete("/api/v1/collect/presets/부산")).json() == {"presets": {}}
        assert (await client.delete("/api/v1/collect/presets/부산")).status_code == 404
        await client.put("/api/v1/collect/presets", json={"name": "백엔드/서울", "settings": cfg})
        res = await client.delete("/api/v1/collect/presets/%EB%B0%B1%EC%97%94%EB%93%9C%2F%EC%84%9C%EC%9A%B8")
        assert res.json() == {"presets": {}}  # 화면은 encodeURIComponent로 보내지만 서버는 %2F를 /로 푼 경로를 받는다


async def test_collect_runs_selected_preset(collect_client):
    """preset을 주면 그 조건으로 돌고 현재 설정은 그대로이며, 기록에 이름이 남는다."""
    client, runner, _ = collect_client(sources=None)
    before = runner.config.model_dump()
    async with client:
        await client.put("/api/v1/collect/presets", json={"name": "점핏만", "settings": {**before, "sites": ["jumpit"]}})
        res = await client.post("/api/v1/collect", json={"preset": "점핏만", "dry_run": True})
        await runner.wait()
        page = await client.get("/collect")
    assert res.status_code == 202 and res.json()["preset"] == "점핏만"
    assert runner._fetcher.urls and all(u.startswith("https://jumpit-api.saramin.co.kr/") for u in runner._fetcher.urls)
    assert runner.config.model_dump() == before
    assert runner.snapshot()["preset"] == "점핏만" and runner.history[0]["preset"] == "점핏만"
    assert "스케줄, 점핏만 미리보기" in page.text
    assert "스케줄에서 '점핏만' 조건으로 실행했어요." in page.text
    assert '<select name="preset" id="run-preset"><option value="">현재 설정</option><option value="점핏만">점핏만</option></select>' in page.text


async def test_collect_unknown_preset_rejected(collect_client):
    """없는 조건 이름은 실행하지 않고 404."""
    client, runner, _ = collect_client(sources=())
    async with client:
        res = await client.post("/api/v1/collect", json={"preset": "없는 조건"})
    assert res.status_code == 404 and "없는 조건" in res.json()["problems"][0]
    assert not runner.running and runner.snapshot() is None


async def test_collect_presets_reject_bad_input(collect_client, monkeypatch):
    """이름 길이·조건 검증·개수 한도·다른 사이트 요청을 막는다."""
    import app.routes.collect as collect_routes
    client, runner, _ = collect_client(sources=())
    ok = runner.config.model_dump()
    async with client:
        bad_name = await client.put("/api/v1/collect/presets", json={"name": "   ", "settings": ok})
        assert bad_name.status_code == 422 and bad_name.json()["detail"][0]["type"] == "preset_name"
        bad_cfg = await client.put("/api/v1/collect/presets", json={"name": "a", "settings": {**ok, "region": "mars"}})
        assert bad_cfg.status_code == 422
        foreign = await client.put("/api/v1/collect/presets", json={"name": "a", "settings": ok}, headers={"origin": "https://evil.example"})
        assert foreign.status_code == 403
        monkeypatch.setattr(collect_routes, "MAX_PRESETS", 1)
        assert (await client.put("/api/v1/collect/presets", json={"name": "a", "settings": ok})).status_code == 200
        assert (await client.put("/api/v1/collect/presets", json={"name": "a", "settings": ok})).status_code == 200  # 덮어쓰기는 한도와 무관
        assert (await client.put("/api/v1/collect/presets", json={"name": "b", "settings": ok})).status_code == 409
    assert list(runner.presets) == ["a"]


async def test_collect_filters_by_skip_reason(collect_client):
    """사유를 고르면 그 사유로 빠진 공고만 보이고, 고른 사유 링크는 제외 전체로 돌아가며, 없는 사유는 무시한다."""
    client, runner, _ = collect_client(sources=())
    site = {"key": "saramin", "name": "사람인", "candidates": 4, "saved": 1, "exists": 0, "skipped": 3, "failed": 0}
    runner._last = _run([
        _item("skipped", "공고 A", "근무지 제외: 부산"),
        _item("skipped", "공고 B", "근무지 제외: 서울"),
        _item("skipped", "공고 C", "경력 제외"),
        _item("saved", "공고 D"),
    ], [site])
    async with client:
        picked = await client.get("/collect/results", params={"status": "all", "reason": "근무지 제외"})
        unknown = await client.get("/collect/results", params={"reason": "없는 사유"})
    title_pattern = r'<h3 class="job-title"><a [^>]+>(.*?)</a></h3>'
    assert re.findall(title_pattern, picked.text) == ["공고 B", "공고 A"]
    assert 'data-collect-status="skipped:근무지 제외"' in picked.text
    assert 'href="/collect?status=skipped" hx-get' in picked.text and 'aria-current="true">근무지 제외' in picked.text
    assert "'근무지 제외' 사유로 제외된 공고 2건만 보고 있어요." in picked.text and 'class="reason-note"' not in unknown.text
    assert re.findall(title_pattern, unknown.text) == ["공고 D", "공고 C", "공고 B", "공고 A"]


async def test_collect_renders_run_history(collect_client):
    """최근 실행 기록을 실행마다 한 줄로, 멈춘 사이트와 미리보기 통과 건수를 함께 보여 준다."""
    client, runner, _ = collect_client(sources=())
    site = {"name": "인크루트", "candidates": 5, "saved": 2, "exists": 0, "skipped": 3, "failed": 0, "error": "응답 시간 초과"}
    runner.history = [
        {"started_at": "2026-12-09T09:30:00+09:00", "trigger": "schedule", "dry_run": False, "error": None, "stopped": False, "sites": [site]},
        {"started_at": "2026-12-08T21:00:00+09:00", "trigger": "screen", "dry_run": True, "error": None, "stopped": False, "sites": [{**site, "error": None}]},
    ]
    async with client:
        res = await client.get("/collect/results")
    table = res.text.split('class="history-table"', 1)[1].split("</table>", 1)[0]
    rows = [re.sub(r"<[^>]+>", " ", r).split() for r in re.findall(r"<tr>(.*?)</tr>", table, re.DOTALL)[1:]]
    assert rows == [["12월", "9일", "(수)", "09:30", "스케줄", "5", "2", "인크루트", "중단"],
                    ["12월", "8일", "(화)", "21:00", "화면", "미리보기", "5", "통과", "2", "없음"]]


async def test_deadline_check_api_and_card(monkeypatch):
    """저장한 공고만 확인하고, 확인 결과를 카드에 그리며, 확인한 값만 고친다."""
    from datetime import timedelta

    from app.models import Job, JobStatus
    from app.parsers.common import today_kst
    from tests.test_service import CANON, DeadlineStore, PostingCollector, _posting

    later = today_kst() + timedelta(days=30)
    store = DeadlineStore(current="2026-12-01")
    service = JobService(PostingCollector(_posting(later)), store, notion_ready=True)
    saved = Job(input_url=CANON, normalized_url=CANON, status=JobStatus.SAVED, page_id="page-1", notion_url="https://notion.so/p1")
    unsaved = Job(input_url=CANON, normalized_url=CANON, status=JobStatus.FETCH_FAILED)
    service.jobs.update({saved.id: saved, unsaved.id: unsaved})
    st = main_mod.app.state
    monkeypatch.setattr(st, "service", service, raising=False)
    monkeypatch.setattr(st, "settings", Settings(_env_file=None), raising=False)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main_mod.app), base_url="http://localhost")
    base = "/api/v1/jobs/"
    async with client:
        assert (await client.post(base + "nope/deadline-check")).status_code == 404
        assert (await client.post(base + unsaved.id + "/deadline-check")).status_code == 409
        assert (await client.post(base + saved.id + "/deadline-check", headers={"origin": "https://evil.example"})).status_code == 403
        early = await client.post(base + saved.id + "/deadline", json={"deadline": later.isoformat()})
        assert early.status_code == 409
        check = (await client.post(base + saved.id + "/deadline-check")).json()
        assert check["state"] == "open" and check["changed"]
        page = (await client.get("/jobs")).text
        assert "모집 중" in page and f"Notion 마감일만 {later.isoformat()}로 고치기" in page and "2026-12-01" in page
        wrong = await client.post(base + saved.id + "/deadline", json={"deadline": "2030-01-01"})
        assert wrong.status_code == 409 and store.writes == []
        done = await client.post(base + saved.id + "/deadline", json={"deadline": later.isoformat()})
        assert done.status_code == 200 and store.writes == [("page-1", later.isoformat())]
        assert "고치기" not in (await client.get("/jobs")).text


async def test_collect_page_new_settings_ui(collect_client):
    client, _, _ = collect_client(sources=())
    async with client:
        html = (await client.get("/collect")).text
        sites = await client.get("/sites")
    for ident in ('id="keywords"', 'id="career_min"', 'id="career_max"', 'id="region_words"'):
        assert ident in html
    for key in ("jasoseol", "rallit", "work24", "remember", "linkedin", "peoplenjob", "okky"):
        assert f'name="sites" value="{key}"' in html
    assert sites.status_code == 200 and "랠릿" in sites.text and "OKKY" in sites.text


async def test_collect_page_loads_conditions_and_results_styles(collect_client):
    """조건 요약과 편집기의 진입점, 페이지 스타일의 로드 순서를 확인한다."""
    client, _, _ = collect_client(sources=())
    async with client:
        response = await client.get("/collect")
        for stylesheet in ("conditions", "results"):
            assert (await client.get(f"/static/{stylesheet}.css")).status_code == 200
    assert response.status_code == 200
    html = response.text
    styles = [html.index(f'href="/static/{name}.css"') for name in ("theme", "conditions", "results")]
    assert styles == sorted(styles)
    assert 'href="#conditions-summary"' in html and 'id="conditions-summary"' in html
    assert 'href="#settings-form"' in html and 'id="settings-form"' in html
    assert 'id="settings-open"' in html and 'id="settings-dialog"' in html


async def test_sites_page_renders_category_controls_and_cards(collect_client):
    """분류 버튼을 해당 카드 섹션과 연결하고 카드가 새 탭에서 열리는지 확인한다."""
    client, _, _ = collect_client(sources=())
    async with client:
        response = await client.get("/sites")
    assert response.status_code == 200
    html = response.text
    assert 'data-group="" aria-pressed="true">전체</button>' in html
    filters = re.findall(r'data-group="(career-group-\d+)" aria-pressed="false"', html)
    sections = re.findall(r'<section aria-labelledby="(career-group-\d+)"', html)
    assert filters and filters == sections
    assert 'href="https://www.saramin.co.kr/" target="_blank" rel="noopener noreferrer"' in html


# ------------------------------------------------------------ 진행 중 공고 마감 일괄 확인


def sweep_app(monkeypatch, urls):
    """마감 일괄 확인 실행기를 붙인 앱. 서비스 수집기는 항상 실패해 sweep 수집기를 쓰는지 드러난다."""
    from app.deadline_sweep import DeadlineSweepRunner
    from tests.test_deadline_sweep import LATER, SweepStore, UrlCollector
    from tests.test_service import PostingCollector

    store = SweepStore(urls)
    store.current = "2026-12-01"
    service = JobService(PostingCollector(error="HTTP 503"), store, notion_ready=True)
    sweeper = DeadlineSweepRunner(service, None)
    sweeper.collector = UrlCollector()
    st = main_mod.app.state
    monkeypatch.setattr(st, "service", service, raising=False)
    monkeypatch.setattr(st, "store", store, raising=False)
    monkeypatch.setattr(st, "deadlines", sweeper, raising=False)
    monkeypatch.setattr(st, "settings", Settings(_env_file=None), raising=False)
    monkeypatch.setattr(st, "problems", [], raising=False)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main_mod.app), base_url="http://localhost")
    return client, sweeper, service, store, LATER.isoformat()


async def test_deadline_sweep_start_responses(monkeypatch):
    from tests.test_deadline_sweep import sa

    client, sweeper, service, _, _ = sweep_app(monkeypatch, [sa(1)])
    path = "/api/v1/deadlines/check"
    async with client:
        assert (await client.post(path, headers={"origin": "https://evil.example"})).status_code == 403
        assert sweeper.sweep is None
        res = await client.post(path)
        assert res.status_code == 202 and res.json() == {"running": True}
        first = sweeper.sweep
        assert (await client.post(path)).status_code == 409 and sweeper.sweep is first
        await sweeper.wait()
        service.notion_ready = False
        assert (await client.post(path)).status_code == 503


async def test_deadline_sweep_stop(monkeypatch):
    from tests.test_deadline_sweep import sa

    client, sweeper, _, _, _ = sweep_app(monkeypatch, [sa(1), sa(2)])
    path = "/api/v1/deadlines/stop"
    gate, collect = asyncio.Event(), sweeper.collector.collect

    async def held(target):  # 확인이 먼저 끝나지 않게 붙잡는다
        await gate.wait()
        return await collect(target)

    sweeper.collector.collect = held
    async with client:
        assert (await client.post(path)).status_code == 409
        sweeper.start()
        assert 'id="deadlines-stop"' in (await client.get("/deadlines/results")).text
        assert (await client.post(path, headers={"origin": "https://evil.example"})).status_code == 403
        assert (await client.post(path)).status_code == 202
        assert "멈춰요" in (await client.get("/deadlines/results")).text
        gate.set()
        await sweeper.wait()
        done = (await client.get("/deadlines/results")).text
    assert sweeper.sweep.cancelled and sweeper.sweep.checked < 2
    assert " 중지, " in done and 'id="deadlines-stop"' not in done


async def test_deadlines_partial_idle_running_finished(monkeypatch):
    from tests.test_deadline_sweep import sa

    client, sweeper, _, _, _ = sweep_app(monkeypatch, [sa(1), "https://www.jobkorea.co.kr/Search/?stext=python"])
    async with client:
        idle = (await client.get("/deadlines/results")).text
        assert "모두 확인" in idle and "data-running" not in idle
        assert 'id="deadlines-check"' in (await client.get("/deadlines")).text
        assert 'id="deadlines-check"' not in (await client.get("/")).text
        sweeper.start()
        running = (await client.get("/deadlines/results")).text
        assert "data-running" in running and "확인하는 중" in running and "disabled" in running
        await sweeper.wait()
        done = (await client.get("/deadlines/results")).text
    assert "data-running" not in done and "1/1건 확인" in done and "<dt>마감일 바뀜</dt><dd>1</dd>" in done
    assert "지원하지 않는 링크 1건" in done and "공고 0" in done and f'data-job-id="{sweeper.sweep.jobs[0].id}"' in done


async def test_sweep_job_deadline_check_and_fix(monkeypatch):
    """일괄 확인한 공고를 sweep 수집기로 다시 확인하고, 고치기를 눌렀을 때만 쓴다."""
    from tests.test_deadline_sweep import sa

    client, sweeper, _, store, later = sweep_app(monkeypatch, [sa(1)])
    async with client:
        sweeper.start()
        await sweeper.wait()
        base = f"/api/v1/jobs/{sweeper.sweep.jobs[0].id}"
        check = (await client.post(base + "/deadline-check")).json()
        assert check["changed"] and check["fetch_error"] is None and len(sweeper.collector.urls) == 2 and store.writes == []
        done = await client.post(base + "/deadline", json={"deadline": later})
        assert done.status_code == 200 and store.writes == [("page-0", later)]
        page = (await client.get("/deadlines/results")).text
    assert "고치기" not in page and "공고 0" in page  # 고친 공고도 결과 목록에 남는다


async def test_deadlines_end_all_button_counts_unhandled_closed(monkeypatch):
    """처리하지 않은 마감 공고가 2건 이상일 때만 모두 종료 처리 버튼을 보인다."""
    from tests.test_deadline_sweep import sa

    client, sweeper, _, _, _ = sweep_app(monkeypatch, [sa(1), sa(2), sa(3)])
    async with client:
        sweeper.start()
        await sweeper.wait()
        sweeper.sweep.listed = sweeper.sweep.jobs
        checks = [job.deadline_check for job in sweeper.sweep.jobs]
        for check in checks:
            check.update(state="closed", done=None)
        checks[0]["done"] = "지원 단계를 종료로 바꿈"
        assert "마감된 2건 모두 종료 처리" in (await client.get("/deadlines/results")).text
        checks[1]["done"] = "지원 단계를 종료로 바꿈"
        assert "deadlines-end-all" not in (await client.get("/deadlines/results")).text


async def test_collect_results_show_remembered_count(collect_client):
    """이전에 제외한 공고가 있을 때만 건수를 보인다."""
    client, runner, _ = collect_client(screen=lambda p: (p, "근무지 제외: 부산"))
    async with client:
        runner.start("screen", False)
        await runner.wait()
        assert "이전에 제외 1건" not in (await client.get("/collect/results")).text
        runner.start("screen", False)
        await runner.wait()
        assert "이전에 제외 1건" in (await client.get("/collect/results")).text


def test_plain_error_keeps_code_and_passes_plain_text():
    """수집 오류는 쉬운 말로(HTTP 코드는 남기고 예외 이름은 숨겨) 보이고, 연속 실패를 차단이라고 하지 않는다."""
    from app.collect_runner import INCRUIT_HTTP_520_ERROR, STOPPED_PREFIX
    from app.routes.deps import plain_error

    blocked = "사이트가 요청을 막았어요. 잠시 뒤 다시 시도해 주세요. (HTTP 403)"
    assert plain_error("HTTP 403") == blocked
    assert plain_error("httpx: 본문 구간 없음 / playwright: HTTP 403") == blocked
    assert plain_error(STOPPED_PREFIX + "httpx: HTTP 403") == "이 사이트는 수집을 중단했어요. " + blocked
    failed = plain_error(STOPPED_PREFIX + "httpx: 연결 실패: ConnectError")
    assert failed.startswith("이 사이트는 수집을 중단했어요. 여러 번") and "막았" not in failed
    assert failed.endswith("사이트에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.")
    for raw in ("httpx: KeyError", "playwright: InvalidURL", "브라우저 로딩 실패: TimeoutError",
                "원티드 목록 형식 오류: KeyError", "Expecting value: line 1 column 1 (char 0)"):
        shown = plain_error(raw)
        assert shown.endswith("요.") and not any(c.isascii() and c.isalpha() for c in shown), shown
    for text in ("", "공고 링크 0건", "같은 공고 URL의 항목이 이미 있음", "노션 조회 실패: Notion 응답 없음", INCRUIT_HTTP_520_ERROR):
        assert plain_error(text) == text
