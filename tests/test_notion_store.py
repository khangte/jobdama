"""노션 API 요청 형식 검증. httpx MockTransport로 실제 notion-client가 보내는 요청을 가로챈다."""

import json
from dataclasses import replace

import httpx
import pytest
from notion_client import AsyncClient
from notion_client.errors import HTTPResponseError

from app.config import Settings
from app.notion.blocks import build_children, location_regions
from app.notion.errors import NotionError
from app.notion.pages import normalize_title
from app.notion.schema import COMPANY_ROLES, JOB_ROLES, pick_option, resolve_props
from app.notion.store import NotionStore, extract_notion_id
from app.models import Posting
from app.parsers.sites import saramin
from app.collection.urls import normalize
from tests.helpers import load, parse_saramin

JOB_DS = "1" * 32  # check_schema가 링크처럼 ID를 해석하므로 실제 형식
JOB_DB = "2" * 32
COMPANY_DS = "company-ds"


def test_location_regions():
    """주소에서 행정구역만 추출하고 중복을 제거한다."""
    assert location_regions("서울특별시 금천구 가산디지털1로 100") == ["서울", "금천구"]
    assert location_regions("경기 성남") == ["경기", "성남"]
    assert location_regions("경기도 성남시 분당구 판교역로") == ["경기", "성남시", "분당구"]
    assert location_regions("전남광주 북구") == ["광주", "북구"]
    assert location_regions("서울 중구 세종대로, 부산 동구") == ["서울", "중구", "부산", "동구"]
    assert location_regions("서울 지구 연구") == ["서울"]
    assert location_regions("전남광주 순천시 조례동") == ["전남", "순천시"]
    assert location_regions("전남광주전체") == ["전남", "광주"]
    assert location_regions("서울 강남구, 서울 송파구") == ["서울", "강남구", "송파구"]
RELATION = {"type": "relation", "relation": {"data_source_id": COMPANY_DS, "type": "dual_property"}}
STAGE = {"type": "status", "status": {
    "options": [{"id": "s1", "name": "📌 시작 전"}, {"id": "s2", "name": "✅ 지원 완료"}],
    "groups": [{"name": "To-do", "option_ids": ["s1"]}, {"name": "Complete", "option_ids": ["s2"]}]}}
JOB_SCHEMA = {"공고명": {"type": "title"}, "기업명": RELATION, "마감일": {"type": "date"},
              "경력": {"type": "select"}, "근무지역": {"type": "select"}, "URL": {"type": "url"}, "지원 단계": STAGE,
              "직무": {"type": "select"}, "직무적합성": {"type": "select"}}
COMPANY_SCHEMA = {"기업명": {"type": "title"}, "상태": {"type": "select", "select": {
    "options": [{"id": "c0", "name": "⭐ 관심"}, {"id": "c1", "name": "⚪️ 리서치 중"}]}}}


def settings() -> Settings:
    return Settings(notion_token="t", job_data_source_id=JOB_DS, _env_file=None)


def make_store(handler, job_schema=JOB_SCHEMA, company_schema=COMPANY_SCHEMA):
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = AsyncClient(auth="t", client=http)
    store = NotionStore(settings(), client)
    # 원래는 check_schema가 스키마를 읽어 채운다
    store.job_props = resolve_props(job_schema, JOB_ROLES)[0]
    store.company_props = resolve_props(company_schema, COMPANY_ROLES)[0]
    store.company_source_id = COMPANY_DS if store.job_props["company"][1]["type"] == "relation" else ""
    return store


def schema_handler(job_schema=JOB_SCHEMA, company_schema=COMPANY_SCHEMA):
    def handler(req: httpx.Request):
        if JOB_DS in req.url.path:
            return httpx.Response(200, json={"object": "data_source", "properties": job_schema})
        assert COMPANY_DS in req.url.path
        return httpx.Response(200, json={"object": "data_source", "properties": company_schema})
    return handler


def company_page(pid: str, title: str) -> dict:
    return {"object": "page", "id": pid, "url": f"https://www.notion.so/{pid}",
            "properties": {"기업명": {"type": "title", "title": [{"plain_text": title}]}}}


