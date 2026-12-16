"""단어 찾기와 동의어, 검색어 일치 선별."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.collection.collect_config import CollectConfig
from app.collection.filters import evaluate
from app.collection.words import find, matches_keyword
from app.models import Posting

SYN = CollectConfig().synonym_groups


def check(keyword, title, **kw):
    """검색어로 찾은 공고의 제외 사유. 다른 조건은 끈다."""
    cfg = CollectConfig(title_exclude_words=[], body_signal_words=[], **kw)
    p = Posting(source="s", url="u", title=title, raw_title=title, company="A", location="서울")
    return evaluate(p, date(2026, 11, 8), cfg, (keyword,))


@pytest.mark.parametrize("keyword,title", [
    ("데이터 엔지니어", "Data Engineer (Junior)"),
    ("데이터 엔지니어", "데이터엔지니어 채용"),
    ("백엔드", "Back-End 개발자"),
    ("백엔드 개발", "Server 개발자"),
])
def test_keyword_passes(keyword, title):
    assert check(keyword, title) is None


def test_keyword_mismatch():
    assert check("데이터 엔지니어", "데이터 복구 엔지니어") == "검색어 불일치: 데이터 엔지니어"
    assert check("데이터 엔지니어", "데이터 복구 엔지니어", keyword_match=False) is None


def test_keyword_in_requirements_only_not_preferred():
    cfg = CollectConfig(title_exclude_words=[], body_signal_words=[])
    make = lambda section: Posting(source="s", url="u", title="t", raw_title="개발자", company="A", location="서울",
                                   sections={section: ["Python 경험"]})
    assert evaluate(make("자격 요건"), date(2026, 11, 8), cfg, ("python",)) is None
    assert evaluate(make("우대 사항"), date(2026, 11, 8), cfg, ("python",)) == "검색어 불일치: python"


def test_any_keyword_is_enough():
    p = Posting(source="s", url="u", title="t", raw_title="백엔드 개발자", company="A", location="서울")
    cfg = CollectConfig(title_exclude_words=[], body_signal_words=[])
    assert evaluate(p, date(2026, 11, 8), cfg, ("디자이너", "백엔드")) is None


def test_short_abbreviation_needs_boundary():
    groups = [["ml", "머신러닝"]]
    assert not find("HTML 퍼블리셔", ("머신러닝",), groups)
    assert find("ML로 추천", ("머신러닝",), groups)
    assert not find("dev idea", ("de",), [])


def test_separators_and_neighbour_words():
    for text in ("data-engineer", "Data Engineer", "dataengineer", "Data Engineers"):
        assert find(text, ("data engineer",), []), text
    assert not find("data engineering", ("data engineer",), [])
    assert not find("서비스 운영 업무", ("영업",), [])
    assert not find("JavaScript", ("java",), [])


def test_no_synonym_group_no_match():
    assert not find("Postgres 경험", ("postgresql",), SYN)
    assert find("Postgres 경험", ("postgresql",), [["postgresql", "postgres"]])
    assert matches_keyword("파이썬으로 개발", "python", SYN)


def test_synonym_in_two_groups_rejected():
    with pytest.raises(ValidationError, match="두 묶음"):
        CollectConfig(synonyms=["백엔드, backend", "server, back-end"])
    assert CollectConfig(synonyms=[" A , b ", ""]).synonyms == ["a, b"]
