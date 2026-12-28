"""URL 정규화·검증 규칙."""

import pytest

from app.collection.urls import (
    CATCH, GENERIC, GREETING, INCRUIT, JASOSEOL, JOBKOREA, JUMPIT, SARAMIN, WANTED, UnsupportedURL, is_allowed_fetch_url,
    LINKEDIN, OKKY, PEOPLENJOB, RALLIT, REMEMBER, WORK24, normalize, same_posting, with_scheme,
)


CANON = "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=54220010"


@pytest.mark.parametrize("raw", [
    "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=54220010",
    "https://www.saramin.co.kr/zf_user/jobs/relay/view?isMypage=no&rec_idx=54220010&recommend_ids=eJx%3D&view_type=list#seq=0",
    "http://saramin.co.kr/zf_user/jobs/view?rec_idx=54220010&t_ref=search",
    "  https://www.saramin.co.kr/zf_user/jobs/view/?rec_idx=54220010  ",
])
def test_normalize_ok(raw):
    n = normalize(raw)
    assert n.url == CANON and n.ident == "54220010"


@pytest.mark.parametrize("raw", [
    "",
    "saramin.co.kr/zf_user/jobs/view?rec_idx=1",
    "https://www.saramin.co.kr/zf_user/company-info/view?csn=abc",
    "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=abc",
    "https://www.jobkorea.co.kr/Search/?stext=python",
    "https://www.wanted.co.kr/company/10785",
    "https://cashwalk12.career.greetinghr.com/ko/home",
    "ftp://www.saramin.co.kr/zf_user/jobs/view?rec_idx=1",
    "http://localhost:8000/x",
    "http://127.0.0.1/admin",
    "http://192.168.0.1/",
    "http://[::1]/",
])
def test_normalize_rejects(raw):
    with pytest.raises(UnsupportedURL):
        normalize(raw)


def test_lookalike_host_is_generic_not_saramin():
    n = normalize("https://www.saramin.co.kr.evil.com/zf_user/jobs/view?rec_idx=1")
    assert n.site is GENERIC


def test_redirect_allowlist():
    assert is_allowed_fetch_url("https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=1", SARAMIN)
    assert not is_allowed_fetch_url("http://www.saramin.co.kr/zf_user/jobs/view?rec_idx=1", SARAMIN)
    assert not is_allowed_fetch_url("https://other.com/", SARAMIN)
    assert is_allowed_fetch_url("https://other.com/", GENERIC)
    assert not is_allowed_fetch_url("http://10.0.0.5/", GENERIC)


@pytest.mark.parametrize("raw,site,url", [
    ("https://www.jobkorea.co.kr/Recruit/GI_Read/49874788?rPageCode=SL&logpath=21&sn=6&sc=611",
     JOBKOREA, "https://www.jobkorea.co.kr/Recruit/GI_Read/49874788"),
    ("https://www.jobkorea.co.kr/Recruit/GI_Read_Comt_Ifrm?Gno=49874788",
     JOBKOREA, "https://www.jobkorea.co.kr/Recruit/GI_Read/49874788"),
    ("https://m.jobkorea.co.kr/Recruit/GI_Read/49874788", JOBKOREA, "https://www.jobkorea.co.kr/Recruit/GI_Read/49874788"),
    ("https://www.wanted.co.kr/wd/394267?utm_source=x#apply", WANTED, "https://www.wanted.co.kr/wd/394267"),
    ("https://job.incruit.com/jobdb_info/jobpost.asp?job=2610210000297&src=gsw*search",
     INCRUIT, "https://job.incruit.com/jobdb_info/jobpost.asp?job=2610210000297"),
    ("https://m.catch.co.kr/NCS/RecruitInfoDetails/578700", CATCH, "https://www.catch.co.kr/NCS/RecruitInfoDetails/578700"),
    ("https://jasoseol.com/recruit/91234?from=main", JASOSEOL, "https://jasoseol.com/recruit/91234"),
    ("https://jumpit.saramin.co.kr/position/55351984?sort=rsp_rate", JUMPIT, "https://jumpit.saramin.co.kr/position/55351984"),
    ("https://cashwalk12.career.greetinghr.com/ko/o/187921?utm_source=x", GREETING,
     "https://cashwalk12.career.greetinghr.com/ko/o/187921"),
    ("https://recruit.i-sens.com/job_posting/DFUxhzD4?utm_source=linkedin&utm_medium=social&page=2#top",
     GENERIC, "https://recruit.i-sens.com/job_posting/DFUxhzD4?page=2"),
])
def test_normalize_sites(raw, site, url):
    n = normalize(raw)
    assert n.site is site and n.url == url


def test_body_url_for_split_sites():
    assert normalize("https://www.jobkorea.co.kr/Recruit/GI_Read/1").extra["body_url"].endswith("GI_Read_Comt_Ifrm?Gno=1")
    assert "jobpostcont.asp?job=2" in normalize("https://job.incruit.com/jobdb_info/jobpost.asp?job=2").extra["body_url"]


def test_same_posting_detects_other_id():
    t = normalize("https://www.wanted.co.kr/wd/1")
    assert same_posting(t, "https://www.wanted.co.kr/wd/1")
    assert not same_posting(t, "https://www.wanted.co.kr/wd/2")
    assert same_posting(t, "https://www.wanted.co.kr/login?next=/wd/1")  # 상세가 아닌 곳은 파서가 판단


@pytest.mark.parametrize("url", [
    "https://career.programmers.co.kr/job_positions/12345",
    "https://programmers.co.kr/job_positions/1",
])
def test_programmers_excluded(url):
    with pytest.raises(UnsupportedURL, match="프로그래머스"):
        normalize(url)