async def test_deadline_read_and_update_touch_only_deadline():
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        return httpx.Response(200, json={"object": "page", "id": "p1", "properties": {
            "마감일": {"type": "date", "date": {"start": "2026-12-20T00:00:00.000+09:00"}},
            "지원 단계": {"type": "status", "status": {"name": "✅ 지원 완료"}}}})

    store = make_store(handler)
    assert await store.read_deadline("p1") == ("마감일", "2026-12-20")
    await store.update_deadline("p1", "2026-12-31")
    assert calls[0][:2] == ("GET", "/v1/pages/p1")
    assert calls[1] == ("PATCH", "/v1/pages/p1", {"properties": {"마감일": {"date": {"start": "2026-12-31"}}}})  # 지원 단계는 보내지 않는다
    store.job_props.pop("deadline")
    assert await store.read_deadline("p1") is None
    with pytest.raises(NotionError):
        await store.update_deadline("p1", "2026-12-31")
    assert len(calls) == 2


async def test_end_and_trash_posting():
    calls = []

    def handler(req: httpx.Request):
        calls.append(json.loads(req.content))
        return httpx.Response(200, json={"object": "page", "id": "p1"})

    store = make_store(handler)
    name, _ = store.job_props["stage"]
    store.job_props["stage"] = (name, {"type": "status", "status": {"options": [{"name": "지원 완료"}, {"name": "❌ 종료"}]}})
    await store.end_posting("p1", "2026-12-09")
    await store.trash_posting("p1")
    assert calls == [{"properties": {name: {"status": {"name": "❌ 종료"}}, "마감일": {"date": {"start": "2026-12-09"}}}},
                     {"in_trash": True}]
    store.job_props["stage"] = (name, {"type": "status", "status": {"options": []}})
    with pytest.raises(NotionError):
        await store.end_posting("p1", None)


async def test_find_by_url_filter():
    seen = {}

    def handler(req: httpx.Request):
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        seen["version"] = req.headers.get("Notion-Version")
        return httpx.Response(200, json={"object": "list", "results": [], "has_more": False})

    store = make_store(handler)
    assert await store.find_by_url(normalize("https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=5")) is None
    assert seen["path"] == f"/v1/data_sources/{JOB_DS}/query"
    assert seen["version"] == "2025-09-03"
    ors = seen["body"]["filter"]["or"]
    assert {"property": "URL", "url": {"equals": "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=5"}} in ors
    assert {"property": "URL", "url": {"ends_with": "rec_idx=5"}} in ors


async def test_company_reuse_by_normalized_name():
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path))
        if req.url.path.endswith("/query"):
            return httpx.Response(200, json={"object": "list", "has_more": False, "results": [
                company_page("c-other", "디비투이랩"), company_page("c-1", "디비투이(주)")]})
        raise AssertionError("기업이 있으면 생성하면 안 됨")

    store = make_store(handler)
    assert await store.find_or_create_company("(주)디비투이") == "c-1"
    assert calls == [("POST", f"/v1/data_sources/{COMPANY_DS}/query")]


async def test_company_reuse_ignores_spacing_and_reads_all_pages():
    bodies = []

    def handler(req: httpx.Request):
        if not req.url.path.endswith("/query"):
            raise AssertionError("기업이 있으면 생성하면 안 됨")
        body = json.loads(req.content)
        bodies.append(body)
        if "start_cursor" not in body:
            return httpx.Response(200, json={"object": "list", "has_more": True, "next_cursor": "c2",
                                             "results": [company_page("c-kakao", "카카오")]})
        return httpx.Response(200, json={"object": "list", "has_more": False, "next_cursor": None,
                                         "results": [company_page("c-sk", "SK텔레콤")]})

    store = make_store(handler)
    assert await store.find_or_create_company("SK 텔레콤") == "c-sk"
    assert "filter" not in bodies[0]
    assert bodies[1]["start_cursor"] == "c2"


async def test_company_created_when_missing():
    created = {}

    def handler(req: httpx.Request):
        if req.url.path.endswith("/query"):
            return httpx.Response(200, json={"object": "list", "results": [], "has_more": False})
        created.update(json.loads(req.content))
        return httpx.Response(200, json={"object": "page", "id": "new-c", "url": "https://www.notion.so/newc"})

    store = make_store(handler)
    assert await store.find_or_create_company("(주)로브로스") == "new-c"
    assert created["parent"] == {"type": "data_source_id", "data_source_id": COMPANY_DS}
    assert created["properties"]["기업명"]["title"][0]["text"]["content"] == "(주)로브로스"
    assert created["properties"]["상태"] == {"select": {"name": "⚪️ 리서치 중"}}
    assert "산업군" not in created["properties"]


