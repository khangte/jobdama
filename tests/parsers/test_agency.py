"""서치펌·파견 공고 표시와 근무지."""

import pytest

from app.collection.urls import normalize
from app.models import Posting
from app.notion.blocks import location_regions
from app.notion.pages import normalize_title
from app.parsers.agency import mark_agency
from app.parsers.dispatch import parse_pages
from tests.helpers import load


def test_incruit_search_firm():
    url = "https://job.incruit.com/jobdb_info/jobpost.asp?job=2612060000108"
    p = parse_pages(normalize(url), {"main": load("incruit_2612060000108.html"),
                                     "body": load("incruit_2612060000108_body.html")})
    assert p.title.startswith("[파견/대행] [") and "스카우트파트너스" in p.title
    assert location_regions(p.location) == ["경기", "김포시"]


def posting(company, raw_title, **kw):
    return Posting(source="s", url="u", title=f"[{company}] {raw_title}", raw_title=raw_title, company=company,
                   location="서울 강남구", **kw)


@pytest.mark.parametrize("p,html,agency", [
    (posting("(주)코리아인 HR", "[외국계 반도체사] 개발자"), "", True),
    (posting("한빛서치", "개발자", sections={"주요 업무": ["고객사 채용"]}), "", True),
    (posting("한빛파트너스", "백엔드 개발자"), "", False),
    (posting("갤럽리서치", "[대기업] 조사원"), "", False),
    (posting("가나", "개발자", employment_type="파견직"), "", True),
    (posting("가나", "개발자"), "<dl><dt>업종</dt><dd>헤드헌팅업</dd></dl>", True),
])
def test_agency_rules(p, html, agency):
    assert mark_agency(p, html).title.startswith("[파견/대행] ") is agency


def test_prefix_does_not_split_duplicates():
    assert normalize_title("[파견/대행] [(주)코리아인] 공고명", "(주)코리아인") == normalize_title("[(주)코리아인] 공고명", "(주)코리아인")
