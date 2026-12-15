"""자동 담기 선별 규칙 검증 (네트워크 없음)."""

from datetime import date

import pytest

from app.collection.collect_config import CollectConfig
from app.collection.filters import career_range, evaluate as _evaluate
from app.collection.filters import screen as _screen
from app.models import Posting

TODAY = date(2026, 11, 8)
CFG = CollectConfig()


def evaluate(p, today, cfg=CFG):
    """기본 설정으로 판정하는 단축 함수."""
    return _evaluate(p, today, cfg)


def screen(p, today, cfg=CFG):
    """기본 설정으로 선별하는 단축 함수."""
    return _screen(p, today, cfg)


def make(**kw) -> Posting:
    """기본값을 통과하는 공고를 만들고 kw로 덮어쓴다."""
    base = {"source": "saramin", "url": "u", "title": "[A] Python 백엔드", "raw_title": "Python 백엔드", "company": "A",
            "location": "서울 강남구", "career_select": "신입", "sections": {"주요 업무": ["Python API 개발"]}}
    return Posting(**{**base, **kw})


def test_passes_baseline(): assert evaluate(make(), TODAY) is None
def test_expired_by_date(): assert evaluate(make(deadline=date(2026, 11, 7)), TODAY) == "마감됨"
def test_expired_flag(): assert evaluate(make(expired=True), TODAY) == "마감됨"
def test_deadline_today_passes(): assert evaluate(make(deadline=TODAY), TODAY) is None
def test_location_missing(): assert evaluate(make(location=None), TODAY) == "근무지 확인 불가"
def test_location_outside(): assert evaluate(make(location="부산 해운대구"), TODAY) == "근무지 제외: 부산 해운대구"
def test_gyeonggi_passes(): assert evaluate(make(location="경기 성남시 분당구"), TODAY) is None
def test_location_district_only_passes(): assert evaluate(make(location="서초구 강남대로89길 30"), TODAY) is None
def test_location_multi_with_seoul_passes(): assert evaluate(make(location="서울 강남구, 부산 해운대구"), TODAY) is None
def test_three_years_excluded(): assert evaluate(make(career_raw="경력 3년 이상"), TODAY) == "경력 범위 밖: 3년 이상"


def test_career_only_passes_and_stays_empty():
    p, reason = screen(make(career_select=None), TODAY)
    assert reason is None and p.career_select is None


def test_body_requirement_stricter():
    p, reason = screen(make(sections={"주요 업무": ["Python"], "자격 요건": ["백엔드 개발 경력 2년 이상"]}), TODAY)
    assert reason is None and p.career_select == "2년 이상"


def test_body_requirement_three_years():
    _, reason = screen(make(sections={"주요 업무": ["Python"], "자격 요건": ["경력 3년 이상"]}), TODAY)
    assert reason == "경력 범위 밖: 3년 이상"


def test_body_requirement_range_and_arrow_forms():
    for line in ("경력 3~5년", "5년차 이상", "5년↑", "경력 3년~5년", "3년 - 5년", "3년차~5년차"):
        p, _ = screen(make(sections={"주요 업무": ["Python"], "자격 요건": [line]}), TODAY)
        assert p.career_select == "3년 이상", line


def test_body_requirement_ignores_non_years():
    for line in ("3-4명 팀 경험", "2020-2024년 프로젝트", "2020년-2024년 프로젝트"):
        p, _ = screen(make(sections={"주요 업무": ["Python"], "자격 요건": [line]}), TODAY)
        assert p.career_select == "신입", line


def test_preference_line_in_requirements_ignored():
    p, reason = screen(make(sections={"주요 업무": ["Python"], "자격 요건": ["Docker 3년 이상 사용 경험 우대"]}), TODAY)
    assert reason is None and p.career_select == "신입"


def test_preferred_section_ignored():
    _, reason = screen(make(sections={"주요 업무": ["Python"], "우대 사항": ["5년 이상"]}), TODAY)
    assert reason is None


def test_title_word(): assert evaluate(make(raw_title="시니어 Python 개발자"), TODAY) == "공고명 제외 단어: 시니어"
def test_title_word_case_insensitive(): assert evaluate(make(raw_title="Senior Backend"), TODAY) == "공고명 제외 단어: senior"


