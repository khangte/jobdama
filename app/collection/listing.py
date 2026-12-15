"""사이트별 공고 목록에서 상세 링크를 뽑는다(자동 담기용). 목록 요청 주소와 링크 추출 규칙은 이 모듈에서만 고친다."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, UTC
from urllib.parse import urlencode

from app.collection.collect_config import CollectConfig
from app.collection.urls import (CATCH, INCRUIT, JASOSEOL, JOBKOREA, JUMPIT, LINKEDIN, OKKY, PEOPLENJOB, RALLIT,
                                 REMEMBER, SARAMIN, WANTED, WORK24, Site)

# 목록 요청 전용 Site. urls.py의 SITES·normalize는 건드리지 않는다(API 호스트는 상세 링크로 받지 않음)
JUMPIT_API = replace(JUMPIT, hosts=("jumpit-api.saramin.co.kr",))
REMEMBER_API = replace(REMEMBER, hosts=("career-api.rememberapp.co.kr",))

Pairs = list[tuple[str, str | None]]


@dataclass(frozen=True)
class ListingRequest:
    """목록 요청 하나. body가 있으면 POST다. keyword는 이 요청을 만든 검색어(서버가 못 거르는 사이트의 거름용)."""

    url: str
    body: bytes | None = None
    content_type: str | None = None
    keyword: str = ""


@dataclass(frozen=True)
class ListingSource:
    """자동 담기 대상 사이트와 그 목록 요청들(검색어 × 페이지)."""

    site: Site
    pages: tuple[ListingRequest, ...]


def _one(name: str, values: dict[str, str]) -> dict[str, Pairs]:
    """선택 키 → 변수 하나짜리 쌍 목록 표를 만든다."""
    return {k: [(name, v)] for k, v in values.items()}


_SARAMIN_REGION = {"seoul_gyeonggi": "101000,102000", "seoul": "101000", "gyeonggi": "102000", "incheon": "108000",
                   "busan": "106000", "daegu": "104000", "gwangju": "112000", "daejeon": "105000", "ulsan": "107000",
                   "sejong": "118000", "gangwon": "109000", "chungbuk": "114000", "chungnam": "115000",
                   "jeonbuk": "113000", "jeonnam": "112000", "gyeongbuk": "111000", "gyeongnam": "110000",
                   "jeju": "116000"}

# 사이트 → 필드 → 선택 키 → 쿼리 쌍. 표에 없는 칸(해당 사이트에 대응 코드 없음)은 변수를 보내지 않고 받은 뒤 거른다
SITE_PARAMS: dict[str, dict[str, dict[str, Pairs]]] = {
    "saramin": {
        "job": _one("cat_kewd", {"backend": "84", "frontend": "92", "app": "86", "data_engineer": "83"})
        | _one("cat_mcls", {"ml": "2", "devops": "2"}),
        "region": _one("loc_mcd", _SARAMIN_REGION),
        "career": _one("exp_cd", {"new": "1"}),
        "education": _one("edu_min", {"high": "6", "college": "7", "bachelor": "8", "master": "9", "doctor": "5"}),
        "employment": _one("job_type", {"fulltime": "1", "contract": "2", "intern": "4", "freelance": "9"}),
        # 사람인 sal_min은 2,400만 원부터라 2000은 쿼리 없이 받는다
        "salary": _one("sal_min", {"3000": "11", "4000": "16", "5000": "17"}),
        "sort": _one("recruitSort", {"latest": "reg_dt", "relevance": "relation"}),
    },
    "jobkorea": {
        "job": _one("duty", {"backend": "1000229", "frontend": "1000230", "app": "1000232", "data_engineer": "1000236",
                             "ml": "1000242", "devops": "1000233"}),
        "career": _one("careerType", {"new": "1"}),
        "education": _one("edu", {"high": "3", "college": "4", "bachelor": "5", "master": "6", "doctor": "7"}),
        "employment": _one("jobtype", {"fulltime": "1", "contract": "2", "intern": "3", "freelance": "6"}),
        "salary": {k: [("payType", "1"), ("payMin", k)] for k in ("2000", "3000", "4000", "5000")},
        "sort": _one("ord", {"latest": "RegDtDesc", "relevance": "RelevanceDesc"}),
    },
    "wanted": {
        "job": _one("tag_type_ids", {"backend": "872", "frontend": "669", "data_engineer": "655", "ml": "1634",
                                     "devops": "674"}),
        "region": {"seoul_gyeonggi": [("locations", "seoul.all"), ("locations", "gyeonggi.all")],
                   "seoul": [("locations", "seoul.all")], "gyeonggi": [("locations", "gyeonggi.all")]},
        "sort": _one("job_sort", {"latest": "job.latest_order"}),
    },
    "incruit": {
        "job": _one("occ1", dict.fromkeys(("backend", "frontend", "app", "data_engineer", "ml", "devops"), "150")),
        "career": _one("crr", {"new": "1"}),
        "education": _one("schol", {"high": "40", "college": "50", "bachelor": "60", "master": "70", "doctor": "80"}),
        "employment": _one("jobty", {"fulltime": "1", "contract": "2", "intern": "4", "freelance": "8"}),
    },
    "jumpit": {
        "job": {"backend": [("jobCategory", "1")], "frontend": [("jobCategory", "2")],
                "app": [("jobCategory", "4"), ("jobCategory", "16"), ("jobCategory", "18")],
                "data_engineer": [("jobCategory", "19")], "ml": [("jobCategory", "8")],
                "devops": [("jobCategory", "9")]},
        "region": _one("locationTag", _SARAMIN_REGION),
        "sort": _one("sort", {"latest": "reg_dt", "relevance": "relation"}),
    },
    "catch": {},  # 필터 코드가 검증되지 않아 검색어만 보낸다
}

_FIELD_ORDER = ("job", "region", "career", "education", "employment", "salary", "sort")
_SITES = {"saramin": SARAMIN, "jobkorea": JOBKOREA, "wanted": WANTED, "incruit": INCRUIT, "jumpit": JUMPIT_API, "catch": CATCH,
          "jasoseol": JASOSEOL, "rallit": RALLIT, "work24": WORK24, "remember": REMEMBER_API, "linkedin": LINKEDIN,
          "peoplenjob": PEOPLENJOB, "okky": OKKY}


# 사이트별 기본 쿼리 쌍. 값이 None인 쌍이 검색어 자리다(검색어가 비면 뺀다)
_BASE: dict[str, Pairs] = {
    "saramin": [("searchword", None), ("recruitPageCount", "40")],
    "jobkorea": [("stext", None), ("tabType", "recruit")],
    "wanted": [("country", "kr"), ("query", None), ("limit", "40")],
    "incruit": [("kw", None)],
    "jumpit": [("keyword", None), ("size", "40")],
    # 서버가 curpage·pageSize가 없으면 null을 준다. 키워드 키는 대문자 Keyword
    "catch": [("Keyword", None), ("curpage", "1"), ("pageSize", "40"), ("onRecruitYN", "Y")],
    # 지역·경력 쿼리는 응답으로 확인하지 못해 보내지 않는다(받은 뒤 filters.py가 거른다)
    "rallit": [("keyword", None), ("pageNumber", "1"), ("pageSize", "20")],
    "work24": [("srcKeyword", None), ("pageIndex", "1")],  # keyword= 는 서버가 무시한다
    "linkedin": [("keywords", None), ("location", "South Korea"), ("start", "0")],
    "peoplenjob": [("field", "all"), ("q", None)],
    "okky": [("keyword", None)],  # 정규직 목록 경로는 확인되지 않아 계약직(/contract)만 지원한다
}
_JOBKOREA_PAGES = ("1", "2")  # 잡코리아만 목록 2페이지를 받는다


_ENDPOINT = {
    "saramin": "https://www.saramin.co.kr/zf_user/search/recruit",
    "jobkorea": "https://www.jobkorea.co.kr/Search/",
    "wanted": "https://www.wanted.co.kr/api/v4/jobs",
    "incruit": "https://job.incruit.com/jobdb_list/searchjob.asp",
    "jumpit": "https://jumpit-api.saramin.co.kr/api/positions",
    "catch": "https://www.catch.co.kr/api/v1.0/recruit/information/getRecruitList",
    "rallit": "https://www.rallit.com/api/v1/position",
    "work24": "https://www.work24.go.kr/wk/a/b/1200/retriveDtlEmpSrchList.do",
    "linkedin": "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
    "peoplenjob": "https://www.peoplenjob.com/jobs",
    "okky": "https://jobs.okky.kr/contract",
}
# POST 목록 사이트(검색어는 body에 넣는다)
_REMEMBER_URL = "https://career-api.rememberapp.co.kr/job_postings/search"
_JASOSEOL_URL = "https://jasoseol.com/employment/calendar_list.json"
_POST_SITES = ("remember", "jasoseol")


def _post_request(key: str, kw: str) -> ListingRequest:
    """POST 목록 요청. 리멤버는 검색어를 body에 넣고, 자소설닷컴은 달력 기간만 보낸다(검색어는 받은 뒤 거른다)."""
    if key == "remember":
        body = {"search": {"keywords": [kw] if kw else []}, "page": 1, "per": 30}
        return ListingRequest(_REMEMBER_URL, json.dumps(body).encode(), "application/json", kw)
    now = datetime.now(UTC)  # 달력은 기간 안에 시작한 공고를 주므로 한 달 전부터 받는다
    fmt = "%Y-%m-%dT%H:%M:%S.000Z"
    body = {"start_time": (now - timedelta(days=30)).strftime(fmt), "end_time": (now + timedelta(days=14)).strftime(fmt)}
    return ListingRequest(_JASOSEOL_URL, json.dumps(body).encode(), "application/json", kw)


def _career_pairs(key: str, cfg: CollectConfig) -> Pairs:
    """경력 범위 → 쿼리 쌍. 응답으로 확인한 사이트만 보낸다: 원티드 years(최소·최대), 점핏 career(내 연차=최대)."""
    lo, hi = cfg.career_min, cfg.career_max
    if key == "wanted" and lo is not None and hi is not None:
        return [("years", str(n)) for n in dict.fromkeys((lo, hi))]
    if key == "jumpit" and hi is not None:
        return [("career", str(hi))]
    return []


def build_sources(cfg: CollectConfig) -> tuple[ListingSource, ...]:
    """설정으로 사이트별 목록 요청을 만든다. 순서는 cfg.sites, 사이트마다 검색어별로 요청한다. 대응 코드가 없는 선택은 변수를 뺀다."""
    sources = []
    keywords = cfg.keywords or [""]
    for key in cfg.sites:
        if key not in _SITES:
            continue
        if key in _POST_SITES:
            # 자소설닷컴은 요청이 검색어와 무관해 한 번만 보내고, 검색어 전체를 "\n"으로 이어 keyword에 담아 응답에서 거른다
            kws = ["\n".join(keywords)] if key == "jasoseol" else keywords
            sources.append(ListingSource(_SITES[key], tuple(_post_request(key, kw) for kw in kws)))
            continue
        extra: Pairs = []
        for field in _FIELD_ORDER:
            if field == "career":  # 사람인·잡코리아·인크루트는 신입 코드만 있어 최대 경력이 0일 때만 보낸다
                extra += _career_pairs(key, cfg) or SITE_PARAMS.get(key, {}).get(field, {}).get("new" if cfg.career_max == 0 else "", [])
                continue
            extra += SITE_PARAMS.get(key, {}).get(field, {}).get(getattr(cfg, field), [])
        enc = "cp949" if key == "incruit" else "utf-8"  # 인크루트는 검색어를 cp949로 받는다
        pages = []
        for kw in keywords:
            base = [(k, kw if v is None else v) for k, v in _BASE[key] if v is not None or kw]
            bases = [base + [("Page_No", n)] for n in _JOBKOREA_PAGES] if key == "jobkorea" else [base]
            pages += [ListingRequest(_ENDPOINT[key] + "?" * bool(b + extra) + urlencode(b + extra, safe=",", encoding=enc), keyword=kw)
                      for b in bases]
        sources.append(ListingSource(_SITES[key], tuple(pages)))
    return tuple(sources)


_SARAMIN_RE = re.compile(r"rec_idx=(\d+)")
_JOBKOREA_RE = re.compile(r"/Recruit/GI_Read/(\d+)")
_INCRUIT_INPUT_RE = re.compile(r"<input[^>]*JobPostNoList[^>]*>")
_VALUE_RE = re.compile(r'value="([^"]*)"')


def _unique(ids: list[str]) -> list[str]:
    """순서를 유지하며 중복을 뺀다."""
    return list(dict.fromkeys(ids))


def _incruit_ids(body: str) -> list[str]:
    """숨은 입력 JobPostNoList(쉼표 구분)에서 일반 공고 id만 뽑는다. 광고 영역 링크는 이 목록에 없다."""
    tag = _INCRUIT_INPUT_RE.search(body)
    value = _VALUE_RE.search(tag.group(0)) if tag else None
    return _unique(re.findall(r"\d+", value.group(1))) if value else []


def _has_words(keyword: str, *texts: str) -> bool:
    """검색어의 모든 단어가 텍스트에 있는지(대소문자 무시). 검색어가 비면 참."""
    hay = " ".join(texts).lower()
    return all(w.lower() in hay for w in keyword.split())


def _text(m: re.Match | None) -> str:
    """정규식 그룹 1의 HTML 조각을 태그·공백을 걷어 낸 글로."""
    return re.sub(r"<[^>]+>|\s+", " ", html.unescape(m.group(1))) if m else ""


def extract_links(site_key: str, body: str, career: tuple[int | None, int | None] = (None, None),
                  keyword: str = "") -> list[str]:
    """목록 응답에서 공고 상세 URL을 순서 유지·중복 제거해 뽑는다.

    career=(최소, 최대)의 최대가 있으면 원티드(annual_from)·점핏(minCareer)에서 그 연차를 넘는 항목을 뺀다(값이 없으면 남긴다).
    keyword는 서버가 검색어로 못 거르는 자소설닷컴·링크드인에서 제목·회사에 단어가 모두 있는 항목만 남기는 데 쓴다.
    JSON이 깨졌으면 ValueError.
    """
    limit = float("inf") if career[1] is None else career[1]
    if site_key == "saramin":
        return [f"https://www.saramin.co.kr/zf_user/jobs/view?rec_idx={i}" for i in _unique(_SARAMIN_RE.findall(body))]
    if site_key == "jobkorea":
        return [f"https://www.jobkorea.co.kr/Recruit/GI_Read/{i}" for i in _unique(_JOBKOREA_RE.findall(body))]
    if site_key == "incruit":
        return [f"https://job.incruit.com/jobdb_info/jobpost.asp?job={i}" for i in _incruit_ids(body)]
    if site_key == "wanted":
        try:
            jobs = json.loads(body)["data"]
            return [f"https://www.wanted.co.kr/wd/{j['id']}" for j in jobs if (j.get("annual_from") or 0) <= limit]
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError(f"원티드 목록 형식 오류: {type(e).__name__}") from e
    if site_key == "jumpit":
        try:
            positions = json.loads(body)["result"]["positions"]
            return [f"https://jumpit.saramin.co.kr/position/{p['id']}" for p in positions
                    if (p.get("minCareer") or 0) <= limit]
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError(f"점핏 목록 형식 오류: {type(e).__name__}") from e
    if site_key == "catch":
        try:
            rows = json.loads(body)["recruitData"]
            return _unique([f"https://www.catch.co.kr/NCS/RecruitInfoDetails/{int(r['RecruitID'])}" for r in rows])
        except (KeyError, TypeError, ValueError, AttributeError) as e:  # 조건에 맞는 공고가 없거나 파라미터가 틀리면 null이 온다
            raise ValueError(f"캐치 목록 형식 오류: {type(e).__name__}") from e
    if site_key == "jasoseol":
        try:
            rows = json.loads(body)["employment"]
            return _unique([f"https://jasoseol.com/recruit/{int(r['id'])}" for r in rows
                            if any(_has_words(k, str(r.get("title") or ""), str(r.get("name") or ""))
                                   for k in keyword.split("\n"))])
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ValueError(f"자소설닷컴 목록 형식 오류: {type(e).__name__}") from e
    if site_key == "rallit":
        try:
            items = json.loads(body)["data"]["items"]
            return _unique([f"https://www.rallit.com/positions/{int(d['id'])}" for d in items
                            if (d.get("status") or {}).get("code", "HIRING") == "HIRING"])
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ValueError(f"랠릿 목록 형식 오류: {type(e).__name__}") from e
    if site_key == "remember":
        try:
            return _unique([f"https://career.rememberapp.co.kr/job/posting/{int(d['id'])}" for d in json.loads(body)["data"]])
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ValueError(f"리멤버 목록 형식 오류: {type(e).__name__}") from e
    if site_key == "work24":
        # 목록 행의 href는 &amp;로 이스케이프돼 있다. 정규화가 infoType 쿼리를 유지한다
        found = [html.unescape(m) for m in re.findall(r'href="(/wk/a/b/1500/empDetailAuthView\.do\?[^"]+)"', body)]
        return _unique(["https://www.work24.go.kr" + h for h in found])
    if site_key == "peoplenjob":
        return [f"https://www.peoplenjob.com/jobs/{i}" for i in _unique(re.findall(r'href="https://www\.peoplenjob\.com/jobs/(\d+)', body))]
    if site_key == "linkedin":
        ids = []
        for card in body.split("<li>")[1:]:
            a = re.search(r'href="https://[a-z]+\.linkedin\.com/jobs/view/(?:[^"?]*?-)?(\d+)', card)
            title = re.search(r'base-search-card__title">(.*?)</h3>', card, re.DOTALL)
            comp = re.search(r'base-search-card__subtitle">(.*?)</h4>', card, re.DOTALL)
            # 맞는 공고가 없으면 관계없는 인기 공고를 돌려주므로 제목·회사에 검색어가 있는 것만 남긴다
            if a and title and _has_words(keyword, _text(title), _text(comp)):
                ids.append(a.group(1))
        return [f"https://www.linkedin.com/jobs/view/{i}" for i in _unique(ids)]
    if site_key == "okky":
        # __next_f 청크를 이어 붙인 뒤 result.content 배열을 읽는다. 상세는 jobs.okky.kr/recruits/{id}
        merged = "".join(re.findall(r'self\.__next_f\.push\(\[1,"(.+?)"\]\)', body)).replace('\\"', '"').replace("\\\\", "\\")
        start = merged.find('"result":{"content":')
        if start < 0:
            raise ValueError("OKKY 목록 형식 오류: result 없음")
        try:  # 배열 끝을 괄호로 세면 문자열 안 대괄호에 속으므로 JSON 디코더가 끝을 찾게 한다
            items, _ = json.JSONDecoder().raw_decode(merged, start + len('"result":{"content":'))
            return _unique([f"https://jobs.okky.kr/recruits/{int(d['id'])}" for d in items])
        except (TypeError, KeyError, ValueError) as e:
            raise ValueError(f"OKKY 목록 형식 오류: {type(e).__name__}") from e
    raise ValueError(f"목록을 지원하지 않는 사이트: {site_key}")