async def test_create_posting_payload():
    body = {}

    def handler(req: httpx.Request):
        body.update(json.loads(req.content))
        return httpx.Response(200, json={"object": "page", "id": "p-1", "url": "https://www.notion.so/p1"})

    html = load("saramin_55434315.html")
    posting = saramin.parse(html, "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=55434315", "55434315")
    store = make_store(handler)
    page = await store.create_posting(posting, "c-1")
    assert page["id"] == "p-1"
    props = body["properties"]
    assert body["parent"] == {"type": "data_source_id", "data_source_id": JOB_DS}
    assert props["공고명"]["title"][0]["text"]["content"] == "[(주)로브로스] Robotics Data Solution Engineer"
    assert props["기업명"] == {"relation": [{"id": "c-1"}]}
    assert props["마감일"] == {"date": {"start": "2026-12-01"}}
    assert props["경력"] == {"select": {"name": "신입/경력"}}
    assert props["근무지역"] == {"select": {"name": "서울 성동구 강남구 송파구"}}
    assert props["URL"] == {"url": "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=55434315"}
    assert props["지원 단계"] == {"status": {"name": "📌 시작 전"}}
    assert "직무" not in props
    assert 0 < len(body["children"]) <= 100


@pytest.mark.parametrize("status", [200, 400])
async def test_append_rest_sends_blocks_after_first_100(status, monkeypatch):
    blocks = [{"n": i} for i in range(250)]
    monkeypatch.setattr("app.notion.store.build_children", lambda p: blocks)
    sent = []

    def handler(req: httpx.Request):
        sent.append(json.loads(req.content)["children"])
        if req.method == "PATCH" and status != 200:
            return httpx.Response(status, json={"object": "error", "code": "validation_error", "message": "x"})
        return httpx.Response(200, json={"object": "page", "id": "p-1", "results": []})

    store = make_store(handler)
    posting = parse_saramin("saramin_55434315.html", "55434315")
    page = await store.create_posting(posting, "c-1")
    assert await store.append_rest(page["id"], posting) is (status == 200)
    assert sent == ([blocks[:100], blocks[100:200], blocks[200:]] if status == 200 else [blocks[:100], blocks[100:200]])


async def test_create_posting_location_multi_select():
    """근무지역 다중 선택에는 주소의 각 지역을 별도 옵션으로 저장한다."""
    body = {}

    def handler(req: httpx.Request):
        """생성 요청을 기록한다."""
        body.update(json.loads(req.content))
        return httpx.Response(200, json={"object": "page", "id": "p-1"})

    schema = {**JOB_SCHEMA, "근무지역": {"type": "multi_select"}}
    store = make_store(handler, job_schema=schema)
    posting = parse_saramin("saramin_55434315.html", "55434315")
    await store.create_posting(posting, "c-1")
    assert body["properties"]["근무지역"] == {
        "multi_select": [{"name": "서울"}, {"name": "성동구"}, {"name": "강남구"}, {"name": "송파구"}]
    }


async def test_schema_check_warns_missing_optional_column():
    schema = {k: v for k, v in JOB_SCHEMA.items() if k != "경력"}
    store = make_store(schema_handler(schema))
    store.company_source_id, store.job_props = "", {}
    assert await store.check_schema() == []
    assert store.company_source_id == COMPANY_DS  # 기업 DB는 기업 relation이 가리키는 곳
    assert store.job_props["deadline"][0] == "마감일" and "career" not in store.job_props
    assert len(store.warnings) == 1 and store.warnings[0].startswith("채용 지원 관리 DB: 경력 열을 정하지 못해 비워 둠")


async def test_schema_check_needs_company_relation_target():
    def handler(req: httpx.Request):
        assert JOB_DS in req.url.path  # 기업 DB를 모르면 조회하지 않는다
        return httpx.Response(200, json={"object": "data_source", "properties": {
            **JOB_SCHEMA, "기업명": {"type": "relation", "relation": {}}}})

    store = make_store(handler)
    store.company_source_id = ""
    problems = await store.check_schema()
    assert problems == ["채용 지원 관리 DB: '기업명' relation이 가리키는 관심 기업 리스트 DB를 찾지 못함"]
    assert store.company_source_id == ""


