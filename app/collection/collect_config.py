"""자동 담기 조건 모델. 화면(/collect)에서 바꾸고 data/collect_settings.json에 저장한다."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.collection.words import word_key

log = logging.getLogger("jobdama.collect_config")

# 지원하는 수집 사이트 키(화면 표시·정렬 순서의 기준)
SITE_KEYS = ("saramin", "jobkorea", "wanted", "incruit", "jumpit", "catch", "jasoseol", "rallit", "work24", "remember", "linkedin", "peoplenjob", "okky")
# 기본으로 켜는 사이트(새 사이트는 사용자가 켠다)
DEFAULT_SITES = SITE_KEYS[:6]
# 사이트 키 → 화면에 보여줄 한글 이름
SITE_NAMES = {"saramin": "사람인", "jobkorea": "잡코리아", "wanted": "원티드", "incruit": "인크루트", "jumpit": "점핏", "catch": "캐치",
              "jasoseol": "자소설닷컴", "rallit": "랠릿", "work24": "고용24", "remember": "리멤버", "linkedin": "링크드인",
              "peoplenjob": "피플앤잡", "okky": "OKKY"}

# 모든 선택지에 공통으로 들어가는 "무관" 항목
_ANY = {"any": "무관"}
# 필드 이름 → {선택 키: 화면 표시 이름}. 검증(_choice)과 화면 선택 상자가 함께 쓴다
CHOICES: dict[str, dict[str, str]] = {
    "job": {**_ANY, "backend": "백엔드·서버", "frontend": "프론트엔드", "app": "앱", "data_engineer": "데이터 엔지니어",
            "ml": "AI·머신러닝", "devops": "DevOps·인프라"},
    "region": {**_ANY, "seoul_gyeonggi": "서울·경기", "seoul": "서울", "gyeonggi": "경기", "incheon": "인천",
                "busan": "부산", "daegu": "대구", "gwangju": "광주", "daejeon": "대전", "ulsan": "울산", "sejong": "세종",
                "gangwon": "강원", "chungbuk": "충북", "chungnam": "충남", "jeonbuk": "전북", "jeonnam": "전남",
                "gyeongbuk": "경북", "gyeongnam": "경남", "jeju": "제주"},
    "education": {**_ANY, "high": "고졸", "college": "초대졸", "bachelor": "대졸(4년)", "master": "석사", "doctor": "박사"},
    "employment": {**_ANY, "fulltime": "정규직", "contract": "계약직", "intern": "인턴", "freelance": "프리랜서"},
    "salary": {**_ANY, "2000": "2,000만 원 이상", "3000": "3,000만 원 이상", "4000": "4,000만 원 이상", "5000": "5,000만 원 이상"},
    "sort": {**_ANY, "latest": "최신순", "relevance": "관련도순"},
}
# 경력 연차 선택지(화면용): "" 무관, "0" 신입, "1"~"10" 년
CAREER_OPTIONS: dict[str, str] = {"": "무관", "0": "신입", **{str(n): f"{n}년" for n in range(1, 11)}}
# 옛 경력 선택 키 → (career_min, career_max)
_LEGACY_CAREER = {"any": (None, None), "new": (0, 0), "upto1": (0, 1), "upto2": (0, 2)}

# 설정 파일을 못 읽어 기본값으로 시작했을 때 화면에 띄우는 경고 문구
CONFIG_PROBLEM = "설정 파일을 읽지 못해 기본값을 쓰고 있어요. 저장하면 새로 만들어요."
# 저장한 조건(프리셋)의 최대 개수 / 이름의 최대 글자 수
MAX_PRESETS, MAX_PRESET_NAME = 20, 20
# 선별 단어 한 개의 최대 글자 수 / 단어 목록의 최대 개수 / 검색어의 최대 글자 수
MAX_WORD_LEN, MAX_WORDS, MAX_KEYWORD_LEN = 30, 100, 30
# 검색어 최대 개수 / 세부 지역 단어의 최대 개수·글자 수
MAX_KEYWORDS, MAX_REGION_WORDS, MAX_REGION_WORD_LEN = 5, 20, 10

# 제목에 있으면 공고에서 뺄 단어 기본값(시니어·프론트엔드·비개발 직군 등). 한 항목이 한 줄, 비슷한 단어는 쉼표로 묶는다
DEFAULT_TITLE_EXCLUDE_WORDS = (
    "시니어, senior, 석사, 박사",
    "팀장, 팀리드, 테크리드, lead, leader, head, principal",
    "프론트엔드, frontend, front-end, 웹퍼블리셔, 퍼블리셔, 풀스택",
    "디자이너, UI, UX",
    "ios, android, 안드로이드",
    "로봇, robot, 제품 개발, 반도체, CAE",
    "QA, 검증, 검수, 품질, 품질보증, 공정",
    "강사, 강의",
    "영업, 세일즈, sales, 기획",
    "인사담당, 인사팀, 총무, 법무, 사무",
    "재무, 회계, 펀드",
    "CS, 고객센터",
    "의학",
    "산업기능요원, 산업기능, 병역특례, 병특, 전문연구요원",
)
# 본문에 하나도 없으면 공고에서 뺄 신호 단어 기본값
DEFAULT_BODY_SIGNAL_WORDS = (
    "python, 파이썬",
    "django, fastapi, flask",
    "데이터 엔지니어, data engineer",
    "데이터 엔지니어링, data engineering",
    "etl, elt",
    "데이터 파이프라인, data pipeline",
)
# 같은 말의 한글·영문·띄어쓰기 표기 묶음. 직무와 무관하게 자주 쓰는 것만 둔다
DEFAULT_SYNONYMS = (
    "데이터 엔지니어, data engineer, 데이터엔지니어",
    "데이터 엔지니어링, data engineering",
    "데이터 분석가, data analyst",
    "데이터 사이언티스트, data scientist",
    "데이터 파이프라인, data pipeline",
    "백엔드, backend, back-end, 서버 개발, server",
    "프론트엔드, frontend, front-end",
    "풀스택, fullstack, full-stack, full stack",
    "머신러닝, machine learning, ml",
    "인공지능, ai",
    "기획, pm, po, product manager, product owner",
    "디자이너, designer",
    "파이썬, python",
    "자바, java",
    "자바스크립트, javascript, js",
    "타입스크립트, typescript, ts",
    "쿠버네티스, kubernetes, k8s",
    "데브옵스, devops",
)


def _error(field: str, message: str, **ctx) -> PydanticCustomError:
    """오류 type을 필드 이름으로 낸다. 화면이 type으로 오류를 해당 필드에 붙인다."""
    return PydanticCustomError(field, message, ctx or None)


class CollectConfig(BaseModel):
    """자동 담기 조건: 사이트 공통 검색 필터 8개와 우리 쪽 선별 조건 4개."""

    # 수집할 사이트 키 목록
    sites: list[str] = Field(default_factory=lambda: list(DEFAULT_SITES))
    # 사이트당 가져올 최대 공고 수(1~40)
    max_per_site: int = 20
    # 검색어(최대 5개, 각 30자, cp949로 인코딩 가능해야 함). 비면 검색어 없이 찾는다
    keywords: list[str] = Field(default_factory=lambda: ["python"])
    # 직무 필터(CHOICES["job"] 키)
    job: str = "any"
    # 근무지 필터(CHOICES["region"] 키)
    region: str = "seoul_gyeonggi"
    # 경력 범위(년, 0~10, None은 제한 없음)
    career_min: int | None = 0
    career_max: int | None = 2
    # 선별: 근무지에 이 단어가 하나는 있어야 통과(비면 검사 안 함)
    region_words: list[str] = Field(default_factory=list)
    # 학력 필터(CHOICES["education"] 키)
    education: str = "any"
    # 고용 형태 필터(CHOICES["employment"] 키)
    employment: str = "any"
    # 최소 연봉 필터(CHOICES["salary"] 키, 단위 만 원)
    salary: str = "any"
    # 검색 결과 정렬 기준(CHOICES["sort"] 키)
    sort: str = "latest"
    # 선별: 제목에 이 단어가 있으면 제외(소문자 비교)
    title_exclude_words: list[str] = Field(default_factory=lambda: list(DEFAULT_TITLE_EXCLUDE_WORDS), validate_default=True)
    # 선별: 공고명·주요 업무·자격 요건에 이 단어가 하나도 없으면 제외, 목록이 비면 검사 안 함(소문자 비교)
    body_signal_words: list[str] = Field(default_factory=lambda: list(DEFAULT_BODY_SIGNAL_WORDS), validate_default=True)
    # 선별: 주요 업무·자격 요건에 있으면 제외
    body_exclude_words: list[str] = Field(default_factory=list)
    # 본문 제외 단어가 있어도 필수 단어가 함께 있으면 남긴다("Java, Python 중 하나" 같은 공고)
    exclude_unless_required: bool = True
    # 선별: 그 공고를 찾은 검색어가 공고명·주요 업무·자격 요건에 없으면 제외
    keyword_match: bool = True
    # 같은 뜻 단어 묶음(한 줄 = 한 묶음). 받아 온 공고를 거를 때만 쓰고 사이트 검색어는 늘리지 않는다
    synonyms: list[str] = Field(default_factory=lambda: list(DEFAULT_SYNONYMS), validate_default=True)

    # 직무 판별: 한 줄이 "노션 직무 값: 단어, 단어". 위에서부터 처음 맞는 값을 쓴다
    job_labels: list[str] = Field(default_factory=list)
    # 내 기술 단어. 비면 직무적합성을 매기지 않는다
    my_skills: list[str] = Field(default_factory=list)
    # 직무적합성 최상·상·중에 필요한 기술 일치 개수
    fit_top_count: int = 3
    fit_high_count: int = 2
    fit_mid_count: int = 1

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy(cls, data: object) -> object:
        """옛 설정의 keyword·career 키를 keywords·career_min/max로 바꾼다."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if "keyword" in data:
            kw = data.pop("keyword")
            if "keywords" not in data:
                data["keywords"] = [kw] if isinstance(kw, str) and kw.strip() else []
        if "career" in data:
            old = data.pop("career")
            if "career_min" not in data and "career_max" not in data and old in _LEGACY_CAREER:
                data["career_min"], data["career_max"] = _LEGACY_CAREER[old]
        return data

    @field_validator("sites", "keywords", "region_words", "title_exclude_words", "body_signal_words",
                     "synonyms", "job_labels", "my_skills",
                     "body_exclude_words", mode="before")
    @classmethod
    def _str_list(cls, v: object, info) -> object:
        """문자열 목록이 아닌 값은 필드 이름의 오류로 막는다. region_words는 쉼표로 받은 문자열도 나눈다."""
        if info.field_name == "region_words" and isinstance(v, str):
            v = v.split(",")
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise _error(info.field_name, "목록 형식이 올바르지 않아요.")
        return v

    @field_validator("career_min", "career_max", mode="before")
    @classmethod
    def _career_year(cls, v: object, info) -> object:
        """빈 값은 None, 아니면 0~10 정수만 받는다."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if isinstance(v, str) and v.strip().isdigit():
            v = int(v)
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10:
            raise _error(info.field_name, "0~10 사이 숫자를 고르세요.")
        return v

    @model_validator(mode="after")
    def _career_order(self) -> CollectConfig:
        if self.career_min is not None and self.career_max is not None and self.career_min > self.career_max:
            raise _error("career_max", "최소 경력이 최대보다 클 수 없어요.")
        return self

    @field_validator("keywords")
    @classmethod
    def _keywords(cls, v: list[str]) -> list[str]:
        """공백을 지우고 빈 값·중복을 버린다. 개수·길이와 cp949 인코딩 가능 여부를 본다(인크루트가 cp949로 받는다)."""
        v = list(dict.fromkeys(k.strip() for k in v if k.strip()))
        if len(v) > MAX_KEYWORDS:
            raise _error("keywords", "검색어는 5개까지 넣을 수 있어요.")
        for k in v:
            if len(k) > MAX_KEYWORD_LEN:
                raise _error("keywords", "검색어는 30자 이내로 입력하세요.")
            try:
                k.encode("cp949")
            except UnicodeEncodeError:
                raise _error("keywords", "인크루트 검색에 쓸 수 없는 글자가 있어요.") from None
        return v

    @field_validator("region_words")
    @classmethod
    def _region_words(cls, v: list[str]) -> list[str]:
        """공백을 지우고 빈 값·중복을 버린 뒤 개수·길이를 제한한다."""
        v = list(dict.fromkeys(w.strip() for w in v if w.strip()))
        if len(v) > MAX_REGION_WORDS:
            raise _error("region_words", "세부 지역은 20개까지 넣을 수 있어요.")
        if any(len(w) > MAX_REGION_WORD_LEN for w in v):
            raise _error("region_words", "세부 지역 단어는 10자 이내로 입력하세요.")
        return v

    @field_validator("sites")
    @classmethod
    def _sites(cls, v: list[str]) -> list[str]:
        """모르는 사이트를 막고 중복을 지운 뒤 SITE_KEYS 순서로 정렬한다."""
        for key in v:
            if key not in SITE_KEYS:
                raise _error("sites", "알 수 없는 사이트예요: {site}", site=key)
        if not v:
            raise _error("sites", "사이트를 하나 이상 고르세요.")
        return [k for k in SITE_KEYS if k in v]

    @field_validator("max_per_site", mode="before")
    @classmethod
    def _max_per_site(cls, v: object) -> int:
        """정수(또는 정수 문자열) 1~40만 받는다."""
        if isinstance(v, str) and v.strip().isdigit():
            v = int(v)
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 40:
            raise _error("max_per_site", "1~40 사이 숫자를 입력하세요.")
        return v

    @field_validator("job", "region", "education", "employment", "salary", "sort", mode="before")
    @classmethod
    def _choice(cls, v: object, info) -> object:
        """CHOICES에 있는 키만 받는다."""
        if not isinstance(v, str) or v not in CHOICES[info.field_name]:
            raise _error(info.field_name, "목록에서 고르세요.")
        return v

    @field_validator("title_exclude_words", "body_signal_words", "body_exclude_words", "my_skills")
    @classmethod
    def _words(cls, v: list[str], info) -> list[str]:
        """한 항목을 한 줄로 보고 쉼표로 단어를 나눈다. 단어는 공백을 지우고 소문자로 바꾸며, 앞 줄에 나온 중복과 빈 줄을 버린 뒤 단어 길이·개수를 제한한다."""
        seen: set[str] = set()
        lines = []
        for line in v:
            words = [w for w in dict.fromkeys(x.strip().lower() for x in line.split(",")) if w and w not in seen]
            for w in words:
                if len(w) > MAX_WORD_LEN:
                    raise _error(info.field_name, "단어는 30자 이내로 입력하세요: {word}", word=w)
            seen.update(words)
            if words:
                lines.append(", ".join(words))
        if len(seen) > MAX_WORDS:
            raise _error(info.field_name, "단어는 100개까지 넣을 수 있어요.")
        return lines

    @field_validator("synonyms")
    @classmethod
    def _synonyms(cls, v: list[str]) -> list[str]:
        """단어 목록과 같은 정리를 하되, 한 단어가 두 묶음에 있으면 막는다."""
        owner: dict[str, int] = {}
        lines, count = [], 0
        for line in v:
            words = [w for w in dict.fromkeys(x.strip().lower() for x in line.split(",")) if word_key(w)]
            if not words:
                continue
            for w in words:
                if len(w) > MAX_WORD_LEN:
                    raise _error("synonyms", "단어는 30자 이내로 입력하세요: {word}", word=w)
                if owner.setdefault(word_key(w), len(lines)) != len(lines):
                    raise _error("synonyms", "두 묶음에 들어 있는 단어가 있어요: {word}", word=w)
            count += len(words)
            lines.append(", ".join(words))
        if count > MAX_WORDS:
            raise _error("synonyms", "단어는 100개까지 넣을 수 있어요.")
        return lines

    @field_validator("job_labels")
    @classmethod
    def _job_labels(cls, v: list[str]) -> list[str]:
        """"값: 단어, 단어" 형식을 확인한다. 값은 그대로, 단어는 소문자로 둔다."""
        lines, count = [], 0
        for line in v:
            if not line.strip():
                continue
            label, _, rest = line.replace("：", ":").partition(":")
            label = label.strip()
            words = [w for w in dict.fromkeys(x.strip().lower() for x in rest.split(",")) if word_key(w)]
            if not label or not words or "," in label:
                raise _error("job_labels", "'직무 값: 단어, 단어' 형식으로 입력하세요: {line}", line=line.strip())
            if len(label) > MAX_WORD_LEN or any(len(w) > MAX_WORD_LEN for w in words):
                raise _error("job_labels", "직무 값과 단어는 30자 이내로 입력하세요: {line}", line=line.strip())
            count += len(words)
            lines.append(f"{label}: {', '.join(words)}")
        if count > MAX_WORDS:
            raise _error("job_labels", "단어는 100개까지 넣을 수 있어요.")
        return lines

    @field_validator("fit_top_count", "fit_high_count", "fit_mid_count", mode="before")
    @classmethod
    def _fit_count(cls, v: object, info) -> int:
        if isinstance(v, str) and v.strip().isdigit():
            v = int(v)
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 20:
            raise _error(info.field_name, "1~20 사이 숫자를 입력하세요.")
        return v

    @model_validator(mode="after")
    def _fit_order(self) -> CollectConfig:
        if not self.fit_top_count >= self.fit_high_count >= self.fit_mid_count:
            raise _error("fit_top_count", "일치 개수는 최상 ≥ 상 ≥ 중 순서로 입력하세요.")
        return self

    @property
    def job_label_words(self) -> list[tuple[str, list[str]]]:
        """(직무 값, 판별 단어 목록)을 적힌 순서로."""
        return [(label, words.split(", ")) for label, _, words in (line.rpartition(": ") for line in self.job_labels)]

    @property
    def body_exclude(self) -> list[str]:
        """본문 제외 단어를 펼친 목록."""
        return split_words(self.body_exclude_words)

    @property
    def skill_words(self) -> list[str]:
        """내 기술 단어를 펼친 목록."""
        return split_words(self.my_skills)

    @property
    def synonym_groups(self) -> list[list[str]]:
        """동의어 묶음마다의 단어 목록."""
        return [line.split(", ") for line in self.synonyms]

    @property
    def title_words(self) -> list[str]:
        """공고명 제외 단어를 줄·쉼표 구분 없이 펼친 목록."""
        return split_words(self.title_exclude_words)

    @property
    def body_words(self) -> list[str]:
        """본문 필수 신호 단어를 줄·쉼표 구분 없이 펼친 목록."""
        return split_words(self.body_signal_words)


def split_words(lines: list[str]) -> list[str]:
    """검증을 거친 줄 목록("a, b")을 단어 목록으로 펼친다."""
    return [w for line in lines for w in line.split(", ")]


def load_config(path: Path) -> tuple[CollectConfig, str | None]:
    """저장된 설정을 읽는다. 파일이 없으면 기본값, 읽기·형식·검증에 실패하면 기본값과 경고 문구."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return CollectConfig(), None
    except (OSError, UnicodeDecodeError) as e:  # UTF-8이 아닌 파일도 기본값으로 시작한다
        log.warning("수집 설정 읽기 실패: %s", e)
        return CollectConfig(), CONFIG_PROBLEM
    try:
        return CollectConfig.model_validate(json.loads(text)), None
    except (ValueError, ValidationError) as e:  # JSONDecodeError와 ValidationError 모두 ValueError
        log.warning("수집 설정이 올바르지 않아 기본값을 씀: %s", e)
        return CollectConfig(), CONFIG_PROBLEM