def test_title_word_not_inside_other_word():
    for raw in ("Linux 서버 개발자", "Data Analytics Engineer, Logistics 백엔드 개발자", "Build 엔지니어", "Kiosk 서버 개발",
                "데이터 인사이트 플랫폼 개발자", "스마트그리드 백엔드 개발자"):
        assert evaluate(make(raw_title=raw), TODAY) is None, raw


def test_title_word_ignores_company_name():
    assert evaluate(make(title="[유진로봇] Python 개발자", raw_title="Python 개발자"), TODAY) is None


def test_title_word_still_excluded():
    for raw, word in (("UX 디자이너", "ux"), ("QA 엔지니어", "qa"), ("Tech Lead", "lead"), ("Team Leader", "leader"), ("인사담당 Python", "인사담당")):
        assert evaluate(make(raw_title=raw), TODAY) == f"공고명 제외 단어: {word}", raw


def test_no_body_signal():
    assert evaluate(make(title="[A] 백엔드", sections={"주요 업무": ["Java Spring"]}), TODAY) == "본문에 필수 신호 단어 없음"


def test_unrelated_titles_excluded_when_body_missing():
    """본문이 없는 야스 공고 두 건은 직무를 확인할 수 없어 제외한다."""
    for team in (1, 2):
        raw_title = f"증착개발{team}팀 신입사원 채용"
        posting = make(title=f"[(주)야스] {raw_title}", raw_title=raw_title, sections={})
        assert evaluate(posting, TODAY) == "직무 확인 불가: 본문 미확인 및 공고명에 필수 신호 없음"


def test_title_signal_passes_when_body_missing():
    """본문이 없어도 공고명에 설정된 신호가 있으면 통과한다."""
    assert evaluate(make(raw_title="데이터 엔지니어 신입 채용", sections={}), TODAY) is None


def test_no_title_signal_required_when_body_signal_filter_disabled():
    """필수 신호를 비운 설정은 본문이 없어도 신호 검사를 건너뛴다."""
    assert evaluate(make(raw_title="백엔드 개발자", sections={}), TODAY, cfg(body_signal_words=[])) is None


def test_pipeline_signal():
    assert evaluate(make(title="[A] 데이터 엔지니어", sections={"주요 업무": ["데이터 파이프라인 구축"]}), TODAY) is None


def test_signal_word_boundary():
    assert evaluate(make(title="[A] 백엔드", sections={"주요 업무": ["settlement 시스템"]}), TODAY) is not None


def test_signal_followed_by_korean_particle():
    assert evaluate(make(title="[A] 백엔드", sections={"주요 업무": ["Python으로 API 개발"]}), TODAY) is None


def test_order_deadline_first(): assert evaluate(make(expired=True, location=None, career_select="3년 이상"), TODAY) == "마감됨"


def cfg(**kw) -> CollectConfig:
    """기본값에 kw를 덮어쓴 설정."""
    return CollectConfig(**kw)


def test_region_choice_changes_rule():
    c = cfg(region="busan")
    assert evaluate(make(location="부산 해운대구"), TODAY, c) is None
    assert evaluate(make(location="해운대구 우동"), TODAY, c) is None
    assert evaluate(make(location="서울 강남구"), TODAY, c) == "근무지 제외: 서울 강남구"


def test_region_alias():
    c = cfg(region="chungnam")
    assert evaluate(make(location="충청남도 천안시"), TODAY, c) is None
    assert evaluate(make(location="충청북도 청주시"), TODAY, c) == "근무지 제외: 충청북도 청주시"


def test_career_reason_uses_setting():
    assert evaluate(make(career_raw="1년 이상"), TODAY, cfg(career_min=0, career_max=0)) == "경력 범위 밖: 1년 이상"
    assert evaluate(make(career_raw="2년 이상"), TODAY, cfg(career_min=0, career_max=1)) == "경력 범위 밖: 2년 이상"
    assert evaluate(make(career_raw="3년 이상"), TODAY, cfg(career_min=0, career_max=2)) == "경력 범위 밖: 3년 이상"


def test_employment_post_filter():
    c = cfg(employment="fulltime")
    assert evaluate(make(employment_type="계약직"), TODAY, c) == "고용형태 제외: 계약직"
    assert evaluate(make(employment_type="정규직(수습 3개월)"), TODAY, c) is None
    assert evaluate(make(employment_type=None), TODAY, c) is None


def test_any_skips_post_filters():
    c = cfg(region="any", career_min=None, career_max=None, employment="fulltime")
    p = make(location=None, career_raw="3년 이상", employment_type="정규직")
    assert evaluate(p, TODAY, c) is None
    assert evaluate(make(location=None, career_raw="3년 이상", employment_type="계약직"), TODAY, cfg(region="any", career_min=None, career_max=None)) is None