async def test_schema_check_blocks_without_url_column():
    schema = {k: v for k, v in JOB_SCHEMA.items() if k != "URL"}
    problems = await make_store(schema_handler(schema)).check_schema()
    assert len(problems) == 1 and problems[0].startswith("채용 지원 관리 DB: URL 열을 정하지 못함")


async def test_schema_check_company_as_text_skips_company_db():
    schema = {**JOB_SCHEMA, "기업명": {"type": "rich_text"}}

    def handler(req: httpx.Request):
        assert JOB_DS in req.url.path  # relation이 없으면 기업 DB를 쓰지 않는다
        return httpx.Response(200, json={"object": "data_source", "properties": schema})

    store = make_store(handler)
    assert await store.check_schema() == []
    assert store.company_source_id == "" and store.job_props["company"][0] == "기업명"
    assert await store.find_or_create_company("(주)로브로스") is None


def test_resolve_renamed_columns_by_type_and_keyword():
    found, problems, warnings = resolve_props({
        "제목": {"type": "title"}, "회사": RELATION, "지원일": {"type": "date"}, "지원 마감": {"type": "date"},
        "연차": {"type": "multi_select"}, "직무": {"type": "select"}, "공고 주소": {"type": "url"}, "직무적합성": {"type": "select"},
        "진행": {"type": "status"}, "근무지": {"type": "rich_text"}, "메모": {"type": "rich_text"},
    }, JOB_ROLES)
    assert {k: v[0] for k, v in found.items()} == {
        "title": "제목", "company": "회사", "url": "공고 주소", "deadline": "지원 마감",
        "career": "연차", "location": "근무지", "fit": "직무적합성", "role": "직무", "stage": "진행"}
    assert problems == warnings == []


def test_resolve_needs_keyword_for_date_and_select():
    # 날짜·선택 열이 하나뿐이어도 이름이 안 맞으면 쓰지 않는다(지원일에 마감일이 들어가지 않게)
    found, problems, warnings = resolve_props({
        "공고명": {"type": "title"}, "기업명": RELATION, "URL": {"type": "url"},
        "지원일": {"type": "date"}, "메모": {"type": "select"},
    }, JOB_ROLES)
    assert set(found) == {"title", "company", "url"} and problems == []
    assert [w.split(":")[0] for w in warnings] == [
        "마감일 열을 정하지 못해 비워 둠", "경력 열을 정하지 못해 비워 둠",
        "근무지역 열을 정하지 못해 비워 둠", "직무적합성 열을 정하지 못해 비워 둠", "직무 열을 정하지 못해 비워 둠",
        "지원 단계 열을 정하지 못해 비워 둠"]


def test_resolve_ambiguous_and_type_priority():
    found, _, warnings = resolve_props({
        "공고명": {"type": "title"}, "기업명": RELATION, "URL": {"type": "url"},
        "서류 마감": {"type": "date"}, "면접 마감": {"type": "date"},
        "경력": {"type": "select"}, "경력 메모": {"type": "rich_text"},  # 같은 키워드면 앞선 형식(select)
    }, JOB_ROLES)
    assert found["career"][0] == "경력" and "deadline" not in found
    assert "후보가 여러 개(서류 마감, 면접 마감)" in warnings[0]


def test_resolve_does_not_reuse_column():
    # 같은 열이 두 역할에 잡히지 않는다: 관계형이 없으면 텍스트 '기업명'이 기업, '기업 상태'는 지원 단계 후보
    found, _, _ = resolve_props({
        "공고명": {"type": "title"}, "기업명": {"type": "rich_text"}, "링크": {"type": "url"},
        "기업 상태": {"type": "select"},
    }, JOB_ROLES)
    assert found["company"][0] == "기업명" and found["stage"][0] == "기업 상태"


def test_pick_option():
    assert pick_option(STAGE, "📌 시작 전") == "📌 시작 전"
    status = {"type": "status", "status": {
        "options": [{"id": "a", "name": "완료"}, {"id": "b", "name": "대기"}],
        "groups": [{"name": "To-do", "option_ids": ["b"]}, {"name": "Complete", "option_ids": ["a"]}]}}
    assert pick_option(status, "📌 시작 전") == "대기"  # 상태는 첫 그룹(할 일)의 첫 옵션
    assert pick_option(COMPANY_SCHEMA["상태"], "없는 옵션") == "⭐ 관심"
    assert pick_option({"type": "select", "select": {"options": []}}, "x") is None


