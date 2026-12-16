"""OKKY(계약직) 공고 파서.

확인한 구조 (2026-12 기준, tests/fixtures 참고): 브라우저로 그린 HTML. h1(공고명), 요약 칸의 라벨/값(계약형태, 필요경력, 근무지역), '프로젝트 소개' 아래 .tiptap 본문. 자유 양식이라 구간 제목이 없으면 본문 전체를 주요 업무로 둔다.
"""

from __future__ import annotations

from dataclasses import replace

from selectolax.lexbor import LexborHTMLParser

from app.models import SECTION_KEYS, Posting
from app.collection.urls import NormalizedURL
from app.parsers.common import clean
from app.parsers.generic import parse_generic
from app.parsers.html import node_lines
from app.parsers.sections import extract_sections, itemize


def parse_okky(html: str, target: NormalizedURL) -> Posting:
    p = parse_generic(html, target, page_sections=False)
    tree = LexborHTMLParser(html)
    lines: list[str] = []
    for node in tree.css(".tiptap"):
        lines += node_lines(node)
    lines = list(dict.fromkeys(lines))  # 같은 소개 문단이 제목 아래 한 번 더 나온다
    sections = extract_sections(lines)
    if lines and not any(sections.get(k) for k in SECTION_KEYS):
        sections = {**sections, "주요 업무": itemize(lines)}
    updates: dict = {}
    for label in tree.css("div.font-medium"):
        if clean(label.text()) == "계약형태" and label.next is not None:
            node = label.next
            while node is not None and node.tag == "-text":
                node = node.next
            if node is not None and clean(node.text()):
                updates["employment_type"] = clean(node.text())
    return replace(p, sections=sections or p.sections, **updates)
