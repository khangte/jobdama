"""노션에 보낼 속성 값과 본문 블록을 만든다."""

from __future__ import annotations

from datetime import datetime
import re

from app.models import KST, PROVINCE_NAMES, Posting

NOT_FOUND_TEXT = "공고에서 확인 불가"
MAX_TEXT = 1900  # 노션 rich_text 한 덩어리 한도(2000자) 여유
# 본문 구간 순서(예약 작업과 같은 목차)
BODY_SECTIONS = ("주요 업무", "자격 요건", "우대 사항", "기술 스택", "전형 절차", "복지/기타")

_REGION = re.compile(
    r"(?<![가-힣])(?:서울(?:특별시)?|부산(?:광역시)?|대구(?:광역시)?|인천(?:광역시)?|"
    r"광주(?:광역시)?|대전(?:광역시)?|울산(?:광역시)?|세종(?:특별자치시)?|"
    r"경기(?:도)?|강원(?:특별자치도|도)?|충청북도|충청남도|충북|충남|"
    r"전북특별자치도|전라북도|전라남도|전북|전남|경상북도|경상남도|경북|경남|"
    r"제주(?:특별자치도|도)?|[가-힣]{2,}(?:시|군|구)|[동서남북중]구)(?=$|[^가-힣])"
)
_PROVINCES = {
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "광주광역시": "광주", "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종",
    "경기도": "경기", "강원도": "강원", "강원특별자치도": "강원", "충청북도": "충북",
    "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북", "전라남도": "전남",
    "경상북도": "경북", "경상남도": "경남", "제주도": "제주", "제주특별자치도": "제주",
    # 광주시는 경기에도 있고 제주시는 시, 군, 구 이름이라 줄이지 않는다
    "서울시": "서울", "부산시": "부산", "대구시": "대구", "인천시": "인천", "대전시": "대전", "울산시": "울산", "세종시": "세종",
}


_JEONNAM_GWANGJU = re.compile(r"(?<![가-힣])전남광주(?:통합특별시|특별시)?(?:\s*전체)?(?:\s*([가-힣]+[시군구])(?![가-힣]))?")
_GWANGJU_DISTRICTS = ("동구", "서구", "남구", "북구", "광산구")


def split_jeonnam_gwangju(location: str) -> str:
    """전남과 광주를 합쳐 적은 '전남광주 북구'를 '광주 북구'처럼 나눈다. 시군구가 없으면 둘 다로 본다."""
    def split(m: re.Match) -> str:
        district = m.group(1)
        if district is None:
            return "전남, 광주"
        return f"{'광주' if district in _GWANGJU_DISTRICTS else '전남'} {district}"
    return _JEONNAM_GWANGJU.sub(split, location)


def location_regions(value: str | None) -> list[str]:
    """주소에서 시·도와 시·군·구만 순서대로 추출한다."""
    if not value:
        return []
    value = split_jeonnam_gwangju(value)
    regions = [_PROVINCES.get(match.group(), match.group()) for match in _REGION.finditer(value)
               if not match.group().endswith("입구")]  # "출입구"는 구 이름이 아니다
    bare_city = re.search(r"(?<![가-힣])경기(?:도)?\s+(성남|수원|용인|고양|부천|안양|안산|화성|평택|의정부|남양주|광명|시흥|파주|김포|하남|군포|오산|이천|양주|구리|포천|의왕|안성|여주|양평|동두천|과천)(?=$|[^가-힣])", value)
    if bare_city:
        regions.append(bare_city.group(1))
    return list(dict.fromkeys(regions))


_REMOTE = re.compile(r"재택|원격|remote", re.IGNORECASE)


def is_remote_only(location: str | None) -> bool:
    """근무지가 지역 없이 재택·원격만인지."""
    return bool(location and _REMOTE.search(location) and not location_regions(location)
                and not any(name in location for name in PROVINCE_NAMES))


def workplace(p: Posting) -> str | None:
    """근무지역 열에 넣을 주소. 재택·원격만 있으면 회사 주소다."""
    return p.company_address if is_remote_only(p.location) else p.location


def prop_value(ptype: str, value: str) -> dict:
    """열 형식에 맞는 노션 속성 값 본문을 만든다."""
    if ptype in ("select", "multi_select"):
        value = value.replace(",", " ")  # 선택 옵션 이름에는 쉼표를 쓸 수 없다
    return {
        "title": lambda: {"title": [_rt(value)]},
        "rich_text": lambda: {"rich_text": [_rt(value)]},
        "url": lambda: {"url": value},
        "date": lambda: {"date": {"start": value}},
        "select": lambda: {"select": {"name": value}},
        "multi_select": lambda: {"multi_select": [{"name": value}]},
        "status": lambda: {"status": {"name": value}},
        "relation": lambda: {"relation": [{"id": value}]},
    }[ptype]()


def _rt(text: str, link: str | None = None, bold: bool = False) -> dict:
    """rich_text 조각 하나를 만든다."""
    item: dict = {"type": "text", "text": {"content": text[:MAX_TEXT]}}
    if link:
        item["text"]["link"] = {"url": link}
    if bold:
        item["annotations"] = {"bold": True}
    return item


def _heading(text: str) -> dict:
    """heading_2 블록을 만든다."""
    return {"object": "block", "type": "heading_2", "heading_2": {"rich_text": [_rt(text)]}}


def _bullet(text: str, link: str | None = None) -> dict:
    """글머리 블록을 만든다."""
    return {"object": "block", "type": "bulleted_list_item", "bulleted_list_item": {"rich_text": [_rt(text, link)]}}


def _labeled(label: str, value: str | None) -> dict:
    """'라벨: 값' 글머리 블록을 만든다. 값이 없으면 확인 불가 문구를 넣는다."""
    return {
        "object": "block",
        "type": "bulleted_list_item",
        "bulleted_list_item": {"rich_text": [_rt(f"{label}: ", bold=True), _rt(value or NOT_FOUND_TEXT)]},
    }


def build_children(p: Posting, collected_at: datetime | None = None) -> list[dict]:
    """공고 페이지 본문 블록 목록을 만든다."""
    collected_at = collected_at or datetime.now(KST)
    blocks: list[dict] = []
    if not p.body_found:
        blocks.append({
            "object": "block",
            "type": "callout",
            "callout": {
                "rich_text": [_rt("상세 페이지 미확인 - 원문 링크에서 직접 확인 필요")],
                "icon": {"type": "emoji", "emoji": "⚠️"},
            },
        })

    if p.deadline:
        deadline = p.deadline.isoformat()
    elif p.deadline_raw:
        deadline = p.deadline_raw
    else:
        deadline = None
    if deadline and p.expired:
        deadline += " (마감된 공고)"

    blocks.append(_heading("공고 요약"))
    blocks += [
        _labeled("기업", p.company),
        _labeled("출처", p.source),
        _labeled("근무지", f"{p.location} (재택 근무)" if is_remote_only(p.location) else p.location),
        _labeled("경력 조건", p.career_raw),
        _labeled("고용 형태", p.employment_type),
        _labeled("학력", p.education),
        _labeled("연봉/급여", p.salary),
        _labeled("마감일", deadline),
        *([_labeled("직무적합성 근거", p.fit_note)] if p.fit_note else []),
        _labeled("수집일", collected_at.date().isoformat()),
    ]
    for key in BODY_SECTIONS:
        blocks.append(_heading(key))
        items = p.sections.get(key) or []
        blocks += [_bullet(i) for i in items] if items else [_bullet(NOT_FOUND_TEXT)]
    blocks.append(_heading("원문 링크"))
    blocks.append(_bullet(p.url, link=p.url))
    return blocks