async def test_create_posting_fits_column_types():
    body = {}
    queries = []

    def handler(req: httpx.Request):
        if req.url.path.endswith("/query"):
            queries.append(json.loads(req.content))
            return httpx.Response(200, json={"object": "list", "results": [], "has_more": False})
        body.update(json.loads(req.content))
        return httpx.Response(200, json={"object": "page", "id": "p-1", "url": "https://www.notion.so/p1"})

    store = make_store(handler, {
        "공고명": {"type": "title"}, "회사": {"type": "rich_text"}, "링크": {"type": "rich_text"},
        "마감": {"type": "rich_text"}, "경력": {"type": "multi_select"},
        "단계": {"type": "select", "select": {"options": [{"id": "x", "name": "대기"}]}},
    })
    posting = parse_saramin("saramin_55434315.html", "55434315")
    await store.create_posting(posting, None)
    props = body["properties"]
    assert props["회사"]["rich_text"][0]["text"]["content"] == "(주)로브로스"
    assert props["링크"]["rich_text"][0]["text"]["content"] == posting.url
    assert props["마감"]["rich_text"][0]["text"]["content"] == "2026-12-01"
    assert props["경력"] == {"multi_select": [{"name": "신입/경력"}]}
    assert props["단계"] == {"select": {"name": "대기"}}

    await store.find_by_url(normalize("https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=5"))
    ors = queries[0]["filter"]["or"]
    assert {"property": "링크", "rich_text": {"equals": "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=5"}} in ors


async def test_schema_check_accepts_database_link():
    # .env에 DB 링크를 붙여넣어도 시작할 때 data source ID로 바꿔 쓴다
    def handler(req: httpx.Request):
        path = req.url.path
        if path.endswith(f"databases/{JOB_DB}"):
            return httpx.Response(200, json={"object": "database", "data_sources": [{"id": JOB_DS}]})
        if path.endswith(f"data_sources/{JOB_DS}"):
            return httpx.Response(200, json={"object": "data_source", "properties": JOB_SCHEMA})
        if path.endswith(f"data_sources/{COMPANY_DS}"):
            return httpx.Response(200, json={"object": "data_source", "properties": COMPANY_SCHEMA})
        return httpx.Response(404, json={"object": "error", "status": 404, "code": "object_not_found", "message": "nf"})

    store = make_store(handler)
    store.s.job_data_source_id = f"https://www.notion.so/ws/Jobs-{JOB_DB}?v={'9' * 32}"
    assert await store.check_schema() == []
    assert store.s.job_data_source_id == JOB_DS


@pytest.mark.parametrize("value, expected", [
    ("not-a-link", "채용 지원 관리 DB: 노션 링크에서 ID를 찾지 못함"),
    ("3" * 32, "채용 지원 관리 DB 접근 실패 (HTTP 404 object_not_found"),
])
async def test_schema_check_reports_unusable_job_link(value, expected):
    def handler(req: httpx.Request):
        return httpx.Response(404, json={"object": "error", "status": 404, "code": "object_not_found", "message": "nf"})

    store = make_store(handler)
    store.s.job_data_source_id = value
    problems = await store.check_schema()
    assert len(problems) == 1 and problems[0].startswith(expected)


async def test_schema_check_without_token():
    s = settings()
    s.notion_token = ""
    store = NotionStore(s, AsyncClient(auth="x"))
    assert await store.check_schema() == ["NOTION_TOKEN이 설정되지 않음 (.env 확인)"]


async def test_find_by_url_filter_other_site():
    seen = {}

    def handler(req: httpx.Request):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"object": "list", "results": [], "has_more": False})

    await make_store(handler).find_by_url(normalize("https://www.wanted.co.kr/wd/394267?utm_source=x"))
    ors = seen["body"]["filter"]["or"]
    assert {"property": "URL", "url": {"equals": "https://www.wanted.co.kr/wd/394267"}} in ors
    assert {"property": "URL", "url": {"ends_with": "wanted.co.kr/wd/394267"}} in ors


