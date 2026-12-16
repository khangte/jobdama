"""수집 조건 설정 모델과 파일 저장·불러오기."""

import json

import pytest
from pydantic import ValidationError

from app.collection.collect_config import (
    CHOICES, CONFIG_PROBLEM, SITE_KEYS, CollectConfig, load_config, load_presets, save_config,
)
from app.models import REGION_NAMES


def first_error(**kw):
    """잘못된 값으로 모델을 만들어 첫 오류를 돌려준다."""
    with pytest.raises(ValidationError) as e:
        CollectConfig(**kw)
    return e.value.errors()[0]


def test_defaults():
    c = CollectConfig()
    assert c.keywords == ["python"] and c.sites == list(SITE_KEYS[:6]) and c.max_per_site == 20
    assert c.job == "any" and c.region == "seoul_gyeonggi" and (c.career_min, c.career_max) == (0, 2) and c.region_words == []
    assert c.education == c.employment == c.salary == "any" and c.sort == "latest"
    assert c.title_exclude_words and all(w == w.lower() for w in c.title_exclude_words)
    assert c.body_signal_words == c.body_exclude_words == [] and c.exclude_unless_required
    assert {"시니어", "팀장", "강사", "영업", "산업기능요원", "보충역"} <= set(c.title_words)
    assert not {"프론트엔드", "디자이너", "기획", "qa", "풀스택"} & set(c.title_words)
    assert "시니어, senior, 석사, 박사" in c.title_exclude_words


def test_choices_start_with_any():
    assert set(CHOICES) == {"job", "region", "education", "employment", "salary", "sort"}
    for v in CHOICES.values():
        assert next(iter(v)) == "any" and v["any"] == "무관"
    assert set(CHOICES["region"]) - {"any"} == set(REGION_NAMES)


def test_keyword_rules():
    assert CollectConfig(keywords=["  데이터 엔지니어 "]).keywords == ["데이터 엔지니어"]
    assert CollectConfig(keywords=[""]).keywords == []
    e = first_error(keywords=["a" * 31])
    assert e["type"] == "keywords" and e["msg"] == "검색어는 30자 이내로 입력하세요."
    e = first_error(keywords=["😀"])
    assert e["type"] == "keywords" and e["msg"] == "인크루트 검색에 쓸 수 없는 글자가 있어요."


@pytest.mark.parametrize("field, value", [("job", "python"), ("region", "평양"), ("sort", ""), ("education", None)])
def test_choice_rejects_unknown(field, value):
    e = first_error(**{field: value})
    assert e["type"] == field and e["msg"] == "목록에서 고르세요."


def test_lists_normalized():
    assert CollectConfig(title_exclude_words=[" Senior ", "senior", "", "C++"]).title_exclude_words == ["senior", "c++"]


def test_words_keep_comma_groups():
    c = CollectConfig(title_exclude_words=[" Senior ,시니어,, senior", "시니어", "lead"])
    assert c.title_exclude_words == ["senior, 시니어", "lead"] and c.title_words == ["senior", "시니어", "lead"]


def test_word_limits():
    word = "a" * 31
    e = first_error(body_signal_words=[word])
    assert e["type"] == "body_signal_words" and e["msg"] == "단어는 30자 이내로 입력하세요: " + word
    e = first_error(title_exclude_words=[f"w{i}" for i in range(101)])
    assert e["type"] == "title_exclude_words" and e["msg"] == "단어는 100개까지 넣을 수 있어요."


def test_sites_rules():
    e = first_error(sites=[])
    assert e["type"] == "sites" and e["msg"] == "사이트를 하나 이상 고르세요."
    e = first_error(sites=["nope"])
    assert e["type"] == "sites" and e["msg"] == "알 수 없는 사이트예요: nope"
    assert CollectConfig(sites=["jumpit", "saramin", "saramin"]).sites == ["saramin", "jumpit"]