def write_json(path: Path, data: object) -> None:
    """같은 폴더의 임시 파일에 쓴 뒤 교체해, 쓰다 끊겨도 이전 파일이 깨지지 않게 한다. OSError는 그대로 올린다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def save_config(path: Path, cfg: CollectConfig) -> None:
    """설정을 파일에 저장한다. OSError는 그대로 올린다."""
    write_json(path, cfg.model_dump())


def load_presets(path: Path) -> dict[str, CollectConfig]:
    """저장한 조건 목록(이름 → 조건)을 읽는다. 파일이 없거나 깨졌으면 빈 목록, 검증에 실패한 항목은 버린다."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:  # shortcut: 깨진 파일은 다음 저장 때 덮어쓴다, 잃으면 안 될 만큼 쌓이면 백업을 남길 것
        log.warning("저장한 조건 읽기 실패: %s", e)
        return {}
    presets = {}
    for name, cfg in (raw.items() if isinstance(raw, dict) else ()):
        try:
            presets[name] = CollectConfig.model_validate(cfg)
        except ValidationError as e:
            log.warning("저장한 조건 %r이 올바르지 않아 뺌: %s", name, e)
    return presets


def save_presets(path: Path, presets: dict[str, CollectConfig]) -> None:
    """저장한 조건 목록을 파일에 저장한다. OSError는 그대로 올린다."""
    write_json(path, {name: cfg.model_dump() for name, cfg in presets.items()})
