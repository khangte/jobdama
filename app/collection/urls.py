"""입력 URL 검증과 정규화.

등록된 채용 사이트는 사이트별 공고 상세 경로만 받아 정해진 형식으로 정규화한다.
등록되지 않은 호스트는 '기업 자체 채용 사이트'로 보고 추적 파라미터와 화면 위치용 해시(#top)만 지운다.
"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.models import NormalizedURL, Site

# 추적용으로만 쓰는 파라미터. sn, ref, from, src처럼 공고 번호로도 쓰는 이름은 넣지 않는다(다른 공고가 하나로 합쳐진다)
TRACKING_PARAMS = {
    "gclid", "fbclid", "igshid", "mc_cid", "mc_eid", "utm", "referrer", "referer",
    "t_ref", "t_ref_content", "t_ref_scnid", "relaynonce", "search_uuid", "searchword", "searchtype",
    "paid_fl", "immediately_apply_layer_open", "recommend_ids", "logpath", "rpagecode",
    "inner_source", "inner_medium", "inner_campaign", "inner_term",
}


class UnsupportedURL(ValueError):
    pass


SARAMIN = Site("saramin", "사람인", ("www.saramin.co.kr", "saramin.co.kr", "m.saramin.co.kr"))
JOBKOREA = Site("jobkorea", "잡코리아", ("www.jobkorea.co.kr", "jobkorea.co.kr", "m.jobkorea.co.kr"))
WANTED = Site("wanted", "원티드", ("www.wanted.co.kr", "wanted.co.kr"))
INCRUIT = Site("incruit", "인크루트", ("job.incruit.com", "m.incruit.com", "www.incruit.com"))
# 캐치·자소설닷컴은 httpx 응답에 공고 데이터가 다 있다. 브라우저로 열면 추천 공고가 섞여 오히려 부정확하다.
CATCH = Site("catch", "캐치", ("www.catch.co.kr", "catch.co.kr", "m.catch.co.kr"))
JASOSEOL = Site("jasoseol", "자소설닷컴", ("jasoseol.com", "www.jasoseol.com"))
JUMPIT = Site("jumpit", "점핏", ("jumpit.saramin.co.kr",))
GREETING = Site("greeting", "그리팅", ("*.greetinghr.com",))
RALLIT = Site("rallit", "랠릿", ("www.rallit.com", "rallit.com"))
WORK24 = Site("work24", "고용24", ("www.work24.go.kr", "work24.go.kr"))
REMEMBER = Site("remember", "리멤버", ("career.rememberapp.co.kr",))
LINKEDIN = Site("linkedin", "링크드인", ("www.linkedin.com", "kr.linkedin.com", "linkedin.com"))
PEOPLENJOB = Site("peoplenjob", "피플앤잡", ("www.peoplenjob.com", "peoplenjob.com"))
# OKKY 상세는 브라우저로 그려야 본문이 나온다(httpx 응답에는 제목뿐).
OKKY = Site("okky", "OKKY", ("jobs.okky.kr",), js_rendered=True)
GENERIC = Site("generic", "기업 채용 사이트", (), js_rendered=True)

SITES: tuple[Site, ...] = (SARAMIN, JUMPIT, JOBKOREA, WANTED, INCRUIT, CATCH, JASOSEOL, GREETING,
                       RALLIT, WORK24, REMEMBER, LINKEDIN, PEOPLENJOB, OKKY)

# 지원 대상에서 뺀 사이트. 자체 채용 사이트로 받지 않도록 명시적으로 거절한다.
EXCLUDED_HOSTS: dict[str, str] = {
    "career.programmers.co.kr": "프로그래머스",
    "programmers.co.kr": "프로그래머스",
    "school.programmers.co.kr": "프로그래머스",
}


def site_for_host(host: str) -> Site | None:
    for site in SITES:
        if site.host_allowed(host):
            return site
    return None


def _num(m: re.Match | None) -> str | None:
    return m.group(1) if m else None


# 스킴 없이 적은 "호스트.최상위도메인[:포트][/경로]". 앞의 "//"는 있어도 된다
_SCHEMELESS = re.compile(r"(?://)?(?:[\w-]+\.)+[^\W\d_]{2,}(?::\d+)?(?:[/?#]\S*)?")
# 경로도 www.도 없으면 주소로 보지 않는 파일명, 기술명 확장자(Node.js, resume.pdf). 실제 최상위 도메인(md, py, sh, zip)은 넣지 않는다.
# app/static/home.js의 BARE_RE와 같은 목록이다
_FILE_NAME = re.compile(
    r"(?!www\.)(?:[\w-]+\.)+(?:js|jsx|tsx|json|html|css|hwp|hwpx|pdf|txt|doc|docx|xls|xlsx|ppt|pptx|csv|png|jpg|jpeg|gif)",
    re.IGNORECASE)


def with_scheme(raw: str) -> str:
    """스킴 없이 적은 주소에는 https://를 붙이고, 그 밖의 입력은 그대로 돌려준다.

    사람이 직접 넣은 링크에만 쓴다. normalize에 넣으면 노션 열 값 같은 주소가 아닌 글도 주소로 읽힌다.
    """
    raw = (raw or "").strip()
    return "https://" + raw.removeprefix("//") if _SCHEMELESS.fullmatch(raw) and not _FILE_NAME.fullmatch(raw) else raw


def normalize(raw: str) -> NormalizedURL:
    raw = (raw or "").strip()
    if not raw:
        raise UnsupportedURL("빈 입력")
    try:
        parts = urlsplit(raw)
        _ = parts.port  # 잘못된 포트는 읽을 때 ValueError가 난다
    except ValueError as e:
        raise UnsupportedURL("주소 형식이 올바르지 않음") from e
    if parts.scheme not in ("http", "https"):
        raise UnsupportedURL("http(s) 링크가 아님")
    host = (parts.hostname or "").lower()
    if not host:
        raise UnsupportedURL("호스트가 없음")
    if host in EXCLUDED_HOSTS:
        raise UnsupportedURL(f"{EXCLUDED_HOSTS[host]}는 지원 대상에서 제외됨")
    path = parts.path.rstrip("/") or "/"
    query = {k.lower(): v for k, v in parse_qsl(parts.query, keep_blank_values=True)}
    site = site_for_host(host)

    if site is SARAMIN:
        if path in ("/zf_user/jobs/view", "/zf_user/jobs/relay/view", "/job-search/view"):
            rid = query.get("rec_idx", "")
            if rid.isdigit():
                return NormalizedURL(
                    SARAMIN, f"https://www.saramin.co.kr/zf_user/jobs/view?rec_idx={rid}", rid,
                    (("ends_with", f"rec_idx={rid}"), ("contains", f"rec_idx={rid}&")),
                )
            raise UnsupportedURL("rec_idx(공고 번호)가 없음")
        raise UnsupportedURL("사람인 공고 상세 페이지 링크가 아님")

    if site is JUMPIT:
        n = _num(re.fullmatch(r"/position/(\d+)", path))
        if n:
            return NormalizedURL(JUMPIT, f"https://jumpit.saramin.co.kr/position/{n}", n,
                                 (("ends_with", f"jumpit.saramin.co.kr/position/{n}"),
                                  ("contains", f"jumpit.saramin.co.kr/position/{n}?")))
        raise UnsupportedURL("점핏 포지션 상세 링크가 아님")

    if site is JOBKOREA:
        n = _num(re.fullmatch(r"/recruit/gi_read/(\d+)", path, re.IGNORECASE))
        if n is None and re.fullmatch(r"/recruit/gi_read_comt_ifrm", path, re.IGNORECASE):
            n = query.get("gno") if (query.get("gno") or "").isdigit() else None
        if n:
            return NormalizedURL(JOBKOREA, f"https://www.jobkorea.co.kr/Recruit/GI_Read/{n}", n,
                                 (("ends_with", f"GI_Read/{n}"), ("contains", f"GI_Read/{n}?"),
                                  ("ends_with", f"Gno={n}"), ("contains", f"Gno={n}&")),
                                 extra={"body_url": f"https://www.jobkorea.co.kr/Recruit/GI_Read_Comt_Ifrm?Gno={n}"})
        raise UnsupportedURL("잡코리아 공고 상세 링크가 아님")

    if site is WANTED:
        n = _num(re.fullmatch(r"/wd/(\d+)", path))
        if n:
            return NormalizedURL(WANTED, f"https://www.wanted.co.kr/wd/{n}", n,
                                 (("ends_with", f"wanted.co.kr/wd/{n}"), ("contains", f"wanted.co.kr/wd/{n}?")))
        raise UnsupportedURL("원티드 공고 상세 링크가 아님")

    if site is INCRUIT:
        job = query.get("job", "")
        if path.lower() == "/jobdb_info/jobpost.asp" and job.isdigit():
            return NormalizedURL(INCRUIT, f"https://job.incruit.com/jobdb_info/jobpost.asp?job={job}", job,
                                 (("ends_with", f"job={job}"), ("contains", f"job={job}&")),
                                 extra={"body_url": f"https://job.incruit.com/s_common/jobpost/jobpostcont.asp?job={job}"})
        raise UnsupportedURL("인크루트 공고 상세 링크가 아님")

    if site is CATCH:
        n = _num(re.fullmatch(r"/ncs/recruitinfodetails/(\d+)", path, re.IGNORECASE))
        if n:
            return NormalizedURL(CATCH, f"https://www.catch.co.kr/NCS/RecruitInfoDetails/{n}", n,
                                 (("ends_with", f"RecruitInfoDetails/{n}"), ("contains", f"RecruitInfoDetails/{n}?")),
                                 extra={"body_url": f"https://www.catch.co.kr/controls/recruitDetail/{n}"})
        raise UnsupportedURL("캐치 채용공고 상세 링크가 아님")

    if site is JASOSEOL:
        n = _num(re.fullmatch(r"/recruit/(\d+)", path))
        if n:
            return NormalizedURL(JASOSEOL, f"https://jasoseol.com/recruit/{n}", n,
                                 (("ends_with", f"jasoseol.com/recruit/{n}"), ("contains", f"jasoseol.com/recruit/{n}?")))
        raise UnsupportedURL("자소설닷컴 공고 상세 링크가 아님")

    if site is GREETING:
        m = re.fullmatch(r"(/[a-z]{2})?/o/(\d+)", path)
        if m:
            lang, n = m.group(1) or "", m.group(2)
            url = f"https://{host}{lang}/o/{n}"
            return NormalizedURL(GREETING, url, f"{host}/{n}",
                                 (("ends_with", f"{host}{lang}/o/{n}"), ("ends_with", f"{host}/o/{n}"),
                                  ("contains", f"{host}{lang}/o/{n}?")))
        raise UnsupportedURL("그리팅 공고 상세 링크가 아님")

    if site is RALLIT:
        n = _num(re.fullmatch(r"/positions/(\d+)(?:/.*)?", path))  # 뒤에 제목 slug가 붙을 수 있다
        if n:
            return NormalizedURL(RALLIT, f"https://www.rallit.com/positions/{n}", n,
                                 (("ends_with", f"rallit.com/positions/{n}"), ("contains", f"rallit.com/positions/{n}?")))
        raise UnsupportedURL("랠릿 포지션 상세 링크가 아님")

    if site is WORK24:
        n = query.get("wantedauthno", "")
        # 목록은 공고 유형마다 infoTypeCd가 다르다(CWT, CSI, 워크넷 연계 VALIDATION). 유형이 틀리면 빈 화면이라 그대로 유지한다.
        # 워크넷 연계 공고의 번호는 영숫자다(Dd02...)
        kind, group = query.get("infotypecd", ""), query.get("infotypegroup", "")
        if not (re.fullmatch(r"[A-Za-z]+", kind) and re.fullmatch(r"[a-z_]+", group)):
            kind, group = "CWT", "tb_workinfogubun"
        if path.lower() == "/wk/a/b/1500/empdetailauthview.do" and re.fullmatch(r"[A-Za-z0-9]+", n):
            url = ("https://www.work24.go.kr/wk/a/b/1500/empDetailAuthView.do"
                   f"?wantedAuthNo={n}&infoTypeCd={kind}&infoTypeGroup={group}")
            return NormalizedURL(WORK24, url, n, (("contains", f"wantedAuthNo={n}&"),))
        raise UnsupportedURL("고용24 채용정보 상세 링크가 아님")

    if site is REMEMBER:
        n = _num(re.fullmatch(r"/job/posting/(\d+)", path))
        if n:
            return NormalizedURL(REMEMBER, f"https://career.rememberapp.co.kr/job/posting/{n}", n,
                                 (("ends_with", f"job/posting/{n}"), ("contains", f"job/posting/{n}?")))
        raise UnsupportedURL("리멤버 공고 상세 링크가 아님")

    if site is LINKEDIN:
        n = _num(re.fullmatch(r"/jobs/view/(?:[^/]*-)?(\d+)", path))  # 제목 slug 뒤 숫자가 공고 번호
        if n:
            return NormalizedURL(LINKEDIN, f"https://www.linkedin.com/jobs/view/{n}", n,
                                 (("ends_with", f"linkedin.com/jobs/view/{n}"), ("contains", f"linkedin.com/jobs/view/{n}?")))
        raise UnsupportedURL("링크드인 공고 상세 링크가 아님")

    if site is PEOPLENJOB:
        n = _num(re.fullmatch(r"/jobs/(\d+)", path))
        if n:
            return NormalizedURL(PEOPLENJOB, f"https://www.peoplenjob.com/jobs/{n}", n,
                                 (("ends_with", f"peoplenjob.com/jobs/{n}"), ("contains", f"peoplenjob.com/jobs/{n}?")))
        raise UnsupportedURL("피플앤잡 공고 상세 링크가 아님")

    if site is OKKY:
        n = _num(re.fullmatch(r"/recruits/(\d+)", path))
        if n:
            return NormalizedURL(OKKY, f"https://jobs.okky.kr/recruits/{n}", n,
                                 (("ends_with", f"jobs.okky.kr/recruits/{n}"), ("contains", f"jobs.okky.kr/recruits/{n}?")))
        raise UnsupportedURL("OKKY 공고 상세 링크가 아님")

    return _normalize_generic(parts, host)


def _normalize_generic(parts, host: str) -> NormalizedURL:
    if is_private_host_literal(host):
        raise UnsupportedURL("내부 주소(localhost, 사설 IP)는 받지 않음")
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")]
    path = parts.path or "/"
    netloc = host if parts.port in (None, 80, 443) else f"{host}:{parts.port}"
    # '#/jobs/1', '#!/jobs/1'은 화면을 JS로 바꾸는 사이트의 공고 경로라 남긴다
    fragment = parts.fragment if parts.fragment.startswith(("/", "!/")) else ""
    url = urlunsplit((parts.scheme, netloc, path, urlencode(kept, doseq=True), fragment))
    return NormalizedURL(GENERIC, url, url, ())


def is_private_host_literal(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not ip.is_global


def is_allowed_fetch_url(url: str, site: Site) -> bool:
    """수집 중 요청·이동 대상이 허용되는지(호스트 기준).

    등록 사이트는 해당 사이트 호스트만, 자체 채용 사이트는 사설 주소가 아닌 공개 호스트만 허용한다.
    (자체 사이트의 DNS 결과 검사는 fetcher에서 추가로 한다.)
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    if site is GENERIC:
        return bool(host) and not is_private_host_literal(host)
    return parts.scheme == "https" and site.host_allowed(host)


def same_posting(target: NormalizedURL, final_url: str) -> bool:
    """이동 후 주소가 같은 사이트의 다른 공고면 False. 판단할 수 없으면 True."""
    if target.site is GENERIC:
        return True
    try:
        final = normalize(final_url)
    except UnsupportedURL:
        return True  # 상세 경로가 아닌 곳(로그인, 안내 페이지 등)은 파서가 판단
    if final.site is not target.site:
        return True
    return final.ident == target.ident
