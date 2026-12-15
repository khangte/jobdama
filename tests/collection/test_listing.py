"""목록 링크 추출. 실제 사이트 목록 응답(httpx로 받음)과 작은 입력으로 검증한다."""

import json
from urllib.parse import quote_plus

import pytest

from app.collection.collect_config import CollectConfig
from app.collection.listing import SITE_PARAMS, build_sources, extract_links
from app.collection.urls import normalize
from tests.helpers import load

FIXTURES = [("saramin", "listing_saramin.html"), ("jobkorea", "listing_jobkorea.html"),
            ("incruit", "listing_incruit_job.html"), ("wanted", "listing_wanted.json"),
            ("jumpit", "listing_jumpit.json")]
# 자소설닷컴 픽스처는 합성이다: 실제 응답(calendar_list.json)에서 id·title·name·end_time만 남겨 줄였다
NEW_FIXTURES = [("jasoseol", "listing_jasoseol.json"), ("rallit", "listing_rallit.json"), ("work24", "listing_work24.html"),
                ("remember", "listing_remember.json"), ("linkedin", "listing_linkedin.html"),
                ("peoplenjob", "listing_peoplenjob.html"), ("okky", "listing_okky.html")]


@pytest.mark.parametrize("key, name", FIXTURES)
def test_extract_from_real_fixtures(key, name):
    links = extract_links(key, load(name))
    assert len(links) >= 3 and len(set(links)) == len(links)
    for u in links:
        n = normalize(u)
        assert n.url == u and n.site.key == key


@pytest.mark.parametrize("key, name", NEW_FIXTURES)
def test_extract_new_site_fixtures(key, name):
    links = extract_links(key, load(name))
    assert len(links) >= 1 and len(set(links)) == len(links)
    for u in links:
        n = normalize(u)
        assert n.url == u and n.site.key == key


def test_saramin_dedup_relay():
    body = '<a href="/zf_user/jobs/relay/view?rec_idx=1&x=y"></a><a href="/zf_user/jobs/relay/view?rec_idx=1&x=y"></a>rec_idx=2'
    assert extract_links("saramin", body) == [
        "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=1", "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=2"]


def test_wanted_career_range_filter():
    body = '{"data": [{"id": 1, "annual_from": 0}, {"id": 2, "annual_from": 3}, {"id": 3, "annual_from": null}]}'
    assert extract_links("wanted", body, career=(0, 2)) == ["https://www.wanted.co.kr/wd/1", "https://www.wanted.co.kr/wd/3"]
    assert extract_links("wanted", body, career=(0, 1)) == ["https://www.wanted.co.kr/wd/1", "https://www.wanted.co.kr/wd/3"]
    assert len(extract_links("wanted", body)) == 3  # 최대가 None이면 거르지 않는다


@pytest.mark.parametrize("body", ["not json", '{"nope": 1}', '{"data": [1]}'])
def test_wanted_broken_json_is_value_error(body):
    with pytest.raises(ValueError):
        extract_links("wanted", body)


def test_extract_incruit_job():
    links = extract_links("incruit", load("listing_incruit_job.html"))
    assert len(links) == 6 and len(set(links)) == 6
    assert all("jobpost.asp?job=" in u for u in links)
    assert not any("2611040003500" in u for u in links)  # 광고 영역 링크는 JobPostNoList에 없다


def test_extract_jumpit():
    body = load("listing_jumpit.json")
    assert len(extract_links("jumpit", body)) == 5
    assert extract_links("jumpit", body, career=(0, 0)) == ["https://jumpit.saramin.co.kr/position/55330482"]
    assert len(extract_links("jumpit", body, career=(0, 2))) == 3  # minCareer 0·2·1


@pytest.mark.parametrize("body", ["not json", '{"result": {}}', '{"result": {"positions": [1]}}'])
def test_jumpit_broken_json_is_value_error(body):
    with pytest.raises(ValueError, match="점핏 목록 형식 오류|Expecting"):
        extract_links("jumpit", body)


def urls(**kw) -> dict[str, tuple[str, ...]]:
    """설정을 덮어써 만든 사이트별 목록 주소."""
    return {s.site.key: tuple(p.url for p in s.pages) for s in build_sources(CollectConfig(**kw))}


