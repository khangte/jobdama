"""값 변환(경력 분류, 마감일, 공고명 형식)."""

from datetime import date

import pytest

from app.parsers.common import classify_career, format_title, parse_deadline, parse_iso_deadline, split_label


@pytest.mark.parametrize("raw,expected", [
    ("신입·경력", "신입/경력"),
    ("신입~경력 5년", "신입/경력"),
    ("신입 또는 1년 이상", "신입/경력"),
    ("신입·경력 3~8년", "신입/경력"),
    ("신입", "신입"),
    ("신입(인턴)", "신입"),
    ("졸업예정자", "신입"),
    ("경력무관", "경력무관"),
    ("경력무관(신입포함)", "경력무관"),
    ("경력 1~5년", "1년 이상"),
    ("경력 1년↑", "1년 이상"),
    ("경력 2~7년", "2년 이상"),
    ("경력 3년 이상", "3년 이상"),
    ("경력 5년↑", "3년 이상"),
    ("", None),
    ("경력", None),
    ("경력 3년 이하", None),
    ("경력 1년 미만", None),
    ("경력 3년↓", None),
    ("경력 1~3년 이하", "1년 이상"),
    ("경력 2~5년 미만", "2년 이상"),
    ("경력 0~3년 이하", "신입/경력"),
    ("경력 5년 이하 (1년 이상)", "1년 이상"),
    ("경력 3년~", "3년 이상"),
    ("경력 2년", "2년 이상"),
])
def test_classify_career(raw, expected):
    assert classify_career(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("2026.11.28 23:59", date(2026, 11, 28)),
    ("2026-08-17", date(2026, 8, 17)),
    ("2026.12.10 ~ 12.24", date(2026, 12, 24)),
    ("2026.12.10(수) ~ 12.24(수)", date(2026, 12, 24)),
    ("2026.12.20 ~ 01.05", date(2027, 1, 5)),
    ("2026.12.01 ~ 2026.12.31", date(2026, 12, 31)),
    ("2026.12.10 10:00 ~ 12.24 18:00", date(2026, 12, 24)),
    ("채용시 마감", None),
    ("상시채용", None),
    ("2026.10.28 ~ 2999.12.31", None),
    ("2999.12.31", None),
    (None, None),
])
def test_parse_deadline(raw, expected):
    assert parse_deadline(raw) == expected


@pytest.mark.parametrize("raw,company,expected", [
    ("[디비투이] 신입,경력 (웹개발자,DBA/DBE) 채용", "(주)디비투이", "[(주)디비투이] 신입,경력 (웹개발자,DBA/DBE) 채용"),
    ("[캐시워크] 데이터엔지니어 모집", "넛지헬스케어(주)", "[넛지헬스케어(주)] [캐시워크] 데이터엔지니어 모집"),
    ("넥스블루 DataBase 엔지니어 신입 모집", "(주)넥스블루", "[(주)넥스블루] DataBase 엔지니어 신입 모집"),
    ("[신입] CGMS 알고리즘 개발 채용", "(주)아이센스", "[(주)아이센스] [신입] CGMS 알고리즘 개발 채용"),
    ("데이터 엔지니어", None, "데이터 엔지니어"),
    ("토스뱅크 Server Developer", "토스", "[토스] 토스뱅크 Server Developer"),
    ("카카오페이 백엔드 개발자", "카카오", "[카카오] 카카오페이 백엔드 개발자"),
    ("[(주)디비투이] 백엔드", "(주)디비투이", "[(주)디비투이] 백엔드"),
    ("(주)디비투이 백엔드", "디비투이", "[디비투이] 백엔드"),
    ("【(주)디비투이】 백엔드", "디비투이", "[디비투이] 백엔드"),
])
def test_format_title(raw, company, expected):
    assert format_title(raw, company) == expected


@pytest.mark.parametrize("raw,today,expected", [
    ("~11/30(일) 23:59", date(2026, 11, 3), date(2026, 11, 30)),
    ("1.15", date(2026, 11, 3), date(2027, 1, 15)),
    ("2026.12.01", date(2026, 11, 3), date(2026, 12, 1)),
    ("상시채용", date(2026, 11, 3), None),
    ("~ 12.31(목) 24시", date(2027, 1, 3), date(2026, 12, 31)),  # 연초에 본 지난 12월은 작년이다
    ("12.20 ~ 12.31", date(2027, 1, 3), date(2026, 12, 31)),
    ("10.30", date(2027, 1, 3), date(2027, 10, 30)),  # 300일 안쪽이면 올해
    ("2.29", date(2028, 12, 1), None),  # 다음 해에 없는 날짜
])
def test_deadline_without_year(raw, today, expected):
    assert parse_deadline(raw, today=today) == expected


@pytest.mark.parametrize("line,expected", [
    ("경력: 신입", ("경력", "신입")),
    ("경력：신입", ("경력", "신입")),  # 전각 콜론
    ("경력 : 3년 이상", ("경력", "3년 이상")),
    ("라벨 없는 줄", (None, "")),
])
def test_split_label(line, expected):
    assert split_label(line) == expected


def test_iso_far_future_deadline_is_open_ended():
    """JSON-LD validThrough 2999-12-31(상시채용 표시)은 마감일로 쓰지 않는다."""
    assert parse_iso_deadline("2999-12-31T23:59:59") is None
    assert parse_iso_deadline("2999-12-31") is None


@pytest.mark.parametrize("raw,expected", [
    ("26.12.31", date(2026, 12, 31)),
    ("~ 26.12.31(목)", date(2026, 12, 31)),
    ("'26.12.01 ~ '26.12.31", date(2026, 12, 31)),
    ("26/01/05 ~ 26/01/31", date(2026, 1, 31)),
    ("12.01.31", date(2012, 1, 31)),
    ("26. 12. 31. 18:00", date(2026, 12, 31)),
    ("26.12.01-26.12.31", date(2026, 12, 31)),
    ("26.12.10 ~ 12.24", date(2026, 12, 24)),
    ("2026.12.01 ~ 26.12.31", date(2026, 12, 31)),
    ("2026. 10. 12. 18:00", date(2026, 10, 12)),
    ("2026. 10. 12. 18시까지", date(2026, 10, 12)),
    ("26.02.30", None),
])
def test_parse_deadline_two_digit_year(raw, expected):
    assert parse_deadline(raw) == expected
    assert parse_deadline(raw, today=date(2026, 12, 28)) == expected


def test_time_after_month_day_is_not_year():
    assert parse_deadline("12.24. 18:00", today=date(2026, 12, 1)) == date(2026, 12, 24)
    assert parse_deadline("10. 12. 18:00", today=date(2026, 10, 1)) == date(2026, 10, 12)
