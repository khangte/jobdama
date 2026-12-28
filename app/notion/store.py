"""노션 저장소: 같은 URL 조회, 기업 조회·생성, 공고 페이지 생성.

notion-client 3.x (API 2025-09-03, data source 기준)를 사용한다.
POST 요청은 클라이언트가 429일 때만 자동 재시도하므로, 응답이 끊긴 생성 요청은
service 쪽에서 '다시 조회 → 없으면 1회 재시도'로 처리한다.
"""

from __future__ import annotations

import asyncio
import logging
import re
import weakref
from collections.abc import AsyncIterator

from notion_client import AsyncClient
from notion_client.errors import HTTPResponseError
from notion_client.helpers import async_iterate_paginated_api

from app.config import Settings
from app.collection.urls import UnsupportedURL, normalize
from app.models import NormalizedURL, Posting
from app.notion.blocks import build_children, location_regions, prop_value, workplace
from app.notion.errors import NotionError, describe_error, is_schema_error
from app.notion.pages import normalize_title, page_title, page_url
from app.notion.schema import COMPANY_ROLES, JOB_ROLES, Found, Role, pick_option, resolve_props
from app.parsers.common import normalize_company

log = logging.getLogger(__name__)

STAGE_DEFAULT = "📌 시작 전"  # 옵션에 있으면 우선, 없으면 첫 옵션
COMPANY_STATUS_DEFAULT = "⚪️ 리서치 중"
MAX_CHILDREN = 100  # 노션이 한 번에 받는 블록 수

_ID_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}(?![0-9a-f])")


def extract_notion_id(link: str) -> str:
    """노션 링크나 ID에서 32자리 ID를 꺼낸다. 링크 뒤 ?v= 보기 ID는 무시한다."""
    ids = _ID_RE.findall(link.strip().split("?")[0].split("#")[0].lower())
    if not ids:
        raise NotionError("노션 링크에서 ID를 찾지 못함")
    return ids[-1].replace("-", "")


def _stage_name(job_props: dict, page: dict) -> str:
    """지원 단계 열의 옵션 이름. 열이 없거나 비어 있으면 빈 문자열."""
    if "stage" not in job_props:
        return ""
    prop = page.get("properties", {}).get(job_props["stage"][0]) or {}
    return (prop.get(prop.get("type")) or {}).get("name") or ""


