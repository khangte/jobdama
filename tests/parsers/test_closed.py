"""페이지 문구로 마감을 알아보는 규칙 (저장한 HTML 고정 파일)."""

import pytest

from app.collection.urls import normalize
from app.parsers.dispatch import parse_pages
from app.parsers.generic import closed_marker
from tests.helpers import load, rd

INCRUIT_URL = "https://job.incruit.com/jobdb_info/jobpost.asp?job="


def test_incruit_closed_while_deadline_says_always_open():
    p = parse_pages(normalize(INCRUIT_URL + "2610160004168"),
                    {"main": load("incruit_2610160004168.html"), "body": load("incruit_2610160004168_body.html")})
    assert p.expired and p.deadline is None


@pytest.mark.parametrize("url,name,expired", [
    ("https://jasoseol.com/recruit/107042", "jasoseol_107042_closed.html", True),
    ("https://jasoseol.com/recruit/107042", "jasoseol_107042.html", False),
    ("https://www.jobkorea.co.kr/Recruit/GI_Read/49874788", "jobkorea_49874788.html", False),
    ("https://www.catch.co.kr/NCS/RecruitInfoDetails/578555", "catch_578555.html", False),
    (INCRUIT_URL + "2610210000297", "incruit_2610210000297.html", False),
])
def test_fixture_expired(url, name, expired):
    assert parse_pages(normalize(url), {"main": rd(name)}).expired is expired


@pytest.mark.parametrize("lines,closed", [
    (["마감된 공고"], True), (["지원마감"], True), (["채용이 마감되었습니다."], True),
    (["본 채용정보는", "마감", "되었습니다."], True),
    (["모집 완료 시 조기 마감될 수 있습니다."], False), (["마감되었습니다."], False),
    (["접수기간 · 방법", "마감되었습니다."], False), (["마감일은 조기 마감될 수 있습니다"], False),
])
def test_closed_marker(lines, closed):
    assert closed_marker(lines) is closed