def test_title_words_custom(): assert evaluate(make(raw_title="C++ 개발자"), TODAY, cfg(title_exclude_words=["c++"])) == "공고명 제외 단어: c++"


def test_body_words_escaped():
    c = cfg(body_signal_words=["node.js"])
    assert evaluate(make(sections={"주요 업무": ["Node.js 서버"]}), TODAY, c) is None
    assert evaluate(make(sections={"주요 업무": ["nodexjs"]}), TODAY, c) == "본문에 필수 신호 단어 없음"


def test_body_words_ascii_boundary():
    c = cfg(body_signal_words=["python"])
    assert evaluate(make(title="[A] 백엔드", sections={"주요 업무": ["Python으로 개발"]}), TODAY, c) is None
    assert evaluate(make(title="[A] 백엔드", sections={"주요 업무": ["pythonic"]}), TODAY, c) is not None


def test_body_words_space_flexible():
    c = cfg(body_signal_words=["데이터 파이프라인"])
    assert evaluate(make(title="[A] 백엔드", sections={"주요 업무": ["데이터파이프라인 구축"]}), TODAY, c) is None


def test_body_words_empty_skips():
    assert evaluate(make(title="[A] 백엔드", sections={"주요 업무": ["Java"]}), TODAY, cfg(body_signal_words=[])) is None


@pytest.mark.parametrize("raw,rng", [("신입", (0, 0)), ("경력무관", (0, None)), (None, (0, None)),
                                     ("경력 3년 이상", (3, None)), ("3~5년", (3, 5)), ("신입/경력", (0, None)),
                                     ("신입·경력 1년↑", (0, None)), ("신입/경력(2년 이상)", (0, None))])
def test_career_range(raw, rng): assert career_range(make(career_raw=raw)) == rng


def test_body_years_raise_min():
    p = make(career_raw="신입/경력", sections={"자격 요건": ["Python 3년 이상 경험"]})
    assert career_range(p) == (3, None)


def test_newcomer_only_excluded_for_experienced():
    r = evaluate(make(career_raw="신입"), TODAY, cfg(career_min=3, career_max=7))
    assert r.startswith("경력 범위 밖")


def test_newcomer_or_experienced_passes_for_newcomer():
    assert evaluate(make(career_raw="신입·경력 1년↑"), TODAY, cfg(career_min=0, career_max=0)) is None


def test_senior_excluded_for_newcomer():
    assert evaluate(make(career_raw="5년 이상"), TODAY, cfg(career_min=0, career_max=0)).startswith("경력 범위 밖")


def test_unknown_career_passes(): assert evaluate(make(career_raw=None), TODAY, cfg(career_min=3, career_max=5)) is None


def test_region_words_city_match():
    assert evaluate(make(location="경기 광명시 일직동"), TODAY, cfg(region_words=["서울", "광명"])) is None


def test_region_words_province_only():
    assert evaluate(make(location="경기"), TODAY, cfg(region_words=["광명"])) == "세부 지역 확인 불가"


def test_region_words_other_city():
    assert evaluate(make(location="경기 성남시 분당구"), TODAY, cfg(region_words=["광명"])) == "근무지 제외: 경기 성남시 분당구"


def test_region_words_empty_keeps_old_rule(): assert evaluate(make(location="경기"), TODAY, cfg(region_words=[])) is None


def test_career_reason_with_max(): assert evaluate(make(career_raw="경력 3~5년"), TODAY, cfg(career_min=0, career_max=2)) == "경력 범위 밖: 3~5년"


def test_anywhere_location_passes_region_checks():
    for loc in ("지역무관", "전국", "재택근무", "원격", "Remote"):
        assert evaluate(make(location=loc), TODAY, cfg(region_words=["서울"])) is None
        assert evaluate(make(location=loc), TODAY, cfg(region="seoul")) is None


@pytest.mark.parametrize("loc,want", [
    ("서울 강남구 (재택 가능)", None),
    ("부산 해운대구 (재택 병행)", "근무지 제외: 부산 해운대구 (재택 병행)"),
    ("재택근무", None),
    ("지역무관", None),
])
def test_anywhere_keyword_with_province(loc, want):
    assert _evaluate(make(location=loc), TODAY, CollectConfig(region="seoul")) == want