async def test_find_by_url_generic_equals_only():
    seen = {}

    def handler(req: httpx.Request):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"object": "list", "results": [], "has_more": False})

    await make_store(handler).find_by_url(normalize("https://recruit.i-sens.com/job_posting/DFUxhzD4"))
    assert seen["body"]["filter"] == {"property": "URL", "url": {"equals": "https://recruit.i-sens.com/job_posting/DFUxhzD4"}}


def test_image_only_body_is_partial():
    html = load("saramin_55434315.html")
    start = html.index('<div class="user_content')
    end = html.index("</div>", start)
    html = html[:start] + '<div class="user_content jobsViewDetail_55434315"><img src="x.png">' + html[end:]
    p = saramin.parse(html, "u", "55434315")
    assert p.title and not p.body_found
    blocks = build_children(p)
    assert blocks[0]["type"] == "callout"


def test_extract_notion_id():
    job_id = "1" * 32
    dashed = "12345678-1234-1234-1234-123456789abc"
    assert extract_notion_id(dashed) == dashed.replace("-", "")
    assert extract_notion_id(f"https://www.notion.so/deadbeef-{job_id}?v={'9' * 32}") == job_id
    with pytest.raises(NotionError):
        extract_notion_id("https://www.notion.so/no-id")


def schema_rejected():
    return httpx.Response(400, json={"object": "error", "status": 400, "code": "validation_error",
                                     "message": "URL is not a property that exists."})


async def test_create_posting_rereads_schema_after_rejection():
    # 연결한 뒤 노션에서 URL 열 이름을 '링크'로 바꾼 상황
    renamed = {**{k: v for k, v in JOB_SCHEMA.items() if k != "URL"}, "링크": {"type": "url"}}
    created = []

    def handler(req: httpx.Request):
        if req.method == "GET":
            assert JOB_DS in req.url.path or COMPANY_DS in req.url.path
            schema = renamed if JOB_DS in req.url.path else COMPANY_SCHEMA
            return httpx.Response(200, json={"object": "data_source", "properties": schema})
        props = json.loads(req.content)["properties"]
        created.append(props)
        if "URL" in props:
            return schema_rejected()
        return httpx.Response(200, json={"object": "page", "id": "p-1", "url": "https://www.notion.so/p1"})

    store = make_store(handler)
    page = await store.create_posting(parse_saramin("saramin_55434315.html", "55434315"), "c-1")
    assert page["id"] == "p-1" and len(created) == 2
    assert "링크" in created[1] and "URL" not in created[1]
    assert store.job_props["url"][0] == "링크"


async def test_schema_reread_with_problem_does_not_retry():
    calls = []

    def handler(req: httpx.Request):
        calls.append(req.method)
        if req.method == "GET":  # URL 열을 지워 버린 상황
            schema = {k: v for k, v in JOB_SCHEMA.items() if k != "URL"}
            return httpx.Response(200, json={"object": "data_source", "properties": schema})
        return schema_rejected()

    store = make_store(handler)
    with pytest.raises(NotionError, match="URL 열을 정하지 못함"):
        await store.find_by_url(normalize("https://www.wanted.co.kr/wd/394267"))
    assert calls[0] == "POST" and calls.count("POST") == 1  # 다시 읽은 스키마에 문제가 있으면 재시도하지 않는다


async def test_other_errors_are_not_retried():
    calls = []

    def handler(req: httpx.Request):
        calls.append(req.method)
        return httpx.Response(404, json={"object": "error", "status": 404, "code": "object_not_found", "message": "nf"})

    store = make_store(handler)
    with pytest.raises(HTTPResponseError):
        await store.find_or_create_company("카카오")
    assert calls == ["POST"]


# ---------------------------------------------------------------- 제목 중복·기업 조회·종료 판별

def test_normalize_title_strips_prefix_company_spaces():
    a = normalize_title("[와이온랩] [파견/대행] Python 백엔드 개발자", "와이온랩")
    assert a == normalize_title("[와이온랩] Python  백엔드개발자", "와이온랩") == "python백엔드개발자"


def test_normalize_title_removes_company_in_body():
    assert normalize_title("[(주)와이온랩] (주)와이온랩 Python 백엔드", "(주)와이온랩") == normalize_title("[와이온랩] Python 백엔드", "와이온랩")


def test_normalize_title_different():
    assert normalize_title("[A] Python 백엔드", "A") != normalize_title("[A] Python 데이터 엔지니어", "A")