@pytest.mark.parametrize("url", ["https://[abc", "https://[채용]", "http://a.com:99999/x", "http://a.com:abc/x"])
def test_malformed_url_is_unsupported(url):
    with pytest.raises(UnsupportedURL, match="주소 형식"):
        normalize(url)


@pytest.mark.parametrize("a,b", [
    ("https://a.careers/view.do?sn=12", "https://a.careers/view.do?sn=34"),
    ("https://a.careers/view?ref=A1", "https://a.careers/view?ref=B2"),
    ("https://a.careers/#/jobs/1", "https://a.careers/#/jobs/2"),
    ("https://a.careers/app#!/jobs/1", "https://a.careers/app#!/jobs/2"),
])
def test_generic_keeps_posting_identifier(a, b):
    """공고 번호일 수 있는 파라미터와 해시 경로를 지우면 다른 공고가 같은 공고로 합쳐진다."""
    assert normalize(a).url == a and normalize(b).url == b


W24 = "https://www.work24.go.kr/wk/a/b/1500/empDetailAuthView.do?wantedAuthNo=294072&infoTypeCd=CWT&infoTypeGroup=tb_workinfogubun"


@pytest.mark.parametrize("raw,site,url", [
    ("https://www.rallit.com/positions/3022/%ED%94%84%EB%A1%A0%ED%8A%B8?utm_source=x", RALLIT,
     "https://www.rallit.com/positions/3022"),
    ("https://career.rememberapp.co.kr/job/posting/339144?search=1#top", REMEMBER,
     "https://career.rememberapp.co.kr/job/posting/339144"),
    ("https://kr.linkedin.com/jobs/view/software-engineer-%E2%80%93-python-at-friendliai-4406990239?position=1&trk=x",
     LINKEDIN, "https://www.linkedin.com/jobs/view/4406990239"),
    ("https://www.linkedin.com/jobs/view/4406990239/?refId=x", LINKEDIN, "https://www.linkedin.com/jobs/view/4406990239"),
    ("https://www.peoplenjob.com/jobs/6337208?q=python", PEOPLENJOB, "https://www.peoplenjob.com/jobs/6337208"),
    ("https://www.work24.go.kr/wk/a/b/1500/empDetailAuthView.do?wantedAuthNo=294072&infoTypeCd=CWT&srcKeyword=x",
     WORK24, W24),
    ("https://jobs.okky.kr/recruits/1568902?from=list", OKKY, "https://jobs.okky.kr/recruits/1568902"),
])
def test_normalize_it_sites(raw, site, url):
    n = normalize(raw)
    assert n.site is site and n.url == url


def test_normalize_it_sites_ident_and_flags():
    assert normalize("https://www.rallit.com/positions/3022").ident == "3022"
    assert normalize(W24).ident == "294072"
    assert OKKY.js_rendered and not RALLIT.js_rendered


@pytest.mark.parametrize("raw", [
    "https://www.rallit.com/companies/1", "https://career.rememberapp.co.kr/job/search",
    "https://www.linkedin.com/jobs/search?keywords=x", "https://www.peoplenjob.com/jobs",
    "https://www.work24.go.kr/wk/a/b/1200/retriveDtlEmpSrchList.do", "https://jobs.okky.kr/contract",
])
def test_it_sites_reject_non_detail(raw):
    with pytest.raises(UnsupportedURL):
        normalize(raw)


@pytest.mark.parametrize("qs", [
    "wantedAuthNo=55836431&infoTypeCd=CSI&infoTypeGroup=tb_workinfogubun",
    "wantedAuthNo=Dd02022612150025&infoTypeCd=VALIDATION&infoTypeGroup=tb_workinfoworknet",
])
def test_work24_keeps_posting_type(qs):
    # 목록의 공고 유형(CSI, 워크넷 연계)을 CWT로 바꾸면 빈 화면이 돌아온다
    raw = "https://www.work24.go.kr/wk/a/b/1500/empDetailAuthView.do?" + qs
    assert normalize(raw).url == raw


@pytest.mark.parametrize("raw,url", [
    ("wanted.co.kr/wd/1", "https://www.wanted.co.kr/wd/1"),
    ("www.wanted.co.kr/wd/1", "https://www.wanted.co.kr/wd/1"),
    ("//www.wanted.co.kr/wd/1", "https://www.wanted.co.kr/wd/1"),
    ("  wanted.co.kr:443/wd/1 ", "https://www.wanted.co.kr/wd/1"),
    ("example.com:8080/x", "https://example.com:8080/x"),
    ("http://example.com/x", "http://example.com/x"),
    ("careers.example.com", "https://careers.example.com/"),
    ("www.example.js", "https://www.example.js/"),
    ("example.html/1", "https://example.html/1"),
])
def test_schemeless_input_gets_https(raw, url):
    assert normalize(with_scheme(raw)).url == url


@pytest.mark.parametrize("raw", [
    "아무 메모", "메모", "javascript:alert(1)", "mailto:a@b.com", "a@b.com", "ftp://example.com/x", "file:///etc/passwd",
    "/wd/1", "(wanted.co.kr/wd/1)", "localhost:8000/x", "127.0.0.1/admin", "//192.168.0.1/", "printer.local/x",
    "Node.js", "Vue.js", "자기소개.hwp", "resume.pdf", "메모.txt", "report.DOCX",
])
def test_schemeless_input_still_rejects(raw):
    with pytest.raises(UnsupportedURL):
        normalize(with_scheme(raw))