class NotionStore:
    """노션 DB를 읽고 쓰는 저장소."""
    def __init__(self, settings: Settings, client: AsyncClient | None = None):
        """설정과 노션 클라이언트를 받아 저장소를 만든다."""
        self.s = settings
        self.client = client or AsyncClient(auth=settings.notion_token, timeout_ms=30_000)
        self._company_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()  # 쓰는 작업이 없으면 저절로 지워진다
        # 아래 값은 check_schema가 스키마를 읽어 채운다
        self.company_source_id = ""  # 기업 열이 relation일 때 그 relation이 가리키는 관심 기업 리스트 DB
        self.job_props: Found = {}
        self.company_props: Found = {}
        self.warnings: list[str] = []  # 정하지 못해 비워 두는 열

    # ------------------------------------------------------------ 점검
    async def check_schema(self) -> list[str]:
        """DB 스키마에서 값을 넣을 열을 정한다. 저장을 막는 문제 목록을 돌려준다(없으면 빈 목록).
        기업 열이 relation이면 그것이 가리키는 관심 기업 리스트 DB도 점검한다."""
        s = self.s
        if not s.notion_token:
            return ["NOTION_TOKEN이 설정되지 않음 (.env 확인)"]
        if not s.job_data_source_id:
            return ["JOB_DATA_SOURCE_ID가 설정되지 않음 (.env 확인)"]
        # .env에 DB 링크나 database ID를 적어도 쓸 수 있게 data source ID로 바꿔 둔다
        try:
            s.job_data_source_id = await self.resolve_data_source_id(s.job_data_source_id)
        except NotionError as e:
            return [f"채용 지원 관리 DB: {e}"]
        except Exception as e:
            return [f"채용 지원 관리 DB 접근 실패 ({describe_error(e)})"]
        name = "채용 지원 관리 DB"
        jobs, problems, warnings = await self._check_source(s.job_data_source_id, JOB_ROLES, name)
        company_id, companies = "", {}
        company = jobs.get("company")
        if company and company[1]["type"] == "relation":
            company_id = (company[1].get("relation") or {}).get("data_source_id", "")
            if not company_id:
                problems.append(f"{name}: '{company[0]}' relation이 가리키는 관심 기업 리스트 DB를 찾지 못함")
            else:
                companies, more, more_warnings = await self._check_source(company_id, COMPANY_ROLES, "관심 기업 리스트 DB")
                problems += more
                warnings += more_warnings
        if problems:
            return problems
        # 점검 중에도 저장 작업이 이 값을 쓰므로 다 정한 뒤 한 번에 바꾼다
        self.job_props, self.company_props, self.company_source_id, self.warnings = jobs, companies, company_id, warnings
        return []

    async def _check_source(self, ds_id: str, roles: dict[str, Role], name: str) -> tuple[Found, list[str], list[str]]:
        """data source 하나의 스키마를 읽어 열을 정한다. (찾은 열, 문제, 경고)"""
        try:
            ds = await self.client.data_sources.retrieve(data_source_id=ds_id)
        except Exception as e:
            return {}, [f"{name} 접근 실패 ({describe_error(e)})"], []
        found, problems, warnings = resolve_props(ds.get("properties", {}), roles)
        return found, [f"{name}: {p}" for p in problems], [f"{name}: {w}" for w in warnings]

    async def resolve_data_source_id(self, link: str) -> str:
        """링크가 data source면 그 ID, database면 그 안의 유일한 data source ID를 돌려준다."""
        nid = extract_notion_id(link)
        try:
            await self.client.data_sources.retrieve(data_source_id=nid)
            return nid
        except HTTPResponseError as e:
            if e.status not in (400, 404):  # 토큰·권한·서버 오류는 database로 다시 물어도 같다
                raise
        db = await self.client.databases.retrieve(database_id=nid)
        sources = db.get("data_sources") or []
        if not sources:
            raise NotionError("database에 data source가 없음")
        if len(sources) > 1:
            raise NotionError("data source가 여러 개라 고를 수 없음, data source ID를 직접 입력")
        return sources[0]["id"]

    async def _retry_on_schema_change(self, call):
        """연결한 뒤 노션에서 열을 바꿔 요청이 거부되면 스키마를 다시 읽고 한 번만 다시 보낸다.
        다시 읽은 스키마에 문제가 있으면(필수 열 없음) 보내지 않고 그 문제로 실패한다."""
        try:
            return await call()
        except Exception as e:
            if not is_schema_error(e):
                raise
            log.warning("노션이 요청을 거부해 스키마를 다시 읽음: %s", e)
        if problems := await self.check_schema():
            raise NotionError(" / ".join(problems))
        return await call()

    # ------------------------------------------------------------ 공고
    async def find_by_url(self, target: NormalizedURL) -> dict | None:
        """같은 공고 URL이 이미 있는지. 예전에 다른 형식(추적 파라미터 포함 등)으로 저장한 URL도 함께 찾는다."""
        return await self._retry_on_schema_change(lambda: self._find_by_url(target))

    def is_ended(self, page: dict) -> bool:
        """지원 단계 열의 값이 종료인지."""
        return "종료" in _stage_name(self.job_props, page)

    async def _find_by_url(self, target: NormalizedURL) -> dict | None:
        """같은 공고 URL 페이지를 조회한다(find_by_url의 본체)."""
        prop, info = self.job_props["url"]
        kind = info["type"]  # url과 rich_text 필터는 같은 조건(equals, ends_with, contains)을 받는다
        conditions = [{"property": prop, kind: {"equals": target.url}}]
        conditions += [{"property": prop, kind: {op: value}} for op, value in target.match]
        filt = {"or": conditions} if len(conditions) > 1 else conditions[0]
        res = await self.client.data_sources.query(
            data_source_id=self.s.job_data_source_id,
            filter=filt,
            sorts=[{"timestamp": "created_time", "direction": "descending"}],
            page_size=5,
        )
        results = res.get("results", [])
        # 종료가 아닌 항목이 있으면 그것을 고른다(종료 항목만 있을 때 갱신 대상이 된다)
        return next((r for r in results if not self.is_ended(r)), results[0] if results else None)

    async def stored_urls(self) -> dict[str, tuple[str | None, str]]:
        """DB에 있는 공고의 정규화 URL → (공고명, 노션 링크). 종료 항목은 갱신 대상이라 뺀다."""
        return await self._retry_on_schema_change(self._stored_urls)

    async def _stored_urls(self) -> dict[str, tuple[str | None, str]]:
        """DB 전체를 한 번 읽는다(stored_urls의 본체)."""
        out: dict[str, tuple[str | None, str]] = {}
        async for page, url in self._active_pages():
            try:
                url = normalize(url).url
            except UnsupportedURL:
                pass
            out[url] = (page_title(page), page_url(page))
        return out

    async def active_postings(self) -> list[tuple[str, str, str | None, str]]:
        """마감을 확인할 페이지(종료·불합격이 아니고 공고 URL이 있음)의 (페이지 ID, 저장된 URL, 공고명, 노션 링크). 쓰지 않는다."""
        return await self._retry_on_schema_change(self._active_postings)

    async def _active_postings(self) -> list[tuple[str, str, str | None, str]]:
        """DB 전체를 한 번 읽는다(active_postings의 본체)."""
        return [(page["id"], url, page_title(page), page_url(page)) async for page, url in self._active_pages()
                if "불합격" not in _stage_name(self.job_props, page)]

    async def _active_pages(self) -> AsyncIterator[tuple[dict, str]]:
        """DB 전체를 읽으며 종료가 아니고 공고 URL이 있는 (페이지, 저장된 URL)을 차례로 준다."""
        name, info = self.job_props["url"]
        pages = async_iterate_paginated_api(
            self.client.data_sources.query, data_source_id=self.s.job_data_source_id, page_size=100)
        async for page in pages:
            value = page.get("properties", {}).get(name, {}).get(info["type"])
            url = value if isinstance(value, str) else "".join(t.get("plain_text", "") for t in value or [])
            if url and not self.is_ended(page):
                yield page, url

    async def find_by_title(self, p: Posting, company_page_id: str | None) -> dict | None:
        """같은 기업의 공고 중 정규화한 공고명이 같은 첫 페이지. 다른 사이트·다른 URL로 올라온 같은 공고를 찾는다."""
        return await self._retry_on_schema_change(lambda: self._find_by_title(p, company_page_id))

    async def _find_by_title(self, p: Posting, company_page_id: str | None) -> dict | None:
        """같은 기업 공고 중 정규화한 공고명이 같은 페이지를 찾는다(find_by_title의 본체)."""
        # shortcut: 같은 기업 공고를 전부 읽는다. 기업당 수백 건이 되면 정규화 제목 속성을 두고 equals로 검색한다.
        col, info = self.job_props["company"]
        kind = info["type"]
        if kind == "relation":
            if not company_page_id:
                return None
            filt = {"property": col, "relation": {"contains": company_page_id}}
        else:
            if not p.company:
                return None
            filt = {"property": col, kind: {"equals": p.company}}
        want = normalize_title(p.title, p.company)
        if not want:  # "[채용공고]"처럼 비교할 글자가 없으면 아무 공고와도 같다고 보지 않는다
            return None
        title_col = self.job_props["title"][0]
        pages = async_iterate_paginated_api(
            self.client.data_sources.query, data_source_id=self.s.job_data_source_id, filter=filt, page_size=100)
        ended = None
        async for page in pages:
            parts = page.get("properties", {}).get(title_col, {}).get("title", [])
            if normalize_title("".join(t.get("plain_text", "") for t in parts), p.company) == want:
                if not self.is_ended(page):
                    return page
                ended = ended or page
        return ended

    async def create_posting(self, p: Posting, company_page_id: str | None) -> dict:
        """공고 페이지를 만든다."""
        return await self._retry_on_schema_change(lambda: self._create_posting(p, company_page_id))

    def _properties(self, p: Posting, company_page_id: str | None) -> dict:
        """스키마에 맞는 속성 값. 값이 없는 열은 넣지 않는다."""
        found = self.job_props
        types = {role: info["type"] for role, (_, info) in found.items()}
        deadline = p.deadline.isoformat() if p.deadline else None
        values = {
            "title": p.title,
            "company": company_page_id if types.get("company") == "relation" else p.company,
            "url": p.url,
            "deadline": deadline or (p.deadline_raw if types.get("deadline") == "rich_text" else None),
            "career": p.career_select,
            "role": p.job_label,
            "fit": p.fit,
            "stage": pick_option(found["stage"][1], STAGE_DEFAULT) if "stage" in found else None,
        }
        props = {found[role][0]: prop_value(types[role], v) for role, v in values.items() if v and role in found}
        regions = location_regions(workplace(p))
        if regions and "location" in found:
            name, info = found["location"]
            if info["type"] == "multi_select":
                props[name] = {"multi_select": [{"name": region} for region in regions]}
            else:
                props[name] = prop_value(info["type"], " ".join(regions))
        return props

    async def _create_posting(self, p: Posting, company_page_id: str | None) -> dict:
        """스키마에 맞는 속성과 본문 앞부분(MAX_CHILDREN개)으로 공고 페이지를 만든다(create_posting의 본체)."""
        return await self.client.pages.create(
            parent={"type": "data_source_id", "data_source_id": self.s.job_data_source_id},
            properties=self._properties(p, company_page_id),
            children=build_children(p)[:MAX_CHILDREN],
        )

    async def append_rest(self, page_id: str, p: Posting) -> bool:
        """create_posting이 한 번에 보내지 못한 본문 뒷부분을 붙인다. 붙이지 못하면 False다."""
        try:
            await self._append(page_id, build_children(p)[MAX_CHILDREN:])
        except Exception as e:  # 페이지는 이미 있다. 실패로 올리면 다시 만들어 중복이 된다
            log.warning("본문 뒷부분을 붙이지 못함 %s: %s", page_id, e)
            return False
        return True

    async def _append(self, page_id: str, children: list[dict]) -> None:
        for i in range(0, len(children), MAX_CHILDREN):
            await self.client.blocks.children.append(block_id=page_id, children=children[i:i + MAX_CHILDREN])

    async def update_posting(self, page_id: str, p: Posting, company_page_id: str | None) -> str | None:
        """종료 항목을 새 공고로 갱신한다. 갱신하지 않았으면 그 이유를 돌려준다."""
        return await self._retry_on_schema_change(lambda: self._update_posting(page_id, p, company_page_id))

    async def _update_posting(self, page_id: str, p: Posting, company_page_id: str | None) -> str | None:
        """본문을 바꾼 뒤 속성을 고친다(update_posting의 본체)."""
        old = [b async for b in async_iterate_paginated_api(self.client.blocks.children.list, block_id=page_id)]
        if await self._has_subpage(old):
            return "하위 페이지·데이터베이스가 있음"
        # 새 본문을 붙인 뒤 옛 블록을 지워, 중간에 끊겨도 내용이 사라지지 않게 한다. 지원 단계는 마지막에 되돌린다
        await self._append(page_id, build_children(p))
        for block in old:
            await self.client.blocks.delete(block_id=block["id"])
        props = self._properties(p, company_page_id)
        # 새 값이 없으면 옛 값을 비운다. 직무·직무적합성은 설정이 있을 때만 손댄다
        clear = ["career", "location"]
        clear += ["role"] if p.job_label is not None else []
        clear += ["fit"] if p.fit_note is not None else []
        if "deadline" in self.job_props and not p.deadline:  # 상시채용이면 비운다
            props.pop(self.job_props["deadline"][0], None)
            clear.append("deadline")
        for role in clear:
            if role in self.job_props:
                name, info = self.job_props[role]
                empty = [] if info["type"] in ("rich_text", "multi_select") else None
                props.setdefault(name, {info["type"]: empty})
        await self.client.pages.update(page_id=page_id, properties=props)
        return None

    async def _has_subpage(self, blocks: list[dict]) -> bool:
        """블록 안(토글·단 포함)에 하위 페이지·데이터베이스가 있는지."""
        for block in blocks:
            if block["type"] in ("child_page", "child_database"):
                return True
            if block.get("has_children"):
                inner = [b async for b in async_iterate_paginated_api(self.client.blocks.children.list, block_id=block["id"])]
                if await self._has_subpage(inner):
                    return True
        return False

    async def read_deadline(self, page_id: str) -> tuple[str, str | None] | None:
        """저장한 공고 페이지의 (마감일 열 이름, 지금 값). 마감일 열을 정하지 못했으면 None. 쓰지 않는다."""
        if "deadline" not in self.job_props:
            return None
        name, info = self.job_props["deadline"]
        prop = (await self.client.pages.retrieve(page_id=page_id)).get("properties", {}).get(name) or {}
        if info["type"] == "date":
            return name, ((prop.get("date") or {}).get("start") or "")[:10] or None
        return name, "".join(t.get("plain_text", "") for t in prop.get("rich_text") or []) or None

    async def update_deadline(self, page_id: str, deadline: str) -> None:
        """마감일 열 하나만 고친다. 지원 단계 등 다른 열은 보내지 않아 그대로 남는다."""
        if "deadline" not in self.job_props:
            raise NotionError("마감일 열을 정하지 못함")
        name, info = self.job_props["deadline"]
        await self.client.pages.update(page_id=page_id, properties={name: prop_value(info["type"], deadline)})

    async def end_posting(self, page_id: str, deadline: str | None) -> None:
        """지원 단계를 종료 옵션으로 바꾼다. deadline이 있으면 마감일 열도 같은 요청에서 고친다."""
        name, info = self.job_props.get("stage") or (None, None)
        options = info[info["type"]].get("options", []) if info else []
        ended = next((o["name"] for o in options if "종료" in o["name"]), None)
        if not ended:
            raise NotionError("지원 단계 열에서 '종료' 옵션을 찾지 못함")
        props = {name: prop_value(info["type"], ended)}
        if deadline:
            column, column_info = self.job_props["deadline"]
            props[column] = prop_value(column_info["type"], deadline)
        await self.client.pages.update(page_id=page_id, properties=props)

    async def trash_posting(self, page_id: str) -> None:
        """공고 페이지를 노션 휴지통으로 보낸다(30일 안에 복구 가능)."""
        await self.client.pages.update(page_id=page_id, in_trash=True)

    # ------------------------------------------------------------ 기업
    async def find_or_create_company(self, name: str) -> str | None:
        """관심 기업 리스트 DB의 기업 페이지 ID. 기업 열이 relation이 아니면(기업명을 글자로 넣음) None."""
        if not self.company_source_id:
            return None
        key = normalize_company(name)
        if not key:
            raise NotionError("기업명이 비어 있음")
        lock = self._company_locks.setdefault(key, asyncio.Lock())
        async with lock:
            return await self._retry_on_schema_change(lambda: self._find_or_create_company(name, key))

    async def find_company(self, name: str) -> str | None:
        """기업 페이지 ID를 읽기만 한다(없어도 만들지 않는다). 기업 열이 relation이 아니거나 이름이 비면 None."""
        key = normalize_company(name)
        if not self.company_source_id or not key:
            return None
        return await self._retry_on_schema_change(lambda: self._find_company_if_linked(key))

    async def _find_company_if_linked(self, key: str) -> str | None:
        """기업 DB에서 기업명이 같은 페이지 ID를 찾는다(find_company의 본체). 기업 열이 relation이 아니면 None."""
        if not self.company_source_id:  # 다시 읽은 스키마에서 기업 열이 relation이 아니게 됐을 수 있다
            return None
        return await self._find_company(key)

    async def _find_or_create_company(self, name: str, key: str) -> str | None:
        """기업 페이지를 찾고 없으면 만든다(find_or_create_company의 본체)."""
        if not self.company_source_id:  # 다시 읽은 스키마에서 기업 열이 relation이 아니게 됐을 수 있다
            return None
        found = await self._find_company(key)
        if found:
            return found
        props = {self.company_props["title"][0]: prop_value("title", name)}
        status = self.company_props.get("status")
        if status and (option := pick_option(status[1], COMPANY_STATUS_DEFAULT)):
            props[status[0]] = prop_value(status[1]["type"], option)
        page = await self.client.pages.create(
            parent={"type": "data_source_id", "data_source_id": self.company_source_id},
            properties=props,
        )
        return page["id"]

    async def _find_company(self, key: str) -> str | None:
        """기업 DB 전체에서 정규화한 기업명이 같은 페이지 ID를 찾는다."""
        # 제목 contains 검색은 띄어쓰기 차이("SK 텔레콤"/"SK텔레콤")를 놓치므로 기업 DB 전체를 받아 정규화해 비교한다.
        # shortcut: 저장할 때마다 기업 DB 전체를 읽는다. 기업이 수천 개로 늘면 정규화 키 속성을 두고 equals로 검색한다.
        pages = async_iterate_paginated_api(
            self.client.data_sources.query,
            data_source_id=self.company_source_id,
            sorts=[{"timestamp": "created_time", "direction": "ascending"}],
            page_size=100,
        )
        async for page in pages:
            title_prop = page.get("properties", {}).get(self.company_props["title"][0], {})
            title = "".join(t.get("plain_text", "") for t in title_prop.get("title", []))
            if normalize_company(title) == key:
                return page["id"]
        return None

    async def aclose(self) -> None:
        """노션 클라이언트를 닫는다."""
        await self.client.aclose()