def test_normalize_title_keeps_distinguishing_brackets():
    n = lambda t: normalize_title(t, "A")
    assert n("(신입) 백엔드 개발자") != n("(경력) 백엔드 개발자")
    assert n("[서울] 백엔드 개발자") != n("[부산] 백엔드 개발자")
    assert n("[신입/경력] 백엔드") != n("[경력] 백엔드")


def test_normalize_title_strips_company_like_brackets():
    assert normalize_title("[서울반도체] 백엔드", "서울반도체") == normalize_title("백엔드", "서울반도체") == "백엔드"
    assert normalize_title("[서울반도체] 백엔드", None) == "백엔드"


def test_normalize_title_empty_when_only_brackets():
    assert normalize_title("[채용공고]", "A") == ""


def test_is_ended_reads_stage_column_only():
    store = make_store(schema_handler())
    page = lambda col, name: {"properties": {col: {"type": "status", "status": name and {"name": name}}}}
    assert store.is_ended(page("지원 단계", "⏹️ 종료"))
    assert not store.is_ended(page("지원 단계", "📌 시작 전"))
    assert not store.is_ended(page("지원 단계", None))
    assert not store.is_ended(page("불합 단계", "전형 종료"))


def job_page(pid: str, title: str, url: str) -> dict:
    return {"object": "page", "id": pid, "url": f"https://www.notion.so/{pid}", "properties": {
        "공고명": {"type": "title", "title": [{"plain_text": title}]}, "URL": {"type": "url", "url": url}}}


def posting(title: str, url: str) -> Posting:
    return Posting(source="jobkorea", url=url, title=title, raw_title=title, company="와이온랩")


def title_store(pages: list[dict]):
    """페이지 목록을 돌려주고 요청을 기록하는 store."""
    seen: list[dict] = []

    def handler(req: httpx.Request):
        assert req.url.path == f"/v1/data_sources/{JOB_DS}/query"
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"object": "list", "results": pages, "has_more": False})

    return make_store(handler), seen


async def test_find_by_title_jobkorea_repost():
    old = job_page("old", "[와이온랩] Python 백엔드 개발자", "https://www.jobkorea.co.kr/Recruit/GI_Read/49947457")
    store, seen = title_store([old])
    found = await store.find_by_title(
        posting("[와이온랩] Python 백엔드 개발자", "https://www.jobkorea.co.kr/Recruit/GI_Read/49999999"), "company-1")
    assert found["id"] == "old"
    assert seen[0]["filter"] == {"property": "기업명", "relation": {"contains": "company-1"}}


async def test_find_by_title_empty_key_returns_none():
    store, seen = title_store([job_page("old", "[채용공고]", "u")])
    assert await store.find_by_title(posting("[채용공고]", "u2"), "company-1") is None
    assert seen == []


async def test_find_by_title_cross_site():
    old = job_page("old", "[와이온랩] [파견/대행] Python 백엔드 개발자", "https://www.jobkorea.co.kr/Recruit/GI_Read/1")
    store, _ = title_store([old])
    new = posting("[와이온랩] Python 백엔드 개발자", "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=5")
    assert (await store.find_by_title(new, "company-1"))["id"] == "old"


async def test_find_by_title_none_when_titles_differ():
    store, _ = title_store([job_page("old", "[와이온랩] 데이터 엔지니어", "u")])
    assert await store.find_by_title(posting("[와이온랩] Python 백엔드 개발자", "u2"), "company-1") is None


async def test_find_by_title_without_company_page_skips_query():
    store, seen = title_store([job_page("old", "[와이온랩] Python 백엔드 개발자", "u")])
    assert await store.find_by_title(posting("[와이온랩] Python 백엔드 개발자", "u2"), None) is None
    assert seen == []


async def test_find_company_read_only():
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path))
        assert req.url.path.endswith("/query"), "읽기 전용이라 생성 요청이 없어야 함"
        return httpx.Response(200, json={"object": "list", "has_more": False, "results": [company_page("c-1", "와이온랩")]})

    store = make_store(handler)
    assert await store.find_company("(주)와이온랩") == "c-1"
    assert await store.find_company("없는회사") is None
    assert all(path.endswith("/query") for _, path in calls)


