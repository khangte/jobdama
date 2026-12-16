from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")

SECTION_KEYS = ("주요 업무", "자격 요건", "우대 사항", "전형 절차")  # 하나라도 있으면 본문이 있는 공고
EXTRA_SECTION_KEYS = ("기술 스택", "복지/기타")  # 저장 본문에만 쓰는 구간

# 근무지 키 → 선별에서 주소에 있는지 볼 시·도 이름(별칭 포함). "충청" 같은 단독 별칭은 북·남을 못 가르므로 뺀다
REGION_NAMES: dict[str, tuple[str, ...]] = {
    "seoul_gyeonggi": ("서울", "경기"), "seoul": ("서울",), "gyeonggi": ("경기",), "incheon": ("인천",),
    "busan": ("부산",), "daegu": ("대구",), "gwangju": ("광주",), "daejeon": ("대전",), "ulsan": ("울산",),
    "sejong": ("세종",), "gangwon": ("강원",), "chungbuk": ("충북", "충청북도"), "chungnam": ("충남", "충청남도"),
    "jeonbuk": ("전북", "전라북도"), "jeonnam": ("전남", "전라남도"), "gyeongbuk": ("경북", "경상북도"),
    "gyeongnam": ("경남", "경상남도"), "jeju": ("제주",),
}
# REGION_NAMES에 나오는 모든 시·도 이름을 중복 없이 모은 목록(주소에서 시·도를 찾을 때 쓴다)
PROVINCE_NAMES: tuple[str, ...] = tuple(dict.fromkeys(n for names in REGION_NAMES.values() for n in names))


@dataclass(frozen=True)
class Site:
    """지원하는 채용 사이트 한 곳의 식별 정보."""

    key: str
    name: str
    hosts: tuple[str, ...]          # 허용 호스트(정확히 일치). '*.' 로 시작하면 하위 도메인 허용
    js_rendered: bool = False       # httpx 응답에 공고 내용이 없을 가능성이 커서 Playwright 우선
    verified: bool = True           # 실제 공고 HTML로 파서를 확인했는지

    def host_allowed(self, host: str) -> bool:
        """호스트가 이 사이트의 허용 목록에 있는지 돌려준다."""
        host = (host or "").lower()
        for h in self.hosts:
            if h.startswith("*."):
                if host.endswith(h[1:]) and host != h[2:]:
                    return True
            elif host == h:
                return True
        return False


@dataclass(frozen=True)
class NormalizedURL:
    """검증·정규화를 마친 공고 URL."""

    site: Site
    url: str                       # 노션에 저장할 정규화 URL
    ident: str                     # 사이트 안의 공고 번호(자체 사이트는 정규화 URL)
    # 노션 URL 속성 중복 조회 조건 (연산자, 값). equals(url)은 항상 포함한다.
    match: tuple[tuple[str, str], ...] = field(default=())
    extra: dict = field(default_factory=dict, compare=False, hash=False)


class JobStatus(str, Enum):
    PROCESSING = "처리 중"
    SAVED = "저장 완료"
    PARTIAL = "부분 저장"
    EXISTS = "이미 있음"
    FETCH_FAILED = "수집 실패"
    SAVE_FAILED = "저장 실패"
    INVALID = "입력 오류"
    SKIPPED = "저장 안 함"  # 자동 담기에서 선별 조건에 걸려 저장하지 않은 공고
    PREVIEW = "저장 대상"  # 자동 담기 미리보기에서 조건을 통과한 공고

    @property
    def css(self) -> str:
        """화면 배지·카드에 붙일 클래스 이름."""
        return {
            JobStatus.PROCESSING: "processing",
            JobStatus.SAVED: "saved",
            JobStatus.PARTIAL: "partial",
            JobStatus.EXISTS: "exists",
            JobStatus.FETCH_FAILED: "failed",
            JobStatus.SAVE_FAILED: "failed",
            JobStatus.INVALID: "failed",
            JobStatus.SKIPPED: "skipped",
            JobStatus.PREVIEW: "preview",
        }[self]

    @property
    def group(self) -> str:
        """수집 결과 집계·필터용 묶음."""
        return {
            JobStatus.PROCESSING: "processing",
            JobStatus.SAVED: "saved",
            JobStatus.PARTIAL: "saved",
            JobStatus.PREVIEW: "saved",
            JobStatus.EXISTS: "exists",
            JobStatus.SKIPPED: "skipped",
            JobStatus.FETCH_FAILED: "failed",
            JobStatus.SAVE_FAILED: "failed",
            JobStatus.INVALID: "failed",
        }[self]


@dataclass
class Job:
    input_url: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    normalized_url: str | None = None
    site: str | None = None
    status: JobStatus = JobStatus.PROCESSING
    message: str = ""
    title: str | None = None
    company: str | None = None  # 수집기가 확정한 회사명
    notion_url: str | None = None
    page_id: str | None = None  # URL이 같은 것으로 확인된 노션 페이지(새로 만들었거나 URL로 찾음). 마감 확인·고치기 대상
    deadline_check: dict | None = None  # 마지막 마감 확인 결과(JobService.check_deadline)
    deadline_store: object = field(default=None, repr=False, compare=False)  # 확인에 쓴 노션 연결. 바뀌면 고치기를 막는다
    created_at: datetime = field(default_factory=lambda: datetime.now(KST))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "input_url": self.input_url,
            "normalized_url": self.normalized_url,
            "site": self.site,
            "status": self.status.value,
            "message": self.message,
            "title": self.title,
            "company": self.company,
            "notion_url": self.notion_url,
            "deadline_check": self.deadline_check,
            "created_at": self.created_at.isoformat(),
        }


@dataclass
class Posting:
    source: str
    url: str
    title: str  # 노션 공고명 형식: [기업명] 공고명
    raw_title: str
    company: str | None
    career_raw: str | None = None
    career_select: str | None = None
    employment_type: str | None = None
    location: str | None = None
    deadline: date | None = None
    deadline_raw: str | None = None
    expired: bool = False
    sections: dict[str, list[str]] = field(default_factory=dict)
    education: str | None = None  # 학력
    salary: str | None = None  # 연봉/급여
    company_address: str | None = None  # 사이트가 주는 회사 주소. 재택 근무 공고의 지역 판단에 쓴다
    # 아래는 자동 담기 선별이 설정으로 채운다. 판단할 수 없으면 비운다
    job_label: str | None = None  # 직무
    fit: str | None = None  # 직무적합성 등급
    fit_note: str | None = None  # 직무적합성 근거

    @property
    def body_found(self) -> bool:
        return any(self.sections.get(k) for k in SECTION_KEYS)
