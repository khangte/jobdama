"""파견·채용대행·헤드헌팅 회사가 올린 공고를 알아보고, 공고명 머리말과 실제 근무지를 반영한다."""

from __future__ import annotations

import re
from dataclasses import replace

from selectolax.lexbor import LexborHTMLParser

from app.models import Posting
from app.parsers.generic import LOCATION_LABELS, clean_location, content_lines
from app.parsers.html import dl_pairs, find_label, html_to_lines, label_in_lines

PREFIX = "[파견/대행] "
# 대행사일 수 있는 회사명. 이름만으로는 정하지 않고 남의 채용을 대신한다는 흔적이 함께 있어야 한다
_NAME_RE = re.compile(r"(?<!리)서치|써치|파트너스|헤드\s*헌팅|리크루팅|리쿠르팅|아데코|맨파워|(?<![A-Za-z])HR(?![A-Za-z])",
                      re.IGNORECASE)
# 남의 채용을 대신한다는 흔적: 본문의 고객사·의뢰 표현, 제목 머리말의 "[중견제조기업/…]" 같은 가린 회사 소개
_ON_BEHALF_RE = re.compile(
    r"고객사|의뢰\s*(?:사|기업)|헤드\s*헌|서치\s*펌|써치\s*펌|채용\s*대행|파견|"
    r"[\[(【][^\])】]*(?:기업|회사|업체|외국계|[가-힣A-Z]사(?=[\s/\])】]))")
# 사이트가 업종·고용 형태로 직접 표기한 경우
_MARKED_RE = re.compile(r"헤드\s*헌|서치\s*펌|써치\s*펌|파견|인력\s*공급|채용\s*대행")
_INDUSTRY_LABELS = ("업종", "산업", "산업(업종)")
_HEADHUNTER_BLOCK = "헤드헌터 정보"  # 인크루트가 서치펌 공고에 붙이는 담당자 칸


def mark_agency(p: Posting, html: str, body_html: str | None = None) -> Posting:
    """대행 공고면 공고명에 머리말을 붙이고, 게시 회사 주소 대신 적힌 근무지를 쓴다."""
    tree = LexborHTMLParser(html)
    industry = find_label(dl_pairs(tree), *_INDUSTRY_LABELS)
    page_lines = content_lines(tree)
    body_lines = html_to_lines(body_html)
    industry = industry or label_in_lines(page_lines, *_INDUSTRY_LABELS)
    marked = _HEADHUNTER_BLOCK in page_lines or _MARKED_RE.search(f"{industry or ''} {p.employment_type or ''}")
    if not marked:
        if not _NAME_RE.search(p.company or ""):
            return p
        text = " ".join([p.raw_title, *body_lines, *(x for lines in p.sections.values() for x in lines)])
        if not _ON_BEHALF_RE.search(text):
            return p
    written = label_in_lines(page_lines, *LOCATION_LABELS) or label_in_lines(body_lines, *LOCATION_LABELS)
    location = clean_location(written.replace(">", " ")) if written else p.location
    return replace(p, title=PREFIX + p.title, location=location)
