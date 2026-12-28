"""자동 담기 선별 규칙. 기준값은 CollectConfig(화면 /collect)에서 바꾼다."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date

from app.collection.collect_config import CHOICES, CollectConfig
from app.collection.words import expand, find, matches_keyword
from app.models import PROVINCE_NAMES, REGION_NAMES, Posting
from app.notion.blocks import is_remote_only, split_jeonnam_gwangju

_RANK = {None: 0, "신입": 0, "신입/경력": 0, "경력무관": 0, "1년 이상": 1, "2년 이상": 2, "3년 이상": 3}
_YEARS_RE = re.compile(r"(\d{1,2})\s*(?:년\s*(?:차\s*)?(?:이상|↑)|(?:년\s*(?:차\s*)?)?[~\-–]\s*\d{1,2}\s*년)")


# 채용 단계 표기. 직급은 "대리점"처럼 다른 낱말 속에 든 것을 세지 않는다
_STAGES = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"주니어|junior", r"미들|middle\s*level", r"시니어|senior",
    *(rf"(?<![가-힣]){rank}(?:급)?(?![가-힣])" for rank in ("사원", "대리", "과장", "차장", "부장"))))
_STAGE_HEADING_LEN = 15  # 연차 없이 단계만 적은 소제목("[주니어]")으로 볼 길이


def _body_years(posting: Posting) -> int:
    """`자격 요건` 본문(우대 줄 제외)이 요구하는 연차. 없으면 0.

    적힌 연차 중 최댓값이고, 여러 단계(주니어·시니어 등)를 함께 뽑는 공고면 가장 낮은 연차다.
    """
    years: list[int] = []
    stages: set[int] = set()
    for line in posting.sections.get("자격 요건", []):
        if "우대" in line:
            continue
        found = [int(m.group(1)) for m in _YEARS_RE.finditer(line)]
        years += found
        if found or len(line) <= _STAGE_HEADING_LEN:
            stages.update(i for i, stage in enumerate(_STAGES) if stage.search(line))
    if not years:
        return 0
    return min(years) if len(stages) >= 2 else max(years)


def with_body_career(posting: Posting) -> Posting:
    """`자격 요건` 본문(우대 줄 제외)의 연차가 더 높으면 경력 선택값을 올린 사본을 돌려준다."""
    n = _body_years(posting)
    if n <= _RANK.get(posting.career_select, 0):
        return posting
    return replace(posting, career_select=f"{min(n, 3)}년 이상")


_RANGE_RE = re.compile(r"(\d{1,2})\s*(?:년\s*)?[~\-–]\s*(\d{1,2})\s*년")
_MIN_RE = re.compile(r"(\d{1,2})\s*년\s*(?:차\s*)?(?:이상|↑)")
_MAX_ONLY_RE = re.compile(r"\d\s*년?\s*(?:차\s*)?(?:이하|미만|↓)|[~\-–]\s*\d")
_PLAIN_RE = re.compile(r"(?<!\d)(\d{1,2})\s*년(?!제)")  # '경력 5년', '5년~'. '2026년', '4년제'는 연차가 아니다


def career_range(posting: Posting) -> tuple[int, int | None]:
    """공고가 요구하는 연차 범위 (하한, 상한). 상한 None은 제한 없음. 표기가 없으면 (0, None)."""
    raw = posting.career_raw or ""
    lo, hi = 0, None
    if (m := _RANGE_RE.search(raw)):
        lo, hi = int(m.group(1)), int(m.group(2))
    elif (m := _MIN_RE.search(raw)):
        lo = int(m.group(1))
    elif "무관" not in raw and not _MAX_ONLY_RE.search(raw) and (m := _PLAIN_RE.search(raw)):
        lo = int(m.group(1))  # 연차만 적으면 최소 연차로 본다(classify_career와 같은 기준)
    elif raw.strip() == "신입":
        hi = 0
    if "신입" in raw or "졸업예정" in raw:
        lo = 0  # 신입 가능 표기는 경력 하한이 있어도 신입을 받는다(classify_career의 신입/경력과 같은 기준)
    body = _body_years(posting)
    return max(lo, body), hi


# 병역특례 대상자가 아니어도 지원할 수 있다는 표기("병역특례 전문연구요원 가능", "(전문연지원가능)").
# "[병역특례] …", "산업기능요원 채용", "…가능자"는 대상자 전용이라 남긴다
_MILITARY = r"(?:병역\s*특례|병특|전문\s*연구\s*요원|전문연|산업\s*기능\s*요원|산업\s*기능|보충역)"
_MILITARY_OPEN = re.compile(
    rf"{_MILITARY}(?:[\s/,·및()]*{_MILITARY})*[\s()]*(?:(?:지원|채용|편입|전직)\s*)?(?:도\s*)?(?:가능|우대|환영)(?!자)")


ANYWHERE = re.compile(r"지역\s*무관|전국|재택|원격|remote", re.IGNORECASE)  # 재택·원격만이면 아래에서 먼저 회사 주소로 바꾼다


def _has_name(location: str, names: tuple[str, ...]) -> bool:
    """시·도 이름이 주소에 단어 시작으로 들어 있는지 본다. "해운대구"의 "대구"처럼 한글 중간에 낀 건 세지 않는다."""
    return any(re.search(rf"(?<![가-힣]){re.escape(n)}", location) for n in names)


def evaluate(posting: Posting, today: date, cfg: CollectConfig, keywords: tuple[str, ...] = ()) -> str | None:
    """제외 사유를 돌려준다. 통과하면 None. 순서: 마감 → 근무지 → 경력 → 고용형태 → 공고명 → 검색어 → 본문 단어.

    검색어·필수 단어는 공고명·주요 업무·자격 요건에서만 찾는다(우대 사항만으로는 통과하지 않는다).

    keywords는 이 공고를 찾은 검색어들이다. 하나라도 맞으면 통과한다.
    """
    if posting.expired or (posting.deadline and posting.deadline < today):
        return "마감됨"
    loc = posting.location
    if is_remote_only(loc):  # 재택·원격만이면 회사 주소가 그 지역이어야 한다
        loc = posting.company_address
        if cfg.region != "any" and not (loc and _has_name(loc, PROVINCE_NAMES)):
            return "근무지 확인 불가"
    if loc and ANYWHERE.search(loc) and not _has_name(loc, PROVINCE_NAMES):  # 시·도 없는 지역무관 근무지는 어느 지역 조건에도 맞는다
        loc = None
        region_ok = True
    else:
        region_ok = False
    if cfg.region != "any" and not region_ok:
        if not loc:
            return "근무지 확인 불가"
        # 시·도 없이 구 이름만 있는 주소(서초구 …)는 통과시킨다
        area = re.sub(r"(경기(?:도)?)\s+광주시?", r"\1", split_jeonnam_gwangju(loc))  # 경기 광주시는 광주광역시가 아니다
        if not _has_name(area, REGION_NAMES[cfg.region]) and _has_name(area, PROVINCE_NAMES):
            return f"근무지 제외: {loc}"
    area = split_jeonnam_gwangju(loc or "")
    if cfg.region_words and loc and not any(re.search(rf"(?<![가-힣]){re.escape(w)}", area) for w in cfg.region_words):
        # 시·도 이름을 지우고 한글이 남지 않으면 시·도만 적힌 근무지다
        if not re.search(r"[가-힣]", re.sub("|".join(map(re.escape, PROVINCE_NAMES)), "", area)):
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
    synonyms = cfg.synonym_groups
    # 기업명이 붙은 title이 아니라 공고명만 본다. 단어 경계로 찾아 "Linux"의 "ux"에 걸리지 않게 한다
    title = _MILITARY_OPEN.sub(" ", posting.raw_title)
    if m := find(title, cfg.title_words, synonyms):
        return f"공고명 제외 단어: {m.group().lower()}"
    body = [*posting.sections.get("주요 업무", []), *posting.sections.get("자격 요건", [])]
    text = " ".join([posting.raw_title, *body])
    if cfg.keyword_match and keywords and not any(matches_keyword(text, k, synonyms) for k in keywords):
        return f"검색어 불일치: {', '.join(keywords)}"
    required = find(text, cfg.body_words, synonyms)
    if (m := find(" ".join(body), cfg.body_exclude, synonyms)) and not (cfg.exclude_unless_required and required):
        return f"본문 제외 단어: {m.group().lower()}"
    if cfg.body_words and not required:
        if not posting.body_found:
            return "직무 확인 불가: 본문 미확인 및 공고명에 필수 신호 없음"
        return "본문에 필수 신호 단어 없음"
    return None


def _job_label(posting: Posting, cfg: CollectConfig) -> str | None:
    """공고명·주요 업무에 판별 단어가 있는 첫 직무 값. 판별 설정이 없으면 None, 맞는 항목이 없으면 ""."""
    if not cfg.job_labels:
        return None
    text = " ".join([posting.raw_title, *posting.sections.get("주요 업무", [])])
    return next((label for label, words in cfg.job_label_words if find(text, words, cfg.synonym_groups)), "")


def _fit(posting: Posting, cfg: CollectConfig) -> tuple[str | None, str | None]:
    """(직무적합성 등급, 근거). 내 기술 단어가 없으면 (None, None), 주요 업무·자격 요건 중 하나가 없으면 보류 근거만."""
    tasks, requirements = posting.sections.get("주요 업무"), posting.sections.get("자격 요건")
    if not cfg.skill_words:
        return None, None
    if not (tasks and requirements):
        return None, "상세 미확인으로 판단 보류"
    text = " ".join([*tasks, *requirements])
    synonyms = cfg.synonym_groups
    matched: dict[tuple[str, ...], str] = {}  # 동의어 묶음이 같은 단어는 한 번만 센다
    for skill in cfg.skill_words:
        if find(text, (skill,), synonyms):
            matched.setdefault(expand((skill,), synonyms), skill)
    years, low = career_range(posting)[0], cfg.career_min or 0
    if len(matched) >= cfg.fit_top_count and years <= low:
        grade = "최상"
    elif len(matched) >= cfg.fit_high_count and years <= low + 1:
        grade = "상"
    else:
        grade = "중" if len(matched) >= cfg.fit_mid_count else "하"
    skills = ", ".join(matched.values()) or "없음"
    return grade, f"{grade} - 일치 기술: {skills} / 최소 경력 {years}년"


def screen(posting: Posting, today: date, cfg: CollectConfig,
           keywords: tuple[str, ...] = ()) -> tuple[Posting, str | None]:
    """본문 경력을 반영한 공고와 제외 사유를 함께 돌려준다. 통과하면 직무·직무적합성도 채운다."""
    p = with_body_career(posting)
    reason = evaluate(p, today, cfg, keywords)
    if reason is None:
        grade, note = _fit(p, cfg)
        p = replace(p, job_label=_job_label(p, cfg), fit=grade, fit_note=note)
    return p, reason