def test_role_and_fit_columns_resolved():
    """'직무적합성'은 직무 열로 잡히지 않는다."""
    props = {"직무적합성": {"type": "select"}, "직무": {"type": "multi_select"}}
    found, _, _ = resolve_props(props, JOB_ROLES)
    assert found["fit"][0] == "직무적합성" and found["role"][0] == "직무"
    found, _, _ = resolve_props({"직무적합성": {"type": "multi_select"}}, JOB_ROLES)
    assert "role" not in found and "fit" not in found


@pytest.mark.parametrize("child_type", ["paragraph", "child_page"])
async def test_update_posting_replaces_body_and_properties(child_type):
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if req.method == "GET":
            return httpx.Response(200, json={"object": "list", "has_more": False,
                                             "results": [{"id": "b1", "type": child_type, "has_children": False}]})
        return httpx.Response(200, json={"object": "page", "id": "p1", "results": []})

    store = make_store(handler)
    posting = replace(parse_saramin("saramin_55434315.html", "55434315"), deadline=None, career_select=None,
                      job_label="", fit_note=None)
    reason = await store.update_posting("p1", posting, "c-1")
    if child_type == "child_page":
        assert reason == "하위 페이지·데이터베이스가 있음" and [c[0] for c in calls] == ["GET"]
        return
    assert reason is None
    assert [(c[0], c[1]) for c in calls] == [("GET", "/v1/blocks/p1/children"), ("PATCH", "/v1/blocks/p1/children"),
                                             ("DELETE", "/v1/blocks/b1"), ("PATCH", "/v1/pages/p1")]
    props = calls[-1][2]["properties"]
    assert props["지원 단계"] == {"status": {"name": "📌 시작 전"}}
    assert props["마감일"] == {"date": None} and props["경력"] == {"select": None} and props["직무"] == {"select": None}
    assert "직무적합성" not in props  # 설정이 없으면 손대지 않는다


async def test_stored_urls_normalized_and_skip_ended():
    def handler(req: httpx.Request):
        ended = job_page("p2", "끝난 공고", "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=2")
        ended["properties"]["지원 단계"] = {"type": "status", "status": {"name": "⏹️ 종료"}}
        return httpx.Response(200, json={"object": "list", "has_more": False, "results": [
            job_page("p1", "공고", "https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx=1&utm=x"), ended]})

    urls = await make_store(handler).stored_urls()
    assert list(urls) == ["https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=1"]
    assert urls[next(iter(urls))] == ("공고", "https://www.notion.so/p1")


async def test_active_postings_reads_all_pages_without_writing():
    """종료, 불합격, URL 없는 페이지를 빼고 모든 쪽을 읽으며, 조회 요청만 보낸다. URL은 저장된 그대로다."""
    calls = []
    raw = "https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx=1&utm=x"
    ended = job_page("p2", "끝난 공고", "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=2")
    ended["properties"]["지원 단계"] = {"type": "status", "status": {"name": "⏹️ 종료"}}
    failed = job_page("p5", "떨어진 공고", "https://example.com/jobs/5")
    failed["properties"]["지원 단계"] = {"type": "status", "status": {"name": "❌ 불합격"}}
    pages = {None: [job_page("p1", "공고", raw), ended, failed, job_page("p3", "URL 없음", None)],
             "c2": [job_page("p4", "둘째 쪽", "https://example.com/jobs/4")]}

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path))
        cursor = json.loads(req.content).get("start_cursor")
        return httpx.Response(200, json={"object": "list", "results": pages[cursor],
                                         "has_more": cursor is None, "next_cursor": None if cursor else "c2"})

    assert await make_store(handler).active_postings() == [
        ("p1", raw, "공고", "https://www.notion.so/p1"),
        ("p4", "https://example.com/jobs/4", "둘째 쪽", "https://www.notion.so/p4")]
    assert calls == [("POST", f"/v1/data_sources/{JOB_DS}/query")] * 2


def test_location_regions_short_city_and_exit():
    for name in ("서울", "부산", "대구", "인천", "대전", "울산", "세종"):
        assert location_regions(f"{name}시") == [name]
    assert location_regions("서울시 강남구") == ["서울", "강남구"]
    assert location_regions("경기 광주시") == ["경기", "광주시"]
    assert location_regions("제주시") == ["제주시"]
    assert location_regions("서울 강남구 (강남역 3번 출입구)") == ["서울", "강남구"]
