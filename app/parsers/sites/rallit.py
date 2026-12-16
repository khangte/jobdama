"""랠릿 공고 파서.

확인한 구조 (2026-12 기준, tests/fixtures 참고): __NEXT_DATA__ props.pageProps.position (title, companyName, jobLevel, addressMain, endedAt, responsibilities/basicQualifications/preferredQualifications HTML)
"""

from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser

from app.models import Posting
from app.collection.urls import NormalizedURL
from app.parsers.common import classify_career, clean, format_title, parse_iso_deadline
from app.parsers.generic import parse_generic
from app.parsers.html import html_to_lines, next_data
from app.parsers.sections import itemize, merge_sections

# 랠릿 직급 코드 → 화면 표기. 연차 범위는 사이트가 정하지 않으므로 신입·무관만 select로 분류한다.
_LEVEL = {"INTERN": "인턴", "NEW_COMER": "신입", "JUNIOR": "주니어", "MIDDLE": "미들", "SENIOR": "시니어",
          "LEAD": "리드", "IRRELEVANT": "경력무관"}


def parse_rallit(html: str, target: NormalizedURL) -> Posting:
    data = next_data(LexborHTMLParser(html)) or {}
    pos = ((data.get("props") or {}).get("pageProps") or {}).get("position") or {}
    if not pos.get("title"):
        return parse_generic(html, target)
    company = clean(pos.get("companyName")) or None
    raw_title = clean(pos["title"])
    levels = pos.get("jobLevels") or ([pos["jobLevel"]] if pos.get("jobLevel") else [])
    career_raw = ", ".join(_LEVEL.get(x, x) for x in levels) or None
    career_select = classify_career("신입" if "INTERN" in levels else career_raw) if career_raw else None
    ended = str(pos.get("endedAt") or "")
    always = ended.startswith("9999") or bool(pos.get("isAlwaysHiring"))
    sections = merge_sections({
        "주요 업무": itemize(html_to_lines(pos.get("responsibilities"))),
        "자격 요건": itemize(html_to_lines(pos.get("basicQualifications"))),
        "우대 사항": itemize(html_to_lines(pos.get("preferredQualifications"))),
        "기술 스택": itemize([x for x in pos.get("jobSkillKeywords") or [] if isinstance(x, str)]),
        "복지/기타": itemize(html_to_lines(pos.get("benefits"))),
    })
    location = clean(pos.get("addressMain")) or None
    return Posting(
        source=target.site.name, url=target.url, title=format_title(raw_title, company), raw_title=raw_title,
        company=company, career_raw=career_raw, career_select=career_select, location=location,
        deadline=None if always else parse_iso_deadline(ended), deadline_raw="상시채용" if always else ended or None,
        expired=(pos.get("status") or {}).get("code") not in (None, "HIRING"), sections=sections,
    )
