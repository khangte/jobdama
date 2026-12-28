"""단어 찾기와 동의어, 검색어 일치 선별."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.collection.collect_config import CollectConfig
from app.collection.filters import evaluate, screen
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


def fit_posting(tasks, requirements, **kw):
    sections = {k: v for k, v in (("주요 업무", tasks), ("자격 요건", requirements)) if v}
    return Posting(source="s", url="u", title="t", raw_title="개발자", company="A", location="서울",
                   sections=sections, **kw)


def graded(p, **kw):
    cfg = CollectConfig(title_exclude_words=[], body_signal_words=[], career_max=None, **kw)
    out, reason = screen(p, date(2026, 11, 8), cfg)
    assert reason is None
    return out


SKILLS = ["python", "airflow", "kafka"]


@pytest.mark.parametrize("requirements,years,grade", [
    (["Python, Airflow, Kafka"], None, "최상"),
    (["Python, Airflow, Kafka"], "경력 1년 이상", "상"),
    (["Python, Airflow, Kafka"], "경력 3년 이상", "중"),
    (["Python, Airflow"], None, "상"),
    (["Python"], None, "중"),
    (["Java"], None, "하"),
])
def test_fit_grade(requirements, years, grade):
    p = graded(fit_posting(["개발"], requirements, career_raw=years), my_skills=SKILLS)
    assert p.fit == grade and p.fit_note.startswith(grade)


def test_fit_blank_without_both_sections_or_skills():
    assert graded(fit_posting(["Python"], []), my_skills=SKILLS).fit is None
    assert graded(fit_posting(["Python"], ["Python"])).fit is None


def test_fit_counts_synonyms_once_and_thresholds_configurable():
    p = fit_posting(["파이썬"], ["Python"])
    assert graded(p, my_skills=["python", "파이썬"]).fit_note == "중 - 일치 기술: python / 최소 경력 0년"
    assert graded(p, my_skills=["python"], fit_top_count=1, fit_high_count=1).fit == "최상"


def test_job_label_first_match_in_list_order():
    labels = ["데이터 엔지니어: etl, data engineer", "백엔드: python"]
    p = fit_posting(["Python ETL 개발"], [])
    assert graded(p, job_labels=labels).job_label == "데이터 엔지니어"
    assert graded(p, job_labels=["디자이너: figma"]).job_label == ""  # 설정은 있고 맞는 항목이 없음


def test_job_labels_format_checked():
    with pytest.raises(ValidationError, match="형식"):
        CollectConfig(job_labels=["etl, python"])


@pytest.mark.parametrize("word,text", [
    ("자바", "자바스크립트 개발자"), ("java", "자바 스크립트 개발자"), ("영업", "시스템 운영업무 개발자"),
    ("영업", "경영업무 시스템 개발"), ("영업", "영업이익 분석"), ("강의", "강의실 예약 플랫폼 개발"),
])
def test_short_korean_word_inside_other_word(word, text):
    assert not find(text, (word,), SYN)


@pytest.mark.parametrize("word,text", [
    ("java", "자바를 쓰는 개발자"), ("자바", "Java/자바 백엔드"), ("영업", "해외영업 담당"), ("영업", "기술영업"),
    ("영업", "영업을 지원"), ("영업", "영업 무경력 가능"), ("강의", "강의 실적 관리"), ("강의", "온라인 강의를 제작"),
])
def test_short_korean_word_still_matches(word, text):
    assert find(text, (word,), SYN)


def test_job_label_with_colon_in_words():
    cfg = CollectConfig(job_labels=["백엔드: go, 언어: 자바"])
    assert cfg.job_label_words == [("백엔드", ["go", "언어: 자바"])]