def test_default_urls():
    u = urls()
    assert u["saramin"] == (("https://www.saramin.co.kr/zf_user/search/recruit?searchword=python&recruitPageCount=40"
                            "&loc_mcd=101000,102000&recruitSort=reg_dt"),)
    assert u["jobkorea"] == tuple(f"https://www.jobkorea.co.kr/Search/?stext=python&tabType=recruit&Page_No={n}&ord=RegDtDesc"
                                  for n in (1, 2))
    assert u["wanted"] == (("https://www.wanted.co.kr/api/v4/jobs?country=kr&query=python&limit=40"
                           "&locations=seoul.all&locations=gyeonggi.all&years=0&years=2&job_sort=job.latest_order"),)
    assert u["incruit"] == ("https://job.incruit.com/jobdb_list/searchjob.asp?kw=python",)
    assert u["jumpit"] == (("https://jumpit-api.saramin.co.kr/api/positions?keyword=python&size=40"
                           "&locationTag=101000,102000&career=2&sort=reg_dt"),)


def test_all_any_base_urls():
    u = urls(keywords=[], job="any", region="any", career_min=None, career_max=None, sort="any")
    assert u["saramin"] == ("https://www.saramin.co.kr/zf_user/search/recruit?recruitPageCount=40",)
    assert u["jobkorea"][0] == "https://www.jobkorea.co.kr/Search/?tabType=recruit&Page_No=1"
    assert u["wanted"] == ("https://www.wanted.co.kr/api/v4/jobs?country=kr&limit=40",)
    assert u["incruit"] == ("https://job.incruit.com/jobdb_list/searchjob.asp",)
    assert u["jumpit"] == ("https://jumpit-api.saramin.co.kr/api/positions?size=40",)


def test_unmapped_choice_omits_param():
    u = urls(region="busan")
    assert "locations" not in u["wanted"][0]
    assert "loc_mcd=106000" in u["saramin"][0] and "locationTag=106000" in u["jumpit"][0]
    u = urls(salary="4000")
    assert "salary" not in u["incruit"][0] and "sal_min" not in u["incruit"][0]
    assert "sal_min=16" in u["saramin"][0] and "payType=1&payMin=4000" in u["jobkorea"][0]
    u = urls(salary="2000")
    assert "sal_min" not in u["saramin"][0] and "payType=1&payMin=2000" in u["jobkorea"][0]
    u = urls(job="app")
    assert "tag_type_ids" not in u["wanted"][0]
    assert "jobCategory=4&jobCategory=16&jobCategory=18" in u["jumpit"][0]
    assert "cat_mcls=2" in urls(job="ml")["saramin"][0]
    assert "job_sort" not in urls(sort="relevance")["wanted"][0]


def test_career_new_params():
    u = urls(career_min=0, career_max=0)
    assert "exp_cd=1" in u["saramin"][0] and "careerType=1" in u["jobkorea"][0]
    assert u["wanted"][0].count("years=") == 1 and "years=0" in u["wanted"][0]
    assert "crr=1" in u["incruit"][0] and "career=0" in u["jumpit"][0]


def test_keyword_encoding():
    u = urls(keywords=["데이터 엔지니어"])
    assert f"searchword={quote_plus('데이터 엔지니어')}" in u["saramin"][0]
    assert f"kw={quote_plus('데이터 엔지니어', encoding='cp949')}" in u["incruit"][0]


def test_sites_subset_order():
    sources = build_sources(CollectConfig(sites=["jumpit", "saramin"]))
    assert tuple(s.site.key for s in sources) == ("saramin", "jumpit")
    assert sources[1].site.hosts == ("jumpit-api.saramin.co.kr",)


def test_site_params_example():
    assert SITE_PARAMS["jumpit"]["job"]["app"] == [("jobCategory", "4"), ("jobCategory", "16"), ("jobCategory", "18")]


def test_catch_url_and_extract():
    """캐치 목록 주소 조립과 RecruitID → 상세 URL 변환·중복 제거를 확인한다."""
    assert urls()["catch"] == (("https://www.catch.co.kr/api/v1.0/recruit/information/getRecruitList"
                                "?Keyword=python&curpage=1&pageSize=40&onRecruitYN=Y"),)
    body = '{"recruitData": [{"RecruitID": 575584}, {"RecruitID": "578557"}, {"RecruitID": 575584}], "intTotalRecordCount": 3}'
    links = extract_links("catch", body)
    assert links == [f"https://www.catch.co.kr/NCS/RecruitInfoDetails/{i}" for i in (575584, 578557)]
    assert normalize(links[0]).url == links[0]