@pytest.mark.parametrize("value", [0, 41, "abc", None, True, 2.5, "2.5", "2e1", ""])
def test_max_per_site_range(value):
    e = first_error(max_per_site=value)
    assert e["type"] == "max_per_site" and e["msg"] == "1~40 사이 숫자를 입력하세요."


def test_max_per_site_accepts_bounds():
    assert CollectConfig(max_per_site=40).max_per_site == 40 and CollectConfig(max_per_site="1").max_per_site == 1


@pytest.mark.parametrize(("field", "value"), [
    ("keywords", None), ("keywords", 5), ("sites", "saramin"), ("sites", None), ("sites", [1]),
    ("title_exclude_words", [1]), ("title_exclude_words", "abc"), ("body_signal_words", None),
])
def test_type_errors_use_field_name(field, value):
    assert first_error(**{field: value})["type"] == field


def test_load_non_utf8_returns_defaults_with_problem(tmp_path):
    path = tmp_path / "s.json"
    path.write_bytes("{\"keyword\": \"가\"}".encode("cp949"))
    assert load_config(path) == (CollectConfig(), CONFIG_PROBLEM)


def test_load_missing_returns_defaults(tmp_path):
    assert load_config(tmp_path / "x.json") == (CollectConfig(), None)


def test_load_corrupt_returns_defaults_with_problem(tmp_path):
    p = tmp_path / "x.json"
    p.write_text("{", encoding="utf-8")
    assert load_config(p) == (CollectConfig(), CONFIG_PROBLEM)


def test_load_invalid_values_returns_defaults(tmp_path):
    p = tmp_path / "x.json"
    p.write_text(json.dumps({"region": "mars"}), encoding="utf-8")
    assert load_config(p) == (CollectConfig(), CONFIG_PROBLEM)


def test_save_then_load_roundtrip(tmp_path):
    p = tmp_path / "data" / "x.json"
    cfg = CollectConfig(keyword="데이터 엔지니어", region="busan", sites=["jumpit"])
    save_config(p, cfg)
    assert load_config(p) == (cfg, None)
    assert not p.with_name("x.json.tmp").exists() and "데이터 엔지니어" in p.read_text(encoding="utf-8")


def test_legacy_keyword_and_career_migrate():
    cfg = CollectConfig.model_validate({"keyword": "데이터 엔지니어", "career": "upto1"})
    assert cfg.keywords == ["데이터 엔지니어"]
    assert (cfg.career_min, cfg.career_max) == (0, 1)


@pytest.mark.parametrize("old,rng", [("any", (None, None)), ("new", (0, 0)), ("upto2", (0, 2))])
def test_legacy_career_values(old, rng):
    cfg = CollectConfig.model_validate({"career": old})
    assert (cfg.career_min, cfg.career_max) == rng


def test_legacy_empty_keyword_becomes_empty_list():
    assert CollectConfig.model_validate({"keyword": ""}).keywords == []


def test_career_min_over_max_rejected():
    e = first_error(career_min=5, career_max=3)
    assert e["loc"] == ("career_max",) or e["type"] == "career_max"
    assert e["msg"] == "최소 경력이 최대보다 클 수 없어요."


def test_keywords_limit_and_dedupe():
    assert first_error(keywords=list("abcdef"))["type"] == "keywords"
    assert CollectConfig(keywords=["a", " a ", ""]).keywords == ["a"]


def test_dump_has_no_legacy_keys():
    d = CollectConfig().model_dump()
    assert "keyword" not in d and "career" not in d


def test_load_presets_legacy_file(tmp_path):
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"x": {"keyword": "django", "career": "new"}}), encoding="utf-8")
    p = load_presets(path)["x"]
    assert p.keywords == ["django"] and (p.career_min, p.career_max) == (0, 0)


def test_new_site_keys_accepted():
    assert CollectConfig(sites=["okky", "saramin"]).sites == ["saramin", "okky"]


def test_region_words_normalized():
    assert CollectConfig(region_words=[" 광명 ", "", "광명", "안양"]).region_words == ["광명", "안양"]
