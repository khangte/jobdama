"""피플앤잡 공고 파서.

확인한 구조 (2026-12 기준, tests/fixtures 참고): 서버 렌더링 HTML. a.jd-v2-company-name, h2.jd-v2-title, .jd-v2-action-bar-info(근무지, 직종, 기간), .jd-v2-section(Tasks, Requirements ...), .jd-v2-info-row(커리어 수준, 경력여부, 고용형태)
"""

from __future__ import annotations

import re
from dataclasses import replace

from selectolax.lexbor import LexborHTMLParser

from app.models import Posting
from app.collection.urls import NormalizedURL
from app.parsers.common import classify_career, clean, format_title, parse_deadline
from app.parsers.generic import parse_generic
from app.parsers.html import node_lines
from app.parsers.sections import itemize, merge_sections

# 소제목(영문) → 본문 구간
_SECTION_TITLES = {"Tasks": "주요 업무", "Requirements": "자격 요건", "Preferred": "우대 사항"}


def parse_peoplenjob(html: str, target: NormalizedURL) -> Posting:
    p = parse_generic(html, target, page_sections=False)
    tree = LexborHTMLParser(html)
    h2 = tree.css_first("h2.jd-v2-title")
    if h2 is None:
        return p
    raw_title = clean(h2.text(separator=" "))
    comp = tree.css_first("a.jd-v2-company-name")
    company = clean(comp.text(separator=" ")) if comp is not None else None
    info = {clean(r.css_first(".jd-v2-info-label").text()): clean(r.css_first(".jd-v2-info-value").text(separator=" "))
            for r in tree.css(".jd-v2-info-row") if r.css_first(".jd-v2-info-label") and r.css_first(".jd-v2-info-value")}
    updates: dict = {}
    bar = [clean(s.text(separator=" ")) for s in tree.css(".jd-v2-action-bar-info > span") if "sep" not in (s.attributes.get("class") or "")]
    if bar:
        updates["location"] = bar[0]
        period = bar[-1]
        if "~" in period:
            updates.update(deadline_raw=period, deadline=parse_deadline(period))
    if re.search(r"신입", info.get("경력여부", "")):
        career = info["경력여부"]
    else:
        career = re.search(r"경력\s*\d+\s*년\s*(?:이상|이하|~\s*\d+\s*년)?", html)
        career = clean(career.group(0)) if career else info.get("경력여부")
    if career:
        updates.update(career_raw=career, career_select=classify_career(career))
    if info.get("고용형태"):
        updates["employment_type"] = info["고용형태"]
    if info.get("학력"):
        updates["education"] = info["학력"]
    sections = {}
    for sec in tree.css(".jd-v2-section"):
        t = sec.css_first(".jd-v2-section-title")
        key = _SECTION_TITLES.get(clean(t.text())) if t is not None else None
        content = sec.css_first(".jd-v2-content")
        if key and content is not None:
            sections[key] = itemize(node_lines(content))
    return replace(p, raw_title=raw_title, title=format_title(raw_title, company or p.company),
                   company=company or p.company, sections=merge_sections(sections) or p.sections, **updates)
