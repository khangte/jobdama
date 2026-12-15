"""자동 담기 선별 규칙. 기준값은 CollectConfig(화면 /collect)에서 바꾼다."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from functools import lru_cache

from app.collection.collect_config import CHOICES, CollectConfig
from app.models import PROVINCE_NAMES, REGION_NAMES, Posting

_RANK = {None: 0, "신입": 0, "신입/경력": 0, "경력무관": 0, "1년 이상": 1, "2년 이상": 2, "3년 이상": 3}
_YEARS_RE = re.compile(r"(\d{1,2})\s*(?:년\s*(?:차\s*)?(?:이상|↑)|(?:년\s*(?:차\s*)?)?[~\-–]\s*\d{1,2}\s*년)")


def _body_years(posting: Posting) -> int:
    """`자격 요건` 본문(우대 줄 제외)에 적힌 연차 중 최댓값. 없으면 0."""
    return max(
        (int(m.group(1)) for line in posting.sections.get("자격 요건", []) if "우대" not in line for m in _YEARS_RE.finditer(line)),
        default=0,
    )


def with_body_career(posting: Posting) -> Posting:
    """`자격 요건` 본문(우대 줄 제외)의 연차가 더 높으면 경력 선택값을 올린 사본을 돌려준다."""
    n = _body_years(posting)
    if n <= _RANK.get(posting.career_select, 0):
        return posting
    return replace(posting, career_select=f"{min(n, 3)}년 이상")


_RANGE_RE = re.compile(r"(\d{1,2})\s*(?:년\s*)?[~\-–]\s*(\d{1,2})\s*년")
_MIN_RE = re.compile(r"(\d{1,2})\s*년\s*(?:차\s*)?(?:이상|↑)")


def career_range(posting: Posting) -> tuple[int, int | None]:
    """공고가 요구하는 연차 범위 (하한, 상한). 상한 None은 제한 없음. 표기가 없으면 (0, None)."""
    raw = posting.career_raw or ""
    lo, hi = 0, None
    if (m := _RANGE_RE.search(raw)):
        lo, hi = int(m.group(1)), int(m.group(2))
    elif (m := _MIN_RE.search(raw)):
        lo = int(m.group(1))
    elif raw.strip() == "신입":
        hi = 0
    if "신입" in raw or "졸업예정" in raw:
        lo = 0  # 신입 가능 표기는 경력 하한이 있어도 신입을 받는다(classify_career의 신입/경력과 같은 기준)
    body = _body_years(posting)
    return max(lo, body), hi


@lru_cache(maxsize=32)
def word_re(words: tuple[str, ...]) -> re.Pattern | None:
    """단어들을 한 정규식으로 묶는다(본문 신호·제목 제외 단어 공용). 단어가 없으면 None.

    영문·숫자만인 단어는 ASCII 경계로 본다(\\b는 "Python으로"처럼 한글 조사가 붙으면 경계로 보지 않는다).
    그 밖의 단어는 이스케이프하고 공백은 \\s*로 바꿔 띄어쓰기 차이를 허용한다.
    """
    parts = []
    for w in words:
        if re.fullmatch(r"[a-z0-9]+", w):
            parts.append(rf"(?<![a-z0-9]){w}(?![a-z0-9])")
        else:
            parts.append(r"\s*".join(re.escape(x) for x in w.split()))
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


ANYWHERE = re.compile(r"지역\s*무관|전국|재택|원격|remote", re.IGNORECASE)


def _has_name(location: str, names: tuple[str, ...]) -> bool:
    """시·도 이름이 주소에 단어 시작으로 들어 있는지 본다. "해운대구"의 "대구"처럼 한글 중간에 낀 건 세지 않는다."""
    return any(re.search(rf"(?<![가-힣]){re.escape(n)}", location) for n in names)


def evaluate(posting: Posting, today: date, cfg: CollectConfig) -> str | None:
    """제외 사유를 돌려준다. 통과하면 None. 순서: 마감 → 근무지 → 경력 → 고용형태 → 공고명 → 본문 신호."""
    if posting.expired or (posting.deadline and posting.deadline < today):
        return "마감됨"
    loc = posting.location
    if loc and ANYWHERE.search(loc) and not _has_name(loc, PROVINCE_NAMES):  # 시·도 없는 지역무관·재택 근무지는 어느 지역 조건에도 맞는다
        loc = None
        region_ok = True
    else:
        region_ok = False
    if cfg.region != "any" and not region_ok:
        if not loc:
            return "근무지 확인 불가"
        # 시·도 없이 구 이름만 있는 주소(서초구 …)는 통과시킨다
        if not _has_name(loc, REGION_NAMES[cfg.region]) and _has_name(loc, PROVINCE_NAMES):
            return f"근무지 제외: {loc}"
    if cfg.region_words and loc:
        if not any(re.search(rf"(?<![가-힣]){re.escape(w)}", loc) for w in cfg.region_words):
            # 시·도 이름을 지우고 한글이 남지 않으면 시·도만 적힌 근무지다
            if not re.search(r"[가-힣]", re.sub("|".join(map(re.escape, PROVINCE_NAMES)), "", loc)):
                return "세부 지역 확인 불가"
            return f"근무지 제외: {loc}"
    pmin, pmax = career_range(posting)
    if (cfg.career_max is not None and pmin > cfg.career_max) or (
        pmax is not None and cfg.career_min is not None and pmax < cfg.career_min
    ):
        return f"경력 범위 밖: {f"{pmin}년 이상" if pmax is None else f"{pmin}~{pmax}년"}"
    et = posting.employment_type
    if cfg.employment != "any" and et and CHOICES["employment"][cfg.employment] not in et:
        return f"고용형태 제외: {et}"
    # 기업명이 붙은 title이 아니라 공고명만 본다. 단어 경계로 찾아 "Linux"의 "ux"에 걸리지 않게 한다
    exclude = word_re(tuple(cfg.title_words))
    if exclude and (m := exclude.search(posting.raw_title)):
        return f"공고명 제외 단어: {m.group().lower()}"
    pattern = word_re(tuple(cfg.body_words))
    if pattern:
        if not posting.body_found:
            return None if pattern.search(posting.raw_title) else "직무 확인 불가: 본문 미확인 및 공고명에 필수 신호 없음"
        text = " ".join([posting.title, *(line for lines in posting.sections.values() for line in lines)])
        if not pattern.search(text):
            return "본문에 필수 신호 단어 없음"
    return None


def screen(posting: Posting, today: date, cfg: CollectConfig) -> tuple[Posting, str | None]:
    """본문 경력을 반영한 공고와 제외 사유를 함께 돌려준다."""
    p = with_body_career(posting)
    return p, evaluate(p, today, cfg)
