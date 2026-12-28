"""저장 본문 목차와 학력·급여·기술 스택·복지 인식."""

from app.models import Posting
from app.notion.blocks import NOT_FOUND_TEXT, build_children
from app.parsers.sections import extract_sections
from tests.helpers import load, parse_saramin
from app.collection.urls import normalize
from app.parsers.dispatch import parse_pages


def text(block):
    return "".join(t["text"]["content"] for t in block[block["type"]]["rich_text"])


def test_body_outline_order():
    blocks = build_children(Posting(source="s", url="https://x", title="t", raw_title="t", company="A",
                                    fit_note="하 - 일치 기술 없음"))
    assert [text(b) for b in blocks if b["type"] == "heading_2"] == [
        "공고 요약", "주요 업무", "자격 요건", "우대 사항", "기술 스택", "전형 절차", "복지/기타", "원문 링크"]
    summary = [text(b) for b in blocks[2 if blocks[0]["type"] == "callout" else 1:][:10]]
    assert [s.split(":")[0] for s in summary] == [
        "기업", "출처", "근무지", "경력 조건", "고용 형태", "학력", "연봉/급여", "마감일", "직무적합성 근거", "수집일"]
    assert f"학력: {NOT_FOUND_TEXT}" in summary
    assert [text(b) for b in blocks].count(NOT_FOUND_TEXT) == 6  # 내용이 없는 본문 구간마다 하나


def test_extra_section_headings():
    got = extract_sections(["자격 요건", "[실무 경험 및 기술 스택]", "Python", "Tech Stack", "Airflow", "복리후생", "점심 제공"])
    assert got == {"자격 요건": ["[실무 경험 및 기술 스택]", "Python"], "기술 스택": ["Airflow"], "복지/기타": ["점심 제공"]}


def test_summary_values_from_sites():
    p = parse_saramin("saramin_55434315.html", "55434315")
    assert p.education and "대" in p.education and p.salary
    q = parse_pages(normalize("https://www.jobkorea.co.kr/Recruit/GI_Read/49874788"),
                    {"main": load("jobkorea_49874788.html")})
    assert q.education == "학력무관" and q.salary == "회사 내규에 따름"


def test_fit_line_only_when_evaluated():
    def lines(**kw):
        p = Posting(source="s", url="https://x", title="t", raw_title="t", company="A", **kw)
        return [b["bulleted_list_item"]["rich_text"][0]["text"]["content"]
                for b in build_children(p) if b["type"] == "bulleted_list_item"]

    assert "직무적합성 근거: " not in lines()
    assert "직무적합성 근거: " in lines(fit_note="중 - 일치 기술: python")