@pytest.mark.parametrize("body", ["null", "not json", '{"recruitData": [1]}', '{"recruitData": [{"RecruitID": "x"}]}'])
def test_catch_broken_is_value_error(body):
    """캐치 목록 응답이 null·깨진 JSON·잘못된 행이면 ValueError를 낸다."""
    with pytest.raises(ValueError):
        extract_links("catch", body)


def test_career_range_params():
    """원티드는 최소·최대 years, 점핏은 최대 연차 career. 최대가 2 이상이면 사람인·잡코리아·인크루트에는 신입 코드를 안 보낸다."""
    u = urls(career_min=1, career_max=3)
    assert "years=1&years=3" in u["wanted"][0] and "career=3" in u["jumpit"][0]
    assert "exp_cd" not in u["saramin"][0] and "careerType" not in u["jobkorea"][0] and "crr=" not in u["incruit"][0]
    u = urls(career_min=None, career_max=None)
    assert "years" not in u["wanted"][0] and "career" not in u["jumpit"][0]


def test_build_sources_multi_keyword():
    (src,) = build_sources(CollectConfig(sites=["saramin"], keywords=["a", "b"]))
    assert [(p.keyword, "searchword=" + p.keyword in p.url) for p in src.pages] == [("a", True), ("b", True)]
    (jk,) = build_sources(CollectConfig(sites=["jobkorea"], keywords=["a", "b"]))
    assert len(jk.pages) == 4  # 검색어 × 2페이지


def test_post_listing_has_body():
    for key in ("remember", "jasoseol"):
        (src,) = build_sources(CollectConfig(sites=[key], keywords=["python"]))
        page = src.pages[0]
        assert page.body and page.content_type == "application/json" and page.keyword == "python"
    (rem,) = build_sources(CollectConfig(sites=["remember"], keywords=["python"]))
    assert json.loads(rem.pages[0].body)["search"] == {"keywords": ["python"]}
    assert rem.site.hosts == ("career-api.rememberapp.co.kr",)


def test_get_listing_urls_new_sites():
    u = urls(sites=["rallit", "work24", "linkedin", "peoplenjob", "okky"])
    assert u["rallit"] == ("https://www.rallit.com/api/v1/position?keyword=python&pageNumber=1&pageSize=20",)
    assert u["work24"] == ("https://www.work24.go.kr/wk/a/b/1200/retriveDtlEmpSrchList.do?srcKeyword=python&pageIndex=1",)
    assert "keywords=python&location=South+Korea" in u["linkedin"][0]
    assert u["peoplenjob"] == ("https://www.peoplenjob.com/jobs?field=all&q=python",)
    assert u["okky"] == ("https://jobs.okky.kr/contract?keyword=python",)


def test_linkedin_keyword_filter():
    """제목·회사에 검색어 단어가 모두 없는 카드는 뺀다."""
    body = load("listing_linkedin.html")
    assert len(extract_links("linkedin", body)) >= 1
    assert extract_links("linkedin", body, keyword="zzzz없는단어") == []
    assert "https://www.linkedin.com/jobs/view/4406990239" in extract_links("linkedin", body, keyword="python developer")


def test_jasoseol_single_request_for_many_keywords():
    (src,) = build_sources(CollectConfig(sites=["jasoseol"], keywords=["LIG", "python"]))
    assert len(src.pages) == 1 and src.pages[0].keyword == "LIG\npython"
    body = load("listing_jasoseol.json")
    assert extract_links("jasoseol", body, keyword="LIG\nzzzz") == ["https://jasoseol.com/recruit/105604"]
    assert len(extract_links("jasoseol", body, keyword="LIG\n")) == 5  # 빈 검색어가 섞이면 전부


def test_jasoseol_keyword_filter():
    body = load("listing_jasoseol.json")
    assert len(extract_links("jasoseol", body)) == 5
    assert extract_links("jasoseol", body, keyword="LIG") == ["https://jasoseol.com/recruit/105604"]


@pytest.mark.parametrize("key", ["jasoseol", "rallit", "remember", "okky"])
def test_new_site_broken_is_value_error(key):
    with pytest.raises(ValueError):
        extract_links(key, "not json")
