"""고용24 공고 파서.

확인한 구조 (2026-12 기준, tests/fixtures 참고): 서버 렌더링 HTML. strong.title(공고명), .corp_info(회사, 워크넷 연계 공고는 p가 아니라 div), table.box_table의 th/td(경력, 고용형태, 근무 예정지), 스크립트의 마감일 변수 date = 'YYYYMMDD'(99991231이면 상시).
  워크넷 연계 공고(infoTypeCd=VALIDATION)의 고용형태와 임금은 .emp_detail의 em.tit(항목명) + p(값)에 있다
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date

from selectolax.lexbor import LexborHTMLParser

from app.models import Posting
from app.collection.urls import NormalizedURL
from app.parsers.common import classify_career, clean, format_title
from app.parsers.generic import clean_location, parse_generic


_CONTRACT_RE = re.compile(r"기간의 정함이 (있는|없는) 근로계약")


def _summary_value(tree: LexborHTMLParser, label: str) -> str | None:
    """요약 영역의 '항목명, 값' 목록에서 label의 값을 찾는다."""
    for li in tree.css(".emp_detail li"):
        name, value = li.css_first("em.tit"), li.css_first("p")
        if name is not None and value is not None and clean(name.text()) == label:
            return clean(value.text(separator=" ")) or None
    return None


def parse_work24(html: str, target: NormalizedURL) -> Posting:
    p = parse_generic(html, target)
    tree = LexborHTMLParser(html)
    title_node = tree.css_first("strong.title")
    if title_node is None:  # 상세가 아닌 화면은 범용 결과를 그대로 둔다
        return p
    raw_title = clean(title_node.text(separator=" "))
    corp = tree.css_first(".corp_info strong")
    company = clean(corp.text(separator=" ")) if corp is not None else None
    cells: dict[str, str] = {}
    # th 다음 노드가 공백 텍스트일 수 있어 td를 찾을 때까지 넘어간다
    for th in tree.css("table.box_table th"):
        td = th.next
        while td is not None and td.tag != "td":
            td = td.next
        cells[clean(th.text())] = clean(td.text(separator=" ")) if td is not None else ""
    career = cells.get("경력") or None
    updates: dict = {}
    if career:
        updates.update(career_raw=career, career_select=classify_career(career))
    employment = cells.get("고용형태") or _summary_value(tree, "고용형태")
    if employment:
        updates["employment_type"] = _CONTRACT_RE.sub(
            lambda m: "정규직" if m.group(1) == "없는" else "계약직", employment)
    if cells.get("근무 예정지"):
        updates["location"] = clean_location(cells["근무 예정지"])  # 칸 안의 지도 버튼 글자를 뺀다
    if cells.get("학력"):
        updates["education"] = cells["학력"]
    if salary := cells.get("임금조건") or cells.get("임금") or _summary_value(tree, "임금"):
        updates["salary"] = salary
    m = re.search(r"var date\s*=\s*'(\d{8})'", html)
    if m:
        d = m.group(1)
        if d.startswith("9999"):
            updates.update(deadline=None, deadline_raw="상시채용")
        else:
            updates.update(deadline=date(int(d[:4]), int(d[4:6]), int(d[6:])), deadline_raw=d)
    company = company or p.company
    return replace(p, raw_title=raw_title, title=format_title(raw_title, company), company=company, **updates)
